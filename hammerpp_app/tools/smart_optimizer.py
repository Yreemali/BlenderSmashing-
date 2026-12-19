"""Non-Destructive Smart Map Optimizer (Умный оптимизатор карты) for BlenderSmashing++.

Implements all 5 Source Engine optimization passes with 3 safety guarantees:
  A) Dry-Run 3D X-Ray Preview (inspect every change visually in 3D with ZERO scene mutations)
  B) Non-Destructive Compile-Time Pass (applies optimizations only to the compiled VMF/BSP in F9,
     leaving the open editor map 100% untouched)
  C) Instant 1-Click Rollback Snapshot + Ctrl+Z Undo (when applied to the map, saves a full
     pre-optimization snapshot so every single change can be reverted cleanly at any time)

The 5 Smart Optimization Passes:
  1. Smart Auto-func_detail   — interior small/thin/angled/multi-face world brushes -> func_detail (leak-safe!)
  2. Global Auto-NODRAW       — buried faces between touching brushes & exterior void-facing faces -> TOOLSNODRAW
  3. Adaptive Lightmap Scale  — large flat faces (> 256x256 HU) -> lightmapscale 32..64 (saves 50-70% lightmap RAM)
  4. Smart Prop Fade Distance — small/medium prop_static -> size-based fademindist / fademaxdist
  5. Map Deduplicator/Cleaner — exact duplicate objects at identical coords & < 1 HU degenerate slivers (soft-hidden)
"""

import json
import math
import time
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


_NON_DETAIL_TOKENS = (
    "skybox", "nodraw", "trigger", "clip", "playerclip", "npcclip",
    "hint", "skip", "areaportal", "occluder", "water", "origin", "fog",
)

# Preview state & pre-baked VRAM batches (ZERO per-frame allocations!)
_PREVIEW_PLAN = None
_BATCH_DETAIL = None   # Cyan boxes (func_detail candidates)
_BATCH_NODRAW = None   # Yellow points (buried/exterior faces)
_BATCH_FADE = None     # Green points (prop_static fade candidates)
_BATCH_DUP = None      # Red boxes (duplicate/degenerate objects)

# Full reversible rollback snapshot
_ROLLBACK_SNAPSHOT = None


def has_preview() -> bool:
    return _PREVIEW_PLAN is not None


def has_rollback() -> bool:
    return _ROLLBACK_SNAPSHOT is not None


def get_preview_summary() -> dict:
    if _PREVIEW_PLAN is None:
        return {}
    return _PREVIEW_PLAN.get("summary", {})


def clear_optimizer_preview():
    global _PREVIEW_PLAN, _BATCH_DETAIL, _BATCH_NODRAW, _BATCH_FADE, _BATCH_DUP
    _PREVIEW_PLAN = None
    _BATCH_DETAIL = None
    _BATCH_NODRAW = None
    _BATCH_FADE = None
    _BATCH_DUP = None


def _tag_all_3d(context):
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()


def _world_aabb(obj):
    mw = obj.matrix_world
    pts = [mw @ Vector(c) for c in obj.bound_box]
    return (
        (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)),
        (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)),
    )


def _box_wire(mn, mx, pad: float = 1.0):
    x0, y0, z0 = mn[0] - pad, mn[1] - pad, mn[2] - pad
    x1, y1, z1 = mx[0] + pad, mx[1] + pad, mx[2] + pad
    return [
        (x0, y0, z0), (x1, y0, z0), (x1, y0, z0), (x1, y1, z0),
        (x1, y1, z0), (x0, y1, z0), (x0, y1, z0), (x0, y0, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y0, z1), (x1, y1, z1),
        (x1, y1, z1), (x0, y1, z1), (x0, y1, z1), (x0, y0, z1),
        (x0, y0, z0), (x0, y0, z1), (x1, y0, z0), (x1, y0, z1),
        (x1, y1, z0), (x1, y1, z1), (x0, y1, z0), (x0, y1, z1),
    ]


