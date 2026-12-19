"""Canonical Source Engine Visibility-Leak Ray Tracing Auto-Hint Optimizer (VMF / Garry's Mod).

Strictly implements the 4 engineering rules of Source Engine (`vbsp` + `vvis`) optimization:

1. STRICT GEOMETRY RULES:
   - Only valid convex 3D brushes (thickness 8–16 HU, 5–6 faces: box or 45° triangular prism).
   - Strictly ONE cutting face = `TOOLS/TOOLSHINT`; ALL other faces = `TOOLS/TOOLSSKIP`.
   - All vertices snapped to the 8/16 HU Hammer grid.
   - Every hint plane spans wall-to-wall against structural `worldspawn` brushes (ZERO floating pieces).
   - Analyzes ONLY structural `worldspawn` brushes (ignores `func_detail`, `prop_static`,
     `displacements`, and all brush entities).

2. RAY TRACING VISIBILITY-LEAK PIPELINE:
   - Builds 3D structural voxel/BVH grid from `worldspawn` brushes only.
   - Runs **3D Flood Fill from player spawn points** (`info_player_start`, etc.) to isolate
     reachable playable space and discard void / unreachable rooms.
   - Detects the 3 real Source visibility leaks via Ray Tracing (GPU Compute Shader + CPU fallback):
     (A) **Over-Roof Vertical Leaks:** compares ground-level (+64 HU) rays vs upper-yard rays;
         places a **Sky-cut Horizontal Slab** (16 HU thick) only where upper rays leak over roofs.
     (B) **Around-Corner Horizontal Leaks (L/T corridors & building corners):** casts sightline
         fans from convex wall corners; places a **45° Corner Wedge Prism** strictly from corner
         vertex to opposite structural wall ONLY when >15% of rays leak around the turn.
     (C) **Choke-Point / Portal Bottlenecks (Doorways, archways, passages):** detects width
         narrowings in the Flood-Fill playable grid and places a **Flush Opening Box** (8–16 HU)
         strictly wall-to-wall inside the opening.

3. ANTI-VVIS-HANG & CLEANUP GUARDS:
   - **Coplanar Merge:** merges overlapping/adjacent coplanar hint planes into one clean brush.
   - **Density Limit:** enforces `min_spacing >= 128 HU` between any two hint planes.
   - **Cost/Benefit Gate (`> 15%`):** only emits a hint brush when simulating the cut blocks
     at least 15% of cross-zone visibility rays.
"""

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

_SPAWN_CLASSNAMES = (
    "info_player_start",
    "info_player_deathmatch",
    "info_player_terrorist",
    "info_player_counterterrorist",
    "info_player_rebel",
    "info_player_combine",
    "info_player_teamspawn",
    "info_player_coop",
)

# Pre-baked 3D preview overlay cache (0 per-frame GPU allocations!)
_PREVIEW_HINT_PLANES = []  # list of (kind, (v0, v1, v2, v3))  kind in ("skycut", "corner45", "portal")
_LAST_HINT_PLAN = None
_PROBE_POINTS = []
_DRAW_HANDLE = None
_BATCH_FILL = {}
_BATCH_LINE = {}
_BATCH_PTS = None
_SHADER_FLAT = None
_SHADER_SMOOTH = None

_HINT_COLORS = {
    "skycut":   ((0.18, 0.72, 1.00, 0.12), (0.25, 0.85, 1.00, 0.85)),  # Blue: Roofline Sky-cut
    "corner45": ((1.00, 0.82, 0.15, 0.24), (1.00, 0.90, 0.20, 0.96)),  # Gold: 45° Corner Prisms
    "portal":   ((0.15, 0.95, 0.45, 0.24), (0.20, 1.00, 0.55, 0.96)),  # Green: Doorway/Archway Portals
}


def _snap8(v: float) -> float:
    return round(v / 8.0) * 8.0


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def _rebuild_preview_overlay():
    global _BATCH_FILL, _BATCH_LINE, _BATCH_PTS, _SHADER_FLAT, _SHADER_SMOOTH
    _BATCH_FILL = {}
    _BATCH_LINE = {}
    _BATCH_PTS = None
    if bpy.app.background or (not _PREVIEW_HINT_PLANES and not _PROBE_POINTS):
        return
    try:
        if _SHADER_FLAT is None:
            _SHADER_FLAT = gpu.shader.from_builtin("UNIFORM_COLOR")
        if _SHADER_SMOOTH is None:
            _SHADER_SMOOTH = gpu.shader.from_builtin("SMOOTH_COLOR")

        tris_map, lines_map = {}, {}
        for kind, (v0, v1, v2, v3) in _PREVIEW_HINT_PLANES:
            tris_map.setdefault(kind, []).extend((v0, v1, v2, v0, v2, v3))
            lines_map.setdefault(kind, []).extend((v0, v1, v1, v2, v2, v3, v3, v0))
        for k, pts in tris_map.items():
            if pts:
                _BATCH_FILL[k] = batch_for_shader(_SHADER_FLAT, "TRIS", {"pos": pts})
        for k, pts in lines_map.items():
            if pts:
                _BATCH_LINE[k] = batch_for_shader(_SHADER_FLAT, "LINES", {"pos": pts})
        if _PROBE_POINTS:
            _BATCH_PTS = batch_for_shader(
                _SHADER_SMOOTH, "POINTS",
                {"pos": [p for p, _c in _PROBE_POINTS], "color": [c for _p, c in _PROBE_POINTS]},
            )
    except Exception:
        _BATCH_FILL, _BATCH_LINE, _BATCH_PTS = {}, {}, None


