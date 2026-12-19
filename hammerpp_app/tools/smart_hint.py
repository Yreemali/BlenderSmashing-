"""RTX-Style Dense Raytraced Visibility + Classical vbsp BSP Auto-Hint Optimizer.

Combines dense RTX-like raycast probing across EVERY room, building, floor, and street with
the classical Source Engine compiler (`vbsp::SelectSplitSide`) orthogonal HINT/SKIP method:

  1. Multi-Floor 3D Voxel Grid (64 HU cells across ALL detected building stories):
     - Unpacks all worldspawn brushes (including `source_chunk_solids_json`).
     - Isolates the main playable skybox cluster (excluding 3D skyboxes & off-map rooms).
     - Builds fast solid/ceiling voxel slices for every playable floor (1st, 2nd, 3rd+ floors).
  2. RTX-Style Dense Visibility Probe Field (ALL rooms, boxy buildings, interiors & streets):
     - Places dense observer probes throughout EVERY enclosed room/building (finer density)
       and across open streets (coarser density) on every floor — no arbitrary 12-room cap!
     - Casts a 360° fan of 12 fast DDA rays from every probe to compute:
         * Indoor vs Outdoor classification (ceiling check)
         * Visibility Signature (which macro map sectors / exterior areas are visible)
         * Overdraw / Sightline Openness score (RTX heatmap!)
         * Local Visibility Gradient (exact places where visibility jumps across a doorway/window/corner)
  3. Classical Compiler (`vbsp::SelectSplitSide`) Hint Placement + RTX Adaptive Detailing:
     - Places strictly orthogonal, wall-clipped `1x TOOLSHINT + 5x TOOLSSKIP` brushes (exact
       compiler mechanics — zero floating walls, never cuts through solid buildings).
     - Uses the RTX Visibility Gradient to **adaptively detail** high-contrast indoor rooms,
       buildings, and street choke-points while avoiding wasted splits in occluded corners.
     - Adds multi-level horizontal layers (story ceilings + upper roofline).
  4. Full 3D Dry-Run Preview (zero per-frame GPU allocations):
     - Renders planned HINT planes (Gold=Indoor/Room, Blue=Multi-Level, Green=Street) +
       all dense RTX probes (colored by visibility/detail heatmap) + sample RTX rays!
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

# Pre-baked 3D overlay cache for Hint Preview Planes + RTX Probes & Rays (0 per-frame allocations!)
_PREVIEW_HINT_PLANES = []  # list of (kind, (v0, v1, v2, v3))  kind in ("room", "level", "street")
_LAST_HINT_PLAN = None     # cached dry-run plan for 1-click Apply Preview -> Create Brushes
_PROBE_POINTS = []         # list of ((x, y, z), (r, g, b, a))
_PROBE_RAYS = []           # list of ((x0, y0, z0), (x1, y1, z1))
_DRAW_HANDLE = None
_BATCH_FILL_BY_KIND = {}   # kind -> GPUBatch (TRIS)
_BATCH_LINE_BY_KIND = {}   # kind -> GPUBatch (LINES)
_BATCH_RAYS = None
_BATCH_PTS = None
_SHADER_FLAT = None
_SHADER_SMOOTH = None

_HINT_KIND_COLORS = {
    "room":   ((1.00, 0.85, 0.15, 0.24), (1.00, 0.90, 0.20, 0.96)),  # Gold: indoor/room BSP cuts
    "level":  ((0.18, 0.72, 1.00, 0.09), (0.25, 0.82, 1.00, 0.72)),  # Sky-blue: multi-level horizontal layers
    "street": ((0.15, 0.95, 0.45, 0.20), (0.20, 1.00, 0.50, 0.92)),  # Green: wall-to-wall street BSP cuts
}


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


def _rtx_heat_color(t: float, is_indoor: bool):
    """Map normalized RTX visibility-gradient/openness [0..1] to an intuitive heatmap color."""
    t = max(0.0, min(1.0, t))
    if is_indoor:
        # Indoor rooms: Cyan (occluded) -> Gold (medium) -> Bright Orange-Red (high visibility change)
        if t < 0.5:
            u = t * 2.0
            return (0.15 + 0.85 * u, 0.80 + 0.15 * u, 1.00 - 0.80 * u, 0.95)
        u = (t - 0.5) * 2.0
        return (1.00, 0.95 - 0.65 * u, 0.20 - 0.10 * u, 0.98)
    # Outdoor streets: Deep Blue -> Emerald -> Lime
    if t < 0.5:
        u = t * 2.0
        return (0.10, 0.45 + 0.45 * u, 0.95 - 0.35 * u, 0.85)
    u = (t - 0.5) * 2.0
    return (0.10 + 0.75 * u, 0.90 + 0.08 * u, 0.60 - 0.45 * u, 0.90)


def _hint_spec_to_quad(mn, mx, nvec: Vector):
    """Return the 4 world-space corners of the active TOOLSHINT cutting plane of a box spec."""
    x0, y0, z0 = mn
    x1, y1, z1 = mx
    ax, ay, az = abs(nvec.x), abs(nvec.y), abs(nvec.z)
    if az >= ax and az >= ay:
        zc = z0 if nvec.z < 0.0 else z1
        return ((x0, y0, zc), (x1, y0, zc), (x1, y1, zc), (x0, y1, zc))
    if ax >= ay:
        xc = (x0 + x1) * 0.5
        return ((xc, y0, z0), (xc, y1, z0), (xc, y1, z1), (xc, y0, z1))
    yc = (y0 + y1) * 0.5
    return ((x0, yc, z0), (x1, yc, z0), (x1, yc, z1), (x0, yc, z1))


def _rebuild_probe_overlay():
    global _BATCH_RAYS, _BATCH_PTS, _SHADER_FLAT, _SHADER_SMOOTH
    global _BATCH_FILL_BY_KIND, _BATCH_LINE_BY_KIND
    _BATCH_RAYS = None
    _BATCH_PTS = None
    _BATCH_FILL_BY_KIND = {}
    _BATCH_LINE_BY_KIND = {}
    if bpy.app.background or (not _PREVIEW_HINT_PLANES and not _PROBE_POINTS and not _PROBE_RAYS):
        return
    try:
        if _SHADER_FLAT is None:
            _SHADER_FLAT = gpu.shader.from_builtin("UNIFORM_COLOR")
        if _SHADER_SMOOTH is None:
            _SHADER_SMOOTH = gpu.shader.from_builtin("SMOOTH_COLOR")

        if _PREVIEW_HINT_PLANES:
            tris_map = {}
            lines_map = {}
            for kind, (v0, v1, v2, v3) in _PREVIEW_HINT_PLANES:
                tris_map.setdefault(kind, []).extend((v0, v1, v2, v0, v2, v3))
                lines_map.setdefault(kind, []).extend((v0, v1, v1, v2, v2, v3, v3, v0))
            for kind, pts in tris_map.items():
                if pts:
                    _BATCH_FILL_BY_KIND[kind] = batch_for_shader(_SHADER_FLAT, "TRIS", {"pos": pts})
            for kind, pts in lines_map.items():
                if pts:
                    _BATCH_LINE_BY_KIND[kind] = batch_for_shader(_SHADER_FLAT, "LINES", {"pos": pts})

        if _PROBE_RAYS:
            line_pos = []
            for a, b in _PROBE_RAYS:
                line_pos.append(a)
                line_pos.append(b)
            _BATCH_RAYS = batch_for_shader(_SHADER_FLAT, "LINES", {"pos": line_pos})
        if _PROBE_POINTS:
            pts_pos = [p for p, _c in _PROBE_POINTS]
            pts_col = [c for _p, c in _PROBE_POINTS]
            _BATCH_PTS = batch_for_shader(_SHADER_SMOOTH, "POINTS", {"pos": pts_pos, "color": pts_col})
    except Exception:
        _BATCH_RAYS = None
        _BATCH_PTS = None
        _BATCH_FILL_BY_KIND = {}
        _BATCH_LINE_BY_KIND = {}


def _draw_probe_overlay():
    if not _BATCH_FILL_BY_KIND and not _BATCH_LINE_BY_KIND and _BATCH_RAYS is None and _BATCH_PTS is None:
        return
    try:
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        if _SHADER_FLAT is not None:
            _SHADER_FLAT.bind()
            for kind in ("level", "street", "room"):
                fill_col, line_col = _HINT_KIND_COLORS[kind]
                fb = _BATCH_FILL_BY_KIND.get(kind)
                if fb is not None:
                    _SHADER_FLAT.uniform_float("color", fill_col)
                    fb.draw(_SHADER_FLAT)
                lb = _BATCH_LINE_BY_KIND.get(kind)
                if lb is not None:
                    gpu.state.line_width_set(2.5 if kind != "level" else 1.5)
                    _SHADER_FLAT.uniform_float("color", line_col)
                    lb.draw(_SHADER_FLAT)
            if _BATCH_RAYS is not None:
                gpu.state.line_width_set(1.0)
                _SHADER_FLAT.uniform_float("color", (0.20, 0.95, 0.85, 0.26))
                _BATCH_RAYS.draw(_SHADER_FLAT)
        if _BATCH_PTS is not None and _SHADER_SMOOTH is not None:
            gpu.state.point_size_set(6.0)
            _SHADER_SMOOTH.bind()
            _BATCH_PTS.draw(_SHADER_SMOOTH)
        gpu.state.depth_mask_set(True)
        gpu.state.blend_set("NONE")
    except Exception:
        pass


def _ensure_probe_draw_handler():
    global _DRAW_HANDLE
    if bpy.app.background or _DRAW_HANDLE is not None:
        return
    try:
        _DRAW_HANDLE = bpy.types.SpaceView3D.draw_handler_add(
            _draw_probe_overlay, (), "WINDOW", "POST_VIEW"
        )
    except Exception:
        _DRAW_HANDLE = None


def _remove_probe_draw_handler():
    global _DRAW_HANDLE, _BATCH_RAYS, _BATCH_PTS, _BATCH_FILL_BY_KIND, _BATCH_LINE_BY_KIND
    if _DRAW_HANDLE is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLE, "WINDOW")
        except Exception:
            pass
        _DRAW_HANDLE = None
    _BATCH_RAYS = None
    _BATCH_PTS = None
    _BATCH_FILL_BY_KIND = {}
    _BATCH_LINE_BY_KIND = {}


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


def _detect_story_levels(walls, env_mn, env_mx):
    """Detect ground_z, all intermediate story Z-levels (1st, 2nd, 3rd floor), and upper roof_z."""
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

    # Detect ALL distinct building story elevations between ground_z and roof_z
    story_hist = {}
    for w in walls:
        sx, sy, sz = w["sz"]
        if 128.0 <= sx <= 2560.0 and 128.0 <= sy <= 2560.0 and sz <= 48.0:
            zb = round(w["mn"][2] / 32.0) * 32.0
            if ground_z + 96.0 <= zb <= roof_z - 64.0:
                story_hist[zb] = story_hist.get(zb, 0.0) + sx * sy

    # Pick up to 2 well-separated intermediate story ceilings (min 96 HU apart)
    stories = []
    for zb, _area in sorted(story_hist.items(), key=lambda kv: kv[1], reverse=True):
        if len(stories) >= 2:
            break
        if all(abs(zb - ex) >= 96.0 for ex in stories):
            stories.append(zb)
    stories.sort()
    return ground_z, stories, roof_z


# ==============================================================================
# PART 1: RTX-STYLE DENSE MULTI-FLOOR RAYTRACED VISIBILITY PROBE FIELD
# ==============================================================================
def _build_rtx_visibility_field(walls, env_mn, env_mx, ground_z, stories, roof_z,
                                probe_spacing: float = 192.0, rays_per_probe: int = 12):
    """Build a fast multi-floor voxel DDA raytracer and cast RTX-style 360° rays from dense
    probes across EVERY room, EVERY boxy building, and ALL streets on ALL floors!

    Returns:
      - probes: list of dicts {x, y, z, floor_z, ceil_z, indoor, sig, grad, openness}
      - probe_pts_overlay: list of ((x,y,z), (r,g,b,a))
      - probe_rays_overlay: list of ((x0,y0,z0), (x1,y1,z1))
      - indoor_zones: list of connected indoor room/building boxes found from the RTX field!
    """
    cell = 64.0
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

    # Floor bands: [ground_z..story1], [story1..story2], ..., [last_story..roof_z]
    z_cuts = [ground_z] + [z for z in stories if ground_z + 80.0 <= z <= roof_z - 64.0] + [roof_z]
    floor_bands = [(z_cuts[i], z_cuts[i + 1]) for i in range(len(z_cuts) - 1)]

    # Precompute 360° ray unit vectors
    ray_dirs = [
        (math.cos(2.0 * math.pi * k / rays_per_probe), math.sin(2.0 * math.pi * k / rays_per_probe))
        for k in range(rays_per_probe)
    ]

    map_w = max(1.0, env_mx[0] - env_mn[0])
    map_h = max(1.0, env_mx[1] - env_mn[1])

    all_probes = []
    probe_rays_overlay = []
    indoor_rooms = []

    step_cells_in = max(2, int(round(probe_spacing / cell)))
    step_cells_out = max(step_cells_in + 2, int(round((probe_spacing * 2.0) / cell)))

    for band_idx, (fz0, fz1) in enumerate(floor_bands):
        eye_z = fz0 + min(64.0, (fz1 - fz0) * 0.5)

        # 1. Rasterize solid walls at eye_z + ceilings/floors for this floor band
        solid = bytearray(nx * ny)
        has_ceil = bytearray(nx * ny)
        has_floor = bytearray(nx * ny)

        for w in walls:
            ix0 = max(0, int((w["mn"][0] - gx0) // cell))
            ix1 = min(nx - 1, int((w["mx"][0] - gx0) // cell))
            iy0 = max(0, int((w["mn"][1] - gy0) // cell))
            iy1 = min(ny - 1, int((w["mx"][1] - gy0) // cell))
            if ix0 > ix1 or iy0 > iy1:
                continue

            # Wall blocking eye_z
            if w["mn"][2] <= eye_z <= w["mx"][2] and w["sz"][2] >= 48.0:
                for iy in range(iy0, iy1 + 1):
                    base = iy * nx
                    for ix in range(ix0, ix1 + 1):
                        solid[base + ix] = 1

            # Ceiling / roof slab directly above this floor band (indoor detector!)
            if w["sz"][2] <= 80.0 and w["sz"][0] >= 96.0 and w["sz"][1] >= 96.0:
                if fz0 + 80.0 <= w["mn"][2] <= fz1 + 96.0:
                    for iy in range(iy0, iy1 + 1):
                        base = iy * nx
                        for ix in range(ix0, ix1 + 1):
                            has_ceil[base + ix] = 1
                if fz0 - 48.0 <= w["mx"][2] <= fz0 + 32.0:
                    for iy in range(iy0, iy1 + 1):
                        base = iy * nx
                        for ix in range(ix0, ix1 + 1):
                            has_floor[base + ix] = 1

        # 2. Fast 2D-DDA raymarcher on `solid` (runs in microseconds!)
        def _dda_ray(ix_s, iy_s, dx, dy, max_steps=40):
            fx = ix_s + 0.5
            fy = iy_s + 0.5
            step_x = 1 if dx >= 0 else -1
            step_y = 1 if dy >= 0 else -1
            t_dx = abs(1.0 / dx) if abs(dx) > 1e-6 else 1e9
            t_dy = abs(1.0 / dy) if abs(dy) > 1e-6 else 1e9
            tx = ((ix_s + 1 - fx) if dx >= 0 else (fx - ix_s)) * t_dx
            ty = ((iy_s + 1 - fy) if dy >= 0 else (fy - iy_s)) * t_dy
            cx, cy = ix_s, iy_s
            dist = 0.0
            for _ in range(max_steps):
                if tx < ty:
                    dist = tx
                    tx += t_dx
                    cx += step_x
                else:
                    dist = ty
                    ty += t_dy
                    cy += step_y
                if cx < 0 or cx >= nx or cy < 0 or cy >= ny or solid[cy * nx + cx]:
                    return dist * cell, cx, cy
            return max_steps * cell, cx, cy

        # 3. Extract connected INDOOR rooms/buildings on this floor (flood-fill `has_ceil & !solid`)
        visited = bytearray(nx * ny)
        for iy in range(1, ny - 1):
            base = iy * nx
            for ix in range(1, nx - 1):
                idx = base + ix
                if visited[idx] or solid[idx] or not has_ceil[idx]:
                    continue
                # On upper floors (band_idx > 0), require a floor slab underneath too
                if band_idx > 0 and not has_floor[idx]:
                    continue
                stack = [(ix, iy)]
                visited[idx] = 1
                comp_x0 = comp_x1 = ix
                comp_y0 = comp_y1 = iy
                comp_cells = 0
                while stack:
                    qx, qy = stack.pop()
                    comp_cells += 1
                    if qx < comp_x0: comp_x0 = qx
                    if qx > comp_x1: comp_x1 = qx
                    if qy < comp_y0: comp_y0 = qy
                    if qy > comp_y1: comp_y1 = qy
                    for nx_c, ny_c in ((qx - 1, qy), (qx + 1, qy), (qx, qy - 1), (qx, qy + 1)):
                        if 0 <= nx_c < nx and 0 <= ny_c < ny:
                            nidx = ny_c * nx + nx_c
                            if not visited[nidx] and not solid[nidx] and has_ceil[nidx]:
                                if band_idx == 0 or has_floor[nidx]:
                                    visited[nidx] = 1
                                    stack.append((nx_c, ny_c))
                # Any real room/building footprint (>= 6 cells = ~24,000 sq HU, at least 192 HU wide)
                rx0 = _snap16(gx0 + comp_x0 * cell)
                ry0 = _snap16(gy0 + comp_y0 * cell)
                rx1 = _snap16(gx0 + (comp_x1 + 1) * cell)
                ry1 = _snap16(gy0 + (comp_y1 + 1) * cell)
                if comp_cells >= 6 and (rx1 - rx0 >= 192.0 or ry1 - ry0 >= 192.0):
                    indoor_rooms.append({
                        "x0": rx0, "y0": ry0, "x1": rx1, "y1": ry1,
                        "z0": fz0, "z1": fz1, "band": band_idx,
                        "area": comp_cells * cell * cell,
                    })

        # 4. Cast RTX probes across EVERY indoor cell (dense!) and EVERY outdoor street cell (on ground floor!)
        band_probes_grid = {}  # (ix, iy) -> probe dict
        for iy in range(1, ny - 1):
            base = iy * nx
            for ix in range(1, nx - 1):
                idx = base + ix
                if solid[idx]:
                    continue
                is_in = bool(has_ceil[idx]) and (band_idx == 0 or bool(has_floor[idx]))
                if is_in:
                    if (ix % step_cells_in) != 0 or (iy % step_cells_in) != 0:
                        continue
                else:
                    # Outdoor street probes only on ground floor (band 0)
                    if band_idx != 0:
                        continue
                    if (ix % step_cells_out) != 0 or (iy % step_cells_out) != 0:
                        continue

                px = gx0 + (ix + 0.5) * cell
                py = gy0 + (iy + 0.5) * cell
                sig = 0
                total_d = 0.0
                max_d = 0.0
                best_ray = None

                for dx, dy in ray_dirs:
                    dist, hcx, hcy = _dda_ray(ix, iy, dx, dy, max_steps=36)
                    total_d += dist
                    # Record which macro 4x4 map sector this ray reaches (Visibility Signature!)
                    hx = gx0 + (hcx + 0.5) * cell
                    hy = gy0 + (hcy + 0.5) * cell
                    sx = min(3, max(0, int((hx - env_mn[0]) / map_w * 4)))
                    sy = min(3, max(0, int((hy - env_mn[1]) / map_h * 4)))
                    sig |= (1 << (sy * 4 + sx))
                    if dist > max_d:
                        max_d = dist
                        best_ray = ((px, py, eye_z), (hx, hy, eye_z))

                openness = min(1.0, (total_d / rays_per_probe) / 1400.0)
                p_rec = {
                    "x": px, "y": py, "z": eye_z,
                    "fz0": fz0, "fz1": fz1, "band": band_idx,
                    "indoor": is_in, "sig": sig, "openness": openness, "grad": 0.0,
                }
                band_probes_grid[(ix, iy)] = p_rec
                all_probes.append(p_rec)
                # Keep longest sightline ray per indoor/high-openness probe for clean 3D RTX preview
                if best_ray is not None and (is_in or openness > 0.35) and len(probe_rays_overlay) < 1600:
                    probe_rays_overlay.append(best_ray)

        # 5. Compute local RTX Visibility Gradient (Hamming distance of sig vs neighboring probes)
        for (ix, iy), p_rec in band_probes_grid.items():
            st = step_cells_in if p_rec["indoor"] else step_cells_out
            diffs = []
            for nb in ((ix + st, iy), (ix - st, iy), (ix, iy + st), (ix, iy - st)):
                np = band_probes_grid.get(nb)
                if np is not None:
                    diffs.append(bin(p_rec["sig"] ^ np["sig"]).count("1"))
            if diffs:
                p_rec["grad"] = min(1.0, (max(diffs) / 8.0))

    # Build colored 3D RTX probe points (heatmap: openness + visibility gradient)
    probe_pts_overlay = [
        ((p["x"], p["y"], p["z"]), _rtx_heat_color(max(p["grad"], p["openness"] * 0.7), p["indoor"]))
        for p in all_probes
    ]
    return all_probes, probe_pts_overlay, probe_rays_overlay, indoor_rooms


# ==============================================================================
# PART 2: CLASSICAL COMPILER (vbsp::SelectSplitSide) + RTX ADAPTIVE DETAILING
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
    if not blocked:
        return [(span_lo, span_hi)]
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


def _clip_split_plane_to_open_space(axis: int, coord: float, span_lo: float, span_hi: float,
                                    band_walls, min_seg_len: float = 160.0):
    """Clip a classical BSP split plane against solid walls so hints NEVER slice through walls!"""
    other = 1 - axis
    blocked = []
    for w in band_walls:
        if w["mn"][axis] < coord + 12.0 and w["mx"][axis] > coord - 12.0:
            b0 = max(span_lo, w["mn"][other])
            b1 = min(span_hi, w["mx"][other])
            if b1 > b0:
                blocked.append((b0, b1))
    raw_segs = _subtract_blocked_intervals(span_lo, span_hi, blocked)
    return [(_snap16(a0), _snap16(a1)) for a0, a1 in raw_segs if _snap16(a1) - _snap16(a0) >= min_seg_len]


def _select_rtx_guided_bsp_split(region, region_walls, region_probes, min_leaf_size: float):
    """Classical vbsp::SelectSplitSide enhanced with RTX Visibility-Gradient weighting!
    Prefers real structural wall planes that ALSO sit right on high RTX visibility transitions."""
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
        margin = max(min_leaf_size * 0.40, span * 0.20)
        c_min = lo + margin
        c_max = hi - margin
        if c_min >= c_max:
            continue
        aspect_boost = 1.35 if ((axis == 0 and rw >= rh) or (axis == 1 and rh >= rw)) else 0.85

        # Candidate planes from real structural walls (classical vbsp)
        plane_wall_area = {}
        for w in region_walls:
            sx, sy, sz = w["sz"]
            if axis == 0 and sy >= 96.0:
                for cx in (w["mn"][0], w["mx"][0]):
                    c = _snap16(cx)
                    if c_min <= c <= c_max:
                        ov = max(0.0, min(w["mx"][1], y1) - max(w["mn"][1], y0))
                        if ov >= 64.0:
                            plane_wall_area[c] = plane_wall_area.get(c, 0.0) + ov * sz
            elif axis == 1 and sx >= 96.0:
                for cy in (w["mn"][1], w["mx"][1]):
                    c = _snap16(cy)
                    if c_min <= c <= c_max:
                        ov = max(0.0, min(w["mx"][0], x1) - max(w["mn"][0], x0))
                        if ov >= 64.0:
                            plane_wall_area[c] = plane_wall_area.get(c, 0.0) + ov * sz

        for coord, aligned_area in sorted(plane_wall_area.items(), key=lambda kv: kv[1], reverse=True)[:24]:
            ratio = (coord - lo) / span
            balance = 1.0 - abs(0.5 - ratio) * 1.4
            if balance <= 0.15:
                continue
            cuts = sum(1 for w in region_walls if w["mn"][axis] < coord - 16.0 and w["mx"][axis] > coord + 16.0)

            # RTX visibility-gradient boost: reward planes that separate probes with different signatures!
            rtx_gain = 1.0
            if region_probes:
                near_grad = sum(
                    p["grad"] for p in region_probes
                    if abs((p["x"] if axis == 0 else p["y"]) - coord) <= 256.0
                )
                rtx_gain = 1.0 + min(2.0, near_grad * 0.25)

            score = aligned_area * balance * aspect_boost * rtx_gain - (cuts * 16000.0)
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


def _select_rtx_room_cuts(room, room_probes, room_walls):
    """Use the RTX probes inside a room/building to find 1–2 classical orthogonal HINT/SKIP cuts
    at the strongest visibility-signature transition planes (dividing the room into 2–3 zones)."""
    x0, y0, x1, y1 = room["x0"], room["y0"], room["x1"], room["y1"]
    z0, z1 = room["z0"], room["z1"]
    rw, rh = x1 - x0, y1 - y0
    if len(room_probes) < 3 or (rw < 224.0 and rh < 224.0):
        return []

    def _axis_candidates(axis: int):
        lo = x0 if axis == 0 else y0
        hi = x1 if axis == 0 else y1
        span = hi - lo
        if span < 224.0:
            return []
        # Sort probes along axis and measure signature Hamming jump across candidate split coordinates
        coords = sorted(set(round((p["x"] if axis == 0 else p["y"]) / 64.0) * 64.0 for p in room_probes))
        if len(coords) < 2:
            return []
        cands = []
        for i in range(len(coords) - 1):
            mid = _snap16((coords[i] + coords[i + 1]) * 0.5)
            if mid < lo + 80.0 or mid > hi - 80.0:
                continue
            left_sig = 0
            right_sig = 0
            l_cnt = r_cnt = 0
            for p in room_probes:
                v = p["x"] if axis == 0 else p["y"]
                if v <= mid:
                    left_sig |= p["sig"]
                    l_cnt += 1
                else:
                    right_sig |= p["sig"]
                    r_cnt += 1
            if l_cnt == 0 or r_cnt == 0:
                continue
            diff = bin(left_sig ^ right_sig).count("1")
            if diff > 0:
                cands.append((diff, axis, mid))
        cands.sort(key=lambda c: c[0], reverse=True)
        return cands

    long_ax = 0 if rw >= rh else 1
    cands_long = _axis_candidates(long_ax)
    cands_short = _axis_candidates(1 - long_ax)

    chosen = []
    for _diff, ax, coord in cands_long:
        if len(chosen) >= 2:
            break
        if all(abs(coord - ex_c) >= 160.0 for _a, ex_c in chosen):
            chosen.append((ax, coord))
    if len(chosen) < 2 and cands_short and min(rw, rh) >= 288.0:
        chosen.append((cands_short[0][1], cands_short[0][2]))

    specs = []
    for ax, coord in chosen:
        span_lo = y0 if ax == 0 else x0
        span_hi = y1 if ax == 0 else x1
        segs = _clip_split_plane_to_open_space(ax, coord, span_lo, span_hi, room_walls, min_seg_len=128.0)
        for a0, a1 in segs:
            if ax == 0:
                specs.append(((coord - 4.0, a0, z0), (coord + 4.0, a1, z1), Vector((1.0, 0.0, 0.0))))
            else:
                specs.append(((a0, coord - 4.0, z0), (a1, coord + 4.0, z1), Vector((0.0, 1.0, 0.0))))
    return specs


def plan_smart_auto_hints(context, probe_spacing: float = 192.0, rays_per_probe: int = 12,
                          room_budget: int = 28, street_budget: int = 24,
                          min_leaf_size: float = 1024.0, do_rooms: bool = True,
                          do_multi_level: bool = True, do_streets: bool = True,
                          use_gpu_rt: bool = True, gpu_rays: int = 24, gpu_bounces: int = 2) -> dict:
    """Pure Dry-Run GPU Multi-Bounce Ray Tracing + Classical BSP planner:
    traces massive bounced rays across the ENTIRE skybox on the GPU, feeds bounce reflections
    into LOD Z-levels + room/street detailing, and outputs canonical GMod HINT/SKIP specs!"""
    plan = {
        "specs": [],
        "probe_pts": [],
        "probe_rays": [],
        "counts": {
            "total": 0, "probes": 0, "indoor_probes": 0, "rays_cast": 0,
            "gpu_backend": "CPU", "gpu_rays": 0, "gpu_sec": 0.0,
            "rooms_found": 0, "rooms_cut": 0, "room_cuts": 0, "levels": 0, "street_cuts": 0,
        },
    }
    scene = context.scene
    all_walls, sky_boxes = _collect_world_solids_and_sky(scene)
    env = _find_main_skybox_envelope(all_walls, sky_boxes)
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

    ground_z, stories, roof_z = _detect_story_levels(walls, env_mn, env_mx)
    vis_walls = [
        w for w in walls
        if w["sz"][2] >= 128.0 and w["mx"][2] >= ground_z + 128.0 and w["mn"][2] <= roof_z - 48.0
    ]

    # 1. FULL-MAP RTX VISIBILITY SCAN (every room, every boxy building, every floor, all streets!)
    probes, probe_pts, probe_rays, indoor_rooms = _build_rtx_visibility_field(
        walls, env_mn, env_mx, ground_z, stories, roof_z,
        probe_spacing=probe_spacing, rays_per_probe=rays_per_probe,
    )

    counts = plan["counts"]
    counts["probes"] = len(probes)
    counts["indoor_probes"] = sum(1 for p in probes if p["indoor"])
    counts["rays_cast"] = len(probes) * rays_per_probe
    counts["rooms_found"] = len(indoor_rooms)

    # 1B. GPU COMPUTE SHADER MULTI-BOUNCE SKYBOX RAY TRACING (massive rays + reflections -> LOD!)
    gpu_rt = None
    if use_gpu_rt:
        from . import gpu_raytracer
        gpu_rt = gpu_raytracer.run_gpu_skybox_raytrace(
            walls, env_mn, env_mx,
            nx=96, ny=96, nz=16,
            rays_per_voxel=gpu_rays,
            bounces=gpu_bounces,
            max_steps=36,
        )
        counts["gpu_backend"] = gpu_rt["backend"]
        counts["gpu_rays"] = gpu_rt["total_rays"]
        counts["gpu_sec"] = gpu_rt["elapsed_sec"]
        counts["rays_cast"] += gpu_rt["total_rays"]

        # Inject GPU multi-bounce reflection energy directly into every probe's gradient & heatmap!
        g_nx, g_ny, g_nz = gpu_rt["nx"], gpu_rt["ny"], gpu_rt["nz"]
        g_vox = gpu_rt["voxels"]
        wx = max(1.0, env_mx[0] - env_mn[0])
        wy = max(1.0, env_mx[1] - env_mn[1])
        wz = max(1.0, env_mx[2] - env_mn[2])
        refreshed_pts = []
        for p in probes:
            ix = min(g_nx - 1, max(0, int((p["x"] - env_mn[0]) / wx * g_nx)))
            iy = min(g_ny - 1, max(0, int((p["y"] - env_mn[1]) / wy * g_ny)))
            iz = min(g_nz - 1, max(0, int((p["z"] - env_mn[2]) / wz * g_nz)))
            gv = g_vox[iz * g_ny * g_nx + iy * g_nx + ix]
            if gv is not None and gv[3] >= 0.0:
                bounce_e = gv[1]
                p["grad"] = min(1.0, p["grad"] * 0.65 + bounce_e * 0.65)
                p["sig"] |= gv[2]
            refreshed_pts.append(((p["x"], p["y"], p["z"]), _rtx_heat_color(max(p["grad"], p["openness"] * 0.7), p["indoor"])))
        probe_pts = refreshed_pts
        # Show multi-bounce reflected 3D ray paths from GPU ray tracer!
        if gpu_rt["sample_bounce_paths"]:
            probe_rays = list(gpu_rt["sample_bounce_paths"]) + probe_rays[:600]

    plan["probe_pts"] = probe_pts
    plan["probe_rays"] = probe_rays

    # 2. MULTI-LEVEL HORIZONTAL DETAIL LAYERS (Roofline + Story Ceilings + GPU Reflection LOD Layer!)
    if do_multi_level:
        used_z = [roof_z]
        plan["specs"].append((
            "level",
            (env_mn[0], env_mn[1], roof_z),
            (env_mx[0], env_mx[1], roof_z + 32.0),
            Vector((0.0, 0.0, -1.0)),
            "autohint_level_roofline",
        ))
        counts["levels"] += 1
        counts["total"] += 1
        for s_idx, sz in enumerate(stories):
            used_z.append(sz)
            plan["specs"].append((
                "level",
                (env_mn[0], env_mn[1], sz),
                (env_mx[0], env_mx[1], sz + 16.0),
                Vector((0.0, 0.0, -1.0)),
                f"autohint_level_story_{s_idx + 1}",
            ))
            counts["levels"] += 1
            counts["total"] += 1

        # Add 1 GPU-discovered multi-bounce reflection LOD cutoff layer if a strong reflection jump exists!
        if gpu_rt is not None and gpu_rt["z_level_scores"]:
            best_gz = sorted(gpu_rt["z_level_scores"], key=lambda item: item[1], reverse=True)
            for z_cand, z_score, _vd in best_gz:
                if z_score < 0.03:
                    break
                if ground_z + 96.0 <= z_cand <= env_mx[2] - 96.0 and all(abs(z_cand - uz) >= 128.0 for uz in used_z):
                    used_z.append(z_cand)
                    plan["specs"].append((
                        "level",
                        (env_mn[0], env_mn[1], z_cand),
                        (env_mx[0], env_mx[1], z_cand + 16.0),
                        Vector((0.0, 0.0, -1.0)),
                        "autohint_level_gpu_bounce_lod",
                    ))
                    counts["levels"] += 1
                    counts["total"] += 1
                    break

    # 3. RTX-DETAILED INDOOR ROOM / BUILDING CUTS (sorted by RTX visibility-gradient * area!)
    if do_rooms and room_budget > 0 and indoor_rooms:
        scored_rooms = []
        for rm in indoor_rooms:
            rm_probes = [
                p for p in probes
                if p["indoor"] and p["band"] == rm["band"]
                and rm["x0"] <= p["x"] <= rm["x1"] and rm["y0"] <= p["y"] <= rm["y1"]
            ]
            if len(rm_probes) < 3:
                continue
            avg_grad = sum(p["grad"] for p in rm_probes) / len(rm_probes)
            scored_rooms.append((rm["area"] * (0.25 + avg_grad), rm, rm_probes))
        scored_rooms.sort(key=lambda item: item[0], reverse=True)

        for _sc, rm, rm_probes in scored_rooms:
            if counts["room_cuts"] >= room_budget:
                break
            rm_walls = [
                w for w in walls
                if (w["sz"][2] >= 64.0 and w["mx"][2] > rm["z0"] + 32.0 and w["mn"][2] < rm["z1"] - 16.0 and
                    w["mx"][0] > rm["x0"] and w["mn"][0] < rm["x1"] and
                    w["mx"][1] > rm["y0"] and w["mn"][1] < rm["y1"])
            ]
            cuts = _select_rtx_room_cuts(rm, rm_probes, rm_walls)
            if cuts:
                counts["rooms_cut"] += 1
                for c_idx, (mn, mx, nvec) in enumerate(cuts):
                    if counts["room_cuts"] >= room_budget:
                        break
                    counts["room_cuts"] += 1
                    counts["total"] += 1
                    plan["specs"].append((
                        "room", mn, mx, nvec,
                        f"autohint_room_{counts['rooms_cut']}_f{rm['band'] + 1}_c{c_idx + 1}",
                    ))

    # 4. CLASSICAL COMPILER BSP STREET CUTS (RTX-weighted SelectSplitSide + wall-clipped!)
    if do_streets and street_budget > 0:
        out_probes = [p for p in probes if not p["indoor"]]
        root_region = (env_mn[0], env_mn[1], env_mx[0], env_mx[1])
        root_area = (env_mx[0] - env_mn[0]) * (env_mx[1] - env_mn[1])
        heap = [(-root_area, 0, root_region)]
        tie = 1
        while heap and counts["street_cuts"] < street_budget:
            _neg_area, _t, region = heapq.heappop(heap)
            x0, y0, x1, y1 = region
            reg_walls = [
                w for w in vis_walls
                if w["mx"][0] > x0 and w["mn"][0] < x1 and w["mx"][1] > y0 and w["mn"][1] < y1
            ]
            reg_probes = [
                p for p in out_probes
                if x0 <= p["x"] <= x1 and y0 <= p["y"] <= y1
            ]
            split = _select_rtx_guided_bsp_split(region, reg_walls, reg_probes, min_leaf_size)
            if split is None:
                continue
            axis, coord = split
            span_lo = y0 if axis == 0 else x0
            span_hi = y1 if axis == 0 else x1
            open_segs = _clip_split_plane_to_open_space(axis, coord, span_lo, span_hi, vis_walls, min_seg_len=192.0)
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
                plan["specs"].append((
                    "street", mn, mx, nvec,
                    f"autohint_street_{'X' if axis == 0 else 'Y'}_{counts['street_cuts']}",
                ))
            left_reg = (x0, y0, coord, y1) if axis == 0 else (x0, y0, x1, coord)
            right_reg = (coord, y0, x1, y1) if axis == 0 else (x0, coord, x1, y1)
            for child in (left_reg, right_reg):
                if child[2] - child[0] >= min_leaf_size * 1.4 or child[3] - child[1] >= min_leaf_size * 1.4:
                    # Boost priority of regions with higher RTX visibility gradient!
                    c_probes = [p for p in reg_probes if child[0] <= p["x"] <= child[2] and child[1] <= p["y"] <= child[3]]
                    g_boost = 1.0 + (sum(p["grad"] for p in c_probes) / max(1, len(c_probes)))
                    heapq.heappush(heap, (-((child[2] - child[0]) * (child[3] - child[1]) * g_boost), tie, child))
                    tie += 1

    return plan


def preview_smart_auto_hints(context, show_probes: bool = True, show_rays: bool = True, **kwargs) -> dict:
    """Compute RTX + Classical BSP Dry-Run plan and render ALL planned HINT planes + dense RTX probes in 3D."""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS, _PROBE_RAYS
    plan = plan_smart_auto_hints(context, **kwargs)
    _LAST_HINT_PLAN = plan
    _PREVIEW_HINT_PLANES = [
        (kind, _hint_spec_to_quad(mn, mx, nvec))
        for kind, mn, mx, nvec, _name in plan["specs"]
    ]
    _PROBE_POINTS = list(plan["probe_pts"]) if show_probes else []
    _PROBE_RAYS = list(plan["probe_rays"]) if (show_probes and show_rays) else []
    _ensure_probe_draw_handler()
    _rebuild_probe_overlay()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return plan["counts"]


def apply_hint_plan(context, plan=None, show_probes: bool = False, clear_previous: bool = True) -> dict:
    """Materialize the planned HINT/SKIP set into real worldspawn brushes in VisGroup 'AutoHints'."""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS, _PROBE_RAYS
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
    for _kind, mn, mx, nvec, name in plan["specs"]:
        _create_hint_skip_box(context, mn, mx, nvec, name)

    _PREVIEW_HINT_PLANES = []
    _PROBE_POINTS = list(plan["probe_pts"]) if show_probes else []
    _PROBE_RAYS = []
    if _PROBE_POINTS:
        _ensure_probe_draw_handler()
    _rebuild_probe_overlay()

    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return plan["counts"]


def generate_smart_auto_hints(context, probe_spacing: float = 192.0, rays_per_probe: int = 12,
                              room_budget: int = 28, street_budget: int = 24,
                              min_leaf_size: float = 1024.0, do_rooms: bool = True,
                              do_multi_level: bool = True, do_streets: bool = True,
                              use_gpu_rt: bool = True, gpu_rays: int = 24, gpu_bounces: int = 2,
                              show_probes: bool = True, show_rays: bool = True,
                              clear_previous: bool = True, preview_only: bool = False, **_kwargs) -> dict:
    """Entry point: either 3D GPU-RT Dry-Run Preview (`preview_only=True`) or direct GMod Brush Creation."""
    kwargs = dict(
        probe_spacing=probe_spacing,
        rays_per_probe=rays_per_probe,
        room_budget=room_budget,
        street_budget=street_budget,
        min_leaf_size=min_leaf_size,
        do_rooms=do_rooms,
        do_multi_level=do_multi_level,
        do_streets=do_streets,
        use_gpu_rt=use_gpu_rt,
        gpu_rays=gpu_rays,
        gpu_bounces=gpu_bounces,
    )
    if preview_only:
        return preview_smart_auto_hints(context, show_probes=show_probes, show_rays=show_rays, **kwargs)
    plan = plan_smart_auto_hints(context, **kwargs)
    return apply_hint_plan(context, plan=plan, show_probes=show_probes, clear_previous=clear_previous)


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """GPU Multi-Bounce Ray Tracing + Classical vbsp BSP Auto-Hint Optimizer."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer (GPU Ray Tracing + Classical BSP)"
    bl_description = "Trace massive multi-bounce 3D rays across the entire skybox on the GPU, map reflections into LOD levels, preview in 3D, and pack into GMod HINT/SKIP brushes"
    bl_options = {"UNDO"}

    preview_only: bpy.props.BoolProperty(
        name="3D Preview Only (Don't Create Brushes Yet)",
        default=True,
        description="Render planned HINT planes (Gold=Rooms, Blue=Levels, Green=Streets) + GPU bounced rays & heatmap in 3D",
    )
    use_gpu_rt: bpy.props.BoolProperty(
        name="GPU Compute Multi-Bounce Ray Tracing (Skybox Reflections -> LOD)",
        default=True,
        description="Execute parallel 3D-DDA multi-bounce ray tracing on the GPU across the entire skybox volume",
    )
    gpu_rays: bpy.props.IntProperty(name="GPU Rays per 3D Skybox Voxel", default=24, min=8, max=64)
    gpu_bounces: bpy.props.IntProperty(name="Ray Reflection Bounces", default=2, min=1, max=4)
    probe_spacing: bpy.props.FloatProperty(
        name="RTX Probe Spacing in Buildings (HU)",
        default=192.0, min=96.0, max=512.0,
        description="Smaller = denser RTX probe cloud across every room and building",
    )
    rays_per_probe: bpy.props.IntProperty(name="Indoor Probe Rays (360°)", default=12, min=8, max=24)
    do_rooms: bpy.props.BoolProperty(name="Adaptive Room / Building Detail Cuts", default=True)
    room_budget: bpy.props.IntProperty(name="Indoor Room Cuts Budget", default=28, min=0, max=96)
    do_multi_level: bpy.props.BoolProperty(name="Multi-Level Story, Roofline & GPU Bounce LOD Layers", default=True)
    do_streets: bpy.props.BoolProperty(name="Classical Compiler Street BSP Cuts (Wall-Clipped)", default=True)
    street_budget: bpy.props.IntProperty(name="Street Cuts Budget", default=24, min=0, max=64)
    min_leaf_size: bpy.props.FloatProperty(name="Min Street Sector (HU)", default=1024.0, min=384.0, max=4096.0)
    show_probes: bpy.props.BoolProperty(name="Show Dense RTX Visibility Probes", default=True)
    show_rays: bpy.props.BoolProperty(name="Show Reflected 3D Ray Paths", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=490)

    def draw(self, context):
        layout = self.layout
        layout.label(text="GPU Multi-Bounce Ray Tracing + GMod HINT/SKIP:", icon="MOD_SOLIDIFY")
        box_mode = layout.box()
        box_mode.prop(self, "preview_only")
        if self.preview_only:
            box_mode.label(text="Preview: Gold=Rooms | Blue=LOD Levels | Green=Streets | Rays=Bounces", icon="HIDE_OFF")
        box_gpu = layout.box()
        box_gpu.prop(self, "use_gpu_rt")
        if self.use_gpu_rt:
            row_g = box_gpu.row(align=True)
            row_g.prop(self, "gpu_rays")
            row_g.prop(self, "gpu_bounces")
        box_gpu.prop(self, "probe_spacing")
        row = box_gpu.row(align=True)
        row.prop(self, "show_probes")
        row.prop(self, "show_rays")
        layout.separator()
        layout.prop(self, "do_rooms")
        if self.do_rooms:
            layout.prop(self, "room_budget")
        layout.prop(self, "do_multi_level")
        layout.prop(self, "do_streets")
        if self.do_streets:
            box2 = layout.box()
            box2.prop(self, "street_budget")
            box2.prop(self, "min_leaf_size")
        if not self.preview_only:
            layout.prop(self, "clear_previous")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            probe_spacing=self.probe_spacing,
            rays_per_probe=self.rays_per_probe,
            room_budget=self.room_budget,
            street_budget=self.street_budget,
            min_leaf_size=self.min_leaf_size,
            do_rooms=self.do_rooms,
            do_multi_level=self.do_multi_level,
            do_streets=self.do_streets,
            use_gpu_rt=self.use_gpu_rt,
            gpu_rays=self.gpu_rays,
            gpu_bounces=self.gpu_bounces,
            show_probes=self.show_probes,
            show_rays=self.show_rays,
            clear_previous=self.clear_previous,
            preview_only=self.preview_only,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable rooms/streets found for Auto-Hints.")
            return {"CANCELLED"}
        gpu_tag = f"{res['gpu_backend']}: {res['rays_cast']:,} rays ({res['gpu_sec']:.2f}s)"
        if self.preview_only:
            self.report(
                {"INFO"},
                f"{gpu_tag} -> Preview {res['total']} GMod HINT planes "
                f"({res['room_cuts']} room, {res['levels']} LOD levels, {res['street_cuts']} street). "
                f"Click 'Apply Hint Preview' to build brushes.",
            )
        else:
            self.report(
                {"INFO"},
                f"{gpu_tag} -> Packed {res['total']} GMod HINT/SKIP brushes "
                f"({res['room_cuts']} room, {res['levels']} LOD levels, {res['street_cuts']} street).",
            )
        return {"FINISHED"}