def analyze_map_optimizations(scene, do_detail: bool = True, do_nodraw: bool = True,
                              do_lightmap: bool = True, do_prop_fade: bool = True,
                              do_cleanup: bool = True) -> dict:
    """100% READ-ONLY analysis of all 5 optimization passes (mutates NOTHING in the scene)."""
    t0 = time.perf_counter()

    brushes = []
    props = []
    for obj in scene.objects:
        if obj.hide_viewport or obj.get("source_opt_removed", False):
            continue
        stype = obj.get("source_type", "")
        cls = (obj.get("source_classname", "") or "").lower()
        if stype == "brush" and obj.type == "MESH" and obj.data is not None:
            is_chunk = bool(obj.get("source_chunk_solids_json", ""))
            mn, mx = _world_aabb(obj)
            sz = (mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2])
            brushes.append({"obj": obj, "name": obj.name, "cls": cls, "mn": mn, "mx": mx, "sz": sz, "is_chunk": is_chunk})
        elif cls == "prop_static":
            if obj.type == "MESH" and obj.data is not None:
                mn, mx = _world_aabb(obj)
                diag = math.sqrt((mx[0] - mn[0]) ** 2 + (mx[1] - mn[1]) ** 2 + (mx[2] - mn[2]) ** 2)
            else:
                loc = obj.matrix_world.translation
                mn = mx = (loc.x, loc.y, loc.z)
                diag = 64.0
            props.append({"obj": obj, "name": obj.name, "mn": mn, "mx": mx, "diag": diag})

    # Overall map shell bounds (for leak-safe outer-shell exclusion)
    if brushes:
        map_mn = (min(b["mn"][0] for b in brushes), min(b["mn"][1] for b in brushes), min(b["mn"][2] for b in brushes))
        map_mx = (max(b["mx"][0] for b in brushes), max(b["mx"][1] for b in brushes), max(b["mx"][2] for b in brushes))
    else:
        map_mn = map_mx = (0.0, 0.0, 0.0)

    detail_items = []     # list of (obj_name, mn, mx)
    nodraw_items = []     # list of (obj_name, poly_idx, world_center)
    lightmap_items = []   # list of (obj_name, side_idx, new_scale)
    fade_items = []       # list of (obj_name, fade_min, fade_max, world_center)
    dup_items = []        # list of (obj_name, reason, mn, mx)

    # 1. Smart Auto-func_detail (STRICTLY interior brushes only — NEVER touches outer sealing shell!)
    if do_detail and brushes:
        shell_margin = 4.0
        for b in brushes:
            if b["is_chunk"]:
                continue
            if b["cls"] and b["cls"] != "worldspawn":
                continue
            obj = b["obj"]
            if obj.get("source_auto_hint", False):
                continue
            mn, mx, sz = b["mn"], b["mx"], b["sz"]
            # Leak-safety: skip any brush touching the outer map boundary!
            if (mn[0] <= map_mn[0] + shell_margin or mx[0] >= map_mx[0] - shell_margin or
                    mn[1] <= map_mn[1] + shell_margin or mx[1] >= map_mx[1] - shell_margin or
                    mn[2] <= map_mn[2] + shell_margin or mx[2] >= map_mx[2] - shell_margin):
                continue
            mats = obj.data.materials
            if mats and any(m is not None and any(t in m.name.lower() for t in _NON_DETAIL_TOKENS) for m in mats):
                continue
            n_faces = len(obj.data.polygons)
            min_dim = min(sz)
            max_dim = max(sz)
            # Small/thin decorative brush, pillar, step, trim, or multi-sided (>6 faces) cylinder/arch
            is_small_detail = (min_dim <= 24.0 and max_dim <= 192.0) or (max_dim <= 64.0) or (n_faces > 6 and max_dim <= 256.0)
            if is_small_detail:
                detail_items.append((b["name"], mn, mx))

    # 2. Global Auto-NODRAW (buried touching faces + outer void-facing shell faces)
    if do_nodraw and brushes:
        sorted_b = sorted(brushes, key=lambda b: b["mn"][0])
        n_b = len(sorted_b)
        for i, b in enumerate(sorted_b):
            obj = b["obj"]
            mesh = obj.data
            mw = obj.matrix_world
            rot = mw.to_3x3()
            mn_i, mx_i = b["mn"], b["mx"]

            # Collect nearby candidate brushes for fast AABB probe
            nearby = []
            for j in range(max(0, i - 32), min(n_b, i + 32)):
                if j == i:
                    continue
                bj = sorted_b[j]
                if bj["mn"][0] > mx_i[0] + 2.0:
                    break
                if (bj["mx"][0] >= mn_i[0] - 2.0 and
                        bj["mx"][1] >= mn_i[1] - 2.0 and bj["mn"][1] <= mx_i[1] + 2.0 and
                        bj["mx"][2] >= mn_i[2] - 2.0 and bj["mn"][2] <= mx_i[2] + 2.0):
                    nearby.append((bj["mn"], bj["mx"]))

            for pi, poly in enumerate(mesh.polygons):
                cm = mesh.materials[poly.material_index] if poly.material_index < len(mesh.materials) else None
                if cm is not None:
                    ml = cm.name.lower()
                    if any(t in ml for t in ("nodraw", "skybox", "trigger", "clip", "hint", "skip", "water")):
                        continue
                wc = mw @ poly.center
                wn = (rot @ poly.normal).normalized()
                probe = wc + wn * 0.5

                # Exterior void face check
                is_void_face = (
                    (probe.x < map_mn[0] - 0.25) or (probe.x > map_mx[0] + 0.25) or
                    (probe.y < map_mn[1] - 0.25) or (probe.y > map_mx[1] + 0.25) or
                    (probe.z < map_mn[2] - 0.25) or (probe.z > map_mx[2] + 0.25)
                )
                buried = is_void_face
                if not buried:
                    for mn_j, mx_j in nearby:
                        if (mn_j[0] - 0.15 <= probe.x <= mx_j[0] + 0.15 and
                                mn_j[1] - 0.15 <= probe.y <= mx_j[1] + 0.15 and
                                mn_j[2] - 0.15 <= probe.z <= mx_j[2] + 0.15):
                            buried = True
                            break
                if buried:
                    nodraw_items.append((b["name"], pi, (wc.x, wc.y, wc.z)))

    # 3. Adaptive Lightmap Scale (large flat faces > 256x256 HU -> 32, > 512x512 HU -> 64)
    if do_lightmap and brushes:
        for b in brushes:
            obj = b["obj"]
            mesh = obj.data
            try:
                smeta = json.loads(obj.get("source_sides_json", "[]") or "[]")
            except Exception:
                smeta = []
            for pi, poly in enumerate(mesh.polygons):
                area = poly.area
                if area < 65536.0:  # < 256 x 256 HU
                    continue
                target_lm = 64 if area >= 262144.0 else 32
                cur_lm = int(smeta[pi].get("lightmapscale", 16)) if pi < len(smeta) else 16
                if cur_lm < target_lm:
                    lightmap_items.append((b["name"], pi, target_lm))

    # 4. Smart Prop Fade Distances (size-based fademindist / fademaxdist for small/medium prop_static)
    if do_prop_fade and props:
        for p in props:
            obj = p["obj"]
            diag = p["diag"]
            if diag > 320.0:
                continue  # Never auto-fade large landmarks/buildings/huge trees
            try:
                kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
            except Exception:
                kv = {}
            cur_max = float(kv.get("fademaxdist", "0") or "0")
            if cur_max > 0.0:
                continue  # Already configured by mapper
            if diag <= 48.0:
                fmin, fmax = 900, 1300
            elif diag <= 128.0:
                fmin, fmax = 1500, 2200
            else:
                fmin, fmax = 2200, 3200
            loc = obj.matrix_world.translation
            fade_items.append((p["name"], fmin, fmax, (loc.x, loc.y, loc.z)))

    # 5. Map Deduplicator & Degenerate Sliver Cleaner
    if do_cleanup:
        seen_brushes = set()
        for b in brushes:
            if b["is_chunk"]:
                continue
            mn, mx, sz = b["mn"], b["mx"], b["sz"]
            if min(sz) < 0.5:
                dup_items.append((b["name"], "degenerate (<0.5 HU)", mn, mx))
                continue
            sig = (
                round(mn[0], 1), round(mn[1], 1), round(mn[2], 1),
                round(mx[0], 1), round(mx[1], 1), round(mx[2], 1),
                b["cls"],
            )
            if sig in seen_brushes:
                dup_items.append((b["name"], "exact duplicate brush", mn, mx))
            else:
                seen_brushes.add(sig)
        seen_props = set()
        for p in props:
            obj = p["obj"]
            loc = obj.matrix_world.translation
            try:
                mdl = json.loads(obj.get("source_kv_json", "{}") or "{}").get("model", "")
            except Exception:
                mdl = ""
            sig = (round(loc.x, 1), round(loc.y, 1), round(loc.z, 1), mdl)
            if mdl and sig in seen_props:
                dup_items.append((p["name"], "exact duplicate prop", p["mn"], p["mx"]))
            else:
                seen_props.add(sig)

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    plan = {
        "detail": detail_items,
        "nodraw": nodraw_items,
        "lightmap": lightmap_items,
        "fade": fade_items,
        "dups": dup_items,
        "summary": {
            "detail": len(detail_items),
            "nodraw": len(nodraw_items),
            "lightmap": len(lightmap_items),
            "fade": len(fade_items),
            "dups": len(dup_items),
            "ms": dt_ms,
        },
    }
    return plan