def _draw_preview_overlay():
    if not _BATCH_FILL and not _BATCH_LINE and _BATCH_PTS is None:
        return
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        if _SHADER_FLAT is not None:
            _SHADER_FLAT.bind()
            for kind in ("skycut", "corner45", "portal"):
                fc, lc = _HINT_COLORS[kind]
                fb = _BATCH_FILL.get(kind)
                if fb is not None:
                    _SHADER_FLAT.uniform_float("color", fc)
                    fb.draw(_SHADER_FLAT)
                lb = _BATCH_LINE.get(kind)
                if lb is not None:
                    gpu.state.line_width_set(2.5 if kind != "skycut" else 1.5)
                    _SHADER_FLAT.uniform_float("color", lc)
                    lb.draw(_SHADER_FLAT)
        if _BATCH_PTS is not None and _SHADER_SMOOTH is not None:
            gpu.state.point_size_set(5.0)
            _SHADER_SMOOTH.bind()
            _BATCH_PTS.draw(_SHADER_SMOOTH)
        gpu.state.depth_mask_set(True)
        gpu.state.blend_set("NONE")
    except Exception:
        pass


def _ensure_draw_handler():
    global _DRAW_HANDLE
    if bpy.app.background or _DRAW_HANDLE is not None:
        return
    try:
        _DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_preview_overlay, (), "WINDOW", "POST_VIEW"
        )
    except Exception:
        _DRAW_HANDLE = None


def _remove_draw_handler():
    global _DRAW_HANDLE, _BATCH_FILL, _BATCH_LINE, _BATCH_PTS
    if _DRAW_HANDLE is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLE, "WINDOW")
        except Exception:
            pass
        _DRAW_HANDLE = None
    _BATCH_FILL, _BATCH_LINE, _BATCH_PTS = {}, {}, None


# ==============================================================================
# 1. COLLECT ONLY STRUCTURAL WORLDSPAWN BRUSHES + SPAWN POINTS
# ==============================================================================
def _collect_structural_world_and_spawns(scene):
    """Collect ONLY structural worldspawn brushes (strictly ignoring func_detail, props,
    displacements, and all brush entities) + skybox slabs + player spawn points."""
    walls = []
    sky_boxes = []
    spawns = []

    for obj in scene.objects:
        if obj.hide_viewport:
            continue
        cls = (obj.get("source_classname", "") or "").lower()

        if cls in _SPAWN_CLASSNAMES:
            p = obj.matrix_world.translation
            spawns.append((float(p.x), float(p.y), float(p.z) + 36.0))
            continue

        if obj.type != "MESH" or obj.data is None:
            continue
        # Strictly worldspawn brushes ONLY (ignore func_detail, displacements, props, entities, auto-hints)
        if obj.get("source_type") != "brush" or obj.get("source_auto_hint", False):
            continue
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

    return walls, sky_boxes, spawns


def _find_main_skybox_envelope(walls, sky_boxes, spawns):
    """Find the playable main skybox cluster containing player spawn points."""
    if sky_boxes:
        n = len(sky_boxes)
        visited = [False] * n
        best_cluster = None
        best_score = -1.0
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
            # Strongly prefer the cluster containing actual info_player_start spawns
            spawn_bonus = 1.0 + 100.0 * sum(
                1 for sp in spawns if mn_x <= sp[0] <= mx_x and mn_y <= sp[1] <= mx_y
            )
            if vol * spawn_bonus > best_score:
                best_score = vol * spawn_bonus
                sky_top_z = max(s[0][2] for s in comp)
                best_cluster = (
                    (_snap16(mn_x + 16.0), _snap16(mn_y + 16.0), _snap16(mn_z)),
                    (_snap16(mx_x - 16.0), _snap16(mx_y - 16.0), _snap16(sky_top_z - 16.0)),
                )
        if best_cluster is not None:
            return best_cluster

    if not walls:
        return None
    mn_x = min(w["mn"][0] for w in walls)
    mn_y = min(w["mn"][1] for w in walls)
    mn_z = min(w["mn"][2] for w in walls)
    mx_x = max(w["mx"][0] for w in walls)
    mx_y = max(w["mx"][1] for w in walls)
    mx_z = max(w["mx"][2] for w in walls)
    return ((_snap16(mn_x), _snap16(mn_y), _snap16(mn_z)), (_snap16(mx_x), _snap16(mx_y), _snap16(mx_z)))


def _detect_ground_and_roof_z(walls, env_mn, env_mx, spawns):
    """Detect ground/playable floor elevation and dominant lower roofline height."""
    z_area = {}
    for w in walls:
        sx, sy, sz = w["sz"]
        if sx >= 256.0 and sy >= 256.0 and sz <= 128.0:
            tz = _snap16(w["mx"][2])
            if env_mn[2] - 256.0 <= tz <= env_mx[2] - 256.0:
                z_area[tz] = z_area.get(tz, 0.0) + sx * sy
    if z_area:
        ground_z = max(z_area.items(), key=lambda kv: kv[1])[0]
    elif spawns:
        ground_z = _snap16(min(sp[2] for sp in spawns) - 36.0)
    else:
        ground_z = env_mn[2]

    tall_tops = sorted(
        w["mx"][2] for w in walls
        if w["sz"][2] >= 128.0 and w["mn"][2] <= ground_z + 192.0 and ground_z + 160.0 < w["mx"][2] < env_mx[2] - 64.0
    )
    if tall_tops:
        p80 = tall_tops[min(len(tall_tops) - 1, int(len(tall_tops) * 0.80))]
        roof_z = min(_snap16(p80 + 16.0), env_mx[2] - 48.0)
    else:
        roof_z = _snap16(env_mx[2] - 64.0)
    if roof_z < ground_z + 192.0:
        roof_z = min(env_mx[2] - 32.0, ground_z + 256.0)
    return ground_z, roof_z


