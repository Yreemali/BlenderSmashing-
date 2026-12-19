"""Smart Auto-Hint & Visleaf Optimizer (Умная авто-расстановка Hint-брашей) for BlenderSmashing++.

Unpacks individual world brushes from both standalone brush objects AND chunked world meshes
(`source_chunk_solids_json`), automatically detects the MAIN playable skybox envelope
(excluding any far-away 3D skybox room around `sky_camera`), and places localized Valve-authentic
1x TOOLS/TOOLSHINT + 5x TOOLS/TOOLSSKIP brushes strictly inside the playable skybox:
  1. Roofline Horizontal Hint — caps open skybox volume just above dominant building rooflines.
  2. Corner Vis-Blocker Hints — localized vertical hints at tall building/street corners.
  3. Doorway / Choke-Point Hints — localized vertical hints across narrow openings between facing walls.
"""

import json
import bpy
from mathutils import Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


_NON_STRUCTURAL_TOKENS = (
    "trigger", "clip", "playerclip", "npcclip", "hint", "skip",
    "invisible", "areaportal", "occluder", "origin", "fog", "skybox",
    "blocklight", "blockbullets", "ladder", "nodraw",
)


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def _collect_structural_walls_and_sky(scene):
    """Collect individual structural walls & skybox bounds (unpacking source_chunk_solids_json!)."""
    walls = []
    sky_boxes = []

    for obj in scene.objects:
        if obj.type != "MESH" or obj.hide_viewport or obj.data is None:
            continue
        if obj.get("source_type") != "brush" or obj.get("source_auto_hint", False):
            continue
        cls = (obj.get("source_classname", "") or "").lower()
        if cls and cls != "worldspawn":
            continue

        mw = obj.matrix_world
        chunk_json = obj.get("source_chunk_solids_json", "")
        if chunk_json:
            try:
                for sol in json.loads(chunk_json):
                    sides = sol.get("sides", [])
                    if not sides:
                        continue
                    mats = [(s.get("material", "") or "").lower() for s in sides]
                    all_pts = []
                    for s in sides:
                        for p in s.get("pts", []):
                            all_pts.append(mw @ Vector(p))
                    if len(all_pts) < 4:
                        continue
                    mn = (min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts))
                    mx = (max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts))
                    sz = (mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2])
                    if sz[0] < 1.0 or sz[1] < 1.0 or sz[2] < 1.0:
                        continue
                    if any("skybox" in m for m in mats):
                        sky_boxes.append((mn, mx))
                        continue
                    if all(any(t in m for t in _NON_STRUCTURAL_TOKENS) for m in mats):
                        continue
                    walls.append({"mn": mn, "mx": mx, "sz": sz})
                continue
            except Exception:
                pass

        # Standalone non-chunked brush
        mats = [m.name.lower() for m in obj.data.materials if m is not None]
        pts = [mw @ Vector(c) for c in obj.bound_box]
        mn = (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
        mx = (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
        sz = (mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2])
        if sz[0] < 1.0 or sz[1] < 1.0 or sz[2] < 1.0:
            continue
        if any("skybox" in m for m in mats):
            sky_boxes.append((mn, mx))
            continue
        if mats and all(any(t in m for t in _NON_STRUCTURAL_TOKENS) for m in mats):
            continue
        walls.append({"mn": mn, "mx": mx, "sz": sz})

    # Find sky_camera position (if any) so we EXCLUDE the 3D skybox room from the main playable envelope!
    sky_cam_pos = None
    for obj in scene.objects:
        if (obj.get("source_classname", "") or "").lower() == "sky_camera":
            sky_cam_pos = obj.matrix_world.translation.copy()
            break

    if sky_cam_pos is not None:
        def _not_in_3d_skybox(mn, mx):
            cx = (mn[0] + mx[0]) * 0.5
            cy = (mn[1] + mx[1]) * 0.5
            cz = (mn[2] + mx[2]) * 0.5
            return (Vector((cx, cy, cz)) - sky_cam_pos).length > 1800.0

        main_walls = [w for w in walls if _not_in_3d_skybox(w["mn"], w["mx"])]
        main_sky = [sb for sb in sky_boxes if _not_in_3d_skybox(sb[0], sb[1])]
        if main_walls:
            walls = main_walls
        if main_sky:
            sky_boxes = main_sky

    return walls, sky_boxes


def _compute_playable_envelope(walls, sky_boxes):
    """Compute tight playable interior bounds strictly INSIDE the main skybox walls/ceiling."""
    if not walls:
        return None
    # Use 2nd-98th percentile of wall centers to ignore stray outlier brushes, then clamp to skybox ceiling
    xs = sorted([(w["mn"][0] + w["mx"][0]) * 0.5 for w in walls])
    ys = sorted([(w["mn"][1] + w["mx"][1]) * 0.5 for w in walls])
    n = len(xs)
    lo_i = max(0, int(n * 0.01))
    hi_i = min(n - 1, int(n * 0.99))

    env_mn_x = max(min(w["mn"][0] for w in walls), xs[lo_i] - 256.0)
    env_mx_x = min(max(w["mx"][0] for w in walls), xs[hi_i] + 256.0)
    env_mn_y = max(min(w["mn"][1] for w in walls), ys[lo_i] - 256.0)
    env_mx_y = min(max(w["mx"][1] for w in walls), ys[hi_i] + 256.0)
    env_mn_z = min(w["mn"][2] for w in walls)
    env_mx_z = max(w["mx"][2] for w in walls)

    if sky_boxes:
        # Ceiling is the bottom face of the highest main skybox slab
        sky_top_z = max(sb[0][2] for sb in sky_boxes)
        if sky_top_z > env_mn_z + 128.0:
            env_mx_z = min(env_mx_z, sky_top_z - 16.0)
        # Clamp X/Y strictly inside skybox extents
        env_mn_x = max(env_mn_x, min(sb[0][0] for sb in sky_boxes) + 32.0)
        env_mx_x = min(env_mx_x, max(sb[1][0] for sb in sky_boxes) - 32.0)
        env_mn_y = max(env_mn_y, min(sb[0][1] for sb in sky_boxes) + 32.0)
        env_mx_y = min(env_mx_y, max(sb[1][1] for sb in sky_boxes) - 32.0)

    return (
        (_snap16(env_mn_x), _snap16(env_mn_y), _snap16(env_mn_z)),
        (_snap16(env_mx_x), _snap16(env_mx_y), _snap16(env_mx_z)),
    )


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


def generate_smart_auto_hints(context, max_hints: int = 24, min_spacing: float = 256.0,
                              do_roofline: bool = True, do_corners: bool = True,
                              do_doorways: bool = True, clear_previous: bool = True) -> dict:
    """Analyze individual structural walls & place localized HINT/SKIP brushes strictly inside main skybox."""
    if sc is None:
        return {"total": 0, "roofline": 0, "corners": 0, "doorways": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    walls, sky_boxes = _collect_structural_walls_and_sky(scene)
    env = _compute_playable_envelope(walls, sky_boxes)
    if not walls or env is None:
        return {"total": 0, "roofline": 0, "corners": 0, "doorways": 0}

    env_mn, env_mx = env
    candidates = []  # (score, kind, axis, coord, mn, mx, normal_vec)

    # 1. Roofline Horizontal Hint (caps open skybox ABOVE dominant building roofs, strictly inside skybox!)
    roof_z = env_mx[2]
    if do_roofline:
        tall_tops = sorted(
            w["mx"][2] for w in walls
            if w["sz"][2] >= 128.0 and env_mn[2] + 128.0 < w["mx"][2] < env_mx[2] - 64.0
        )
        if tall_tops:
            # 88th percentile of tall wall tops = upper building roofline (above 1-2 story roofs, below skybox ceiling)
            p88 = tall_tops[min(len(tall_tops) - 1, int(len(tall_tops) * 0.88))]
            roof_z = min(_snap16(p88 + 16.0), env_mx[2] - 32.0)
            candidates.append((
                1e12,
                "roofline",
                2,
                roof_z,
                (env_mn[0] + 16.0, env_mn[1] + 16.0, roof_z),
                (env_mx[0] - 16.0, env_mx[1] - 16.0, roof_z + 16.0),
                Vector((0.0, 0.0, 1.0)),
            ))

    # 2. Localized Vertical Corner Vis-Blocker Hints (at tall building walls, clamped to roofline & street width!)
    if do_corners:
        x_clusters = {}  # xb -> [score, y_min, y_max, z_min, z_max]
        y_clusters = {}  # yb -> [score, x_min, x_max, z_min, z_max]
        for w in walls:
            sx, sy, sz = w["sz"]
            if sz < 96.0:
                continue
            if sy >= 128.0 and sx <= 96.0:
                xb = _snap16((w["mn"][0] + w["mx"][0]) * 0.5)
                if env_mn[0] + 128.0 < xb < env_mx[0] - 128.0:
                    rec = x_clusters.get(xb)
                    if rec is None:
                        x_clusters[xb] = [sy * sz, w["mn"][1], w["mx"][1], w["mn"][2], min(w["mx"][2], roof_z)]
                    else:
                        rec[0] += sy * sz
                        rec[1] = min(rec[1], w["mn"][1])
                        rec[2] = max(rec[2], w["mx"][1])
                        rec[3] = min(rec[3], w["mn"][2])
                        rec[4] = max(rec[4], min(w["mx"][2], roof_z))
            if sx >= 128.0 and sy <= 96.0:
                yb = _snap16((w["mn"][1] + w["mx"][1]) * 0.5)
                if env_mn[1] + 128.0 < yb < env_mx[1] - 128.0:
                    rec = y_clusters.get(yb)
                    if rec is None:
                        y_clusters[yb] = [sx * sz, w["mn"][0], w["mx"][0], w["mn"][2], min(w["mx"][2], roof_z)]
                    else:
                        rec[0] += sx * sz
                        rec[1] = min(rec[1], w["mn"][0])
                        rec[2] = max(rec[2], w["mx"][0])
                        rec[3] = min(rec[3], w["mn"][2])
                        rec[4] = max(rec[4], min(w["mx"][2], roof_z))

        for xb, (score, y0, y1, z0, z1) in x_clusters.items():
            # Extend localized hint across the adjacent street/corridor (clamped strictly inside skybox!)
            hy0 = max(env_mn[1] + 16.0, _snap16(y0 - 256.0))
            hy1 = min(env_mx[1] - 16.0, _snap16(y1 + 256.0))
            hz0 = max(env_mn[2] + 16.0, _snap16(z0))
            hz1 = min(roof_z, _snap16(z1 + 32.0))
            if hy1 - hy0 >= 128.0 and hz1 - hz0 >= 96.0:
                candidates.append((
                    score,
                    "corners",
                    0,
                    xb,
                    (xb - 8.0, hy0, hz0),
                    (xb + 8.0, hy1, hz1),
                    Vector((1.0, 0.0, 0.0)),
                ))
        for yb, (score, x0, x1, z0, z1) in y_clusters.items():
            hx0 = max(env_mn[0] + 16.0, _snap16(x0 - 256.0))
            hx1 = min(env_mx[0] - 16.0, _snap16(x1 + 256.0))
            hz0 = max(env_mn[2] + 16.0, _snap16(z0))
            hz1 = min(roof_z, _snap16(z1 + 32.0))
            if hx1 - hx0 >= 128.0 and hz1 - hz0 >= 96.0:
                candidates.append((
                    score,
                    "corners",
                    1,
                    yb,
                    (hx0, yb - 8.0, hz0),
                    (hx1, yb + 8.0, hz1),
                    Vector((0.0, 1.0, 0.0)),
                ))

    # 3. Localized Doorway / Corridor Choke-Point Hints (narrow openings 64..288 HU between facing walls)
    if do_doorways:
        tall = [w for w in walls if w["sz"][2] >= 80.0 and w["mn"][0] >= env_mn[0] and w["mx"][0] <= env_mx[0]]
        tall.sort(key=lambda w: w["mn"][0])
        for i in range(len(tall)):
            wi = tall[i]
            for j in range(i + 1, min(len(tall), i + 20)):
                wj = tall[j]
                gx = wj["mn"][0] - wi["mx"][0]
                if gx > 288.0:
                    break
                gy = max(wj["mn"][1] - wi["mx"][1], wi["mn"][1] - wj["mx"][1])
                gz = max(wj["mn"][2] - wi["mx"][2], wi["mn"][2] - wj["mx"][2])
                if 64.0 <= gx <= 288.0 and -gy >= 16.0 and -gz >= 80.0:
                    ymid = _snap16((max(wi["mn"][1], wj["mn"][1]) + min(wi["mx"][1], wj["mx"][1])) * 0.5)
                    z0 = max(env_mn[2] + 16.0, _snap16(max(wi["mn"][2], wj["mn"][2])))
                    z1 = min(roof_z, _snap16(min(wi["mx"][2], wj["mx"][2])))
                    if z1 - z0 >= 64.0:
                        candidates.append((
                            (z1 - z0) * 600.0,
                            "doorways",
                            1,
                            ymid,
                            (_snap16(wi["mx"][0]), ymid - 4.0, z0),
                            (_snap16(wj["mn"][0]), ymid + 4.0, z1),
                            Vector((0.0, 1.0, 0.0)),
                        ))

    # Balanced category selection: roofline (1) + top corners + top doorways, with anti-over-splitting spacing
    roof_cands = [c for c in candidates if c[1] == "roofline"]
    corner_cands = sorted([c for c in candidates if c[1] == "corners"], key=lambda c: c[0], reverse=True)
    door_cands = sorted([c for c in candidates if c[1] == "doorways"], key=lambda c: c[0], reverse=True)

    chosen = []

    def _try_add(cand) -> bool:
        _sc, kind, ax, coord, mn, mx, _n = cand
        if mx[0] - mn[0] < 4.0 or mx[1] - mn[1] < 4.0 or mx[2] - mn[2] < 4.0:
            return False
        cx = (mn[0] + mx[0]) * 0.5
        cy = (mn[1] + mx[1]) * 0.5
        for ex in chosen:
            if kind == "doorways" and ex[1] == "doorways":
                ex_cx = (ex[4][0] + ex[5][0]) * 0.5
                ex_cy = (ex[4][1] + ex[5][1]) * 0.5
                if ((cx - ex_cx) ** 2 + (cy - ex_cy) ** 2) ** 0.5 < min_spacing:
                    return False
                continue
            if ex[2] == ax and abs(ex[3] - coord) < min_spacing:
                return False
        chosen.append(cand)
        return True

    for c in roof_cands:
        if len(chosen) < max_hints:
            _try_add(c)

    rem = max(0, max_hints - len(chosen))
    corner_quota = int(rem * 0.65) if (do_corners and do_doorways and door_cands) else rem
    door_quota = rem - corner_quota

    added_corners = 0
    for c in corner_cands:
        if added_corners >= corner_quota or len(chosen) >= max_hints:
            break
        if _try_add(c):
            added_corners += 1

    added_doors = 0
    for c in door_cands:
        if added_doors >= door_quota or len(chosen) >= max_hints:
            break
        if _try_add(c):
            added_doors += 1

    # Fill any leftover budget with remaining corners/doorways
    for c in corner_cands + door_cands:
        if len(chosen) >= max_hints:
            break
        _try_add(c)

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
    """Smart Auto-Hint Generator: place localized Valve HINT/SKIP brushes strictly inside main skybox."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer"
    bl_description = "Analyze individual structural walls & place localized Valve HINT/SKIP brushes strictly inside the playable skybox"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="Max Hints Budget", default=24, min=2, max=96)
    min_spacing: bpy.props.FloatProperty(name="Min Spacing (HU)", default=384.0, min=64.0, max=2048.0)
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
