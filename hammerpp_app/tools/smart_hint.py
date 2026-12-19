"""Modified Original Source Engine (vbsp SelectSplitSide) BSP + Aperture Ray-Wall Auto-Hint Optimizer.

Combines two complementary Source Engine visibility optimization passes:
  1. Modified Original `vbsp::SelectSplitSide` BSP-Tree Partitioning:
     - Unpacks all worldspawn brushes (including `source_chunk_solids_json`).
     - Isolates the main playable skybox cluster (excluding 3D skyboxes & off-map admin rooms).
     - Places 1 full skybox-wide Roofline Horizontal HINT/SKIP block at `Z = roof_z`.
     - Recursively splits the LARGEST remaining BSP regions (max-heap by area -> 100% even
       coverage across the ENTIRE map) along real structural wall planes into clean, strictly
       orthogonal rectangular HINT/SKIP blocks (`1 TOOLSHINT + 5 TOOLSSKIP`).
  2. Aperture Ray-Wall Visibility Hinting (Doors / Windows / Archways Sightline Fans):
     - Detects real openings/holes ("дыры" — doors, archways, windows) between coplanar
       structural walls facing open space.
     - Casts 2–3 visibility ray-walls (sightline fan: left jamb ray, right jamb ray, optional
       center ray) from each opening into open space until hitting opposite structural walls.
     - Builds valid 6-face convex HINT/SKIP ray-wall brushes (`1 TOOLSHINT + 5 TOOLSSKIP`)
       aligned along each ray to cull off-angle visibility through the opening.
     - Renders a zero-allocation pre-baked 3D GPU overlay showing the detected openings and
       their cyan/green ray-wall planes in the 3D viewport.
"""

import heapq
import json
import math
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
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

# Pre-baked 3D overlay cache for Aperture Ray-Walls (0 per-frame allocations!)
_RAY_WALLS_DATA = []   # list of (origin_vec, p0_vec, p1_vec, z0, z1)
_RAY_DRAW_HANDLE = None
_RAY_BATCH_FILL = None
_RAY_BATCH_LINES = None
_RAY_SHADER = None


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def _rebuild_ray_overlay_batches():
    """Pre-bake VRAM batches for Aperture Ray-Walls (called ONLY when hints change)."""
    global _RAY_BATCH_FILL, _RAY_BATCH_LINES, _RAY_SHADER
    _RAY_BATCH_FILL = None
    _RAY_BATCH_LINES = None
    if not _RAY_WALLS_DATA or bpy.app.background:
        return
    try:
        if _RAY_SHADER is None:
            _RAY_SHADER = gpu.shader.from_builtin("UNIFORM_COLOR")
        tri_pts = []
        line_pts = []
        for _orig, p0, p1, z0, z1 in _RAY_WALLS_DATA:
            v00 = (p0[0], p0[1], z0)
            v10 = (p1[0], p1[1], z0)
            v11 = (p1[0], p1[1], z1)
            v01 = (p0[0], p0[1], z1)
            tri_pts.extend((v00, v10, v11, v00, v11, v01))
            line_pts.extend((v00, v10, v10, v11, v11, v01, v01, v00))
        if tri_pts:
            _RAY_BATCH_FILL = batch_for_shader(_RAY_SHADER, "TRIS", {"pos": tri_pts})
        if line_pts:
            _RAY_BATCH_LINES = batch_for_shader(_RAY_SHADER, "LINES", {"pos": line_pts})
    except Exception:
        _RAY_BATCH_FILL = None
        _RAY_BATCH_LINES = None


