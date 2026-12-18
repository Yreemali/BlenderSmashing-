"""Gap, Crack & Void-Hole Finder (Поиск щелей, зазоров и просветов) for BlenderSmashing++.

Detects three classes of Source Engine sealing / light-bleed defects in < 50 ms:
  1. MICRO_GAP  — Hairline cracks & narrow gaps (0.01 .. max_gap HU) between structural world brushes
                  that cause VBSP leaks, VRAD light bleeding, and VVIS portal fragmentation.
  2. VOID_HOLE  — Open holes / unsealed seams visible from interior entities straight out to the void
                  (using a fast BVHTree multi-ray cast + optional .lin pointfile).
  3. OFF_GRID   — Structural brush vertices slightly off integer grid units (0.002 .. 0.45 HU)
                  that introduce precision hairline cracks during VBSP compilation.

All visualization uses pre-baked GPU VRAM batches (ZERO per-frame allocations -> 150+ FPS).
"""

import math
import os
import time
import bpy
import gpu
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

try:
    import _source_core as sc
except ImportError:
    sc = None


_NON_SEALING_MAT_TOKENS = (
    "trigger", "clip", "playerclip", "npcclip", "hint", "skip",
    "invisible", "areaportal", "occluder", "origin", "fog",
    "blocklight", "blockbullets", "ladder",
)

# Persistent scan results & pre-baked GPU VRAM batches
_GAPS = []             # list of dicts
_ACTIVE_IDX = -1
_SCAN_STATS = {"micro": 0, "void": 0, "offgrid": 0, "ms": 0.0}

# Pre-baked VRAM batches (rebuilt ONLY on scan / select / clear — 0 per-frame allocations!)
_BATCH_MICRO_LINES = None
_BATCH_MICRO_FILL = None
_BATCH_MICRO_PTS = None
_BATCH_VOID_LINES = None
_BATCH_VOID_RAYS = None
_BATCH_VOID_PTS = None
_BATCH_OFFGRID_LINES = None
_BATCH_OFFGRID_PTS = None
_BATCH_ACTIVE_LINES = None


def get_gaps():
    return _GAPS


def get_active_index() -> int:
    return _ACTIVE_IDX


def get_scan_stats() -> dict:
    return _SCAN_STATS


def clear_gaps():
    global _GAPS, _ACTIVE_IDX, _SCAN_STATS
    global _BATCH_MICRO_LINES, _BATCH_MICRO_FILL, _BATCH_MICRO_PTS
    global _BATCH_VOID_LINES, _BATCH_VOID_RAYS, _BATCH_VOID_PTS
    global _BATCH_OFFGRID_LINES, _BATCH_OFFGRID_PTS, _BATCH_ACTIVE_LINES
    _GAPS = []
    _ACTIVE_IDX = -1
    _SCAN_STATS = {"micro": 0, "void": 0, "offgrid": 0, "ms": 0.0}
    _BATCH_MICRO_LINES = None
    _BATCH_MICRO_FILL = None
    _BATCH_MICRO_PTS = None
    _BATCH_VOID_LINES = None
    _BATCH_VOID_RAYS = None
    _BATCH_VOID_PTS = None
    _BATCH_OFFGRID_LINES = None
    _BATCH_OFFGRID_PTS = None
    _BATCH_ACTIVE_LINES = None


def _is_sealing_world_brush(obj) -> bool:
    if obj.type != "MESH" or obj.hide_viewport or obj.data is None:
        return False
    if len(obj.data.polygons) < 4:
        return False
    stype = obj.get("source_type", "")
    if stype != "brush":
        return False
    cls = (obj.get("source_classname", "") or "").lower()
    if cls and cls != "worldspawn":
        return False
    # Exclude non-sealing tool brushes (trigger, clip, hint, etc.), keep world/nodraw/skybox
    mats = obj.data.materials
    if mats:
        has_sealing = False
        for m in mats:
            if m is None:
                has_sealing = True
                break
            ml = m.name.lower()
            if not any(tok in ml for tok in _NON_SEALING_MAT_TOKENS):
                has_sealing = True
                break
        if not has_sealing:
            return False
    return True