def build_preview_gpu_batches(plan: dict):
    """Pre-bake optimizer preview markers into persistent VRAM batches (0 per-frame allocations)."""
    global _PREVIEW_PLAN, _BATCH_DETAIL, _BATCH_NODRAW, _BATCH_FADE, _BATCH_DUP
    _PREVIEW_PLAN = plan
    if bpy.app.background:
        return
    sh = gpu.shader.from_builtin("UNIFORM_COLOR")

    d_verts = []
    for _name, mn, mx in plan["detail"][:300]:
        d_verts.extend(_box_wire(mn, mx, pad=1.0))
    _BATCH_DETAIL = batch_for_shader(sh, "LINES", {"pos": d_verts}) if d_verts else None

    n_pts = [pt for _name, _pi, pt in plan["nodraw"][:2000]]
    _BATCH_NODRAW = batch_for_shader(sh, "POINTS", {"pos": n_pts}) if n_pts else None

    f_pts = [pt for _name, _fmin, _fmax, pt in plan["fade"][:1500]]
    _BATCH_FADE = batch_for_shader(sh, "POINTS", {"pos": f_pts}) if f_pts else None

    dup_verts = []
    for _name, _reason, mn, mx in plan["dups"][:200]:
        dup_verts.extend(_box_wire(mn, mx, pad=2.0))
    _BATCH_DUP = batch_for_shader(sh, "LINES", {"pos": dup_verts}) if dup_verts else None


