"""Smart Auto-Hint & Visleaf Optimizer (Умная авто-расстановка Hint-брашей) for BlenderSmashing++.

Generates Valve-authentic 1x TOOLS/TOOLSHINT + 5x TOOLS/TOOLSSKIP brushes using 3 proven
Source Engine visleaf optimization strategies while enforcing a strict anti-over-splitting budget:
  1. Roofline Horizontal Hint — caps open skybox volume just above dominant building rooflines.
  2. Corner Vis-Blocker Hints — vertical hints aligned to tall structural wall corners/junctions.
  3. Doorway / Choke-Point Hints — vertical hints across narrow openings between facing walls.

All generated brushes are placed into the 'AutoHints' User VisGroup (source_auto_hint = True)
for 1-click preview, editing, or removal, and compile cleanly in BOTH our C++20 vbsp and stock Valve vbsp.
"""

import math
import bpy
from mathutils import Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


_NON_STRUCTURAL_TOKENS = (
    "trigger", "clip", "playerclip", "npcclip", "hint", "skip",
    "invisible", "areaportal", "occluder", "origin", "fog", "skybox",
    "blocklight", "blockbullets", "ladder",
)


def _collect_structural_walls(scene):
    walls = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.data is None:
            continue
        if obj.get("source_type") != "brush" or obj.get("source_auto_hint", False):
            continue
        cls = (obj.get("source_classname", "") or "").lower()
        if cls and cls != "worldspawn":
            continue
        mats = obj.data.materials
        if mats and all(m is not None and any(t in m.name.lower() for t in _NON_STRUCTURAL_TOKENS) for m in mats):
            continue
        mw = obj.matrix_world
        pts = [mw @ Vector(c) for c in obj.bound_box]
        mn = (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
        mx = (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
        sz = (mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2])
        if sz[0] < 1.0 or sz[1] < 1.0 or sz[2] < 1.0:
            continue
        walls.append({"mn": mn, "mx": mx, "sz": sz, "name": obj.name})
    return walls


def _ensure_autohints_visgroup(scene):
    st = scene.hammerpp
    for vg in st.visgroups:
        if not vg.is_auto and vg.name == "AutoHints":
            return vg
    vg = st.visgroups.add()
    vg.name = "AutoHints"
    vg.is_auto = False
    vg.visible = True
    return vg


def _create_hint_skip_brush(context, mn, mx, hint_normal: Vector, name: str):
    """Build a proper Valve 1-face TOOLSHINT + 5-face TOOLSSKIP brush."""
    from . import vmf_bridge, hammer_parity_ops
    solid = sc.BrushSolid.create_box(
        sc.Vec3(mn[0], mn[1], mn[2]),
        sc.Vec3(mx[0], mx[1], mx[2]),
        "TOOLS/TOOLSSKIP",
    )
    obj = vmf_bridge._build_brush_object(solid, name, context.scene.collection)
    obj["source_classname"] = "worldspawn"
    obj["source_auto_hint"] = True
    obj["source_visgroup"] = "AutoHints"

    if obj.data is not None:
        best_i = 0
        best_d = -2.0
        for pi, poly in enumerate(obj.data.polygons):
            d = poly.normal.dot(hint_normal)
            if d > best_d:
                best_d = d
                best_i = pi
        hammer_parity_ops.paint_single_brush_face(obj, best_i, "TOOLS/TOOLSHINT", align_uv=True)
    return obj


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def generate_smart_auto_hints(context, max_hints: int = 24, min_spacing: float = 256.0,
                              do_roofline: bool = True, do_corners: bool = True,
                              do_doorways: bool = True, clear_previous: bool = True) -> dict:
    """Analyze map structural geometry and place optimal HINT/SKIP brushes within budget."""
    if sc is None:
        return {"total": 0, "roofline": 0, "corners": 0, "doorways": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    walls = _collect_structural_walls(scene)
    if not walls:
        return {"total": 0, "roofline": 0, "corners": 0, "doorways": 0}

    map_mn = (min(w["mn"][0] for w in walls), min(w["mn"][1] for w in walls), min(w["mn"][2] for w in walls))
    map_mx = (max(w["mx"][0] for w in walls), max(w["mx"][1] for w in walls), max(w["mx"][2] for w in walls))

    candidates = []  # (score, kind, axis, coord, mn, mx, normal_vec)

    # 1. Roofline Horizontal Hint (cuts empty skybox volume above building roofs)
    if do_roofline:
        z_hist = {}
        for w in walls:
            h = w["sz"][2]
            top_z = w["mx"][2]
            if h >= 96.0 and top_z < map_mx[2] - 64.0 and top_z > map_mn[2] + 96.0:
                zb = _snap16(top_z + 8.0)
                z_hist[zb] = z_hist.get(zb, 0.0) + max(w["sz"][0], w["sz"][1]) * h
        if z_hist:
            best_z, score = max(z_hist.items(), key=lambda kv: kv[1])
            candidates.append((
                score * 2.5,
                "roofline",
                2,
                best_z,
                (_snap16(map_mn[0] + 16), _snap16(map_mn[1] + 16), best_z),
                (_snap16(map_mx[0] - 16), _snap16(map_mx[1] - 16), best_z + 16.0),
                Vector((0.0, 0.0, 1.0)),
            ))

    # 2. Vertical Corner Vis-Blocker Hints (tall structural walls aligned to X/Y)
    if do_corners:
        x_hist = {}
        y_hist = {}
        for w in walls:
            sx, sy, sz = w["sz"]
            if sz < 96.0:
                continue
            if sy >= 128.0 and sx <= 96.0:
                xb = _snap16((w["mn"][0] + w["mx"][0]) * 0.5)
                if map_mn[0] + 128.0 < xb < map_mx[0] - 128.0:
                    x_hist[xb] = x_hist.get(xb, 0.0) + sy * sz
            if sx >= 128.0 and sy <= 96.0:
                yb = _snap16((w["mn"][1] + w["mx"][1]) * 0.5)
                if map_mn[1] + 128.0 < yb < map_mx[1] - 128.0:
                    y_hist[yb] = y_hist.get(yb, 0.0) + sx * sz

        top_cap = map_mx[2] - 16.0
        bot_cap = map_mn[2] + 16.0
        for xb, score in x_hist.items():
            candidates.append((
                score,
                "corners",
                0,
                xb,
                (xb - 8.0, _snap16(map_mn[1] + 16), _snap16(bot_cap)),
                (xb + 8.0, _snap16(map_mx[1] - 16), _snap16(top_cap)),
                Vector((1.0, 0.0, 0.0)),
            ))
        for yb, score in y_hist.items():
            candidates.append((
                score,
                "corners",
                1,
                yb,
                (_snap16(map_mn[0] + 16), yb - 8.0, _snap16(bot_cap)),
                (_snap16(map_mx[0] - 16), yb + 8.0, _snap16(top_cap)),
                Vector((0.0, 1.0, 0.0)),
            ))

    # 3. Doorway / Corridor Choke-Point Hints (narrow openings 64..320 HU between two facing walls)
    if do_doorways:
        tall = [w for w in walls if w["sz"][2] >= 80.0]
        tall.sort(key=lambda w: w["mn"][0])
        for i in range(len(tall)):
            wi = tall[i]
            for j in range(i + 1, min(len(tall), i + 24)):
                wj = tall[j]
                gx = wj["mn"][0] - wi["mx"][0]
                if gx > 320.0:
                    break
                gy = max(wj["mn"][1] - wi["mx"][1], wi["mn"][1] - wj["mx"][1])
                gz = max(wj["mn"][2] - wi["mx"][2], wi["mn"][2] - wj["mx"][2])
                if 64.0 <= gx <= 320.0 and -gy >= 16.0 and -gz >= 80.0:
                    ymid = _snap16((max(wi["mn"][1], wj["mn"][1]) + min(wi["mx"][1], wj["mx"][1])) * 0.5)
                    z0 = _snap16(max(wi["mn"][2], wj["mn"][2]))
                    z1 = _snap16(min(wi["mx"][2], wj["mx"][2]))
                    candidates.append((
                        (z1 - z0) * 600.0,
                        "doorways",
                        1,
                        ymid,
                        (_snap16(wi["mx"][0]), ymid - 4.0, z0),
                        (_snap16(wj["mn"][0]), ymid + 4.0, z1),
                        Vector((0.0, 1.0, 0.0)),
                    ))

    # Sort by visibility culling gain descending & enforce anti-over-splitting spacing + budget
    candidates.sort(key=lambda c: c[0], reverse=True)
    chosen = []
    for cand in candidates:
        if len(chosen) >= max_hints:
            break
        _sc, _kind, ax, coord, mn, mx, _n = cand
        if mx[0] - mn[0] < 4.0 or mx[1] - mn[1] < 4.0 or mx[2] - mn[2] < 4.0:
            continue
        too_close = False
        for ex in chosen:
            if ex[2] == ax and abs(ex[3] - coord) < min_spacing:
                too_close = True
                break
        if not too_close:
            chosen.append(cand)

    counts = {"total": 0, "roofline": 0, "corners": 0, "doorways": 0}
    if chosen:
        _ensure_autohints_visgroup(scene)
        for idx, (_sc, kind, _ax, _coord, mn, mx, nvec) in enumerate(chosen):
            _create_hint_skip_brush(context, mn, mx, nvec, f"autohint_{kind}_{idx + 1}")
            counts[kind] += 1
            counts["total"] += 1

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return counts


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Smart Auto-Hint Generator: place optimal Valve HINT/SKIP brushes (roofline, corners, doorways) with portal budget."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer"
    bl_description = "Analyze map geometry and automatically place optimal Valve HINT/SKIP brushes in 'AutoHints' VisGroup"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="Max Hints Budget", default=24, min=2, max=96)
    min_spacing: bpy.props.FloatProperty(name="Min Spacing (HU)", default=256.0, min=64.0, max=1024.0)
    do_roofline: bpy.props.BoolProperty(name="Roofline Horizontal Hint (Cut Skybox)", default=True)
    do_corners: bpy.props.BoolProperty(name="Corner Vis-Blocker Hints (Tall Walls)", default=True)
    do_doorways: bpy.props.BoolProperty(name="Doorway / Choke-Point Hints", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_hints=self.max_hints,
            min_spacing=self.min_spacing,
            do_roofline=self.do_roofline,
            do_corners=self.do_corners,
            do_doorways=self.do_doorways,
            clear_previous=self.clear_previous,
        )
        self.report(
            {"INFO"},
            f"Smart Auto-Hint: placed {res['total']} HINT/SKIP brush(es) "
            f"(Roofline: {res['roofline']}, Corners: {res['corners']}, Doorways: {res['doorways']})",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes from the map."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints"
    bl_description = "Delete all brushes generated by Smart Auto-Hint Optimizer"
    bl_options = {"UNDO"}

    def execute(self, context):
        removed = 0
        for obj in list(context.scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
                removed += 1
        context.view_layer.update()
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        self.report({"INFO"}, f"Removed {removed} Auto-Hint brush(es)")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_smart_auto_hint,
    HAMMERPP_OT_clear_auto_hints,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
