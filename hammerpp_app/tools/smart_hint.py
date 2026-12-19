"""Canonical Source Engine Smart Auto-Hint & Skip Optimizer for BlenderSmashing++.

Follows strict Valve Developer Community (VDC) Visibility Optimization rules for vbsp/vvis:
  1. Main Skybox Isolation:
     - Unpacks individual world brushes from both standalone brush objects AND chunked world meshes
       (`source_chunk_solids_json`).
     - Detects the main playable skybox cluster and EXCLUDES any 3D skybox (`sky_camera`) or
       off-map admin/secret rooms outside the main skybox.
  2. Ground & Roofline Detection:
     - Finds the dominant street/ground elevation (`ground_z`) from large horizontal floor slabs.
     - Finds the upper building roofline (`roof_z`, ~88th percentile of tall exterior buildings).
  3. 2D Structural Building Footprint Grid (64 HU cells, strictly between ground_z and roof_z):
     - Ignores windows, trim, curbs, and sub-ground basements — only full-height structural walls
       that actually block player line-of-sight on the street.
  4. Three Canonical Valve HINT/SKIP Brush Types (ZERO window strips, ZERO floating slivers):
     - Roofline Horizontal Hint Block: 1 full-skybox slab at `roof_z` (1 face TOOLSHINT + 5 TOOLSSKIP)
       sealing the open sky volume above buildings.
     - 45° Corner Wedge Hints: True 5-face triangular prisms (1 diagonal 45° TOOLSHINT face +
       4 TOOLSSKIP faces) placed at exterior building corners across street intersections,
       spanning strictly from `ground_z` to `roof_z` and stopping at opposite walls.
     - Street Sector Portal Blocks: Full-height (`ground_z..roof_z`), wall-to-wall vertical
       HINT/SKIP blocks aligned with major building facades, spanning ONLY open street corridors
       (>= 256 HU wide) from one structural wall to the opposite wall/skybox without slicing through
       buildings or windows.
"""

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


def _snap64(v: float) -> float:
    return round(v / 64.0) * 64.0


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
        # Cluster skybox brushes by proximity (touching/within 512 HU) and pick the largest cluster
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
                # Interior bounds strictly INSIDE the skybox slabs
                sky_top_z = max(s[0][2] for s in comp)
                best_cluster = (
                    (_snap16(mn_x + 32.0), _snap16(mn_y + 32.0), _snap16(mn_z)),
                    (_snap16(mx_x - 32.0), _snap16(mx_y - 32.0), _snap16(sky_top_z - 16.0)),
                )
        if best_cluster is not None:
            return best_cluster

    if not walls:
        return None
    # Fallback for indoor-only maps without skybox brushes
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
    # 1. Dominant street/ground elevation from large horizontal floor slabs inside skybox
    z_area = {}
    for w in walls:
        sx, sy, sz = w["sz"]
        if sx >= 256.0 and sy >= 256.0 and sz <= 128.0:
            top_z = _snap16(w["mx"][2])
            if env_mn[2] - 256.0 <= top_z <= env_mx[2] - 256.0:
                z_area[top_z] = z_area.get(top_z, 0.0) + sx * sy
    if z_area:
        ground_z = max(z_area.items(), key=lambda kv: kv[1])[0]
    else:
        ground_z = env_mn[2]

    # 2. Upper building roofline (88th percentile of tall exterior walls standing above ground_z)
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