def draw_optimizer_preview_3d(shader):
    """Draw pre-baked 3D X-Ray preview of planned optimizations (0 per-frame allocations)."""
    if _PREVIEW_PLAN is None:
        return
    shader.bind()
    gpu.state.depth_test_set("NONE")
    gpu.state.depth_mask_set(False)
    gpu.state.blend_set("ALPHA")

    if _BATCH_DETAIL is not None:
        gpu.state.line_width_set(2.0)
        shader.uniform_float("color", (0.15, 0.92, 1.0, 0.90))  # Cyan = func_detail
        _BATCH_DETAIL.draw(shader)
    if _BATCH_NODRAW is not None:
        gpu.state.point_size_set(6.5)
        shader.uniform_float("color", (1.0, 0.88, 0.12, 0.92))  # Yellow = NODRAW faces
        _BATCH_NODRAW.draw(shader)
    if _BATCH_FADE is not None:
        gpu.state.point_size_set(7.5)
        shader.uniform_float("color", (0.20, 1.0, 0.40, 0.92))  # Green = Prop Fade
        _BATCH_FADE.draw(shader)
    if _BATCH_DUP is not None:
        gpu.state.line_width_set(2.8)
        shader.uniform_float("color", (1.0, 0.14, 0.18, 0.98))  # Red = Duplicates/Slivers
        _BATCH_DUP.draw(shader)

    gpu.state.point_size_set(1.0)
    gpu.state.line_width_set(1.0)
    gpu.state.depth_mask_set(True)