def _draw_ray_walls_overlay():
    if _RAY_SHADER is None or (_RAY_BATCH_FILL is None and _RAY_BATCH_LINES is None):
        return
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        _RAY_SHADER.bind()
        if _RAY_BATCH_FILL is not None:
            _RAY_SHADER.uniform_float("color", (0.10, 0.95, 0.65, 0.16))
            _RAY_BATCH_FILL.draw(_RAY_SHADER)
        if _RAY_BATCH_LINES is not None:
            gpu.state.line_width_set(2.0)
            _RAY_SHADER.uniform_float("color", (0.15, 1.0, 0.72, 0.90))
            _RAY_BATCH_LINES.draw(_RAY_SHADER)
        gpu.state.depth_mask_set(True)
        gpu.state.blend_set("NONE")
    except Exception:
        pass


def _ensure_ray_draw_handler():
    global _RAY_DRAW_HANDLE
    if bpy.app.background or _RAY_DRAW_HANDLE is not None:
        return
    try:
        _RAY_DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_ray_walls_overlay, (), "WINDOW", "POST_VIEW"
        )
    except Exception:
        _RAY_DRAW_HANDLE = None


def _remove_ray_draw_handler():
    global _RAY_DRAW_HANDLE, _RAY_BATCH_FILL, _RAY_BATCH_LINES
    if _RAY_DRAW_HANDLE is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_RAY_DRAW_HANDLE, "WINDOW")
        except Exception:
            pass
        _RAY_DRAW_HANDLE = None
    _RAY_BATCH_FILL = None
    _RAY_BATCH_LINES = None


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


def _create_hint_skip_ray_wall(context, p0, p1, z0: float, z1: float, half_t: float, name: str):
    """Build a valid 6-face convex HINT/SKIP ray-wall brush strictly along 2D ray p0 -> p1.
    1 long side face along the ray = TOOLS/TOOLSHINT, all 5 other faces = TOOLS/TOOLSSKIP."""
    from . import vmf_bridge, hammer_parity_ops
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    length = math.hypot(dx, dy)
    if length < 64.0 or z1 - z0 < 64.0:
        return None
    ux, uy = dx / length, dy / length
    nx, ny = -uy, ux

    # Enclosing AABB + 4 vertical clip planes (exact oriented thin wall from p0 to p1)
    pad = half_t + 32.0
    mn_x = min(p0[0], p1[0]) - pad
    mx_x = max(p0[0], p1[0]) + pad
    mn_y = min(p0[1], p1[1]) - pad
    mx_y = max(p0[1], p1[1]) + pad
    solid = sc.BrushSolid.create_box(
        sc.Vec3(mn_x, mn_y, z0),
        sc.Vec3(mx_x, mx_y, z1),
        "TOOLS/TOOLSSKIP",
    )

    def _clip(px, py, dist, mat):
        pl = sc.Plane()
        pl.normal = sc.Vec3(px, py, 0.0)
        pl.dist = dist
        solid.clip_by_plane(pl, mat)

    # +n side = TOOLSHINT (the exact sightline cut plane!), -n, +u (end), -u (start) = TOOLSSKIP
    _clip(nx, ny, nx * p0[0] + ny * p0[1] + half_t, "TOOLS/TOOLSHINT")
    _clip(-nx, -ny, -(nx * p0[0] + ny * p0[1]) + half_t, "TOOLS/TOOLSSKIP")
    _clip(ux, uy, ux * p1[0] + uy * p1[1], "TOOLS/TOOLSSKIP")
    _clip(-ux, -uy, -(ux * p0[0] + uy * p0[1]), "TOOLS/TOOLSSKIP")

    solid.build_windings()
    if not solid.is_valid_convex():
        return None

    obj = vmf_bridge._build_brush_object(solid, name, context.scene.collection)
    obj["source_classname"] = "worldspawn"
    obj["source_auto_hint"] = True
    obj["source_visgroup"] = "AutoHints"

    # Guarantee strictly 1 face (+n) is TOOLSHINT and 5 faces are TOOLSSKIP
    nvec = Vector((nx, ny, 0.0))
    if obj.data is not None:
        best_i = 0
        best_d = -2.0
        for pi, poly in enumerate(obj.data.polygons):
            d = poly.normal.dot(nvec)
            if d > best_d:
                best_d = d
                best_i = pi
        for pi in range(len(obj.data.polygons)):
            mat = "TOOLS/TOOLSHINT" if pi == best_i else "TOOLS/TOOLSSKIP"
            hammer_parity_ops.paint_single_brush_face(obj, pi, mat, align_uv=True)
    return obj


