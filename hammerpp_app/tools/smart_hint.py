"""Visibility-Probe Room & Multi-Level Source Engine Auto-Hint Optimizer.

Places canonical 1x TOOLS/TOOLSHINT + 5x TOOLS/TOOLSSKIP brushes driven by actual raycast
visibility signatures from N observer probes:

  1. Interior Room Detection & Visibility-Probe Partitioning:
     - Detects enclosed interior rooms on ALL floors (1st, 2nd, 3rd floors) from ceiling/floor
       slabs + surrounding walls inside the main skybox.
     - Detects all openings ("дырки" — doors & windows) around each room's perimeter.
     - Places an N-point grid of eye-level visibility probes inside each room and casts rays
       from every probe toward every opening and external sightline sector to compute each
       probe's **Visibility Signature** (which openings & street sectors are visible from it).
     - Finds the exact transition planes where the visibility signature changes and splits each
       room into 2–3 optimal visibility zones using clean wall-to-wall, floor-to-ceiling
       `HINT/SKIP` brushes (`1 TOOLSHINT + 5 TOOLSSKIP`).
  2. Multi-Level Inter-Building Detail Layers:
     - Detects dominant building story heights (e.g., 1st-floor ceiling & upper roofline).
     - Places horizontal level-of-detail `HINT/SKIP` planes between buildings (ground-story
       cutoff + full-skybox roofline cutoff) so street-level players don't render distant
       upper floors/sky visleafs.
  3. Wall-Clipped Street BSP Partitioning:
     - Partitions open street corridors evenly across the map using modified `vbsp::SelectSplitSide`
       with building-interval subtraction (hints NEVER slice through solid houses).
  4. Optional 3D Visibility-Probe & Ray Overlay (zero per-frame GPU allocations):
     - Visualizes room probes (colored by visibility zone) and sightline rays toward openings.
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

# Pre-baked 3D overlay cache for Hint Preview Planes + Visibility Probes & Rays (0 per-frame allocations!)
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
    "room":   ((1.00, 0.85, 0.15, 0.24), (1.00, 0.90, 0.20, 0.96)),  # Gold: interior room cuts
    "level":  ((0.18, 0.72, 1.00, 0.10), (0.25, 0.82, 1.00, 0.75)),  # Sky-blue: multi-level horizontal layers
    "street": ((0.15, 0.95, 0.45, 0.20), (0.20, 1.00, 0.50, 0.92)),  # Green: wall-to-wall street cuts
}

_ZONE_PALETTE = (
    (0.20, 0.95, 0.55, 0.95),  # Zone 0: green
    (0.20, 0.75, 1.00, 0.95),  # Zone 1: cyan
    (1.00, 0.78, 0.15, 0.95),  # Zone 2: amber
    (1.00, 0.35, 0.65, 0.95),  # Zone 3: magenta
    (0.70, 0.45, 1.00, 0.95),  # Zone 4: violet
)


def _snap16(v: float) -> float:
    return round(v / 16.0) * 16.0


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
            # Draw planned HINT cutting planes (Rooms=Gold, Levels=Cyan, Streets=Green)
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
                gpu.state.line_width_set(1.2)
                _SHADER_FLAT.uniform_float("color", (0.15, 0.95, 0.80, 0.40))
                _BATCH_RAYS.draw(_SHADER_FLAT)
        if _BATCH_PTS is not None and _SHADER_SMOOTH is not None:
            gpu.state.point_size_set(7.0)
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


def _detect_ground_story_and_roof_z(walls, env_mn, env_mx):
    """Detect ground_z, dominant story ceiling level (story1_z), and upper roofline (roof_z)."""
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

    # Find dominant intermediate story ceiling (between ground_z+96 and roof_z-96) for multi-level detail
    story_hist = {}
    for w in walls:
        sx, sy, sz = w["sz"]
        if 160.0 <= sx <= 2048.0 and 160.0 <= sy <= 2048.0 and sz <= 48.0:
            zb = _snap16(w["mn"][2])
            if ground_z + 96.0 <= zb <= roof_z - 96.0:
                story_hist[zb] = story_hist.get(zb, 0.0) + sx * sy
    story1_z = max(story_hist.items(), key=lambda kv: kv[1])[0] if story_hist else None
    return ground_z, story1_z, roof_z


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


def _ray_hits_wall_2d(ox, oy, tx, ty, walls_xy, ignore_end_tol=24.0):
    """Return True if segment (ox, oy) -> (tx, ty) hits any structural wall AABB before reaching target."""
    dx = tx - ox
    dy = ty - oy
    seg_len = math.hypot(dx, dy)
    if seg_len < 1e-4:
        return False
    ux, uy = dx / seg_len, dy / seg_len
    max_t = max(0.0, seg_len - ignore_end_tol)
    inv_x = (1.0 / ux) if abs(ux) > 1e-8 else None
    inv_y = (1.0 / uy) if abs(uy) > 1e-8 else None

    for wx0, wy0, wx1, wy1 in walls_xy:
        if inv_x is not None:
            t1 = (wx0 - ox) * inv_x
            t2 = (wx1 - ox) * inv_x
            tx0, tx1 = (t1, t2) if t1 <= t2 else (t2, t1)
        else:
            if ox < wx0 or ox > wx1:
                continue
            tx0, tx1 = -1e18, 1e18
        if inv_y is not None:
            t1 = (wy0 - oy) * inv_y
            t2 = (wy1 - oy) * inv_y
            ty0, ty1 = (t1, t2) if t1 <= t2 else (t2, t1)
        else:
            if oy < wy0 or oy > wy1:
                continue
            ty0, ty1 = -1e18, 1e18
        t_enter = max(tx0, ty0)
        t_exit = min(tx1, ty1)
        if t_exit >= max(8.0, t_enter) and 8.0 <= t_enter < max_t:
            return True
    return False


# ==============================================================================
# PART 1: INTERIOR ROOM DETECTION & VISIBILITY-PROBE PARTITIONING
# ==============================================================================
def _detect_interior_rooms(walls, ground_z, roof_z, max_rooms: int = 16):
    """Detect real enclosed interior rooms on ALL floors from ceiling slabs + floor slabs + walls."""
    # Candidate room ceilings: medium horizontal slabs above ground_z
    ceil_slabs = [
        w for w in walls
        if 224.0 <= w["sz"][0] <= 2048.0 and 224.0 <= w["sz"][1] <= 2048.0 and w["sz"][2] <= 48.0
        and ground_z + 96.0 <= w["mn"][2] <= roof_z + 64.0
    ]
    floor_slabs = [
        w for w in walls
        if w["sz"][0] >= 160.0 and w["sz"][1] >= 160.0 and w["sz"][2] <= 64.0
        and ground_z - 32.0 <= w["mx"][2] <= roof_z
    ]

    rooms = []
    for cs in ceil_slabs:
        rx0, ry0 = _snap16(cs["mn"][0]), _snap16(cs["mn"][1])
        rx1, ry1 = _snap16(cs["mx"][0]), _snap16(cs["mx"][1])
        rz1 = _snap16(cs["mn"][2])
        cx, cy = (rx0 + rx1) * 0.5, (ry0 + ry1) * 0.5

        # Find closest floor slab directly beneath this ceiling (96..256 HU below)
        best_fz = None
        for fs in floor_slabs:
            if fs["mn"][0] <= cx <= fs["mx"][0] and fs["mn"][1] <= cy <= fs["mx"][1]:
                fz = _snap16(fs["mx"][2])
                if 96.0 <= rz1 - fz <= 256.0:
                    if best_fz is None or fz > best_fz:
                        best_fz = fz
        if best_fz is None:
            continue
        rz0 = best_fz

        # Verify at least 2 perimeter walls enclose this room band [rz0..rz1]
        perim_hits = 0
        has_n = has_s = has_e = has_w = False
        for w in walls:
            if w["sz"][2] < 64.0 or w["mx"][2] <= rz0 + 32.0 or w["mn"][2] >= rz1 - 16.0:
                continue
            if w["mx"][1] >= ry0 and w["mn"][1] <= ry1:
                if abs(w["mn"][0] - rx0) <= 32.0 or abs(w["mx"][0] - rx0) <= 32.0:
                    has_w = True
                if abs(w["mn"][0] - rx1) <= 32.0 or abs(w["mx"][0] - rx1) <= 32.0:
                    has_e = True
            if w["mx"][0] >= rx0 and w["mn"][0] <= rx1:
                if abs(w["mn"][1] - ry0) <= 32.0 or abs(w["mx"][1] - ry0) <= 32.0:
                    has_s = True
                if abs(w["mn"][1] - ry1) <= 32.0 or abs(w["mx"][1] - ry1) <= 32.0:
                    has_n = True
        perim_hits = int(has_n) + int(has_s) + int(has_e) + int(has_w)
        if perim_hits < 2:
            continue

        # Deduplicate overlapping rooms on the same floor
        dup = False
        for r in rooms:
            if abs(r["z0"] - rz0) <= 32.0 and abs(r["z1"] - rz1) <= 32.0:
                ix = max(0.0, min(r["x1"], rx1) - max(r["x0"], rx0))
                iy = max(0.0, min(r["y1"], ry1) - max(r["y0"], ry0))
                if ix * iy > 0.35 * min((r["x1"] - r["x0"]) * (r["y1"] - r["y0"]), (rx1 - rx0) * (ry1 - ry0)):
                    dup = True
                    break
        if not dup:
            rooms.append({
                "x0": rx0 + 16.0, "y0": ry0 + 16.0,
                "x1": rx1 - 16.0, "y1": ry1 - 16.0,
                "z0": rz0, "z1": rz1,
                "area": (rx1 - rx0) * (ry1 - ry0),
            })

    rooms.sort(key=lambda r: r["area"], reverse=True)
    return rooms[:max_rooms]


def _partition_room_by_visibility_probes(room, walls, probes_per_axis: int = 5):
    """Place an N-point grid of observer probes inside `room`, cast rays toward all room
    openings (doors/windows) + external sightlines, compute each probe's Visibility Signature,
    and return 1–2 optimal HINT/SKIP cut planes dividing the room into 2–3 visibility zones!"""
    x0, y0, x1, y1 = room["x0"], room["y0"], room["x1"], room["y1"]
    z0, z1 = room["z0"], room["z1"]
    rw, rh = x1 - x0, y1 - y0
    if rw < 192.0 and rh < 192.0:
        return [], [], []

    eye_z = z0 + min(64.0, (z1 - z0) * 0.5)

    # Collect structural walls intersecting eye_z near this room (for fast accurate raycasting)
    pad = 256.0
    local_walls = [
        (w["mn"][0], w["mn"][1], w["mx"][0], w["mx"][1])
        for w in walls
        if (w["mn"][2] <= eye_z <= w["mx"][2] and w["sz"][2] >= 48.0 and
            w["mx"][0] >= x0 - pad and w["mn"][0] <= x1 + pad and
            w["mx"][1] >= y0 - pad and w["mn"][1] <= y1 + pad)
    ]

    # 1. Detect openings ("дырки": doors & windows) around the 4 perimeter walls of the room
    #    by sampling perimeter points every 48 HU and checking if a short ray outward passes through open space!
    openings = []  # list of (ox, oy, out_tx, out_ty)
    step = 48.0
    # South & North walls
    nx_samples = max(2, int(rw // step))
    for i in range(1, nx_samples):
        sx = x0 + rw * (i / nx_samples)
        # South edge (y0 -> y0 - 160)
        if not _ray_hits_wall_2d(sx, y0 + 24.0, sx, y0 - 160.0, local_walls, ignore_end_tol=8.0):
            openings.append((sx, y0, sx, y0 - 224.0))
        # North edge (y1 -> y1 + 160)
        if not _ray_hits_wall_2d(sx, y1 - 24.0, sx, y1 + 160.0, local_walls, ignore_end_tol=8.0):
            openings.append((sx, y1, sx, y1 + 224.0))
    # West & East walls
    ny_samples = max(2, int(rh // step))
    for j in range(1, ny_samples):
        sy = y0 + rh * (j / ny_samples)
        if not _ray_hits_wall_2d(x0 + 24.0, sy, x0 - 160.0, sy, local_walls, ignore_end_tol=8.0):
            openings.append((x0, sy, x0 - 224.0, sy))
        if not _ray_hits_wall_2d(x1 - 24.0, sy, x1 + 160.0, sy, local_walls, ignore_end_tol=8.0):
            openings.append((x1, sy, x1 + 224.0, sy))

    # Cluster nearby opening samples into distinct door/window centers (min 96 HU apart)
    distinct_openings = []
    for op in openings:
        if not any(math.hypot(op[0] - ex[0], op[1] - ex[1]) < 96.0 for ex in distinct_openings):
            distinct_openings.append(op)
    if not distinct_openings:
        return [], [], []

    # 2. Place N = nx * ny visibility probes inside the room
    nx = max(3, min(probes_per_axis, int(rw // 80.0)))
    ny = max(3, min(probes_per_axis, int(rh // 80.0)))
    px_coords = [x0 + rw * ((i + 0.5) / nx) for i in range(nx)]
    py_coords = [y0 + rh * ((j + 0.5) / ny) for j in range(ny)]

    # For each probe, compute its Visibility Signature (bitmask of visible openings & external angle targets!)
    # Each opening generates 3 external sightline targets (left-angled, straight, right-angled) so we capture
    # WHICH angle outside the window/door is visible from each point in the room!
    targets = []  # list of (tx, ty, op_x, op_y)
    for ox, oy, out_tx, out_ty in distinct_openings[:10]:
        dx, dy = out_tx - ox, out_ty - oy
        # Left, Center, Right targets outside the opening
        targets.append((out_tx, out_ty, ox, oy))
        targets.append((out_tx - dy * 0.65, out_ty + dx * 0.65, ox, oy))
        targets.append((out_tx + dy * 0.65, out_ty - dx * 0.65, ox, oy))

    sigs = [[0] * nx for _ in range(ny)]
    vis_rays = []
    for j, py in enumerate(py_coords):
        for i, px in enumerate(px_coords):
            mask = 0
            for t_idx, (tx, ty, ox, oy) in enumerate(targets):
                if not _ray_hits_wall_2d(px, py, tx, ty, local_walls, ignore_end_tol=16.0):
                    mask |= (1 << t_idx)
                    if t_idx % 3 == 0:
                        vis_rays.append(((px, py, eye_z), (ox, oy, eye_z)))
            sigs[j][i] = mask

    # 3. Find the 1 or 2 best split planes (dividing the room into 2 or 3 visibility zones!)
    #    Score every candidate split between adjacent probe columns (X) or rows (Y) by how many
    #    visibility signature bits differ across the boundary (Hamming distance!).
    def _best_splits_along(axis: int):
        # axis=0 -> split X between col i and i+1; axis=1 -> split Y between row j and j+1
        cands = []
        if axis == 0 and rw >= 224.0:
            for i in range(nx - 1):
                diff = 0
                for j in range(ny):
                    diff += bin(sigs[j][i] ^ sigs[j][i + 1]).count("1")
                coord = _snap16((px_coords[i] + px_coords[i + 1]) * 0.5)
                if x0 + 64.0 <= coord <= x1 - 64.0 and diff > 0:
                    cands.append((diff, 0, coord))
        elif axis == 1 and rh >= 224.0:
            for j in range(ny - 1):
                diff = 0
                for i in range(nx):
                    diff += bin(sigs[j][i] ^ sigs[j + 1][i]).count("1")
                coord = _snap16((py_coords[j] + py_coords[j + 1]) * 0.5)
                if y0 + 64.0 <= coord <= y1 - 64.0 and diff > 0:
                    cands.append((diff, 1, coord))
        cands.sort(key=lambda c: c[0], reverse=True)
        return cands

    # Prefer dividing along the longer room axis into 2 or 3 zones (up to 2 cuts -> 3 zones!)
    long_axis = 0 if rw >= rh else 1
    short_axis = 1 - long_axis
    long_cands = _best_splits_along(long_axis)
    short_cands = _best_splits_along(short_axis)

    chosen_cuts = []  # list of (axis, coord)
    # Pick up to 2 well-spaced cuts along the primary axis (splits room into 3 visibility zones!)
    for _diff, ax, coord in long_cands:
        if len(chosen_cuts) >= 2:
            break
        if all(abs(coord - ex_c) >= 128.0 for _a, ex_c in chosen_cuts):
            chosen_cuts.append((ax, coord))
    # If room is wide enough in both directions and only 1 cut was found, add 1 perpendicular cut
    if len(chosen_cuts) < 2 and short_cands and min(rw, rh) >= 256.0:
        chosen_cuts.append((short_cands[0][1], short_cands[0][2]))

    # Build probe overlay points colored by which visibility zone they fell into
    probe_pts = []
    for j, py in enumerate(py_coords):
        for i, px in enumerate(px_coords):
            zone_id = 0
            for idx, (ax, c) in enumerate(chosen_cuts):
                val = px if ax == 0 else py
                if val > c:
                    zone_id += (1 << idx)
            col = _ZONE_PALETTE[zone_id % len(_ZONE_PALETTE)]
            probe_pts.append(((px, py, eye_z), col))

    # Build exact wall-to-wall, floor-to-ceiling room HINT/SKIP specs
    room_cuts = []
    for ax, coord in chosen_cuts:
        if ax == 0:
            room_cuts.append(((coord - 4.0, y0, z0), (coord + 4.0, y1, z1), Vector((1.0, 0.0, 0.0))))
        else:
            room_cuts.append(((x0, coord - 4.0, z0), (x1, coord + 4.0, z1), Vector((0.0, 1.0, 0.0))))

    return room_cuts, probe_pts, vis_rays


# ==============================================================================
# PART 2: WALL-CLIPPED STREET BSP & MULTI-LEVEL DETAIL LAYERS
# ==============================================================================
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


def _clip_split_plane_to_open_streets(axis: int, coord: float, span_lo: float, span_hi: float,
                                      vis_walls, min_seg_len: float = 192.0):
    other = 1 - axis
    blocked = []
    for w in vis_walls:
        if w["mn"][axis] < coord + 12.0 and w["mx"][axis] > coord - 12.0:
            b0 = max(span_lo, w["mn"][other])
            b1 = min(span_hi, w["mx"][other])
            if b1 > b0:
                blocked.append((b0, b1))
    raw_segs = _subtract_blocked_intervals(span_lo, span_hi, blocked)
    return [(_snap16(a0), _snap16(a1)) for a0, a1 in raw_segs if _snap16(a1) - _snap16(a0) >= min_seg_len]


def _select_best_bsp_split(region, region_walls, min_leaf_size: float):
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


def plan_smart_auto_hints(context, max_rooms: int = 12, probes_per_axis: int = 5,
                          street_budget: int = 20, min_leaf_size: float = 1024.0,
                          do_rooms: bool = True, do_multi_level: bool = True,
                          do_streets: bool = True) -> dict:
    """Pure Dry-Run planner: computes all room cuts, multi-level layers, street cuts, probes & rays
    WITHOUT modifying any Blender objects in the scene!"""
    plan = {
        "specs": [],        # list of (kind, mn, mx, nvec, name)
        "probe_pts": [],
        "probe_rays": [],
        "counts": {"total": 0, "rooms": 0, "room_cuts": 0, "levels": 0, "street_cuts": 0},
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

    ground_z, story1_z, roof_z = _detect_ground_story_and_roof_z(walls, env_mn, env_mx)
    vis_walls = [
        w for w in walls
        if w["sz"][2] >= 128.0 and w["mx"][2] >= ground_z + 128.0 and w["mn"][2] <= roof_z - 48.0
    ]
    counts = plan["counts"]

    # 1. MULTI-LEVEL INTER-BUILDING DETAIL LAYERS
    if do_multi_level:
        plan["specs"].append((
            "level",
            (env_mn[0], env_mn[1], roof_z),
            (env_mx[0], env_mx[1], roof_z + 32.0),
            Vector((0.0, 0.0, -1.0)),
            "autohint_level_roofline",
        ))
        counts["levels"] += 1
        counts["total"] += 1

        if story1_z is not None and ground_z + 96.0 <= story1_z <= roof_z - 96.0:
            plan["specs"].append((
                "level",
                (env_mn[0], env_mn[1], story1_z),
                (env_mx[0], env_mx[1], story1_z + 16.0),
                Vector((0.0, 0.0, -1.0)),
                "autohint_level_story1",
            ))
            counts["levels"] += 1
            counts["total"] += 1

    # 2. INTERIOR ROOM DETECTION & VISIBILITY-PROBE PARTITIONING
    if do_rooms and max_rooms > 0:
        rooms = _detect_interior_rooms(walls, ground_z, roof_z, max_rooms=max_rooms)
        for room in rooms:
            cuts, p_pts, p_rays = _partition_room_by_visibility_probes(
                room, walls, probes_per_axis=probes_per_axis
            )
            if cuts:
                counts["rooms"] += 1
                plan["probe_pts"].extend(p_pts)
                plan["probe_rays"].extend(p_rays)
                for c_idx, (mn, mx, nvec) in enumerate(cuts):
                    counts["room_cuts"] += 1
                    counts["total"] += 1
                    plan["specs"].append((
                        "room", mn, mx, nvec,
                        f"autohint_room_{counts['rooms']}_cut_{c_idx + 1}",
                    ))

    # 3. WALL-CLIPPED STREET BSP PARTITIONING
    if do_streets and street_budget > 0:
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
            split = _select_best_bsp_split(region, reg_walls, min_leaf_size)
            if split is None:
                continue
            axis, coord = split
            span_lo = y0 if axis == 0 else x0
            span_hi = y1 if axis == 0 else x1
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
                plan["specs"].append((
                    "street", mn, mx, nvec,
                    f"autohint_street_{'X' if axis == 0 else 'Y'}_{counts['street_cuts']}",
                ))
            left_reg = (x0, y0, coord, y1) if axis == 0 else (x0, y0, x1, coord)
            right_reg = (coord, y0, x1, y1) if axis == 0 else (x0, coord, x1, y1)
            for child in (left_reg, right_reg):
                if child[2] - child[0] >= min_leaf_size * 1.4 or child[3] - child[1] >= min_leaf_size * 1.4:
                    heapq.heappush(heap, (-((child[2] - child[0]) * (child[3] - child[1])), tie, child))
                    tie += 1

    return plan


def preview_smart_auto_hints(context, show_probes: bool = True, **kwargs) -> dict:
    """Compute a Dry-Run hint plan and display ALL planned HINT planes + probes in 3D WITHOUT modifying the scene!"""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS, _PROBE_RAYS
    plan = plan_smart_auto_hints(context, **kwargs)
    _LAST_HINT_PLAN = plan
    _PREVIEW_HINT_PLANES = [
        (kind, _hint_spec_to_quad(mn, mx, nvec))
        for kind, mn, mx, nvec, _name in plan["specs"]
    ]
    _PROBE_POINTS = list(plan["probe_pts"]) if show_probes else []
    _PROBE_RAYS = list(plan["probe_rays"]) if show_probes else []
    _ensure_probe_draw_handler()
    _rebuild_probe_overlay()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
    return plan["counts"]


def apply_hint_plan(context, plan=None, show_probes: bool = True, clear_previous: bool = True) -> dict:
    """Materialize a planned HINT/SKIP set into real worldspawn brushes in VisGroup 'AutoHints'."""
    global _LAST_HINT_PLAN, _PREVIEW_HINT_PLANES, _PROBE_POINTS, _PROBE_RAYS
    if sc is None:
        return {"total": 0, "rooms": 0, "room_cuts": 0, "levels": 0, "street_cuts": 0}
    if plan is None:
        plan = _LAST_HINT_PLAN
    if not plan or not plan.get("specs"):
        return {"total": 0, "rooms": 0, "room_cuts": 0, "levels": 0, "street_cuts": 0}

    scene = context.scene
    if clear_previous:
        for obj in list(scene.objects):
            if obj.get("source_auto_hint", False):
                bpy.data.objects.remove(obj, do_unlink=True)
        context.view_layer.update()

    _ensure_autohints_visgroup(scene)
    for _kind, mn, mx, nvec, name in plan["specs"]:
        _create_hint_skip_box(context, mn, mx, nvec, name)

    # Clear preview planes (now real brushes exist), optionally keep probes/rays visible
    _PREVIEW_HINT_PLANES = []
    _PROBE_POINTS = list(plan["probe_pts"]) if show_probes else []
    _PROBE_RAYS = list(plan["probe_rays"]) if show_probes else []
    if _PROBE_POINTS or _PROBE_RAYS:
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


def generate_smart_auto_hints(context, max_rooms: int = 12, probes_per_axis: int = 5,
                              street_budget: int = 20, min_leaf_size: float = 1024.0,
                              do_rooms: bool = True, do_multi_level: bool = True,
                              do_streets: bool = True, show_probes: bool = True,
                              clear_previous: bool = True, preview_only: bool = False, **_kwargs) -> dict:
    """Entry point: either 3D Dry-Run Preview (`preview_only=True`) or direct Brush Creation."""
    kwargs = dict(
        max_rooms=max_rooms,
        probes_per_axis=probes_per_axis,
        street_budget=street_budget,
        min_leaf_size=min_leaf_size,
        do_rooms=do_rooms,
        do_multi_level=do_multi_level,
        do_streets=do_streets,
    )
    if preview_only:
        return preview_smart_auto_hints(context, show_probes=show_probes, **kwargs)
    plan = plan_smart_auto_hints(context, **kwargs)
    return apply_hint_plan(context, plan=plan, show_probes=show_probes, clear_previous=clear_previous)


class HAMMERPP_OT_smart_auto_hint(bpy.types.Operator):
    """Visibility-Probe Room & Multi-Level Auto-Hint Optimizer (with 3D Dry-Run Preview)."""
    bl_idname = "hammerpp.smart_auto_hint"
    bl_label = "Smart Auto-Hint Optimizer (Preview / Apply)"
    bl_description = "Preview planned HINT/SKIP planes + room visibility probes in 3D, or create real HINT/SKIP brushes"
    bl_options = {"UNDO"}

    preview_only: bpy.props.BoolProperty(
        name="3D Preview Only (Don't Create Brushes Yet)",
        default=True,
        description="Render planned HINT planes (Gold=Rooms, Blue=Levels, Green=Streets) in 3D before creating brushes",
    )
    do_rooms: bpy.props.BoolProperty(name="Interior Room Visibility-Probe Splits (2–3 zones/room)", default=True)
    max_rooms: bpy.props.IntProperty(name="Max Interior Rooms", default=12, min=1, max=48)
    probes_per_axis: bpy.props.IntProperty(name="Probes per Axis (NxN in each room)", default=5, min=3, max=8)
    do_multi_level: bpy.props.BoolProperty(name="Multi-Level Detail Layers (1st Story + Roofline)", default=True)
    do_streets: bpy.props.BoolProperty(name="Wall-Clipped Street BSP Cuts", default=True)
    street_budget: bpy.props.IntProperty(name="Street Cuts Budget", default=20, min=0, max=64)
    min_leaf_size: bpy.props.FloatProperty(name="Min Street Sector (HU)", default=1024.0, min=384.0, max=4096.0)
    show_probes: bpy.props.BoolProperty(name="Show 3D Visibility Probes & Rays", default=True)
    clear_previous: bpy.props.BoolProperty(name="Replace Previous Auto-Hints", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=470)

    def draw(self, context):
        layout = self.layout
        layout.label(text="Visibility-Probe Room & Multi-Level Optimizer:", icon="MOD_SOLIDIFY")
        box_mode = layout.box()
        box_mode.prop(self, "preview_only")
        if self.preview_only:
            box_mode.label(text="Preview Colors: Gold=Rooms | Blue=Levels | Green=Streets", icon="HIDE_OFF")
        layout.separator()
        layout.prop(self, "do_rooms")
        if self.do_rooms:
            box = layout.box()
            box.prop(self, "max_rooms")
            box.prop(self, "probes_per_axis")
            box.prop(self, "show_probes")
        layout.separator()
        layout.prop(self, "do_multi_level")
        layout.prop(self, "do_streets")
        if self.do_streets:
            box2 = layout.box()
            box2.prop(self, "street_budget")
            box2.prop(self, "min_leaf_size")
        layout.separator()
        if not self.preview_only:
            layout.prop(self, "clear_previous")

    def execute(self, context):
        res = generate_smart_auto_hints(
            context,
            max_rooms=self.max_rooms,
            probes_per_axis=self.probes_per_axis,
            street_budget=self.street_budget,
            min_leaf_size=self.min_leaf_size,
            do_rooms=self.do_rooms,
            do_multi_level=self.do_multi_level,
            do_streets=self.do_streets,
            show_probes=self.show_probes,
            clear_previous=self.clear_previous,
            preview_only=self.preview_only,
        )
        if res["total"] == 0:
            self.report({"WARNING"}, "No suitable rooms/streets found for Auto-Hints.")
            return {"CANCELLED"}
        if self.preview_only:
            self.report(
                {"INFO"},
                f"3D Hint Preview: {res['total']} planes "
                f"({res['rooms']} rooms / {res['room_cuts']} cuts, {res['levels']} levels, {res['street_cuts']} streets). "
                f"Use 'Apply Hint Preview' to create brushes.",
            )
        else:
            self.report(
                {"INFO"},
                f"Created {res['total']} HINT/SKIP brushes: "
                f"{res['rooms']} rooms ({res['room_cuts']} cuts), "
                f"{res['levels']} multi-level layers, {res['street_cuts']} street cuts.",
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
        res = apply_hint_plan(context, plan=_LAST_HINT_PLAN, show_probes=bool(_PROBE_POINTS), clear_previous=True)
        self.report(
            {"INFO"},
            f"Applied Hint Preview -> created {res['total']} HINT/SKIP brushes "
            f"({res['rooms']} rooms / {res['room_cuts']} cuts, {res['levels']} levels, {res['street_cuts']} streets).",
        )
        return {"FINISHED"}


class HAMMERPP_OT_clear_auto_hints(bpy.types.Operator):
    """Remove all generated Smart Auto-Hint brushes, 3D Hint Preview & Visibility Probes."""
    bl_idname = "hammerpp.clear_auto_hints"
    bl_label = "Clear Auto-Hints & Preview"
    bl_description = "Delete all generated Smart Auto-Hint (HINT/SKIP) brushes and clear 3D Hint Preview / Probes"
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
    _remove_probe_draw_handler()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