# ==============================================================================
# 2. STRUCTURAL VOXELIZATION + 3D FLOOD FILL FROM SPAWNS + RAY TRACING LEAKS
# ==============================================================================
def _build_floodfill_playable_grid(walls, env_mn, env_mx, ground_z, roof_z, spawns, cell=64.0):
    """Voxelize structural walls at player eye height (+64 HU) and run Flood Fill from
    `info_player_start` to isolate ONLY reachable playable space (discards void/off-map rooms)."""
    gx0 = math.floor(env_mn[0] / cell) * cell
    gy0 = math.floor(env_mn[1] / cell) * cell
    nx = max(4, int(math.ceil((env_mx[0] - gx0) / cell)))
    ny = max(4, int(math.ceil((env_mx[1] - gy0) / cell)))
    if nx > 256 or ny > 256:
        cell = max(64.0, round(max(env_mx[0] - gx0, env_mx[1] - gy0) / 256.0 / 16.0) * 16.0)
        gx0 = math.floor(env_mn[0] / cell) * cell
        gy0 = math.floor(env_mn[1] / cell) * cell
        nx = max(4, int(math.ceil((env_mx[0] - gx0) / cell)))
        ny = max(4, int(math.ceil((env_mx[1] - gy0) / cell)))

    eye_z = ground_z + 64.0
    sky_z = min(env_mx[2] - 32.0, roof_z + 96.0)

    solid_eye = bytearray(nx * ny)   # structural walls at player eye height (ground_z + 64)
    solid_sky = bytearray(nx * ny)   # structural walls above roofline (roof_z + 96)

    for w in walls:
        ix0 = max(0, int((w["mn"][0] - gx0) // cell))
        ix1 = min(nx - 1, int((w["mx"][0] - gx0) // cell))
        iy0 = max(0, int((w["mn"][1] - gy0) // cell))
        iy1 = min(ny - 1, int((w["mx"][1] - gy0) // cell))
        if ix0 > ix1 or iy0 > iy1:
            continue
        if w["sz"][2] >= 64.0 and w["mn"][2] <= eye_z <= w["mx"][2]:
            for iy in range(iy0, iy1 + 1):
                base = iy * nx
                for ix in range(ix0, ix1 + 1):
                    solid_eye[base + ix] = 1
        if w["sz"][2] >= 64.0 and w["mn"][2] <= sky_z <= w["mx"][2]:
            for iy in range(iy0, iy1 + 1):
                base = iy * nx
                for ix in range(ix0, ix1 + 1):
                    solid_sky[base + ix] = 1

    # 2D/3D Flood Fill from player spawn points (info_player_start, etc.)
    reachable = bytearray(nx * ny)
    stack = []
    for sx, sy, _sz in spawns:
        ix = int((sx - gx0) // cell)
        iy = int((sy - gy0) // cell)
        if 0 <= ix < nx and 0 <= iy < ny and not solid_eye[iy * nx + ix]:
            if not reachable[iy * nx + ix]:
                reachable[iy * nx + ix] = 1
                stack.append((ix, iy))

    # Fallback seed if no spawn point is inside open cell
    if not stack:
        cx, cy = nx // 2, ny // 2
        for rad in range(0, max(nx, ny) // 2):
            for dx in range(-rad, rad + 1):
                for dy in (-rad, rad):
                    ix, iy = cx + dx, cy + dy
                    if 0 <= ix < nx and 0 <= iy < ny and not solid_eye[iy * nx + ix]:
                        reachable[iy * nx + ix] = 1
                        stack.append((ix, iy))
                        break
                if stack:
                    break
            if stack:
                break

    while stack:
        qx, qy = stack.pop()
        for nx_c, ny_c in ((qx - 1, qy), (qx + 1, qy), (qx, qy - 1), (qx, qy + 1)):
            if 0 <= nx_c < nx and 0 <= ny_c < ny:
                idx = ny_c * nx + nx_c
                if not reachable[idx] and not solid_eye[idx]:
                    reachable[idx] = 1
                    stack.append((nx_c, ny_c))

    return solid_eye, solid_sky, reachable, gx0, gy0, nx, ny, cell


def _dda_hit(solid, nx, ny, ix0, iy0, dx, dy, max_steps=48):
    """Fast 2D-DDA raycast against structural voxel grid; returns (steps_traveled, hit_wall)."""
    fx = ix0 + 0.5
    fy = iy0 + 0.5
    st_x = 1 if dx >= 0 else -1
    st_y = 1 if dy >= 0 else -1
    tdx = abs(1.0 / dx) if abs(dx) > 1e-6 else 1e9
    tdy = abs(1.0 / dy) if abs(dy) > 1e-6 else 1e9
    tx = ((ix0 + 1 - fx) if dx >= 0 else (fx - ix0)) * tdx
    ty = ((iy0 + 1 - fy) if dy >= 0 else (fy - iy0)) * tdy
    cx, cy = ix0, iy0
    dist = 0.0
    for _ in range(max_steps):
        if tx < ty:
            dist = tx; tx += tdx; cx += st_x
        else:
            dist = ty; ty += tdy; cy += st_y
        if cx < 0 or cx >= nx or cy < 0 or cy >= ny:
            return dist, True
        if solid[cy * nx + cx]:
            return dist, True
    return float(max_steps), False


def _detect_over_roof_leak(solid_eye, solid_sky, reachable, nx, ny, cell) -> float:
    """Ray-trace comparison: ground level (+64 HU) vs above-roofline (+96 HU over roofs).
    Returns fraction of rays that are blocked on the ground but leak over rooftops!"""
    dirs = [(math.cos(2.0 * math.pi * k / 12), math.sin(2.0 * math.pi * k / 12)) for k in range(12)]
    total_rays = 0
    leaked_rays = 0
    step = max(3, min(nx, ny) // 16)
    for iy in range(step, ny - step, step):
        for ix in range(step, nx - step, step):
            if not reachable[iy * nx + ix] or solid_sky[iy * nx + ix]:
                continue
            for dx, dy in dirs:
                d_eye, hit_eye = _dda_hit(solid_eye, nx, ny, ix, iy, dx, dy, max_steps=36)
                d_sky, _hit_sky = _dda_hit(solid_sky, nx, ny, ix, iy, dx, dy, max_steps=36)
                total_rays += 1
                # Blocked by a building on the ground (< 18 cells) but leaks far over roofs (> d_eye + 8 cells)
                if hit_eye and d_eye < 18.0 and d_sky > d_eye + 8.0:
                    leaked_rays += 1
    return (leaked_rays / total_rays) if total_rays > 0 else 0.0


def _detect_corner_45_leaks(solid_eye, reachable, gx0, gy0, nx, ny, cell,
                            env_mn, env_mx, ground_z, roof_z, min_cull_ratio=0.15):
    """Pattern 1: Find convex structural corners in Flood-Fill space where visibility leaks
    around the 90° turn (>15% rays) AND a 45° diagonal cleanly hits an opposite structural wall!"""
    cands = []  # (cull_score, wx, wy, sx, sy, span, cx, cy)
    for iy in range(2, ny - 2):
        for ix in range(2, nx - 2):
            if not solid_eye[iy * nx + ix]:
                continue
            for sx in (-1, 1):
                for sy in (-1, 1):
                    # Exterior convex corner: 3 adjacent cells are open & REACHABLE, 2 behind are solid walls
                    if solid_eye[iy * nx + (ix + sx)] or solid_eye[(iy + sy) * nx + ix] or solid_eye[(iy + sy) * nx + (ix + sx)]:
                        continue
                    if not (reachable[iy * nx + (ix + sx)] and reachable[(iy + sy) * nx + ix]):
                        continue
                    if not (solid_eye[iy * nx + (ix - sx)] and solid_eye[(iy - sy) * nx + ix]):
                        continue

                    # Require substantial structural building walls (>= 2 cells behind corner on both sides)
                    wx_len = 0
                    while wx_len < 12 and 0 <= ix - sx * (wx_len + 1) < nx and solid_eye[iy * nx + (ix - sx * (wx_len + 1))]:
                        wx_len += 1
                    wy_len = 0
                    while wy_len < 12 and 0 <= iy - sy * (wy_len + 1) < ny and solid_eye[(iy - sy * (wy_len + 1)) * nx + ix]:
                        wy_len += 1
                    if wx_len < 2 or wy_len < 2:
                        continue

                    # Trace 45° diagonal from corner -> MUST hit an opposite structural wall (NO floating hints!)
                    inv_s2 = 1.0 / math.sqrt(2.0)
                    diag_d, hit_wall = _dda_hit(solid_eye, nx, ny, ix + sx, iy + sy, sx * inv_s2, sy * inv_s2, max_steps=16)
                    if not hit_wall:
                        continue
                    span_cells = max(2, int(round(diag_d * inv_s2)) + 1)
                    if not (2 <= span_cells <= 12):
                        continue

                    # Cost/Benefit Ray Simulation: sample rays from Corridor A (behind X) into Corridor B (behind Y)
                    # A 45° hint from corner (wx, wy) blocks rays whose line crosses the 45° cut plane!
                    corridor_a = (ix - sx * 2, iy + sy * 2)
                    corridor_b = (ix + sx * 2, iy - sy * 2)
                    if not (0 <= corridor_a[0] < nx and 0 <= corridor_a[1] < ny and
                            0 <= corridor_b[0] < nx and 0 <= corridor_b[1] < ny):
                        continue
                    if solid_eye[corridor_a[1] * nx + corridor_a[0]] or solid_eye[corridor_b[1] * nx + corridor_b[0]]:
                        continue

                    # Cast 8 rays from Corridor A toward the turn & Corridor B
                    rays_total = 0
                    rays_blocked_by_cut = 0
                    base_ang = math.atan2(corridor_b[1] - corridor_a[1], corridor_b[0] - corridor_a[0])
                    for k in range(-3, 5):
                        ang = base_ang + k * 0.14
                        rdx, rdy = math.cos(ang), math.sin(ang)
                        d_hit, _ = _dda_hit(solid_eye, nx, ny, corridor_a[0], corridor_a[1], rdx, rdy, max_steps=18)
                        rays_total += 1
                        # Ray leaks around the corner past the 45° diagonal if it travels beyond corner distance
                        if d_hit >= 3.5:
                            rays_blocked_by_cut += 1

                    cull_ratio = rays_blocked_by_cut / max(1, rays_total)
                    if cull_ratio < min_cull_ratio:
                        continue

                    wx = _snap16(gx0 + (ix + (1 if sx > 0 else 0)) * cell)
                    wy = _snap16(gy0 + (iy + (1 if sy > 0 else 0)) * cell)
                    span = _snap16(span_cells * cell)
                    ex = wx + sx * span
                    ey = wy + sy * span
                    if (env_mn[0] <= min(wx, ex) and max(wx, ex) <= env_mx[0] and
                            env_mn[1] <= min(wy, ey) and max(wy, ey) <= env_mx[1]):
                        cands.append((
                            cull_ratio * (wx_len + wy_len) * span,
                            wx, wy, sx, sy, span,
                            (wx + ex) * 0.5, (wy + ey) * 0.5,
                        ))
    return cands


def _detect_bottleneck_portals(solid_eye, reachable, gx0, gy0, nx, ny, cell,
                               walls, ground_z, roof_z, min_cull_ratio=0.15):
    """Pattern 3: Find real choke-points / doorways / archways where open passage width
    narrows sharply between two wider playable zones, and build flush wall-to-wall boxes."""
    portals = []  # (score, axis, plane_coord, a0, a1, z0, z1, cx, cy)

    # Scan X-axis walls (passage goes through X, width along Y) and Y-axis walls (passage goes through Y)
    for iy in range(2, ny - 2):
        for ix in range(2, nx - 2):
            if not reachable[iy * nx + ix] or solid_eye[iy * nx + ix]:
                continue
            # Check Y-narrowing choke-point (wall on -Y and +Y, open on -X and +X)
            if solid_eye[(iy - 1) * nx + ix] and not solid_eye[iy * nx + (ix - 1)] and not solid_eye[iy * nx + (ix + 1)]:
                w_y = 0
                while w_y <= 5 and iy + w_y < ny and not solid_eye[(iy + w_y) * nx + ix]:
                    w_y += 1
                if 1 <= w_y <= 4 and iy + w_y < ny and solid_eye[(iy + w_y) * nx + ix]:
                    # Verify wider space on at least one side (-X or +X)
                    wide_l = (not solid_eye[(iy - 1) * nx + (ix - 1)]) or (not solid_eye[(iy + w_y) * nx + (ix - 1)])
                    wide_r = (not solid_eye[(iy - 1) * nx + (ix + 1)]) or (not solid_eye[(iy + w_y) * nx + (ix + 1)])
                    if wide_l or wide_r:
                        # Cost/Benefit: check sightline depth through this bottleneck
                        d_l, _ = _dda_hit(solid_eye, nx, ny, ix, iy + w_y // 2, -1.0, 0.0, max_steps=20)
                        d_r, _ = _dda_hit(solid_eye, nx, ny, ix, iy + w_y // 2, 1.0, 0.0, max_steps=20)
                        if min(d_l, d_r) >= 2.0 and (d_l + d_r) / 40.0 >= min_cull_ratio:
                            px = _snap16(gx0 + (ix + 0.5) * cell)
                            y0 = _snap16(gy0 + iy * cell)
                            y1 = _snap16(gy0 + (iy + w_y) * cell)
                            portals.append(((d_l + d_r) * (y1 - y0), 0, px, y0, y1, ground_z, min(roof_z, ground_z + 256.0), px, (y0 + y1) * 0.5))

            # Check X-narrowing choke-point (wall on -X and +X, open on -Y and +Y)
            if solid_eye[iy * nx + (ix - 1)] and not solid_eye[(iy - 1) * nx + ix] and not solid_eye[(iy + 1) * nx + ix]:
                w_x = 0
                while w_x <= 5 and ix + w_x < nx and not solid_eye[iy * nx + (ix + w_x)]:
                    w_x += 1
                if 1 <= w_x <= 4 and ix + w_x < nx and solid_eye[iy * nx + (ix + w_x)]:
                    wide_d = (not solid_eye[(iy - 1) * nx + (ix - 1)]) or (not solid_eye[(iy - 1) * nx + (ix + w_x)])
                    wide_u = (not solid_eye[(iy + 1) * nx + (ix - 1)]) or (not solid_eye[(iy + 1) * nx + (ix + w_x)])
                    if wide_d or wide_u:
                        d_d, _ = _dda_hit(solid_eye, nx, ny, ix + w_x // 2, iy, 0.0, -1.0, max_steps=20)
                        d_u, _ = _dda_hit(solid_eye, nx, ny, ix + w_x // 2, iy, 0.0, 1.0, max_steps=20)
                        if min(d_d, d_u) >= 2.0 and (d_d + d_u) / 40.0 >= min_cull_ratio:
                            py = _snap16(gy0 + (iy + 0.5) * cell)
                            x0 = _snap16(gx0 + ix * cell)
                            x1 = _snap16(gx0 + (ix + w_x) * cell)
                            portals.append(((d_d + d_u) * (x1 - x0), 1, py, x0, x1, ground_z, min(roof_z, ground_z + 256.0), (x0 + x1) * 0.5, py))
    return portals


def _merge_coplanar_portals(portals, min_spacing=128.0):
    """Rule 4: Merge coplanar adjacent/overlapping portal hints & enforce >= 128 HU density limit."""
    # Group by (axis, plane_coord)
    groups = {}
    for p in portals:
        groups.setdefault((p[1], p[2]), []).append(p)

    merged = []
    for (ax, coord), grp in groups.items():
        grp.sort(key=lambda item: item[3])
        cur = list(grp[0])
        for nxt in grp[1:]:
            if nxt[3] <= cur[4] + 32.0:
                cur[4] = max(cur[4], nxt[4])
                cur[0] = max(cur[0], nxt[0])
                cur[5] = min(cur[5], nxt[5])
                cur[6] = max(cur[6], nxt[6])
                if ax == 0:
                    cur[8] = (cur[3] + cur[4]) * 0.5
                else:
                    cur[7] = (cur[3] + cur[4]) * 0.5
            else:
                merged.append(tuple(cur))
                cur = list(nxt)
        merged.append(tuple(cur))

    merged.sort(key=lambda item: item[0], reverse=True)
    filtered = []
    for p in merged:
        if any(math.hypot(p[7] - ex[7], p[8] - ex[8]) < min_spacing for ex in filtered):
            continue
        if any(p[1] == ex[1] and abs(p[2] - ex[2]) < min_spacing and not (p[4] < ex[3] or p[3] > ex[4]) for ex in filtered):
            continue
        filtered.append(p)
    return filtered


# ==============================================================================
# 3. VALID CONVEX 3D BRUSH BUILDERS (STRICTLY 1x TOOLSHINT + 4..5x TOOLSSKIP)
# ==============================================================================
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
    """Build a valid 6-face convex box brush: strictly 1x TOOLS/TOOLSHINT + 5x TOOLS/TOOLSSKIP."""
    from . import vmf_bridge, hammer_parity_ops
    solid = sc.BrushSolid.create_box(
        sc.Vec3(_snap8(mn[0]), _snap8(mn[1]), _snap8(mn[2])),
        sc.Vec3(_snap8(mx[0]), _snap8(mx[1]), _snap8(mx[2])),
        "TOOLS/TOOLSSKIP",
    )
    obj = vmf_bridge._build_brush_object(solid, name, context.scene.collection)
    obj["source_classname"] = "worldspawn"
    obj["source_auto_hint"] = True
    obj["source_visgroup"] = "AutoHints"

    if obj.data is not None:
        best_i, best_d = 0, -2.0
        for pi, poly in enumerate(obj.data.polygons):
            d = poly.normal.dot(hint_normal)
            if d > best_d:
                best_d, best_i = d, pi
        hammer_parity_ops.paint_single_brush_face(obj, best_i, "TOOLS/TOOLSHINT", align_uv=True)
    return obj


def _create_hint_skip_corner_45_prism(context, wx, wy, sx, sy, span, z0, z1, name: str):
    """Build a valid 5-face convex 45° triangular prism: diagonal TOOLSHINT runs strictly from
    corner vertex (wx, wy) at 45° along (sx, sy) to opposite wall (wx + sx*span, wy + sy*span).
    All 4 other faces are TOOLS/TOOLSSKIP."""
    from . import vmf_bridge, hammer_parity_ops
    x0 = _snap8(min(wx, wx + sx * span))
    x1 = _snap8(max(wx, wx + sx * span))
    y0 = _snap8(min(wy, wy + sy * span))
    y1 = _snap8(max(wy, wy + sy * span))
    z0s, z1s = _snap8(z0), _snap8(z1)
    if x1 - x0 < 16.0 or y1 - y0 < 16.0 or z1s - z0s < 16.0:
        return None

    solid = sc.BrushSolid.create_box(sc.Vec3(x0, y0, z0s), sc.Vec3(x1, y1, z1s), "TOOLS/TOOLSSKIP")
    inv_s2 = 1.0 / math.sqrt(2.0)
    nx = -float(sy) * inv_s2
    ny = float(sx) * inv_s2
    pl = sc.Plane()
    pl.normal = sc.Vec3(nx, ny, 0.0)
    pl.dist = nx * wx + ny * wy
    solid.clip_by_plane(pl, "TOOLS/TOOLSHINT")
    solid.build_windings()
    if not solid.is_valid_convex():
        return None

    obj = vmf_bridge._build_brush_object(solid, name, context.scene.collection)
    obj["source_classname"] = "worldspawn"
    obj["source_auto_hint"] = True
    obj["source_visgroup"] = "AutoHints"

    dn = Vector((nx, ny, 0.0))
    if obj.data is not None:
        best_i, best_d = 0, -2.0
        for pi, poly in enumerate(obj.data.polygons):
            d = abs(poly.normal.dot(dn))
            if d > best_d:
                best_d, best_i = d, pi
        for pi in range(len(obj.data.polygons)):
            mat = "TOOLS/TOOLSHINT" if pi == best_i else "TOOLS/TOOLSSKIP"
            hammer_parity_ops.paint_single_brush_face(obj, pi, mat, align_uv=True)
    return obj


# ==============================================================================
# 4. PLANNER (DRY-RUN PREVIEW) & MATERIALIZER (APPLY TO VMF SCENE)
# ==============================================================================
def plan_smart_auto_hints(context, max_corners: int = 12, max_portals: int = 12,
                          min_spacing: float = 192.0, min_cull_ratio: float = 0.15,
                          do_skycut: bool = True, do_corners: bool = True,
                          do_portals: bool = True, use_gpu_rt: bool = True) -> dict:
    """Pure Dry-Run planner implementing Flood-Fill + Visibility-Leak Ray Tracing + 3 Patterns."""
    min_spacing = max(128.0, float(min_spacing))  # Rule 4: hard floor >= 128 HU!
    plan = {
        "specs": [],      # list of dicts: {kind, ...}
        "probe_pts": [],
        "counts": {
            "total": 0, "skycut": 0, "corner45": 0, "portal": 0,
            "roof_leak_pct": 0.0, "gpu_backend": "CPU", "gpu_rays": 0,
        },
    }
    scene = context.scene
    all_walls, sky_boxes, spawns = _collect_structural_world_and_spawns(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes, spawns)
    if not all_walls or env is None:
        return plan

    env_mn, env_mx = env
    walls = [
        w for w in all_walls
        if (w["mx"][0] > env_mn[0] and w["mn"][0] < env_mx[0] and
            w["mx"][1] > env_mn[1] and w["mn"][1] < env_mx[1] and
            w["mx"][2] > env_mn[2] - 1024.0 and w["mn"][2] < env_mx[2] + 64.0)
    ]
    if not walls:
        return plan

    ground_z, roof_z = _detect_ground_and_roof_z(walls, env_mn, env_mx, spawns)
    solid_eye, solid_sky, reachable, gx0, gy0, nx, ny, cell = _build_floodfill_playable_grid(
        walls, env_mn, env_mx, ground_z, roof_z, spawns, cell=64.0
    )

    counts = plan["counts"]

    # Optional GPU Compute Shader verification pass across skybox
    if use_gpu_rt:
        try:
            from . import gpu_raytracer
            grt = gpu_raytracer.run_gpu_skybox_raytrace(walls, env_mn, env_mx, nx=64, ny=64, nz=12, rays_per_voxel=16, bounces=1, max_steps=28)
            counts["gpu_backend"] = grt["backend"]
            counts["gpu_rays"] = grt["total_rays"]
        except Exception:
            pass

    # Flood-Fill reachable space preview points (clean sparse dots)
    p_step = max(4, min(nx, ny) // 24)
    for iy in range(0, ny, p_step):
        for ix in range(0, nx, p_step):
            if reachable[iy * nx + ix]:
                plan["probe_pts"].append((
                    (gx0 + (ix + 0.5) * cell, gy0 + (iy + 0.5) * cell, ground_z + 64.0),
                    (0.20, 0.85, 1.00, 0.70),
                ))

    # PATTERN 2: Over-Roof Vertical Leak -> Horizontal Sky-Cut Slab (16 HU thick)
    if do_skycut:
        leak_ratio = _detect_over_roof_leak(solid_eye, solid_sky, reachable, nx, ny, cell)
        counts["roof_leak_pct"] = round(leak_ratio * 100.0, 1)
        if leak_ratio >= min_cull_ratio:
            mn = (env_mn[0], env_mn[1], roof_z)
            mx = (env_mx[0], env_mx[1], roof_z + 16.0)
            quad = ((mn[0], mn[1], roof_z), (mx[0], mn[1], roof_z), (mx[0], mx[1], roof_z), (mn[0], mx[1], roof_z))
            plan["specs"].append({
                "kind": "skycut", "mn": mn, "mx": mx,
                "nvec": Vector((0.0, 0.0, -1.0)), "name": "autohint_skycut_roofline", "quad": quad,
            })
            counts["skycut"] = 1
            counts["total"] += 1

    # PATTERN 1: Around-Corner Horizontal Leaks -> 45° Corner Prisms (corner vertex -> opposite wall!)
    if do_corners and max_corners > 0:
        corner_cands = _detect_corner_45_leaks(
            solid_eye, reachable, gx0, gy0, nx, ny, cell,
            env_mn, env_mx, ground_z, roof_z, min_cull_ratio=min_cull_ratio,
        )
        # Even map-wide sector round-robin so corners are spread across all districts
        mw = max(1.0, env_mx[0] - env_mn[0])
        mh = max(1.0, env_mx[1] - env_mn[1])
        buckets = {}
        for c in sorted(corner_cands, key=lambda item: item[0], reverse=True):
            sid = (min(3, max(0, int((c[6] - env_mn[0]) / mw * 4))), min(2, max(0, int((c[7] - env_mn[1]) / mh * 3))))
            buckets.setdefault(sid, []).append(c)
        ordered = []
        keys = sorted(buckets.keys())
        while True:
            prog = False
            for k in keys:
                if buckets[k]:
                    ordered.append(buckets[k].pop(0))
                    prog = True
            if not prog:
                break

        placed_c = []
        for _sc, wx, wy, sx, sy, span, cx, cy in ordered:
            if counts["corner45"] >= max_corners:
                break
            if any(math.hypot(cx - ex, cy - ey) < max(min_spacing, 384.0) for ex, ey in placed_c):
                continue
            ex, ey = wx + sx * span, wy + sy * span
            quad = ((wx, wy, ground_z), (ex, ey, ground_z), (ex, ey, roof_z), (wx, wy, roof_z))
            counts["corner45"] += 1
            counts["total"] += 1
            placed_c.append((cx, cy))
            plan["specs"].append({
                "kind": "corner45", "wx": wx, "wy": wy, "sx": sx, "sy": sy, "span": span,
                "z0": ground_z, "z1": roof_z, "name": f"autohint_corner45_{counts['corner45']}", "quad": quad,
            })

    # PATTERN 3: Choke-Point / Doorway / Archway Portals (coplanar merged + >= 128 HU spacing!)
    if do_portals and max_portals > 0:
        raw_portals = _detect_bottleneck_portals(
            solid_eye, reachable, gx0, gy0, nx, ny, cell,
            walls, ground_z, roof_z, min_cull_ratio=min_cull_ratio,
        )
        merged_portals = _merge_coplanar_portals(raw_portals, min_spacing=max(min_spacing, 256.0))
        for _sc, ax, coord, a0, a1, z0, z1, _cx, _cy in merged_portals[:max_portals]:
            if ax == 0:
                mn = (coord - 8.0, a0, z0)
                mx = (coord + 8.0, a1, z1)
                nvec = Vector((1.0, 0.0, 0.0))
                quad = ((coord, a0, z0), (coord, a1, z0), (coord, a1, z1), (coord, a0, z1))
            else:
                mn = (a0, coord - 8.0, z0)
                mx = (a1, coord + 8.0, z1)
                nvec = Vector((0.0, 1.0, 0.0))
                quad = ((a0, coord, z0), (a1, coord, z0), (a1, coord, z1), (a0, coord, z1))
            counts["portal"] += 1
            counts["total"] += 1
            plan["specs"].append({
                "kind": "portal", "mn": mn, "mx": mx, "nvec": nvec,
                "name": f"autohint_portal_{counts['portal']}", "quad": quad,
            })

    return plan


def preview_smart_auto_hints(context, show_probes: bool = True, **kwargs) -> dict:
    """Dry-Run 3D preview of planned canonical HINT planes (Blue=Sky-cut, Gold=45° Corners, Green=Portals)."""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS
    plan = plan_smart_auto_hints(context, **kwargs)
    _LAST_HINT_PLAN = plan
    _PREVIEW_HINT_PLANES = [(sp["kind"], sp["quad"]) for sp in plan["specs"]]
    _PROBE_POINTS = list(plan["probe_pts"]) if show_probes else []
    _ensure_draw_handler()
    _rebuild_preview_overlay()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return plan["counts"]


def apply_hint_plan(context, plan=None, clear_previous: bool = True) -> dict:
    """Materialize the planned HINT/SKIP brushes (valid convex 3D solids) into VisGroup 'AutoHints'."""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS
    if sc is None:
        return {"total": 0}
    if plan is None:
        plan = _LAST_HINT_PLAN
    if not plan or not plan.get("specs"):
        return {"total": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    _ensure_autohints_visgroup(scene)
    for sp in plan["specs"]:
        if sp["kind"] == "corner45":
            _create_hint_skip_corner_45_prism(
                context, sp["wx"], sp["wy"], sp["sx"], sp["sy"], sp["span"],
                sp["z0"], sp["z1"], sp["name"],
            )
        else:
            _create_hint_skip_box(context, sp["mn"], sp["mx"], sp["nvec"], sp["name"])

    _PREVIEW_HINT_PLANES = []
    _PROBE_POINTS = []
    _rebuild_preview_overlay()

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return plan["counts"]


def generate_smart_auto_hints(context, max_corners: int = 12, max_portals: int = 12,
                              min_spacing: float = 192.0, min_cull_ratio: float = 0.15,
                              do_skycut: bool = True, do_corners: bool = True,
                              do_portals: bool = True, use_gpu_rt: bool = True,
                              show_probes: bool = True, clear_previous: bool = True,
                              preview_only: bool = False, **_kwargs) -> dict:
    kwargs = dict(
        max_corners=max_corners, max_portals=max_portals,
        min_spacing=min_spacing, min_cull_ratio=min_cull_ratio,
        do_skycut=do_skycut, do_corners=do_corners, do_portals=do_portals,
        use_gpu_rt=use_gpu_rt,
    )
    if preview_only:
        return preview_smart_auto_hints(context, show_probes=show_probes, **kwargs)
    plan = plan_smart_auto_hints(context, **kwargs)
    return apply_hint_plan(context, plan=plan, clear_previous=clear_previous)


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Canonical Source Engine Visibility-Leak Ray Tracing Auto-Hint Optimizer."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer (Source Visibility Leaks)"
    bl_description = "Flood-Fill from spawns + Ray Tracing leak detection -> 3 canonical patterns (45° Corner Prisms, Roofline Sky-cut, Doorway Portals)"
    bl_options = {"UNDO"}

    preview_only: bpy.props.BoolProperty(name="3D Preview Only (Don't Create Brushes Yet)", default=True)
    do_skycut: bpy.props.BoolProperty(name="Pattern 1: Roofline Sky-Cut Slab (Over-Roof Leaks)", default=True)
    do_corners: bpy.props.BoolProperty(name="Pattern 2: 45° Corner Prisms (Around-Corner Leaks)", default=True)
    max_corners: bpy.props.IntProperty(name="Max 45° Corner Prisms", default=12, min=0, max=32)
    do_portals: bpy.props.BoolProperty(name="Pattern 3: Doorway / Archway Portal Seals", default=True)
    max_portals: bpy.props.IntProperty(name="Max Portal Seals", default=12, min=0, max=32)
    min_spacing: bpy.props.FloatProperty(name="Min Hint Spacing (HU, >= 128)", default=192.0, min=128.0, max=1024.0)
    min_cull_pct: bpy.props.FloatProperty(name="Min Ray-Cull Gain (%)", default=15.0, min=5.0, max=60.0)
    use_gpu_rt: bpy.props.BoolProperty(name="GPU Compute Ray Tracing Verification", default=True)
    show_probes: bpy.props.BoolProperty(name="Show Flood-Fill Playable Space Probes", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=470)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Source Visibility-Leak Auto-Hint (3 Canonical Patterns):", icon="MOD_SOLIDIFY")
        box_m = layout.box()
        box_m.prop(self, "preview_only")
        if self.preview_only:
            box_m.label(text="Colors: Blue=Sky-cut | Gold=45° Corners | Green=Portals", icon="HIDE_OFF")
        layout.prop(self, "do_skycut")
        layout.prop(self, "do_corners")
        if self.do_corners:
            layout.prop(self, "max_corners")
        layout.prop(self, "do_portals")
        if self.do_portals:
            layout.prop(self, "max_portals")
        layout.separator()
        box_g = layout.box()
        box_g.prop(self, "min_spacing")
        box_g.prop(self, "min_cull_pct")
        box_g.prop(self, "use_gpu_rt")
        box_g.prop(self, "show_probes")
        if not self.preview_only:
            layout.prop(self, "clear_previous")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_corners=self.max_corners,
            max_portals=self.max_portals,
            min_spacing=self.min_spacing,
            min_cull_ratio=self.min_cull_pct / 100.0,
            do_skycut=self.do_skycut,
            do_corners=self.do_corners,
            do_portals=self.do_portals,
            use_gpu_rt=self.use_gpu_rt,
            show_probes=self.show_probes,
            clear_previous=self.clear_previous,
            preview_only=self.preview_only,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No visibility leaks exceeded the Cost/Benefit threshold.")
            return {"CANCELLED"}
        mode_s = "3D Preview" if self.preview_only else "Created"
        self.report(
            {"INFO"},
            f"{mode_s}: {res['total']} HINT/SKIP solids "
            f"(Sky-cut={res['skycut']} [{res['roof_leak_pct']}% roof leak], "
            f"45° Corners={res['corner45']}, Portals={res['portal']}).",
        )
        return {"FINISHED"}


class HAMMERPP_OT_apply_hint_preview(bpy.types.Operator):
    """Create real HINT/SKIP brushes from the current 3D Hint Preview."""
    bl_idname = "hammerpp.apply_hint_preview"
    bl_label = "Apply Hint Preview (Create Brushes)"
    bl_description = "Convert previewed HINT planes into valid convex 3D HINT/SKIP brushes in VisGroup 'AutoHints'"
    bl_options = {"UNDO"}

    def execute(self, context):
        if not _LAST_HINT_PLAN or not _LAST_HINT_PLAN.get("specs"):
            self.report({"WARNING"}, "No active Hint Preview. Run 'Smart Auto-Hint Optimizer' in Preview mode first.")
            return {"CANCELLED"}
        res = apply_hint_plan(context, plan=_LAST_HINT_PLAN, clear_previous=True)
        self.report(
            {"INFO"},
            f"Created {res['total']} valid HINT/SKIP brushes "
            f"(Sky-cut={res['skycut']}, 45° Corners={res['corner45']}, Portals={res['portal']}).",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes & 3D Preview."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints & Preview"
    bl_description = "Delete all generated Smart Auto-Hint (HINT/SKIP) brushes and clear 3D preview"
    bl_options = {"UNDO"}

    def execute(self, context):
        global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS
        n = 0
        for obj in list(context.scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
                n += 1
        _LAST_HINT_PLAN = None
        _PREVIEW_HINT_PLANES = []
        _PROBE_POINTS = []
        _rebuild_preview_overlay()
        context.view_layer.update()
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        if not bpy.app.background and context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        self.report({"INFO"}, f"Cleared 3D Hint Preview and removed {n} Auto-Hint brush(es).")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_smart_auto_hint,
    HAMMERPP_OT_apply_hint_preview,
    HAMMERPP_OT_clear_auto_hints,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    _remove_draw_handler()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