class HAMMERPP_OT_apply_hint_preview(bpy.types.Operator):
    """Create real HINT/SKIP brushes from the current 3D Hint Preview."""
    bl_idname = "hammerpp.apply_hint_preview"
    bl_label = "Apply Hint Preview (Create Brushes)"
    bl_description = "Convert the currently previewed 3D HINT planes into real HINT/SKIP brushes in VisGroup 'AutoHints'"
    bl_options = {"UNDO"}

    def execute(self, context):
        if not _LAST_HINT_PLAN or not _LAST_HINT_PLAN.get("specs"):
            self.report({"WARNING"}, "No active Hint Preview. Run 'Smart Auto-Hint Optimizer' in Preview mode first.")
            return {"CANCELLED"}
        res = apply_hint_plan(context, plan=_LAST_HINT_PLAN, show_probes=False, clear_previous=True)
        self.report(
            {"INFO"},
            f"Applied RTX Hint Preview -> created {res['total']} HINT/SKIP brushes "
            f"({res['room_cuts']} room, {res['levels']} levels, {res['street_cuts']} street).",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes, 3D Hint Preview & RTX Probes."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints & Preview"
    bl_description = "Delete all generated Smart Auto-Hint (HINT/SKIP) brushes and clear 3D RTX Hint Preview"
    bl_options = {"UNDO"}

    def execute(self, context):
        global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS, _PROBE_RAYS
        n = 0
        for obj in list(context.scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
                n += 1
        _LAST_HINT_PLAN = None
        _PREVIEW_HINT_PLANES = []
        _PROBE_POINTS = []
        _PROBE_RAYS = []
        _rebuild_probe_overlay()
        context.view_layer.update()
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        if not bpy.app.background and context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        self.report({"INFO"}, f"Cleared RTX Hint Preview and removed {n} Auto-Hint brush(es).")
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
    _remove_probe_draw_handler()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