def _select_best_bsp_split(region, region_walls, min_leaf_size: float):
    """Modified original vbsp::SelectSplitSide for a 2D BSP region (x0, y0, x1, y1)."""
    x0, y0, x1, y1 = region
    rw = x1 - x0
    rh = y1 - y0
    if rw < min_leaf_size * 1.4 and rh < min_leaf_size * 1.4:
        return None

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

        aspect_boost = 1.35 if ((axis == 0 and rw >= rh) or (axis == 1 and rh >= rw)) else 0.85

        plane_wall_area = {}
        for w in region_walls:
            sx, sy, sz = w["sz"]
            if axis == 0:
                if sy >= 96.0:
                    for cx in (w["mn"][0], w["mx"][0]):
                        c = _snap16(cx)
                        if c_min <= c <= c_max:
                            overlap = max(0.0, min(w["mx"][1], y1) - max(w["mn"][1], y0))
                            if overlap >= 64.0:
                                plane_wall_area[c] = plane_wall_area.get(c, 0.0) + overlap * sz
            else:
                if sx >= 96.0:
                    for cy in (w["mn"][1], w["mx"][1]):
                        c = _snap16(cy)
                        if c_min <= c <= c_max:
                            overlap = max(0.0, min(w["mx"][0], x1) - max(w["mn"][0], x0))
                            if overlap >= 64.0:
                                plane_wall_area[c] = plane_wall_area.get(c, 0.0) + overlap * sz

        top_planes = sorted(plane_wall_area.items(), key=lambda kv: kv[1], reverse=True)[:24]
        for coord, aligned_area in top_planes:
            ratio = (coord - lo) / span
            balance = 1.0 - abs(0.5 - ratio) * 1.4
            if balance <= 0.15:
                continue

            cuts = 0
            for w in region_walls:
                w_lo = w["mn"][axis]
                w_hi = w["mx"][axis]
                if w_lo < coord - 16.0 and w_hi > coord + 16.0:
                    cuts += 1

            score = aligned_area * balance * aspect_boost - (cuts * 18000.0)
            if best is None or score > best[0]:
                best = (score, axis, coord)

    if best is not None and best[0] > 0.0:
        return (best[1], best[2])

    long_axis = 0 if rw >= rh else 1
    long_span = rw if long_axis == 0 else rh
    if long_span >= max(2048.0, min_leaf_size * 2.2):
        lo = x0 if long_axis == 0 else y0
        hi = x1 if long_axis == 0 else y1
        mid = round(((lo + hi) * 0.5) / 128.0) * 128.0
        if lo + min_leaf_size * 0.5 < mid < hi - min_leaf_size * 0.5:
            return (long_axis, mid)
    return None


