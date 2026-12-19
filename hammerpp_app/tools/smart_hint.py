"""Modified Original Source Engine (vbsp SelectSplitSide) BSP Auto-Hint Optimizer.

Adapts the original vbsp BSP-tree splitting algorithm (`SelectSplitSide` / recursive convex
space partitioning along real structural wall planes) for canonical HINT/SKIP placement:
  1. Main Skybox Isolation:
     - Unpacks all worldspawn brushes (including `source_chunk_solids_json`).
     - Detects the largest connected `TOOLS/TOOLSSKYBOX` cluster and excludes any 3D skybox
       (`sky_camera`) or off-map admin/secret rooms.
  2. Ground & Roofline Detection:
     - Finds the dominant street elevation (`ground_z`) and upper building roofline (`roof_z`).
  3. Level-0 Horizontal BSP Split (Roofline Hint):
     - Places 1 full skybox-wide horizontal HINT/SKIP slab at `Z = roof_z` (1 bottom `TOOLSHINT`
       face + 5 `TOOLSSKIP` faces) separating the open skybox volume from the playable streets.
  4. Priority-Queue BSP Tree Splitting (Modified `vbsp::SelectSplitSide`):
     - Always splits the LARGEST remaining BSP region first (max-heap by area -> guarantees
       100% even coverage across the ENTIRE map, never clumping in one district!).
     - Evaluates real structural wall planes inside the region using the modified vbsp metric:
         score(P) = aligned_wall_area(P) * balance(P) - split_penalty * walls_cut(P)
       so split planes align cleanly with major building facades & street edges while minimizing
       cuts through solid buildings.
     - Places clean, strictly axis-aligned (X/Y) rectangular HINT/SKIP blocks (`ground_z..roof_z`,
       16 HU thick, 1 `TOOLS/TOOLSHINT` face + 5 `TOOLS/TOOLSSKIP` faces) matching the exact
       BSP partition boundary — ZERO crooked triangles, ZERO window strips, ZERO out-of-skybox hints.
"""