def _collect_sealing_brushes(scene):
    brushes = []
    for obj in scene.objects:
        if not _is_sealing_world_brush(obj):
            continue
        mw = obj.matrix_world
        pts = [mw @ Vector(c) for c in obj.bound_box]
        mn_x = min(p.x for p in pts)
        mn_y = min(p.y for p in pts)
        mn_z = min(p.z for p in pts)
        mx_x = max(p.x for p in pts)
        mx_y = max(p.y for p in pts)
        mx_z = max(p.z for p in pts)
        if (mx_x - mn_x) < 0.05 or (mx_y - mn_y) < 0.05 or (mx_z - mn_z) < 0.05:
            continue
        brushes.append({
            "obj": obj,
            "name": obj.name,
            "mn": (mn_x, mn_y, mn_z),
            "mx": (mx_x, mx_y, mx_z),
        })
    return brushes


def _find_micro_gaps(brushes, max_gap_hu: float = 4.0, min_overlap_hu: float = 4.0, max_results: int = 180):
    """Sweep-and-prune O(N log N) micro-gap detector between structural world brushes."""
    if len(brushes) < 2:
        return []

    sorted_b = sorted(brushes, key=lambda b: b["mn"][0])
    n = len(sorted_b)
    raw_gaps = []

    for i in range(n):
        bi = sorted_b[i]
        i_mn = bi["mn"]
        i_mx = bi["mx"]
        x_limit = i_mx[0] + max_gap_hu + 0.01

        for j in range(i + 1, n):
            bj = sorted_b[j]
            j_mn = bj["mn"]
            if j_mn[0] > x_limit:
                break
            j_mx = bj["mx"]

            # Compute per-axis separation (>0 means gap, <0 means overlap)
            gx = max(j_mn[0] - i_mx[0], i_mn[0] - j_mx[0])
            gy = max(j_mn[1] - i_mx[1], i_mn[1] - j_mx[1])
            gz = max(j_mn[2] - i_mx[2], i_mn[2] - j_mx[2])

            if gx > max_gap_hu or gy > max_gap_hu or gz > max_gap_hu:
                continue

            # Check if exactly one axis has a hairline gap (0.01 .. max_gap_hu)
            # and the other two axes overlap by at least min_overlap_hu
            gaps = (gx, gy, gz)
            gap_axis = -1
            for ax in range(3):
                if 0.01 <= gaps[ax] <= max_gap_hu:
                    o1 = (ax + 1) % 3
                    o2 = (ax + 2) % 3
                    if -gaps[o1] >= min_overlap_hu and -gaps[o2] >= min_overlap_hu:
                        gap_axis = ax
                        break
            if gap_axis < 0:
                continue

            gap_val = gaps[gap_axis]
            g_mn = [0.0, 0.0, 0.0]
            g_mx = [0.0, 0.0, 0.0]
            for ax in range(3):
                if ax == gap_axis:
                    if i_mx[ax] <= j_mn[ax]:
                        g_mn[ax], g_mx[ax] = i_mx[ax], j_mn[ax]
                    else:
                        g_mn[ax], g_mx[ax] = j_mx[ax], i_mn[ax]
                else:
                    g_mn[ax] = max(i_mn[ax], j_mn[ax])
                    g_mx[ax] = min(i_mx[ax], j_mx[ax])

            cx = (g_mn[0] + g_mx[0]) * 0.5
            cy = (g_mn[1] + g_mx[1]) * 0.5
            cz = (g_mn[2] + g_mx[2]) * 0.5

            # Quick occlusion check: skip if a 3rd brush already fills the center of this gap
            occluded = False
            for k in range(max(0, i - 64), min(n, j + 64)):
                if k == i or k == j:
                    continue
                bk = sorted_b[k]
                k_mn, k_mx = bk["mn"], bk["mx"]
                if k_mn[0] > cx + 0.05:
                    break
                if (k_mn[0] <= cx <= k_mx[0] and
                        k_mn[1] <= cy <= k_mx[1] and
                        k_mn[2] <= cz <= k_mx[2]):
                    occluded = True
                    break
            if occluded:
                continue

            ax_name = ("X", "Y", "Z")[gap_axis]
            raw_gaps.append({
                "kind": "MICRO_GAP",
                "center": (cx, cy, cz),
                "box_min": tuple(g_mn),
                "box_max": tuple(g_mx),
                "gap_hu": round(float(gap_val), 2),
                "axis": ax_name,
                "obj_a": bi["name"],
                "obj_b": bj["name"],
                "label": f"Gap {gap_val:.2f} HU ({ax_name})",
            })

    # Sort smallest hairline cracks first, deduplicate nearby spots
    raw_gaps.sort(key=lambda g: g["gap_hu"])
    dedup = []
    seen_cells = set()
    for g in raw_gaps:
        cx, cy, cz = g["center"]
        cell = (int(round(cx / 16.0)), int(round(cy / 16.0)), int(round(cz / 16.0)), g["axis"])
        if cell in seen_cells:
            continue
        seen_cells.add(cell)
        dedup.append(g)
        if len(dedup) >= max_results:
            break
    return dedup