def _raycast_2d_walls(ox, oy, dx, dy, max_dist, walls_xy, env_mn, env_mx):
    """Exact 2D slab raycast against structural wall AABBs & skybox bounds; returns hit distance."""
    best_t = max_dist
    # Clamp against skybox walls
    if dx > 1e-6:
        best_t = min(best_t, (env_mx[0] - 16.0 - ox) / dx)
    elif dx < -1e-6:
        best_t = min(best_t, (env_mn[0] + 16.0 - ox) / dx)
    if dy > 1e-6:
        best_t = min(best_t, (env_mx[1] - 16.0 - oy) / dy)
    elif dy < -1e-6:
        best_t = min(best_t, (env_mn[1] + 16.0 - oy) / dy)

    inv_dx = (1.0 / dx) if abs(dx) > 1e-8 else None
    inv_dy = (1.0 / dy) if abs(dy) > 1e-8 else None

    for wx0, wy0, wx1, wy1 in walls_xy:
        if inv_dx is not None:
            t1 = (wx0 - ox) * inv_dx
            t2 = (wx1 - ox) * inv_dx
            tmin_x, tmax_x = (t1, t2) if t1 <= t2 else (t2, t1)
        else:
            if ox < wx0 or ox > wx1:
                continue
            tmin_x, tmax_x = -1e18, 1e18

        if inv_dy is not None:
            t1 = (wy0 - oy) * inv_dy
            t2 = (wy1 - oy) * inv_dy
            tmin_y, tmax_y = (t1, t2) if t1 <= t2 else (t2, t1)
        else:
            if oy < wy0 or oy > wy1:
                continue
            tmin_y, tmax_y = -1e18, 1e18

        t_enter = max(tmin_x, tmin_y)
        t_exit = min(tmax_x, tmax_y)
        if t_exit >= max(24.0, t_enter) and 24.0 <= t_enter < best_t:
            best_t = t_enter

    return max(0.0, best_t)