def _build_street_occupancy_grid(walls, env_mn, env_mx, ground_z, roof_z, cell=64.0):
    """Build 2D occupancy grid of full-height structural buildings (ignoring windows/trim/basements)."""
    gx0 = math.floor(env_mn[0] / cell) * cell
    gy0 = math.floor(env_mn[1] / cell) * cell
    nx = max(4, int(math.ceil((env_mx[0] - gx0) / cell)))
    ny = max(4, int(math.ceil((env_mx[1] - gy0) / cell)))
    # Cap grid size for speed on ultra-huge maps
    if nx > 256 or ny > 256:
        scale = max(nx, ny) / 256.0
        cell = _snap64(cell * scale) or 128.0
        gx0 = math.floor(env_mn[0] / cell) * cell
        gy0 = math.floor(env_mn[1] / cell) * cell
        nx = max(4, int(math.ceil((env_mx[0] - gx0) / cell)))
        ny = max(4, int(math.ceil((env_mx[1] - gy0) / cell)))

    grid = [[False] * nx for _ in range(ny)]
    # Mark cells blocked by substantial structural walls rising from street level (height >= 128 HU)
    for w in walls:
        if w["sz"][2] < 128.0:
            continue
        # Must actually occupy the street-to-roof visibility band (not underground basement or tiny roof trim)
        if w["mx"][2] < ground_z + 128.0 or w["mn"][2] > roof_z - 64.0:
            continue
        ix0 = max(0, int((w["mn"][0] - gx0) // cell))
        ix1 = min(nx - 1, int((w["mx"][0] - gx0) // cell))
        iy0 = max(0, int((w["mn"][1] - gy0) // cell))
        iy1 = min(ny - 1, int((w["mx"][1] - gy0) // cell))
        for iy in range(iy0, iy1 + 1):
            row = grid[iy]
            for ix in range(ix0, ix1 + 1):
                row[ix] = True

    return grid, gx0, gy0, nx, ny, cell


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


def _create_hint_skip_wedge_45(context, wx, wy, sx, sy, span, z0, z1, name: str):
    """Build a TRUE Valve 45° corner wedge: diagonal TOOLSHINT runs FROM building corner (wx, wy)
    at 45° along (sx, sy) directly TO the opposite wall (wx + sx*span, wy + sy*span).
    All 4 other faces (2 legs + top + bottom) are TOOLS/TOOLSSKIP."""
    from . import vmf_bridge, hammer_parity_ops
    x0 = min(wx, wx + sx * span)
    x1 = max(wx, wx + sx * span)
    y0 = min(wy, wy + sy * span)
    y1 = max(wy, wy + sy * span)
    solid = sc.BrushSolid.create_box(
        sc.Vec3(x0, y0, z0),
        sc.Vec3(x1, y1, z1),
        "TOOLS/TOOLSSKIP",
    )
    # Diagonal vector along the hint cut is (sx, sy, 0) -> plane normal is perpendicular: (-sy, sx, 0)
    inv_s2 = 1.0 / math.sqrt(2.0)
    nx = -float(sy) * inv_s2
    ny = float(sx) * inv_s2
    p = sc.Plane()
    p.normal = sc.Vec3(nx, ny, 0.0)
    p.dist = nx * wx + ny * wy
    solid.clip_by_plane(p, "TOOLS/TOOLSHINT")
    solid.build_windings()
    if not solid.is_valid_convex():
        return None

    obj = vmf_bridge._build_brush_object(solid, name, context.scene.collection)
    obj["source_classname"] = "worldspawn"
    obj["source_auto_hint"] = True
    obj["source_visgroup"] = "AutoHints"

    # Guarantee ONLY the diagonal 45° face is TOOLSHINT and all 4 other faces are TOOLSSKIP
    dn = Vector((nx, ny, 0.0))
    if obj.data is not None:
        best_i = 0
        best_d = -2.0
        for pi, poly in enumerate(obj.data.polygons):
            d = abs(poly.normal.dot(dn))
            if d > best_d:
                best_d = d
                best_i = pi
        for pi in range(len(obj.data.polygons)):
            mat = "TOOLS/TOOLSHINT" if pi == best_i else "TOOLS/TOOLSSKIP"
            hammer_parity_ops.paint_single_brush_face(obj, pi, mat, align_uv=True)
    return obj


def generate_smart_auto_hints(context, max_hints: int = 32, min_spacing: float = 512.0,
                              do_roofline: bool = True, do_corners: bool = True,
                              do_streets: bool = True, clear_previous: bool = True) -> dict:
    """Place canonical Valve HINT/SKIP blocks & 45° corner wedges evenly across the ENTIRE map."""
    if sc is None:
        return {"total": 0, "roofline": 0, "wedges": 0, "streets": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    all_walls, sky_boxes = _collect_world_solids_and_sky(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes)
    if not all_walls or env is None:
        return {"total": 0, "roofline": 0, "wedges": 0, "streets": 0}

    env_mn, env_mx = env

    # STRICTLY filter walls to those inside the main skybox (eliminates off-map admin rooms & 3D skybox!)
    walls = [
        w for w in all_walls
        if (w["mx"][0] > env_mn[0] and w["mn"][0] < env_mx[0] and
            w["mx"][1] > env_mn[1] and w["mn"][1] < env_mx[1] and
            w["mx"][2] > env_mn[2] - 1024.0 and w["mn"][2] < env_mx[2] + 64.0)
    ]
    if not walls:
        return {"total": 0, "roofline": 0, "wedges": 0, "streets": 0}

    ground_z, roof_z = _detect_ground_and_roof_z(walls, env_mn, env_mx)
    grid, gx0, gy0, nx, ny, cell = _build_street_occupancy_grid(walls, env_mn, env_mx, ground_z, roof_z, cell=64.0)

    def _is_solid(ix, iy):
        if ix < 0 or ix >= nx or iy < 0 or iy >= ny:
            return True
        return grid[iy][ix]

    def _ray_open_steps(ix, iy, dx, dy, max_steps=48):
        steps = 0
        cx, cy = ix + dx, iy + dy
        while steps < max_steps and 0 <= cx < nx and 0 <= cy < ny and not grid[cy][cx]:
            steps += 1
            cx += dx
            cy += dy
        hit_wall = (0 <= cx < nx and 0 <= cy < ny and grid[cy][cx]) or (cx < 0 or cx >= nx or cy < 0 or cy >= ny)
        return steps, hit_wall

    counts = {"total": 0, "roofline": 0, "wedges": 0, "streets": 0}
    created_any = False

    # ------------------------------------------------------------------
    # 1. CANONICAL ROOFLINE HORIZONTAL HINT BLOCK (1 full skybox-wide slab)
    # ------------------------------------------------------------------
    if do_roofline and max_hints >= 1:
        _ensure_autohints_visgroup(scene)
        created_any = True
        _create_hint_skip_box(
            context,
            (env_mn[0], env_mn[1], roof_z),
            (env_mx[0], env_mx[1], roof_z + 32.0),
            Vector((0.0, 0.0, -1.0)),  # Bottom face is TOOLSHINT, top + 4 sides are TOOLSSKIP
            "autohint_roofline_skybox",
        )
        counts["roofline"] = 1
        counts["total"] = 1

    # ------------------------------------------------------------------
    # 2. DETECT EXTERIOR BUILDING CORNERS & OPEN STREET PORTALS ON 2D GRID
    # ------------------------------------------------------------------
    wedge_cands = []   # (score, wx, wy, sx, sy, span, cx, cy)
    street_cands = []  # (score, axis, coord, span_a, span_b, normal, cx, cy)

    for iy in range(2, ny - 2):
        for ix in range(2, nx - 2):
            if not grid[iy][ix]:
                continue
            for sx in (-1, 1):
                for sy in (-1, 1):
                    if _is_solid(ix + sx, iy) or _is_solid(ix, iy + sy) or _is_solid(ix + sx, iy + sy):
                        continue
                    if not (_is_solid(ix - sx, iy) and _is_solid(ix, iy - sy)):
                        continue
                    wall_x_len = 0
                    while wall_x_len < 16 and _is_solid(ix - sx * (wall_x_len + 1), iy):
                        wall_x_len += 1
                    wall_y_len = 0
                    while wall_y_len < 16 and _is_solid(ix, iy - sy * (wall_y_len + 1)):
                        wall_y_len += 1
                    if wall_x_len < 2 or wall_y_len < 2:
                        continue

                    open_x, hit_x = _ray_open_steps(ix, iy, sx, 0, max_steps=44)
                    open_y, hit_y = _ray_open_steps(ix, iy, 0, sy, max_steps=44)

                    wx = _snap16(gx0 + (ix + (1 if sx > 0 else 0)) * cell)
                    wy = _snap16(gy0 + (iy + (1 if sy > 0 else 0)) * cell)

                    # (A) True 45° Corner Wedge Hint:
                    # ONLY place when diagonal ray from building corner (wx, wy) along (sx, sy)
                    # actually HITS an opposite wall/corner (3..16 cells = 192..1024 HU) so both ends seal!
                    if do_corners and open_x >= 3 and open_y >= 3:
                        diag_steps, hit_diag = _ray_open_steps(ix, iy, sx, sy, max_steps=16)
                        if hit_diag and 3 <= diag_steps <= 16:
                            span = _snap16(diag_steps * cell)
                            ex = wx + sx * span
                            ey = wy + sy * span
                            if (env_mn[0] <= min(wx, ex) and max(wx, ex) <= env_mx[0] and
                                    env_mn[1] <= min(wy, ey) and max(wy, ey) <= env_mx[1]):
                                score = (wall_x_len + wall_y_len) * span
                                wedge_cands.append((
                                    score, wx, wy, sx, sy, span,
                                    (wx + ex) * 0.5, (wy + ey) * 0.5,
                                ))

                    # (B) Wall-to-Wall Street Sector Portal Block (strictly spanning open street 256..2816 HU)
                    if do_streets:
                        if hit_y and 4 <= open_y <= 44:
                            sy0 = max(env_mn[1], _snap16(min(wy, wy + sy * open_y * cell)))
                            sy1 = min(env_mx[1], _snap16(max(wy, wy + sy * open_y * cell)))
                            if sy1 - sy0 >= 256.0 and env_mn[0] + 64.0 < wx < env_mx[0] - 64.0:
                                score = wall_y_len * (sy1 - sy0)
                                street_cands.append((
                                    score, 0, wx, sy0, sy1,
                                    Vector((1.0, 0.0, 0.0)),
                                    wx, (sy0 + sy1) * 0.5,
                                ))
                        if hit_x and 4 <= open_x <= 44:
                            sx0 = max(env_mn[0], _snap16(min(wx, wx + sx * open_x * cell)))
                            sx1 = min(env_mx[0], _snap16(max(wx, wx + sx * open_x * cell)))
                            if sx1 - sx0 >= 256.0 and env_mn[1] + 64.0 < wy < env_mx[1] - 64.0:
                                score = wall_x_len * (sx1 - sx0)
                                street_cands.append((
                                    score, 1, wy, sx0, sx1,
                                    Vector((0.0, 1.0, 0.0)),
                                    (sx0 + sx1) * 0.5, wy,
                                ))

    # ------------------------------------------------------------------
    # 3. MAP-WIDE SECTOR ROUND-ROBIN SELECTION (even coverage across ALL districts!)
    # ------------------------------------------------------------------
    map_w = max(1.0, env_mx[0] - env_mn[0])
    map_h = max(1.0, env_mx[1] - env_mn[1])
    sec_nx = max(2, min(5, int(round(map_w / 2400.0))))
    sec_ny = max(2, min(4, int(round(map_h / 2400.0))))

    def _sector_id(cx, cy):
        ix = min(sec_nx - 1, max(0, int((cx - env_mn[0]) / map_w * sec_nx)))
        iy = min(sec_ny - 1, max(0, int((cy - env_mn[1]) / map_h * sec_ny)))
        return (ix, iy)

    def _round_robin_order(cands, cx_idx, cy_idx):
        buckets = {}
        for c in sorted(cands, key=lambda item: item[0], reverse=True):
            sid = _sector_id(c[cx_idx], c[cy_idx])
            buckets.setdefault(sid, []).append(c)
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
        return ordered

    ordered_streets = _round_robin_order(street_cands, 6, 7)
    ordered_wedges = _round_robin_order(wedge_cands, 6, 7)

    rem = max(0, max_hints - counts["total"])
    # Prioritize clean wall-to-wall street portals (~65%) + true wall-sealed 45° wedges (~35%)
    street_budget = int(rem * 0.65) if (do_streets and do_corners and ordered_wedges) else (rem if do_streets else 0)
    placed_centers = []  # (cx, cy, kind, axis, coord)

    def _far_enough(cx, cy, kind, axis=-1, coord=0.0):
        for ex_x, ex_y, ex_k, ex_ax, ex_c in placed_centers:
            if math.hypot(cx - ex_x, cy - ex_y) < min_spacing:
                return False
            if kind == "streets" and ex_k == "streets" and axis == ex_ax and abs(coord - ex_c) < min_spacing * 0.75:
                return False
        return True

    # Place Wall-to-Wall Street Sector Portals evenly across all map sectors first
    if ordered_streets and street_budget > 0:
        if not created_any:
            _ensure_autohints_visgroup(scene)
            created_any = True
        for _sc, axis, coord, a0, a1, nvec, cx, cy in ordered_streets:
            if counts["streets"] >= street_budget or counts["total"] >= max_hints:
                break
            if not _far_enough(cx, cy, "streets", axis, coord):
                continue
            if axis == 0:
                mn = (coord - 16.0, a0, ground_z)
                mx = (coord + 16.0, a1, roof_z)
            else:
                mn = (a0, coord - 16.0, ground_z)
                mx = (a1, coord + 16.0, roof_z)
            _create_hint_skip_box(
                context, mn, mx, nvec,
                f"autohint_street_{counts['streets'] + 1}",
            )
            counts["streets"] += 1
            counts["total"] += 1
            placed_centers.append((cx, cy, "streets", axis, coord))

    # Place True 45° Corner Wedges (corner-to-wall sealed) evenly across all map sectors
    if ordered_wedges and counts["total"] < max_hints:
        if not created_any:
            _ensure_autohints_visgroup(scene)
            created_any = True
        for _sc, wx, wy, sx, sy, span, cx, cy in ordered_wedges:
            if counts["total"] >= max_hints:
                break
            if not _far_enough(cx, cy, "wedges"):
                continue
            obj = _create_hint_skip_wedge_45(
                context, wx, wy, sx, sy, span, ground_z, roof_z,
                f"autohint_wedge45_{counts['wedges'] + 1}",
            )
            if obj is not None:
                counts["wedges"] += 1
                counts["total"] += 1
                placed_centers.append((cx, cy, "wedges", -1, 0.0))

    # Top up remaining budget with any leftover street portals if wedges were sparse
    if ordered_streets and counts["total"] < max_hints:
        for _sc, axis, coord, a0, a1, nvec, cx, cy in ordered_streets:
            if counts["total"] >= max_hints:
                break
            if not _far_enough(cx, cy, "streets", axis, coord):
                continue
            if axis == 0:
                mn = (coord - 16.0, a0, ground_z)
                mx = (coord + 16.0, a1, roof_z)
            else:
                mn = (a0, coord - 16.0, ground_z)
                mx = (a1, coord + 16.0, roof_z)
            _create_hint_skip_box(
                context, mn, mx, nvec,
                f"autohint_street_{counts['streets'] + 1}",
            )
            counts["streets"] += 1
            counts["total"] += 1
            placed_centers.append((cx, cy, "streets", axis, coord))

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return counts


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Canonical Source Engine Smart Auto-Hint & Skip Optimizer (Valve VDC rules)."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer"
    bl_description = "Place canonical Valve HINT/SKIP blocks & 45° corner wedges evenly across the entire map"
    bl_options = {"UNDO"}

    max_hints: bpy.props.IntProperty(name="Max Hints Budget", default=32, min=1, max=64)
    min_spacing: bpy.props.FloatProperty(name="Min Spacing (HU)", default=512.0, min=192.0, max=2048.0)
    do_roofline: bpy.props.BoolProperty(name="Roofline Horizontal Hint Block (Cut Skybox)", default=True)
    do_corners: bpy.props.BoolProperty(name="45° Corner Wedge Hints (Building Corners)", default=True)
    do_streets: bpy.props.BoolProperty(name="Wall-to-Wall Street Sector Hints", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Canonical Source Engine Auto-Hint (Valve VDC):", icon="MOD_SOLIDIFY")
        col = layout.column(align=True)
        col.prop(self, "do_roofline")
        col.prop(self, "do_corners")
        col.prop(self, "do_streets")
        layout.separator()
        layout.prop(self, "max_hints")
        layout.prop(self, "min_spacing")
        layout.prop(self, "clear_previous")
        box = layout.box()
        box.label(text="Rules: 1x TOOLSHINT + 4..5x TOOLSSKIP, ground-to-roof,", icon="INFO")
        box.label(text="strictly inside main skybox, wall-to-wall, zero window strips.")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_hints=self.max_hints,
            min_spacing=self.min_spacing,
            do_roofline=self.do_roofline,
            do_corners=self.do_corners,
            do_streets=self.do_streets,
            clear_previous=self.clear_previous,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable structural streets/corners found for Auto-Hints.")
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            f"Placed {res['total']} canonical HINT/SKIP brushes "
            f"(roofline={res['roofline']}, 45° wedges={res['wedges']}, street portals={res['streets']}) "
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