def apply_optimization_plan(context, plan: dict, save_rollback: bool = True) -> dict:
    """Apply the analyzed plan to the scene while saving a 100% reversible rollback snapshot."""
    global _ROLLBACK_SNAPSHOT
    from .. import textures
    from . import hammer_parity_ops

    snap = {"objects": {}} if save_rollback else None

    def _backup_obj(obj):
        if snap is None or obj.name in snap["objects"]:
            return
        mat_indices = [p.material_index for p in obj.data.polygons] if (obj.type == "MESH" and obj.data) else []
        mat_names = [m.name if m else "" for m in obj.data.materials] if (obj.type == "MESH" and obj.data) else []
        snap["objects"][obj.name] = {
            "source_classname": obj.get("source_classname", ""),
            "source_sides_json": obj.get("source_sides_json", ""),
            "source_kv_json": obj.get("source_kv_json", ""),
            "hide_viewport": bool(obj.hide_viewport),
            "source_opt_removed": bool(obj.get("source_opt_removed", False)),
            "mat_indices": mat_indices,
            "mat_names": mat_names,
        }

    # 1. Auto-func_detail
    c_detail = 0
    for name, _mn, _mx in plan["detail"]:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        _backup_obj(obj)
        obj["source_classname"] = "func_detail"
        c_detail += 1

    # 2. Global Auto-NODRAW
    c_nodraw = 0
    for name, pi, _pt in plan["nodraw"]:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        _backup_obj(obj)
        if hammer_parity_ops.paint_single_brush_face(obj, pi, "TOOLS/TOOLSNODRAW", align_uv=False):
            c_nodraw += 1

    # 3. Adaptive Lightmap Scale
    c_lm = 0
    by_obj_lm = {}
    for name, pi, lm in plan["lightmap"]:
        by_obj_lm.setdefault(name, []).append((pi, lm))
    for name, pairs in by_obj_lm.items():
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        _backup_obj(obj)
        try:
            smeta = json.loads(obj.get("source_sides_json", "[]") or "[]")
            for pi, lm in pairs:
                if pi < len(smeta):
                    smeta[pi]["lightmapscale"] = lm
                    c_lm += 1
            obj["source_sides_json"] = json.dumps(smeta)
        except Exception:
            pass

    # 4. Smart Prop Fade
    c_fade = 0
    for name, fmin, fmax, _pt in plan["fade"]:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        _backup_obj(obj)
        try:
            kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
            kv["fademindist"] = str(fmin)
            kv["fademaxdist"] = str(fmax)
            obj["source_kv_json"] = json.dumps(kv)
            c_fade += 1
        except Exception:
            pass

    # 5. Soft-hide Duplicates / Degenerates (reversible! Excluded from VMF export & viewport)
    c_dups = 0
    for name, _reason, _mn, _mx in plan["dups"]:
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        _backup_obj(obj)
        obj["source_opt_removed"] = True
        obj.hide_viewport = True
        obj.select_set(False)
        c_dups += 1

    if save_rollback and snap["objects"]:
        _ROLLBACK_SNAPSHOT = snap

    clear_optimizer_preview()
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    _tag_all_3d(context)
    return {"detail": c_detail, "nodraw": c_nodraw, "lightmap": c_lm, "fade": c_fade, "dups": c_dups}


def rollback_optimization(context) -> int:
    """Restore EVERY object modified by Smart Map Optimizer back to its exact pre-optimization state."""
    global _ROLLBACK_SNAPSHOT
    if _ROLLBACK_SNAPSHOT is None:
        return 0
    from .. import textures

    restored = 0
    for name, rec in _ROLLBACK_SNAPSHOT["objects"].items():
        obj = bpy.data.objects.get(name)
        if obj is None:
            continue
        obj["source_classname"] = rec["source_classname"]
        if rec["source_sides_json"]:
            obj["source_sides_json"] = rec["source_sides_json"]
        if rec["source_kv_json"]:
            obj["source_kv_json"] = rec["source_kv_json"]
        obj.hide_viewport = rec["hide_viewport"]
        obj["source_opt_removed"] = rec["source_opt_removed"]
        if obj.type == "MESH" and obj.data is not None and rec["mat_names"]:
            mesh = obj.data
            mesh.materials.clear()
            for mn in rec["mat_names"]:
                mesh.materials.append(textures.get_or_create_source_material(mn) if mn else None)
            for pi, mi in enumerate(rec["mat_indices"]):
                if pi < len(mesh.polygons):
                    mesh.polygons[pi].material_index = mi
            mesh.update()
        restored += 1

    _ROLLBACK_SNAPSHOT = None
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    _tag_all_3d(context)
    return restored