def _detect_apertures_and_cast_ray_walls(vis_walls, env_mn, env_mx, ground_z, roof_z,
                                         max_apertures: int = 8, rays_per_aperture: int = 2,
                                         max_ray_len: float = 896.0):
    """Find doors/windows/archways (holes in walls facing open space) & cast sightline ray-walls."""
    walls_xy = [(w["mn"][0], w["mn"][1], w["mx"][0], w["mx"][1]) for w in vis_walls]
    apertures = []  # (score, center_x, center_y, jamb_a, jamb_b, out_nx, out_ny, z0, z1)

    # Group thin structural wall segments by plane coordinate to find coplanar gaps (doors/windows!)
    x_groups = {}  # plane_x -> list of walls
    y_groups = {}  # plane_y -> list of walls
    for w in vis_walls:
        sx, sy, sz = w["sz"]
        if sz < 80.0:
            continue
        if sx <= 48.0 and sy >= 48.0:
            px = round(((w["mn"][0] + w["mx"][0]) * 0.5) / 16.0) * 16.0
            x_groups.setdefault(px, []).append(w)
        elif sy <= 48.0 and sx >= 48.0:
            py = round(((w["mn"][1] + w["mx"][1]) * 0.5) / 16.0) * 16.0
            y_groups.setdefault(py, []).append(w)

    # Scan X-aligned walls (normal +/-X) for gaps along Y (48..256 HU = door/window/archway)
    for px, grp in x_groups.items():
        if len(grp) < 2:
            continue
        grp.sort(key=lambda w: w["mn"][1])
        for i in range(len(grp) - 1):
            w1, w2 = grp[i], grp[i + 1]
            gap = w2["mn"][1] - w1["mx"][1]
            if not (48.0 <= gap <= 256.0):
                continue
            z0 = max(ground_z, min(w1["mn"][2], w2["mn"][2]))
            z1 = min(roof_z, max(w1["mx"][2], w2["mx"][2]))
            if z1 - z0 < 80.0:
                continue
            cy = (w1["mx"][1] + w2["mn"][1]) * 0.5
            # Check which side (+X or -X) opens into wider street/room space
            d_pos = _raycast_2d_walls(px + 24.0, cy, 1.0, 0.0, max_ray_len, walls_xy, env_mn, env_mx)
            d_neg = _raycast_2d_walls(px - 24.0, cy, -1.0, 0.0, max_ray_len, walls_xy, env_mn, env_mx)
            if max(d_pos, d_neg) < 224.0:
                continue
            nx = 1.0 if d_pos >= d_neg else -1.0
            open_d = max(d_pos, d_neg)
            jamb_a = (px + nx * 16.0, w1["mx"][1])
            jamb_b = (px + nx * 16.0, w2["mn"][1])
            score = gap * open_d * (z1 - z0)
            apertures.append((score, px + nx * 16.0, cy, jamb_a, jamb_b, nx, 0.0, ground_z, roof_z))

    # Scan Y-aligned walls (normal +/-Y) for gaps along X (48..256 HU = door/window/archway)
    for py, grp in y_groups.items():
        if len(grp) < 2:
            continue
        grp.sort(key=lambda w: w["mn"][0])
        for i in range(len(grp) - 1):
            w1, w2 = grp[i], grp[i + 1]
            gap = w2["mn"][0] - w1["mx"][0]
            if not (48.0 <= gap <= 256.0):
                continue
            z0 = max(ground_z, min(w1["mn"][2], w2["mn"][2]))
            z1 = min(roof_z, max(w1["mx"][2], w2["mx"][2]))
            if z1 - z0 < 80.0:
                continue
            cx = (w1["mx"][0] + w2["mn"][0]) * 0.5
            d_pos = _raycast_2d_walls(cx, py + 24.0, 0.0, 1.0, max_ray_len, walls_xy, env_mn, env_mx)
            d_neg = _raycast_2d_walls(cx, py - 24.0, 0.0, -1.0, max_ray_len, walls_xy, env_mn, env_mx)
            if max(d_pos, d_neg) < 224.0:
                continue
            ny = 1.0 if d_pos >= d_neg else -1.0
            open_d = max(d_pos, d_neg)
            jamb_a = (w1["mx"][0], py + ny * 16.0)
            jamb_b = (w2["mn"][0], py + ny * 16.0)
            score = gap * open_d * (z1 - z0)
            apertures.append((score, cx, py + ny * 16.0, jamb_a, jamb_b, 0.0, ny, ground_z, roof_z))

    # Select top well-spaced apertures evenly across map sectors
    map_w = max(1.0, env_mx[0] - env_mn[0])
    map_h = max(1.0, env_mx[1] - env_mn[1])
    buckets = {}
    for ap in sorted(apertures, key=lambda item: item[0], reverse=True):
        sx = min(3, max(0, int((ap[1] - env_mn[0]) / map_w * 4)))
        sy = min(2, max(0, int((ap[2] - env_mn[1]) / map_h * 3)))
        buckets.setdefault((sx, sy), []).append(ap)

    ordered = []
    keys = sorted(buckets.keys())
    while True:
        progressed = False
        for k in keys:
            if buckets[k]:
                ordered.append(buckets[k].pop(0))
                progressed = True
        if not progressed:
            break

    chosen_aps = []
    for ap in ordered:
        if len(chosen_aps) >= max_apertures:
            break
        if any(math.hypot(ap[1] - ex[1], ap[2] - ex[2]) < 512.0 for ex in chosen_aps):
            continue
        chosen_aps.append(ap)

    # From each chosen opening, cast 2 (left/right frustum) or 3 (+center) sightline ray-walls!
    ray_walls = []  # (origin_xy, p0, p1, z0, z1)
    angles_deg = (-38.0, 38.0) if rays_per_aperture <= 2 else (-42.0, 0.0, 42.0)

    for _sc, cx, cy, jamb_a, jamb_b, out_nx, out_ny, z0, z1 in chosen_aps:
        base_ang = math.atan2(out_ny, out_nx)
        for deg in angles_deg:
            ang = base_ang + math.radians(deg)
            rx, ry = math.cos(ang), math.sin(ang)
            # Start ray from the corresponding jamb (left/right edge of the opening) or center
            if deg < -1.0:
                start = jamb_a
            elif deg > 1.0:
                start = jamb_b
            else:
                start = (cx, cy)
            hit_d = _raycast_2d_walls(start[0], start[1], rx, ry, max_ray_len, walls_xy, env_mn, env_mx)
            if hit_d < 160.0:
                continue
            p0 = (_snap16(start[0]), _snap16(start[1]))
            p1 = (_snap16(start[0] + rx * hit_d), _snap16(start[1] + ry * hit_d))
            # Clamp strictly inside main skybox
            p0 = (max(env_mn[0], min(env_mx[0], p0[0])), max(env_mn[1], min(env_mx[1], p0[1])))
            p1 = (max(env_mn[0], min(env_mx[0], p1[0])), max(env_mn[1], min(env_mx[1], p1[1])))
            if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 160.0:
                ray_walls.append(((cx, cy), p0, p1, z0, z1))

    return len(chosen_aps), ray_walls


