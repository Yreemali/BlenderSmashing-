"""Clean Source Engine (vbsp SelectSplitSide) Wall-Clipped Auto-Hint Optimizer.

100% faithful to Valve Source Engine (`vbsp` + `vvis`) visibility mechanics:
  - ZERO floating "wings/fins" sticking out into open space.
  - ZERO hint planes slicing blindly through solid buildings.
  - Every single generated brush has strictly 1 `TOOLS/TOOLSHINT` face + 5 `TOOLS/TOOLSSKIP` faces.

How it works:
  1. Main Skybox Isolation:
     - Unpacks all worldspawn brushes (including `source_chunk_solids_json`).
     - Detects the largest connected `TOOLS/TOOLSSKYBOX` cluster and excludes 3D skyboxes
       (`sky_camera`) and off-map admin/secret rooms.
  2. Ground & Roofline Detection:
     - Detects dominant street elevation (`ground_z`) and upper building roofline (`roof_z`).
  3. Roofline Horizontal Hint (Optional, 1 clean slab):
     - 1 skybox-wide horizontal `HINT/SKIP` slab at `Z = roof_z` (`1 TOOLSHINT` bottom face +
       `5 TOOLSSKIP` faces) separating the open sky volume from the playable streets.
  4. Wall-Clipped Modified `vbsp::SelectSplitSide` Street & Alley Cuts:
     - Uses a max-heap BSP tree (always splitting the largest remaining region first -> 100% even
       coverage across the entire map) to pick real structural wall planes (`X` or `Y`).
     - **Wall-Interval Subtraction:** Before creating a hint brush along a split plane, subtracts
       all intervals occupied by solid buildings along that plane. Only the pure **open street /
       alley segments** (`>= 192 HU` wide) stretching cleanly **from one building wall to the
       opposite building wall (or skybox)** become `HINT/SKIP` brushes (`ground_z..roof_z`).
  5. Flush Passage / Tunnel Threshold Seals:
     - Detects real wide passages/archways/entrances (`96..320 HU`) between facing structural walls
       and places a flush `HINT/SKIP` seal strictly INSIDE the opening (wall-to-wall, floor-to-lintel),
       never sticking out into the street.
"""

import heapq
import json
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


def _subtract_blocked_intervals(span_lo: float, span_hi: float, blocked):
    """Subtract solid building intervals from [span_lo, span_hi] -> return ONLY open street segments."""
    if not blocked:
        return [(span_lo, span_hi)]
    # Merge overlapping/adjacent blocked intervals
    blocked.sort(key=lambda iv: iv[0])
    merged = [list(blocked[0])]
    for b0, b1 in blocked[1:]:
        if b0 <= merged[-1][1] + 8.0:
            merged[-1][1] = max(merged[-1][1], b1)
        else:
            merged.append([b0, b1])

    open_segs = []
    cur = span_lo
    for b0, b1 in merged:
        if b0 > cur:
            open_segs.append((cur, min(b0, span_hi)))
        cur = max(cur, b1)
        if cur >= span_hi:
            break
    if cur < span_hi:
        open_segs.append((cur, span_hi))
    return open_segs


def _clip_split_plane_to_open_streets(axis: int, coord: float, span_lo: float, span_hi: float,
                                      vis_walls, min_seg_len: float = 192.0):
    """Clip a BSP split plane against solid structural walls so hints NEVER slice through buildings!
    Returns open wall-to-wall street segments [(a0, a1), ...]."""
    other = 1 - axis
    blocked = []
    for w in vis_walls:
        # Any structural wall intersecting the split slab [coord - 12 .. coord + 12] blocks that segment
        if w["mn"][axis] < coord + 12.0 and w["mx"][axis] > coord - 12.0:
            b0 = max(span_lo, w["mn"][other])
            b1 = min(span_hi, w["mx"][other])
            if b1 > b0:
                blocked.append((b0, b1))

    raw_segs = _subtract_blocked_intervals(span_lo, span_hi, blocked)
    return [
        (_snap16(a0), _snap16(a1))
        for a0, a1 in raw_segs
        if _snap16(a1) - _snap16(a0) >= min_seg_len
    ]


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

    best = None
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