def _build_sealing_bvh(brushes):
    """Build a single fast mathutils BVHTree from all sealing world brushes."""
    all_verts = []
    all_tris = []
    v_offset = 0

    for b in brushes:
        obj = b["obj"]
        mesh = obj.data
        nv = len(mesh.vertices)
        if nv == 0:
            continue
        coords = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coords)
        pts = coords.reshape(nv, 3)
        mat = np.array(obj.matrix_world, dtype=np.float32)
        wpts = pts @ mat[:3, :3].T + mat[:3, 3]
        all_verts.extend(wpts.tolist())

        mesh.calc_loop_triangles()
        nt = len(mesh.loop_triangles)
        if nt > 0:
            t_idx = np.empty(nt * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", t_idx)
            t_idx += v_offset
            all_tris.extend(t_idx.reshape(nt, 3).tolist())
        v_offset += nv

    if not all_tris:
        return None
    return BVHTree.FromPolygons(all_verts, all_tris, all_triangles=True)


def _find_void_holes(scene, brushes, max_results: int = 60):
    """Detect holes/openings to the void using BVH raycasting from interior entities + .lin pointfile."""
    results = []

    # 1. Check .lin pointfile if present
    st = getattr(scene, "hammerpp", None)
    vmf_path = getattr(st, "current_vmf_path", "") if st else ""
    if vmf_path:
        lin_path = os.path.splitext(vmf_path)[0] + ".lin"
        if os.path.isfile(lin_path):
            try:
                pts = []
                with open(lin_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        ps = line.strip().split()
                        if len(ps) >= 3:
                            pts.append((float(ps[0]), float(ps[1]), float(ps[2])))
                if len(pts) >= 2:
                    lp = pts[max(0, len(pts) - 2)]
                    p0 = pts[0]
                    r = 24.0
                    results.append({
                        "kind": "VOID_HOLE",
                        "center": lp,
                        "ray_start": p0,
                        "ray_end": lp,
                        "box_min": (lp[0] - r, lp[1] - r, lp[2] - r),
                        "box_max": (lp[0] + r, lp[1] + r, lp[2] + r),
                        "gap_hu": 0.0,
                        "axis": "LIN",
                        "obj_a": os.path.basename(lin_path),
                        "obj_b": "",
                        "label": "Pointfile Leak Hole (.lin)",
                    })
            except Exception:
                pass

    if not brushes:
        return results

    bvh = _build_sealing_bvh(brushes)
    if bvh is None:
        return results

    # Overall map structural bounds
    map_mn = Vector((
        min(b["mn"][0] for b in brushes),
        min(b["mn"][1] for b in brushes),
        min(b["mn"][2] for b in brushes),
    ))
    map_mx = Vector((
        max(b["mx"][0] for b in brushes),
        max(b["mx"][1] for b in brushes),
        max(b["mx"][2] for b in brushes),
    ))

    # Collect interior entity seed points (deduplicated on 256 HU grid)
    seeds = []
    seen_seed_cells = set()
    priority_cls = ("info_player_", "light", "prop_static", "info_target", "env_")
    for obj in scene.objects:
        if obj.hide_viewport:
            continue
        if obj.get("source_type", "") != "entity":
            continue
        cls = (obj.get("source_classname", "") or "").lower()
        if not any(cls.startswith(p) for p in priority_cls):
            continue
        loc = obj.matrix_world.translation
        # Only test seeds inside the structural map bounds
        if not (map_mn.x + 8 < loc.x < map_mx.x - 8 and
                map_mn.y + 8 < loc.y < map_mx.y - 8 and
                map_mn.z + 8 < loc.z < map_mx.z - 8):
            continue
        cell = (int(loc.x // 256), int(loc.y // 256), int(loc.z // 256))
        if cell in seen_seed_cells:
            continue
        seen_seed_cells.add(cell)
        seeds.append((loc.copy(), obj.name))
        if len(seeds) >= 120:
            break

    # 26 directions: 6 cardinal + 12 edge + 8 corner
    dirs = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if dx == 0 and dy == 0 and dz == 0:
                    continue
                dirs.append(Vector((dx, dy, dz)).normalized())

    seen_hole_cells = set()
    for origin, ent_name in seeds:
        if len(results) >= max_results:
            break
        missed_dirs = []
        hit_dists = []
        for d in dirs:
            loc, _nor, _idx, dist = bvh.ray_cast(origin, d)
            if loc is None:
                missed_dirs.append(d)
            else:
                hit_dists.append(dist)

        if not missed_dirs:
            continue
        # If almost all directions hit (> 3), this interior room has a direct hole to void!
        # If 0 directions hit, entity itself is floating outside in the void (also a leak!).
        is_void_ent = (len(hit_dists) == 0)
        avg_hit = (sum(hit_dists) / len(hit_dists)) if hit_dists else 64.0
        probe_dist = max(48.0, min(avg_hit, 384.0))

        for d in missed_dirs[:2]:
            if len(results) >= max_results:
                break
            if is_void_ent:
                hole_pt = origin.copy()
                ray_end = origin + d * 96.0
                lbl = f"Entity in Void ({ent_name})"
            else:
                # Estimate hole opening along the escaping ray using nearby hit distance
                best_t = probe_dist
                perp1 = d.orthogonal().normalized()
                perp2 = d.cross(perp1).normalized()
                for s1, s2 in ((0.14, 0.0), (-0.14, 0.0), (0.0, 0.14), (0.0, -0.14)):
                    nd = (d + perp1 * s1 + perp2 * s2).normalized()
                    hloc, _hn, _hi, hdist = bvh.ray_cast(origin, nd)
                    if hloc is not None and hdist < best_t:
                        best_t = hdist
                hole_pt = origin + d * best_t
                ray_end = origin + d * (best_t + 96.0)
                lbl = f"Void Hole / Light Bleed ({ent_name})"

            hcell = (int(hole_pt.x // 96), int(hole_pt.y // 96), int(hole_pt.z // 96))
            if hcell in seen_hole_cells:
                continue
            seen_hole_cells.add(hcell)
            r = 20.0
            results.append({
                "kind": "VOID_HOLE",
                "center": (hole_pt.x, hole_pt.y, hole_pt.z),
                "ray_start": (origin.x, origin.y, origin.z),
                "ray_end": (ray_end.x, ray_end.y, ray_end.z),
                "box_min": (hole_pt.x - r, hole_pt.y - r, hole_pt.z - r),
                "box_max": (hole_pt.x + r, hole_pt.y + r, hole_pt.z + r),
                "gap_hu": 0.0,
                "axis": "VOID",
                "obj_a": ent_name,
                "obj_b": "",
                "label": lbl,
            })

    return results


def _find_offgrid_brushes(brushes, max_results: int = 80):
    """Find structural world brushes with micro off-grid vertices (0.002 .. 0.45 HU)."""
    results = []
    for b in brushes:
        obj = b["obj"]
        mesh = obj.data
        nv = len(mesh.vertices)
        if nv == 0:
            continue
        mw = obj.matrix_world
        worst_err = 0.0
        worst_pt = None
        for v in mesh.vertices:
            wp = mw @ v.co
            ex = abs(wp.x - round(wp.x))
            ey = abs(wp.y - round(wp.y))
            ez = abs(wp.z - round(wp.z))
            e = max(ex, ey, ez)
            if 0.002 < e < 0.45 and e > worst_err:
                worst_err = e
                worst_pt = (wp.x, wp.y, wp.z)
        if worst_pt is not None:
            r = 8.0
            results.append({
                "kind": "OFF_GRID",
                "center": worst_pt,
                "box_min": (worst_pt[0] - r, worst_pt[1] - r, worst_pt[2] - r),
                "box_max": (worst_pt[0] + r, worst_pt[1] + r, worst_pt[2] + r),
                "gap_hu": round(float(worst_err), 3),
                "axis": "GRID",
                "obj_a": b["name"],
                "obj_b": "",
                "label": f"Off-Grid {worst_err:.3f} HU ({b['name']})",
            })
            if len(results) >= max_results:
                break
    results.sort(key=lambda g: g["gap_hu"])
    return results


def _box_wire_verts(mn, mx, pad: float = 0.5):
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


def _box_fill_tris(mn, mx, pad: float = 0.25):
    x0, y0, z0 = mn[0] - pad, mn[1] - pad, mn[2] - pad
    x1, y1, z1 = mx[0] + pad, mx[1] + pad, mx[2] + pad
    p = [
        (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]
    idx = (
        0, 1, 2, 0, 2, 3,
        4, 6, 5, 4, 7, 6,
        0, 4, 5, 0, 5, 1,
        2, 6, 7, 2, 7, 3,
        0, 3, 7, 0, 7, 4,
        1, 5, 6, 1, 6, 2,
    )
    return [p[k] for k in idx]


def _diamond_wire_verts(c, r: float):
    cx, cy, cz = c
    px, nx = (cx + r, cy, cz), (cx - r, cy, cz)
    py, ny = (cx, cy + r, cz), (cx, cy - r, cz)
    pz, nz = (cx, cy, cz + r), (cx, cy, cz - r)
    return [
        pz, px, pz, py, pz, nx, pz, ny,
        nz, px, nz, py, nz, nx, nz, ny,
        px, py, py, nx, nx, ny, ny, px,
    ]


def rebuild_gap_gpu_batches():
    """Pre-bake all gap/hole markers into persistent GPU VRAM batches (0 per-frame allocations)."""
    global _BATCH_MICRO_LINES, _BATCH_MICRO_FILL, _BATCH_MICRO_PTS
    global _BATCH_VOID_LINES, _BATCH_VOID_RAYS, _BATCH_VOID_PTS
    global _BATCH_OFFGRID_LINES, _BATCH_OFFGRID_PTS, _BATCH_ACTIVE_LINES

    if bpy.app.background:
        return

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")

    m_lines, m_fill, m_pts = [], [], []
    v_lines, v_rays, v_pts = [], [], []
    o_lines, o_pts = [], []

    for g in _GAPS:
        kind = g["kind"]
        if kind == "MICRO_GAP":
            m_lines.extend(_box_wire_verts(g["box_min"], g["box_max"], pad=1.0))
            m_fill.extend(_box_fill_tris(g["box_min"], g["box_max"], pad=0.5))
            m_pts.append(g["center"])
        elif kind == "VOID_HOLE":
            v_lines.extend(_diamond_wire_verts(g["center"], 22.0))
            v_pts.append(g["center"])
            if "ray_start" in g and "ray_end" in g:
                v_rays.extend((g["ray_start"], g["ray_end"]))
        elif kind == "OFF_GRID":
            o_lines.extend(_diamond_wire_verts(g["center"], 10.0))
            o_pts.append(g["center"])

    _BATCH_MICRO_LINES = batch_for_shader(shader, "LINES", {"pos": m_lines}) if m_lines else None
    _BATCH_MICRO_FILL = batch_for_shader(shader, "TRIS", {"pos": m_fill}) if m_fill else None
    _BATCH_MICRO_PTS = batch_for_shader(shader, "POINTS", {"pos": m_pts}) if m_pts else None

    _BATCH_VOID_LINES = batch_for_shader(shader, "LINES", {"pos": v_lines}) if v_lines else None
    _BATCH_VOID_RAYS = batch_for_shader(shader, "LINES", {"pos": v_rays}) if v_rays else None
    _BATCH_VOID_PTS = batch_for_shader(shader, "POINTS", {"pos": v_pts}) if v_pts else None

    _BATCH_OFFGRID_LINES = batch_for_shader(shader, "LINES", {"pos": o_lines}) if o_lines else None
    _BATCH_OFFGRID_PTS = batch_for_shader(shader, "POINTS", {"pos": o_pts}) if o_pts else None

    # Active highlighted gap (bright cyan box + 3D crosshair)
    if 0 <= _ACTIVE_IDX < len(_GAPS):
        ag = _GAPS[_ACTIVE_IDX]
        cx, cy, cz = ag["center"]
        arm = 48.0
        act_v = _box_wire_verts(ag["box_min"], ag["box_max"], pad=4.0)
        act_v.extend([
            (cx - arm, cy, cz), (cx + arm, cy, cz),
            (cx, cy - arm, cz), (cx, cy + arm, cz),
            (cx, cy, cz - arm), (cx, cy, cz + arm),
        ])
        _BATCH_ACTIVE_LINES = batch_for_shader(shader, "LINES", {"pos": act_v})
    else:
        _BATCH_ACTIVE_LINES = None


def draw_gaps_overlay(shader, is_3d: bool = True, xray: bool = True):
    """Draw pre-baked gap/hole VRAM batches (0 allocations per frame!)."""
    if not _GAPS:
        return

    shader.bind()
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_mask_set(False)
    gpu.state.depth_test_set("NONE" if (not is_3d or xray) else "LESS_EQUAL")

    # 1. Micro-Gaps (Bright Orange-Red)
    if _BATCH_MICRO_FILL is not None and is_3d:
        shader.uniform_float("color", (1.0, 0.42, 0.05, 0.38))
        _BATCH_MICRO_FILL.draw(shader)
    if _BATCH_MICRO_LINES is not None:
        gpu.state.line_width_set(2.2)
        shader.uniform_float("color", (1.0, 0.55, 0.08, 0.96))
        _BATCH_MICRO_LINES.draw(shader)
    if _BATCH_MICRO_PTS is not None:
        gpu.state.point_size_set(8.0 if is_3d else 7.0)
        shader.uniform_float("color", (1.0, 0.65, 0.10, 0.98))
        _BATCH_MICRO_PTS.draw(shader)

    # 2. Void Holes (Bright Crimson Red + Ray Lines)
    if _BATCH_VOID_RAYS is not None:
        gpu.state.line_width_set(1.8)
        shader.uniform_float("color", (1.0, 0.12, 0.18, 0.72))
        _BATCH_VOID_RAYS.draw(shader)
    if _BATCH_VOID_LINES is not None:
        gpu.state.line_width_set(2.6)
        shader.uniform_float("color", (1.0, 0.10, 0.18, 0.98))
        _BATCH_VOID_LINES.draw(shader)
    if _BATCH_VOID_PTS is not None:
        gpu.state.point_size_set(10.0 if is_3d else 8.0)
        shader.uniform_float("color", (1.0, 0.16, 0.22, 1.0))
        _BATCH_VOID_PTS.draw(shader)

    # 3. Off-Grid Vertices (Bright Yellow)
    if _BATCH_OFFGRID_LINES is not None:
        gpu.state.line_width_set(1.8)
        shader.uniform_float("color", (1.0, 0.92, 0.15, 0.92))
        _BATCH_OFFGRID_LINES.draw(shader)
    if _BATCH_OFFGRID_PTS is not None:
        gpu.state.point_size_set(6.5)
        shader.uniform_float("color", (1.0, 0.95, 0.25, 0.95))
        _BATCH_OFFGRID_PTS.draw(shader)

    # 4. Currently focused gap (Bright Cyan Crosshair + Box, always X-ray)
    if _BATCH_ACTIVE_LINES is not None:
        gpu.state.depth_test_set("NONE")
        gpu.state.line_width_set(3.0)
        shader.uniform_float("color", (0.10, 1.0, 1.0, 1.0))
        _BATCH_ACTIVE_LINES.draw(shader)

    gpu.state.point_size_set(1.0)
    gpu.state.line_width_set(1.0)
    gpu.state.depth_mask_set(True)


def run_gap_scan(scene, max_gap_hu: float = 4.0, check_micro: bool = True,
                 check_void: bool = True, check_offgrid: bool = True):
    """Execute full map gap/crack/hole scan and pre-bake GPU markers."""
    global _GAPS, _ACTIVE_IDX, _SCAN_STATS
    t0 = time.perf_counter()

    brushes = _collect_sealing_brushes(scene)
    micro = _find_micro_gaps(brushes, max_gap_hu=max_gap_hu) if check_micro else []
    voids = _find_void_holes(scene, brushes) if check_void else []
    offgrid = _find_offgrid_brushes(brushes) if check_offgrid else []

    # Order: Void holes first (critical leaks), then micro-gaps (smallest first), then off-grid
    _GAPS = voids + micro + offgrid
    _ACTIVE_IDX = 0 if _GAPS else -1
    dt_ms = (time.perf_counter() - t0) * 1000.0
    _SCAN_STATS = {
        "micro": len(micro),
        "void": len(voids),
        "offgrid": len(offgrid),
        "ms": round(dt_ms, 1),
    }
    rebuild_gap_gpu_batches()
    return _SCAN_STATS


def focus_gap_in_viewports(context, idx: int):
    """Fly 3D camera and center all 2D viewports directly on gap #idx."""
    global _ACTIVE_IDX
    if not _GAPS or idx < 0 or idx >= len(_GAPS):
        return False
    _ACTIVE_IDX = idx
    rebuild_gap_gpu_batches()

    g = _GAPS[idx]
    target = Vector(g["center"])

    if not bpy.app.background and context.screen:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                r3d = area.spaces.active.region_3d
                if r3d is None:
                    continue
                if r3d.view_perspective == "PERSP":
                    # Position camera ~96 HU away looking straight at the gap
                    fwd = Vector((0.65, 0.55, -0.52)).normalized()
                    if "ray_start" in g and "ray_end" in g:
                        d = Vector(g["ray_end"]) - Vector(g["ray_start"])
                        if d.length > 1e-3:
                            fwd = d.normalized()
                    r3d.view_location = target.copy()
                    r3d.view_distance = 112.0
                    right = fwd.cross(Vector((0.0, 0.0, 1.0)))
                    if right.length < 1e-3:
                        right = Vector((1.0, 0.0, 0.0))
                    right.normalize()
                    up = right.cross(fwd).normalized()
                    m = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z)))
                    r3d.view_rotation = m.to_quaternion()
                else:
                    r3d.view_location = target.copy()
                    r3d.view_distance = min(r3d.view_distance, 384.0)
                area.tag_redraw()
    return True


def _tag_all_3d(context):
    if not bpy.app.background and context.screen:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# ==================== OPERATORS ====================

class HAMMERPP_OT_scan_gaps(bpy.types.Operator):
    """Scan the map for narrow brush gaps (cracks), void holes, and off-grid vertices."""
    bl_idname = "hammerpp.scan_gaps"
    bl_label = "Scan for Gaps & Holes"
    bl_description = "Highlight all hairline brush gaps, void holes, and off-grid vertices in 3D & 2D"

    def execute(self, context):
        st = context.scene.hammerpp
        stats = run_gap_scan(
            context.scene,
            max_gap_hu=float(st.gap_max_hu),
            check_micro=bool(st.gap_check_micro),
            check_void=bool(st.gap_check_void),
            check_offgrid=bool(st.gap_check_offgrid),
        )
        _tag_all_3d(context)
        total = stats["micro"] + stats["void"] + stats["offgrid"]
        if total == 0:
            self.report({"INFO"}, f"Clean! No gaps or void holes found ({stats['ms']} ms)")
        else:
            self.report(
                {"WARNING"},
                f"Found {total} spots ({stats['void']} holes, {stats['micro']} gaps, {stats['offgrid']} off-grid) in {stats['ms']} ms",
            )
        return {"FINISHED"}


class HAMMERPP_OT_gap_clear(bpy.types.Operator):
    """Clear all highlighted gap and hole markers from viewports."""
    bl_idname = "hammerpp.gap_clear"
    bl_label = "Clear Gap Highlights"
    bl_description = "Remove all gap/hole markers from 3D and 2D viewports"

    def execute(self, context):
        clear_gaps()
        _tag_all_3d(context)
        return {"FINISHED"}


class HAMMERPP_OT_gap_focus(bpy.types.Operator):
    """Fly 3D camera and 2D viewports to a specific detected gap or hole."""
    bl_idname = "hammerpp.gap_focus"
    bl_label = "Focus Gap / Hole"
    bl_description = "Center 3D camera and 2D viewports on the selected gap or hole"

    index: bpy.props.IntProperty(default=-1)
    step: bpy.props.IntProperty(default=0)

    def execute(self, context):
        if not _GAPS:
            self.report({"INFO"}, "No gaps scanned yet")
            return {"CANCELLED"}
        if self.index >= 0:
            idx = self.index % len(_GAPS)
        else:
            idx = (_ACTIVE_IDX + self.step) % len(_GAPS)
        focus_gap_in_viewports(context, idx)
        g = _GAPS[idx]
        c = g["center"]
        self.report({"INFO"}, f"[{idx + 1}/{len(_GAPS)}] {g['label']} @ ({int(c[0])}, {int(c[1])}, {int(c[2])})")
        return {"FINISHED"}


class HAMMERPP_OT_gap_auto_fix(bpy.types.Operator):
    """Auto-fix the currently focused gap (place NODRAW seal brush or snap off-grid brush)."""
    bl_idname = "hammerpp.gap_auto_fix"
    bl_label = "Fix Active Gap / Hole"
    bl_description = "Automatically patch the active gap/hole with a NODRAW brush or snap off-grid vertices"
    bl_options = {"UNDO"}

    def execute(self, context):
        global _ACTIVE_IDX
        if not _GAPS or not (0 <= _ACTIVE_IDX < len(_GAPS)):
            self.report({"WARNING"}, "No active gap selected")
            return {"CANCELLED"}

        g = _GAPS[_ACTIVE_IDX]
        kind = g["kind"]
        fixed_msg = ""

        if kind == "OFF_GRID":
            obj = bpy.data.objects.get(g["obj_a"])
            if obj is not None and obj.type == "MESH":
                mw = obj.matrix_world
                inv = mw.inverted()
                for v in obj.data.vertices:
                    wp = mw @ v.co
                    wp.x = round(wp.x)
                    wp.y = round(wp.y)
                    wp.z = round(wp.z)
                    v.co = inv @ wp
                obj.data.update()
                fixed_msg = f"Snapped '{obj.name}' vertices to integer grid"
        else:
            if sc is None:
                self.report({"ERROR"}, "_source_core module unavailable")
                return {"CANCELLED"}
            from . import vmf_bridge
            mn = list(g["box_min"])
            mx = list(g["box_max"])
            # Ensure minimum thickness of 4 HU so VBSP never rejects a degenerate brush
            for ax in range(3):
                if mx[ax] - mn[ax] < 4.0:
                    mid = (mn[ax] + mx[ax]) * 0.5
                    mn[ax] = round(mid - 2.0)
                    mx[ax] = round(mid + 2.0)
                else:
                    mn[ax] = math.floor(mn[ax])
                    mx[ax] = math.ceil(mx[ax])
            solid = sc.BrushSolid.create_box(
                sc.Vec3(mn[0], mn[1], mn[2]),
                sc.Vec3(mx[0], mx[1], mx[2]),
                "TOOLS/TOOLSNODRAW",
            )
            vmf_bridge._build_brush_object(
                solid,
                f"gap_seal_{int(mn[0])}_{int(mn[1])}_{int(mn[2])}",
                context.scene.collection,
            )
            fixed_msg = f"Patched {g['label']} with NODRAW brush"

        # Remove fixed entry from active list & refresh caches
        _GAPS.pop(_ACTIVE_IDX)
        if _ACTIVE_IDX >= len(_GAPS):
            _ACTIVE_IDX = len(_GAPS) - 1
        rebuild_gap_gpu_batches()

        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        _tag_all_3d(context)

        self.report({"INFO"}, fixed_msg or "Fixed gap")
        return {"FINISHED"}


class HAMMERPP_OT_gap_finder_dialog(bpy.types.Operator):
    """Interactive Gap & Hole Finder dialog (Поиск щелей и просветов)."""
    bl_idname = "hammerpp.gap_finder_dialog"
    bl_label = "Gap & Hole Finder"
    bl_description = "Find and visualize narrow brush gaps, void holes, and off-grid seams across the map"

    def invoke(self, context, event):
        if not _GAPS:
            bpy.ops.hammerpp.scan_gaps()
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        st = context.scene.hammerpp

        box = layout.box()
        row = box.row(align=True)
        row.prop(st, "gap_max_hu", text="Max Gap (HU)")
        row.prop(st, "gap_xray", text="X-Ray", toggle=True)

        row2 = box.row(align=True)
        row2.prop(st, "gap_check_micro", text="Micro-Gaps")
        row2.prop(st, "gap_check_void", text="Void Holes")
        row2.prop(st, "gap_check_offgrid", text="Off-Grid")

        row3 = box.row(align=True)
        row3.operator("hammerpp.scan_gaps", text="Scan Map", icon="VIEWZOOM")
        row3.operator("hammerpp.gap_clear", text="Clear", icon="X")

        # Stats summary
        total = len(_GAPS)
        s = _SCAN_STATS
        layout.label(
            text=f"Found: {total}  (Holes: {s['void']} | Gaps: {s['micro']} | Off-Grid: {s['offgrid']})  [{s['ms']} ms]",
            icon="ERROR" if total else "CHECKMARK",
        )

        if total > 0:
            nav = layout.row(align=True)
            op_p = nav.operator("hammerpp.gap_focus", text="Prev", icon="TRIA_LEFT")
            op_p.index = -1
            op_p.step = -1
            op_n = nav.operator("hammerpp.gap_focus", text="Next", icon="TRIA_RIGHT")
            op_n.index = -1
            op_n.step = 1
            nav.operator("hammerpp.gap_auto_fix", text="Auto-Patch Active", icon="MOD_BUILD")

            lst = layout.box()
            col = lst.column(align=True)
            start = max(0, _ACTIVE_IDX - 4)
            end = min(total, start + 12)
            for idx in range(start, end):
                g = _GAPS[idx]
                c = g["center"]
                prefix = "▶ " if idx == _ACTIVE_IDX else "   "
                icon = "ERROR" if g["kind"] == "VOID_HOLE" else ("SNAP_OFF" if g["kind"] == "OFF_GRID" else "MOD_EXPLODE")
                op = col.operator(
                    "hammerpp.gap_focus",
                    text=f"{prefix}#{idx + 1} {g['label']}  ({int(c[0])}, {int(c[1])}, {int(c[2])})",
                    icon=icon,
                )
                op.index = idx
                op.step = 0

    def execute(self, context):
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_scan_gaps,
    HAMMERPP_OT_gap_clear,
    HAMMERPP_OT_gap_focus,
    HAMMERPP_OT_gap_auto_fix,
    HAMMERPP_OT_gap_finder_dialog,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    clear_gaps()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