def generate_smart_auto_hints(context, max_hints: int = 32, min_leaf_size: float = 1024.0,
                              do_roofline: bool = True, do_aperture_rays: bool = True,
                              max_apertures: int = 8, rays_per_aperture: int = 2,
                              show_ray_preview: bool = True, clear_previous: bool = True, **_kwargs) -> dict:
    """Modified vbsp BSP-tree + Aperture Ray-Wall HINT/SKIP optimizer."""
    global _RAY_WALLS_DATA
    if sc is None:
        return {"total": 0, "roofline": 0, "bsp_splits": 0, "apertures": 0, "ray_walls": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        _RAY_WALLS_DATA = []
        _rebuild_ray_overlay_batches()
        context.view_layer.update()

    all_walls, sky_boxes = _collect_world_solids_and_sky(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes)
    if not all_walls or env is None:
        return {"total": 0, "roofline": 0, "bsp_splits": 0, "apertures": 0, "ray_walls": 0}

    env_mn, env_mx = env

    walls = [
        w for w in all_walls
        if (w["mx"][0] > env_mn[0] and w["mn"][0] < env_mx[0] and
            w["mx"][1] > env_mn[1] and w["mn"][1] < env_mx[1] and
            w["mx"][2] > env_mn[2] - 1024.0 and w["mn"][2] < env_mx[2] + 64.0)
    ]
    if not walls:
        return {"total": 0, "roofline": 0, "bsp_splits": 0, "apertures": 0, "ray_walls": 0}

    ground_z, roof_z = _detect_ground_and_roof_z(walls, env_mn, env_mx)
    vis_walls = [
        w for w in walls
        if w["sz"][2] >= 128.0 and w["mx"][2] >= ground_z + 128.0 and w["mn"][2] <= roof_z - 48.0
    ]

    counts = {"total": 0, "roofline": 0, "bsp_splits": 0, "apertures": 0, "ray_walls": 0}
    _ensure_autohints_visgroup(scene)

    # 1. Level-0 Horizontal BSP Split: Roofline Hint Block
    if do_roofline and max_hints >= 1:
        _create_hint_skip_box(
            context,
            (env_mn[0], env_mn[1], roof_z),
            (env_mx[0], env_mx[1], roof_z + 32.0),
            Vector((0.0, 0.0, -1.0)),
            "autohint_roofline_skybox",
        )
        counts["roofline"] = 1
        counts["total"] = 1

    # 2. Priority-Queue BSP Tree Splitting (modified vbsp::SelectSplitSide, even across entire map)
    root_region = (env_mn[0], env_mn[1], env_mx[0], env_mx[1])
    root_area = (env_mx[0] - env_mn[0]) * (env_mx[1] - env_mn[1])
    heap = [(-root_area, 0, root_region)]
    tie = 1

    while heap and counts["total"] < max_hints:
        _neg_area, _t, region = heapq.heappop(heap)
        x0, y0, x1, y1 = region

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
            context, mn, mx, nvec,
            f"autohint_bsp_{'X' if axis == 0 else 'Y'}_{counts['bsp_splits']}",
        )

        for child in (left_reg, right_reg):
            cw = child[2] - child[0]
            ch = child[3] - child[1]
            if cw >= min_leaf_size * 1.4 or ch >= min_leaf_size * 1.4:
                heapq.heappush(heap, (-(cw * ch), tie, child))
                tie += 1

    # 3. Additional Aperture Ray-Wall Optimization (Doors / Windows / Archways Sightline Fans)
    if do_aperture_rays and max_apertures > 0:
        n_aps, ray_walls = _detect_apertures_and_cast_ray_walls(
            vis_walls, env_mn, env_mx, ground_z, roof_z,
            max_apertures=max_apertures,
            rays_per_aperture=rays_per_aperture,
        )
        counts["apertures"] = n_aps
        built_rays = []
        for idx, (orig, p0, p1, z0, z1) in enumerate(ray_walls):
            obj = _create_hint_skip_ray_wall(
                context, p0, p1, z0, z1, 8.0,
                f"autohint_raywall_{idx + 1}",
            )
            if obj is not None:
                counts["ray_walls"] += 1
                counts["total"] += 1
                built_rays.append((orig, p0, p1, z0, z1))
        if show_ray_preview and built_rays:
            _RAY_WALLS_DATA = built_rays
            _ensure_ray_draw_handler()
            _rebuild_ray_overlay_batches()

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return counts


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Modified Original vbsp BSP-Tree + Aperture Ray-Wall Smart Auto-Hint Optimizer."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer (vbsp BSP + Ray-Walls)"
    bl_description = "Partition the map via modified vbsp SelectSplitSide BSP + cast sightline ray-wall HINT/SKIP brushes from doors/windows"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="BSP Splits Budget", default=24, min=2, max=96)
    min_leaf_size: bpy.props.FloatProperty(name="Min Visleaf Sector (HU)", default=1024.0, min=384.0, max=4096.0)
    do_roofline: bpy.props.BoolProperty(name="Roofline Horizontal Hint Block (Cut Skybox)", default=True)
    do_aperture_rays: bpy.props.BoolProperty(name="Aperture Ray-Wall Hints (Doors / Windows Fans)", default=True)
    max_apertures: bpy.props.IntProperty(name="Max Openings (Doors/Windows)", default=8, min=1, max=32)
    rays_per_aperture: bpy.props.IntProperty(name="Ray-Walls per Opening", default=2, min=2, max=3)
    show_ray_preview: bpy.props.BoolProperty(name="Show 3D Ray-Wall Overlay", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=440)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Modified vbsp BSP + Aperture Ray-Wall Optimizer:", icon="MOD_SOLIDIFY")
        layout.prop(self, "do_roofline")
        layout.prop(self, "max_hints")
        layout.prop(self, "min_leaf_size")
        layout.separator()
        layout.prop(self, "do_aperture_rays")
        if self.do_aperture_rays:
            sub = layout.box()
            sub.prop(self, "max_apertures")
            sub.prop(self, "rays_per_aperture")
            sub.prop(self, "show_ray_preview")
        layout.separator()
        layout.prop(self, "clear_previous")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_hints=self.max_hints,
            min_leaf_size=self.min_leaf_size,
            do_roofline=self.do_roofline,
            do_aperture_rays=self.do_aperture_rays,
            max_apertures=self.max_apertures,
            rays_per_aperture=self.rays_per_aperture,
            show_ray_preview=self.show_ray_preview,
            clear_previous=self.clear_previous,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable structural geometry found for Auto-Hints.")
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Placed {res['total']} HINT/SKIP blocks "
            f"(roofline={res['roofline']}, BSP cuts={res['bsp_splits']}, "
            f"openings={res['apertures']} -> {res['ray_walls']} ray-walls) in 'AutoHints'.",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes & 3D Ray-Wall overlay."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints"
    bl_description = "Delete all generated Smart Auto-Hint (HINT/SKIP) brushes and clear Ray-Wall overlay"
    bl_options = {"UNDO"}

    def execute(self, context):
        global _RAY_WALLS_DATA
        n = 0
        for obj in list(context.scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
                n += 1
        _RAY_WALLS_DATA = []
        _rebuild_ray_overlay_batches()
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
    _remove_ray_draw_handler()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