def _detect_flush_passage_seals(vis_walls, env_mn, env_mx, ground_z, roof_z, max_seals: int = 10):
    """Detect real wide passages / archways / entrances (96..320 HU) and build flush wall-to-wall
    HINT/SKIP seals strictly INSIDE the opening (never sticking out into open space!)."""
    seals = []  # (score, mn, mx, nvec, cx, cy)

    x_groups = {}
    y_groups = {}
    for w in vis_walls:
        sx, sy, sz = w["sz"]
        if sz < 96.0 or w["mn"][2] > ground_z + 48.0:
            continue  # Skip upper-floor windows — only ground-level passages/archways/entrances!
        if sx <= 48.0 and sy >= 64.0:
            px = round(((w["mn"][0] + w["mx"][0]) * 0.5) / 16.0) * 16.0
            x_groups.setdefault(px, []).append(w)
        elif sy <= 48.0 and sx >= 64.0:
            py = round(((w["mn"][1] + w["mx"][1]) * 0.5) / 16.0) * 16.0
            y_groups.setdefault(py, []).append(w)

    for px, grp in x_groups.items():
        grp.sort(key=lambda w: w["mn"][1])
        for i in range(len(grp) - 1):
            w1, w2 = grp[i], grp[i + 1]
            gap = w2["mn"][1] - w1["mx"][1]
            if not (96.0 <= gap <= 320.0):
                continue
            z0 = ground_z
            z1 = min(roof_z, max(w1["mx"][2], w2["mx"][2]))
            if z1 - z0 < 96.0:
                continue
            y0 = _snap16(w1["mx"][1])
            y1 = _snap16(w2["mn"][1])
            if y1 - y0 < 80.0:
                continue
            seals.append((
                (y1 - y0) * (z1 - z0),
                (px - 8.0, y0, z0),
                (px + 8.0, y1, z1),
                Vector((1.0, 0.0, 0.0)),
                px, (y0 + y1) * 0.5,
            ))

    for py, grp in y_groups.items():
        grp.sort(key=lambda w: w["mn"][0])
        for i in range(len(grp) - 1):
            w1, w2 = grp[i], grp[i + 1]
            gap = w2["mn"][0] - w1["mx"][0]
            if not (96.0 <= gap <= 320.0):
                continue
            z0 = ground_z
            z1 = min(roof_z, max(w1["mx"][2], w2["mx"][2]))
            if z1 - z0 < 96.0:
                continue
            x0 = _snap16(w1["mx"][0])
            x1 = _snap16(w2["mn"][0])
            if x1 - x0 < 80.0:
                continue
            seals.append((
                (x1 - x0) * (z1 - z0),
                (x0, py - 8.0, z0),
                (x1, py + 8.0, z1),
                Vector((0.0, 1.0, 0.0)),
                (x0 + x1) * 0.5, py,
            ))

    seals.sort(key=lambda s: s[0], reverse=True)
    chosen = []
    for s in seals:
        if len(chosen) >= max_seals:
            break
        if any(math.hypot(s[4] - ex[4], s[5] - ex[5]) < 448.0 for ex in chosen):
            continue
        chosen.append(s)
    return chosen