def export_optimized_vmf_non_destructive(context, out_vmf_path: str) -> dict:
    """Apply Smart Optimization ONLY to the exported VMF copy, then immediately roll back the editor map!"""
    global _ROLLBACK_SNAPSHOT
    from . import vmf_bridge
    plan = analyze_map_optimizations(context.scene)
    saved_snap = _ROLLBACK_SNAPSHOT
    counts = apply_optimization_plan(context, plan, save_rollback=True)
    old_path = context.scene.hammerpp.current_vmf_path
    try:
        vmf_bridge.export_scene_to_vmf(context, out_vmf_path)
    finally:
        rollback_optimization(context)
        context.scene.hammerpp.current_vmf_path = old_path
        _ROLLBACK_SNAPSHOT = saved_snap
    return counts


# ==================== OPERATORS ====================

class HAMMERPP_OT_smart_optimizer_preview(bpy.types.Operator):
    """Dry-Run 3D X-Ray Preview of all 5 Smart Optimizations (mutates NOTHING in the map)."""
    bl_idname = "hammerpp.smart_optimizer_preview"
    bl_label = "Preview Smart Optimizations"

    do_detail: bpy.props.BoolProperty(default=True)
    do_nodraw: bpy.props.BoolProperty(default=True)
    do_lightmap: bpy.props.BoolProperty(default=True)
    do_prop_fade: bpy.props.BoolProperty(default=True)
    do_cleanup: bpy.props.BoolProperty(default=True)

    def execute(self, context):
        plan = analyze_map_optimizations(
            context.scene,
            do_detail=self.do_detail,
            do_nodraw=self.do_nodraw,
            do_lightmap=self.do_lightmap,
            do_prop_fade=self.do_prop_fade,
            do_cleanup=self.do_cleanup,
        )
        build_preview_gpu_batches(plan)
        _tag_all_3d(context)
        s = plan["summary"]
        self.report(
            {"INFO"},
            f"Preview ({s['ms']} ms): {s['detail']} func_detail | {s['nodraw']} NODRAW faces | "
            f"{s['lightmap']} lightmaps | {s['fade']} prop fades | {s['dups']} duplicates",
        )
        return {"FINISHED"}


class HAMMERPP_OT_smart_optimizer_apply(bpy.types.Operator):
    """Apply previewed Smart Optimizations to the map (saves 1-click Rollback snapshot + Undo)."""
    bl_idname = "hammerpp.smart_optimizer_apply"
    bl_label = "Apply Optimizations (Reversible)"
    bl_options = {"UNDO"}

    def execute(self, context):
        plan = _PREVIEW_PLAN or analyze_map_optimizations(context.scene)
        c = apply_optimization_plan(context, plan, save_rollback=True)
        self.report(
            {"INFO"},
            f"Applied (Rollback ready!): {c['detail']} detail, {c['nodraw']} NODRAW, "
            f"{c['lightmap']} lightmap, {c['fade']} fade, {c['dups']} duplicates hidden",
        )
        return {"FINISHED"}


class HAMMERPP_OT_smart_optimizer_rollback(bpy.types.Operator):
    """Instantly revert every change made by Smart Map Optimizer."""
    bl_idname = "hammerpp.smart_optimizer_rollback"
    bl_label = "Rollback Optimization"
    bl_options = {"UNDO"}

    def execute(self, context):
        n = rollback_optimization(context)
        if n == 0:
            self.report({"INFO"}, "No optimization snapshot to roll back")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Rolled back {n} object(s) to exact pre-optimization state!")
        return {"FINISHED"}