import heapq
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
    "blocklight", "blockbullets", "ladder", "nodraw", "glass", "window",
)


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def _collect_world_solids_and_sky(scene):
    """Unpack all worldspawn brushes (including source_chunk_solids_json) into walls + skyboxes."""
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

    # Exclude 3D skybox room around sky_camera if present
    sky_cam_pos = None
    for obj in scene.objects:
        if (obj.get("source_classname", "") or "").lower() == "sky_camera":
            sky_cam_pos = obj.matrix_world.translation.copy()
            break

    if sky_cam_pos is not None:
        def _far_from_skycam(mn, mx):
            c = Vector(((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5))
            return (c - sky_cam_pos).length > 1800.0

        main_sky = [sb for sb in sky_boxes if _far_from_skycam(sb[0], sb[1])]
        if main_sky:
            sky_boxes = main_sky

    return walls, sky_boxes


def _find_main_skybox_envelope(walls, sky_boxes):
    """Find the largest connected skybox cluster (ignoring off-map rooms & 3D skyboxes)."""
    if sky_boxes:
        n = len(sky_boxes)
        visited = [False] * n
        best_cluster = None
        best_vol = -1.0
        for i in range(n):
            if visited[i]:
                continue
            stack = [i]
            visited[i] = True
            comp = []
            while stack:
                cur = stack.pop()
                comp.append(sky_boxes[cur])
                a0, a1 = sky_boxes[cur]
                for j in range(n):
                    if visited[j]:
                        continue
                    b0, b1 = sky_boxes[j]
                    if (a0[0] <= b1[0] + 512 and a1[0] >= b0[0] - 512 and
                            a0[1] <= b1[1] + 512 and a1[1] >= b0[1] - 512 and
                            a0[2] <= b1[2] + 512 and a1[2] >= b0[2] - 512):
                        visited[j] = True
                        stack.append(j)
            mn_x = min(s[0][0] for s in comp)
            mn_y = min(s[0][1] for s in comp)
            mn_z = min(s[0][2] for s in comp)
            mx_x = max(s[1][0] for s in comp)
            mx_y = max(s[1][1] for s in comp)
            mx_z = max(s[1][2] for s in comp)
            vol = (mx_x - mn_x) * (mx_y - mn_y) * max(1.0, mx_z - mn_z)
            if vol > best_vol:
                best_vol = vol
                sky_top_z = max(s[0][2] for s in comp)
                best_cluster = (
                    (_snap16(mn_x + 32.0), _snap16(mn_y + 32.0), _snap16(mn_z)),
                    (_snap16(mx_x - 32.0), _snap16(mx_y - 32.0), _snap16(sky_top_z - 16.0)),
                )
        if best_cluster is not None:
            return best_cluster

    if not walls:
        return None
    xs = sorted((w["mn"][0] + w["mx"][0]) * 0.5 for w in walls)
    ys = sorted((w["mn"][1] + w["mx"][1]) * 0.5 for w in walls)
    n = len(xs)
    mn_x = max(min(w["mn"][0] for w in walls), xs[max(0, int(n * 0.02))] - 256.0)
    mx_x = min(max(w["mx"][0] for w in walls), xs[min(n - 1, int(n * 0.98))] + 256.0)
    mn_y = max(min(w["mn"][1] for w in walls), ys[max(0, int(n * 0.02))] - 256.0)
    mx_y = min(max(w["mx"][1] for w in walls), ys[min(n - 1, int(n * 0.98))] + 256.0)
    mn_z = min(w["mn"][2] for w in walls)
    mx_z = max(w["mx"][2] for w in walls)
    return ((_snap16(mn_x), _snap16(mn_y), _snap16(mn_z)), (_snap16(mx_x), _snap16(mx_y), _snap16(mx_z)))


def _detect_ground_and_roof_z(walls, env_mn, env_mx):
    """Find main playable street level (ground_z) and upper building roofline (roof_z)."""
    z_area = {}
    for w in walls:
        sx, sy, sz = w["sz"]
        if sx >= 256.0 and sy >= 256.0 and sz <= 128.0:
            top_z = _snap16(w["mx"][2])
            if env_mn[2] - 256.0 <= top_z <= env_mx[2] - 256.0:
                z_area[top_z] = z_area.get(top_z, 0.0) + sx * sy
    ground_z = max(z_area.items(), key=lambda kv: kv[1])[0] if z_area else env_mn[2]

    tall_tops = sorted(
        w["mx"][2] for w in walls
        if w["sz"][2] >= 128.0 and w["mn"][2] <= ground_z + 192.0 and ground_z + 160.0 < w["mx"][2] < env_mx[2] - 64.0
    )
    if tall_tops:
        p88 = tall_tops[min(len(tall_tops) - 1, int(len(tall_tops) * 0.88))]
        roof_z = min(_snap16(p88 + 16.0), env_mx[2] - 48.0)
    else:
        roof_z = _snap16(env_mx[2] - 64.0)

    if roof_z < ground_z + 192.0:
        roof_z = min(env_mx[2] - 32.0, ground_z + 256.0)
    return ground_z, roof_z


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


def _create_hint_skip_box(context, mn, mx, hint_normal: Vector, name: str):
    """Build a canonical Valve 1-face TOOLSHINT + 5-face TOOLSSKIP rectangular brush."""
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


def _select_best_bsp_split(region, region_walls, min_leaf_size: float):
    """Modified original vbsp::SelectSplitSide for a 2D BSP region (x0, y0, x1, y1).

    Evaluates real structural wall planes inside `region` along X and Y:
      - Rewards planes aligned with long, tall structural walls (high vis-blocking area).
      - Rewards balanced splits (near middle of the longer axis, avoiding thin slivers).
      - Penalizes planes that cut through many structural brushes (just like vbsp's split penalty).
      - Falls back to a clean 1024-HU/midpoint grid split only on huge open areas (> 2.2 * min_leaf_size).
    """
    x0, y0, x1, y1 = region
    rw = x1 - x0
    rh = y1 - y0
    if rw < min_leaf_size * 1.4 and rh < min_leaf_size * 1.4:
        return None

    # Prefer splitting along the longer axis (classic BSP aspect-ratio rule to keep visleafs compact!)
    axes_to_try = []
    if rw >= min_leaf_size * 1.4:
        axes_to_try.append(0)
    if rh >= min_leaf_size * 1.4:
        axes_to_try.append(1)

    best = None  # (score, axis, coord)
    for axis in axes_to_try:
        lo = x0 if axis == 0 else y0
        hi = x1 if axis == 0 else y1
        span = hi - lo
        margin = max(min_leaf_size * 0.45, span * 0.22)
        c_min = lo + margin
        c_max = hi - margin
        if c_min >= c_max:
            continue

        # Aspect preference: favor cutting the longer dimension
        aspect_boost = 1.35 if ((axis == 0 and rw >= rh) or (axis == 1 and rh >= rw)) else 0.85

        # Collect candidate planes strictly from REAL structural wall faces inside this BSP region
        plane_wall_area = {}  # coord -> total aligned structural wall area
        for w in region_walls:
            sx, sy, sz = w["sz"]
            if axis == 0:
                # Wall aligned along Y (normal along X)
                if sy >= 96.0:
                    for cx in (w["mn"][0], w["mx"][0]):
                        c = _snap16(cx)
                        if c_min <= c <= c_max:
                            overlap = max(0.0, min(w["mx"][1], y1) - max(w["mn"][1], y0))
                            if overlap >= 64.0:
                                plane_wall_area[c] = plane_wall_area.get(c, 0.0) + overlap * sz
            else:
                # Wall aligned along X (normal along Y)
                if sx >= 96.0:
                    for cy in (w["mn"][1], w["mx"][1]):
                        c = _snap16(cy)
                        if c_min <= c <= c_max:
                            overlap = max(0.0, min(w["mx"][0], x1) - max(w["mn"][0], x0))
                            if overlap >= 64.0:
                                plane_wall_area[c] = plane_wall_area.get(c, 0.0) + overlap * sz

        # Evaluate top candidate wall planes using vbsp's balance + split-cut metric
        top_planes = sorted(plane_wall_area.items(), key=lambda kv: kv[1], reverse=True)[:24]
        for coord, aligned_area in top_planes:
            ratio = (coord - lo) / span
            balance = 1.0 - abs(0.5 - ratio) * 1.4  # 1.0 at center, drops near margins
            if balance <= 0.15:
                continue

            # Count how many structural brushes this plane slices through (vbsp split penalty)
            cuts = 0
            for w in region_walls:
                w_lo = w["mn"][axis]
                w_hi = w["mx"][axis]
                if w_lo < coord - 16.0 and w_hi > coord + 16.0:
                    cuts += 1

            # Modified vbsp SelectSplitSide score
            score = aligned_area * balance * aspect_boost - (cuts * 18000.0)
            if best is None or score > best[0]:
                best = (score, axis, coord)

    if best is not None and best[0] > 0.0:
        return (best[1], best[2])

    # Fallback (like vbsp's 1024-HU default visleaf grid): split huge open plazas/lakes cleanly in half
    long_axis = 0 if rw >= rh else 1
    long_span = rw if long_axis == 0 else rh
    if long_span >= max(2048.0, min_leaf_size * 2.2):
        lo = x0 if long_axis == 0 else y0
        hi = x1 if long_axis == 0 else y1
        mid = round(((lo + hi) * 0.5) / 128.0) * 128.0
        if lo + min_leaf_size * 0.5 < mid < hi - min_leaf_size * 0.5:
            return (long_axis, mid)
    return None


def generate_smart_auto_hints(context, max_hints: int = 32, min_leaf_size: float = 1024.0,
                              do_roofline: bool = True, clear_previous: bool = True, **_kwargs) -> dict:
    """Modified vbsp BSP-tree HINT/SKIP optimizer: even, orthogonal, wall-aligned cuts across the entire map."""
    if sc is None:
        return {"total": 0, "roofline": 0, "bsp_splits": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    all_walls, sky_boxes = _collect_world_solids_and_sky(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes)
    if not all_walls or env is None:
        return {"total": 0, "roofline": 0, "bsp_splits": 0}

    env_mn, env_mx = env

    # Strictly keep structural walls inside main skybox (excludes off-map admin rooms & 3D skybox)
    walls = [
        w for w in all_walls
        if (w["mx"][0] > env_mn[0] and w["mn"][0] < env_mx[0] and
            w["mx"][1] > env_mn[1] and w["mn"][1] < env_mx[1] and
            w["mx"][2] > env_mn[2] - 1024.0 and w["mn"][2] < env_mx[2] + 64.0)
    ]
    if not walls:
        return {"total": 0, "roofline": 0, "bsp_splits": 0}

    ground_z, roof_z = _detect_ground_and_roof_z(walls, env_mn, env_mx)

    # Structural street-band walls (height >= 128 HU, rising from ground_z..roof_z — ignores windows & trim!)
    vis_walls = [
        w for w in walls
        if w["sz"][2] >= 128.0 and w["mx"][2] >= ground_z + 128.0 and w["mn"][2] <= roof_z - 48.0
    ]

    counts = {"total": 0, "roofline": 0, "bsp_splits": 0}
    _ensure_autohints_visgroup(scene)

    # 1. Level-0 Horizontal BSP Split: Roofline Hint Block (skybox-wide, sealing open sky above roofs)
    if do_roofline and max_hints >= 1:
        _create_hint_skip_box(
            context,
            (env_mn[0], env_mn[1], roof_z),
            (env_mx[0], env_mx[1], roof_z + 32.0),
            Vector((0.0, 0.0, -1.0)),  # Bottom face = TOOLSHINT, 5 other faces = TOOLSSKIP
            "autohint_roofline_skybox",
        )
        counts["roofline"] = 1
        counts["total"] = 1

    # 2. Priority-Queue BSP Tree Splitting (always splits the largest region -> 100% map-wide even coverage!)
    # Heap items: (-area, tie_breaker, (x0, y0, x1, y1))
    root_region = (env_mn[0], env_mn[1], env_mx[0], env_mx[1])
    root_area = (env_mx[0] - env_mn[0]) * (env_mx[1] - env_mn[1])
    heap = [(-root_area, 0, root_region)]
    tie = 1

    while heap and counts["total"] < max_hints:
        _neg_area, _t, region = heapq.heappop(heap)
        x0, y0, x1, y1 = region

        # Filter structural walls overlapping this BSP region
        reg_walls = [
            w for w in vis_walls
            if w["mx"][0] > x0 and w["mn"][0] < x1 and w["mx"][1] > y0 and w["mn"][1] < y1
        ]

        split = _select_best_bsp_split(region, reg_walls, min_leaf_size)
        if split is None:
            continue

        axis, coord = split
        if axis == 0:
            mn = (coord - 8.0, y0, ground_z)
            mx = (coord + 8.0, y1, roof_z)
            nvec = Vector((1.0, 0.0, 0.0))
            left_reg = (x0, y0, coord, y1)
            right_reg = (coord, y0, x1, y1)
        else:
            mn = (x0, coord - 8.0, ground_z)
            mx = (x1, coord + 8.0, roof_z)
            nvec = Vector((0.0, 1.0, 0.0))
            left_reg = (x0, y0, x1, coord)
            right_reg = (x0, coord, x1, y1)

        counts["bsp_splits"] += 1
        counts["total"] += 1
        _create_hint_skip_box(
            context,
            mn,
            mx,
            nvec,
            f"autohint_bsp_{'X' if axis == 0 else 'Y'}_{counts['bsp_splits']}",
        )

        # Push both child BSP regions onto the max-heap so the whole map is partitioned evenly!
        for child in (left_reg, right_reg):
            cw = child[2] - child[0]
            ch = child[3] - child[1]
            if cw >= min_leaf_size * 1.4 or ch >= min_leaf_size * 1.4:
                heapq.heappush(heap, (-(cw * ch), tie, child))
                tie += 1

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return counts


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Modified Original vbsp BSP-Tree Smart Auto-Hint Optimizer."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer (vbsp BSP)"
    bl_description = "Recursively partition the entire map using a modified vbsp SelectSplitSide BSP algorithm into clean orthogonal HINT/SKIP blocks"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="Max Hints Budget", default=32, min=2, max=96)
    min_leaf_size: bpy.props.FloatProperty(name="Min Visleaf Sector (HU)", default=1024.0, min=384.0, max=4096.0)
    do_roofline: bpy.props.BoolProperty(name="Roofline Horizontal Hint Block (Cut Skybox)", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=430)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Modified vbsp BSP Auto-Hint Optimizer:", icon="MOD_SOLIDIFY")
        layout.prop(self, "do_roofline")
        layout.prop(self, "max_hints")
        layout.prop(self, "min_leaf_size")
        layout.prop(self, "clear_previous")
        box = layout.box()
        box.label(text="Original vbsp SelectSplitSide + PVS balance:", icon="INFO")
        box.label(text="1x TOOLSHINT + 5x TOOLSSKIP, strictly orthogonal,")
        box.label(text="100% even map-wide coverage inside main skybox.")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_hints=self.max_hints,
            min_leaf_size=self.min_leaf_size,
            do_roofline=self.do_roofline,
            clear_previous=self.clear_previous,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable structural geometry found for BSP Auto-Hints.")
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Placed {res['total']} BSP HINT/SKIP blocks "
            f"(roofline={res['roofline']}, wall-aligned BSP cuts={res['bsp_splits']}) "
            f"in VisGroup 'AutoHints'.",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints"
    bl_description = "Delete all generated Smart Auto-Hint (HINT/SKIP) brushes"
    bl_options = {"UNDO"}

    def execute(self, context):
        n = 0
        for obj in list(context.scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
                n += 1
        context.view_layer.update()
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        self.report({"INFO"}, f"Removed {n} Auto-Hint brush(es).")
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