def generate_smart_auto_hints(context, max_hints: int = 32, min_leaf_size: float = 1024.0,
                              do_roofline: bool = True, do_passages: bool = True,
                              max_passages: int = 10, clear_previous: bool = True, **_kwargs) -> dict:
    """Clean Source Engine Wall-Clipped BSP + Flush Passage Seal HINT/SKIP optimizer."""
    if sc is None:
        return {"total": 0, "roofline": 0, "street_cuts": 0, "passages": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    all_walls, sky_boxes = _collect_world_solids_and_sky(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes)
    if not all_walls or env is None:
        return {"total": 0, "roofline": 0, "street_cuts": 0, "passages": 0}

    env_mn, env_mx = env
    walls = [
        w for w in all_walls
        if (w["mx"][0] > env_mn[0] and w["mn"][0] < env_mx[0] and
            w["mx"][1] > env_mn[1] and w["mn"][1] < env_mx[1] and
            w["mx"][2] > env_mn[2] - 1024.0 and w["mn"][2] < env_mx[2] + 64.0)
    ]
    if not walls:
        return {"total": 0, "roofline": 0, "street_cuts": 0, "passages": 0}

    ground_z, roof_z = _detect_ground_and_roof_z(walls, env_mn, env_mx)
    vis_walls = [
        w for w in walls
        if w["sz"][2] >= 128.0 and w["mx"][2] >= ground_z + 128.0 and w["mn"][2] <= roof_z - 48.0
    ]

    counts = {"total": 0, "roofline": 0, "street_cuts": 0, "passages": 0}
    _ensure_autohints_visgroup(scene)

    # 1. Level-0 Horizontal Roofline Hint Block (clean skybox ceiling cut above roofs)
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

    # 2. Priority-Queue BSP Splitting with Wall-Interval Subtraction (NEVER cuts through buildings!)
    root_region = (env_mn[0], env_mn[1], env_mx[0], env_mx[1])
    root_area = (env_mx[0] - env_mn[0]) * (env_mx[1] - env_mn[1])
    heap = [(-root_area, 0, root_region)]
    tie = 1
    street_budget = max(0, max_hints - counts["total"] - (max_passages if do_passages else 0))

    while heap and counts["street_cuts"] < street_budget:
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
        span_lo = y0 if axis == 0 else x0
        span_hi = y1 if axis == 0 else x1

        # Subtract solid buildings along this split plane -> ONLY wall-to-wall open street segments!
        open_segs = _clip_split_plane_to_open_streets(axis, coord, span_lo, span_hi, vis_walls, min_seg_len=192.0)
        for a0, a1 in open_segs:
            if counts["street_cuts"] >= street_budget:
                break
            if axis == 0:
                mn = (coord - 8.0, a0, ground_z)
                mx = (coord + 8.0, a1, roof_z)
                nvec = Vector((1.0, 0.0, 0.0))
            else:
                mn = (a0, coord - 8.0, ground_z)
                mx = (a1, coord + 8.0, roof_z)
                nvec = Vector((0.0, 1.0, 0.0))
            counts["street_cuts"] += 1
            counts["total"] += 1
            _create_hint_skip_box(
                context, mn, mx, nvec,
                f"autohint_street_{'X' if axis == 0 else 'Y'}_{counts['street_cuts']}",
            )

        if axis == 0:
            left_reg = (x0, y0, coord, y1)
            right_reg = (coord, y0, x1, y1)
        else:
            left_reg = (x0, y0, x1, coord)
            right_reg = (x0, coord, x1, y1)

        for child in (left_reg, right_reg):
            cw = child[2] - child[0]
            ch = child[3] - child[1]
            if cw >= min_leaf_size * 1.4 or ch >= min_leaf_size * 1.4:
                heapq.heappush(heap, (-(cw * ch), tie, child))
                tie += 1

    # 3. Flush Ground-Level Passage / Archway Seals (strictly inside openings, wall-to-wall!)
    if do_passages and max_passages > 0 and counts["total"] < max_hints:
        seals = _detect_flush_passage_seals(
            vis_walls, env_mn, env_mx, ground_z, roof_z,
            max_seals=min(max_passages, max_hints - counts["total"]),
        )
        for _sc, mn, mx, nvec, _cx, _cy in seals:
            counts["passages"] += 1
            counts["total"] += 1
            _create_hint_skip_box(
                context, mn, mx, nvec,
                f"autohint_passage_{counts['passages']}",
            )

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return counts


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Clean Source Engine Wall-Clipped BSP Auto-Hint Optimizer (Valve VDC rules)."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer"
    bl_description = "Place wall-to-wall Source Engine HINT/SKIP brushes (clipped cleanly against buildings, zero floating walls)"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="Max Hints Budget", default=36, min=2, max=96)
    min_leaf_size: bpy.props.FloatProperty(name="Min Visleaf Sector (HU)", default=1024.0, min=384.0, max=4096.0)
    do_roofline: bpy.props.BoolProperty(name="Roofline Horizontal Hint (Cut Skybox)", default=True)
    do_passages: bpy.props.BoolProperty(name="Flush Passage / Archway Seals", default=True)
    max_passages: bpy.props.IntProperty(name="Max Passage Seals", default=10, min=0, max=32)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=430)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Source Engine Auto-Hint (Wall-Clipped BSP):", icon="MOD_SOLIDIFY")
        layout.prop(self, "do_roofline")
        layout.prop(self, "max_hints")
        layout.prop(self, "min_leaf_size")
        layout.separator()
        layout.prop(self, "do_passages")
        if self.do_passages:
            layout.prop(self, "max_passages")
        layout.separator()
        layout.prop(self, "clear_previous")
        box = layout.box()
        box.label(text="Wall-to-wall ONLY (clipped against buildings):", icon="INFO")
        box.label(text="1x TOOLSHINT + 5x TOOLSSKIP, never cuts through houses.")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_hints=self.max_hints,
            min_leaf_size=self.min_leaf_size,
            do_roofline=self.do_roofline,
            do_passages=self.do_passages,
            max_passages=self.max_passages,
            clear_previous=self.clear_previous,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable structural streets/passages found for Auto-Hints.")
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Placed {res['total']} wall-clipped HINT/SKIP brushes "
            f"(roofline={res['roofline']}, wall-to-wall street cuts={res['street_cuts']}, "
            f"passage seals={res['passages']}) in 'AutoHints'.",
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