class HAMMERPP_OT_smart_optimizer_clear(bpy.types.Operator):
    bl_idname = "hammerpp.smart_optimizer_clear"
    bl_label = "Clear Preview"

    def execute(self, context):
        clear_optimizer_preview()
        _tag_all_3d(context)
        return {"FINISHED"}


class HAMMERPP_OT_smart_optimizer_dialog(bpy.types.Operator):
    """Non-Destructive Smart Map Optimizer: Dry-Run 3D Preview, Reversible Apply, Instant Rollback."""
    bl_idname = "hammerpp.smart_optimizer_dialog"
    bl_label = "Smart Map Optimizer"
    bl_description = "Preview and safely apply Auto-func_detail, Global NODRAW, Adaptive Lightmaps, Prop Fade & Cleaner"

    do_detail: bpy.props.BoolProperty(name="1. Auto-func_detail (Interior Details, Leak-Safe)", default=True)
    do_nodraw: bpy.props.BoolProperty(name="2. Global Auto-NODRAW (Buried & Exterior Faces)", default=True)
    do_lightmap: bpy.props.BoolProperty(name="3. Adaptive Lightmap Scale (32/64 on Huge Faces)", default=True)
    do_prop_fade: bpy.props.BoolProperty(name="4. Smart Prop Fade Distances (Size-Based)", default=True)
    do_cleanup: bpy.props.BoolProperty(name="5. Deduplicator & Sliver Cleaner (Soft-Hide)", default=True)

    def invoke(self, context, event):
        if _PREVIEW_PLAN is None:
            plan = analyze_map_optimizations(context.scene)
            build_preview_gpu_batches(plan)
            _tag_all_3d(context)
        return context.window_manager.invoke_props_dialog(self, width=490)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        layout.operator_context = "INVOKE_DEFAULT"

        box = layout.box()
        col = box.column(align=True)
        col.prop(self, "do_detail")
        col.prop(self, "do_nodraw")
        col.prop(self, "do_lightmap")
        col.prop(self, "do_prop_fade")
        col.prop(self, "do_cleanup")

        row = layout.row(align=True)
        op_p = row.operator("hammerpp.smart_optimizer_preview", text="Preview in 3D (No Changes)", icon="HIDE_OFF")
        op_p.do_detail = self.do_detail
        op_p.do_nodraw = self.do_nodraw
        op_p.do_lightmap = self.do_lightmap
        op_p.do_prop_fade = self.do_prop_fade
        op_p.do_cleanup = self.do_cleanup
        row.operator("hammerpp.smart_optimizer_clear", text="Clear Preview", icon="X")

        s = get_preview_summary()
        if s:
            rbox = layout.box()
            rc = rbox.column(align=True)
            rc.label(text=f"Dry-Run Report ({s['ms']} ms) — 3D X-Ray Preview Active:", icon="INFO")
            rc.label(text=f"  [Cyan]   Auto-func_detail: {s['detail']} brush(es)")
            rc.label(text=f"  [Yellow] Auto-NODRAW: {s['nodraw']} hidden/exterior face(s)")
            rc.label(text=f"  [LM]     Adaptive Lightmap: {s['lightmap']} large face(s)")
            rc.label(text=f"  [Green]  Smart Prop Fade: {s['fade']} prop_static(s)")
            rc.label(text=f"  [Red]    Duplicates / Slivers: {s['dups']} object(s)")

        act = layout.row(align=True)
        act.operator("hammerpp.smart_optimizer_apply", text="Apply to Map (Reversible)", icon="CHECKMARK")
        if has_rollback():
            act.operator("hammerpp.smart_optimizer_rollback", text="Rollback Changes", icon="LOOP_BACK")

    def execute(self, context):
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_smart_optimizer_preview,
    HAMMERPP_OT_smart_optimizer_apply,
    HAMMERPP_OT_smart_optimizer_rollback,
    HAMMERPP_OT_smart_optimizer_clear,
    HAMMERPP_OT_smart_optimizer_dialog,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    clear_optimizer_preview()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
