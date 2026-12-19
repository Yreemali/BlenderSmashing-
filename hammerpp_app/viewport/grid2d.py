import math
import time
import bpy
import blf
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

_DRAW_HANDLE_VIEW = None
_DRAW_HANDLE_PIXEL = None
_POINTFILE_PTS = []
_POINTFILE_BATCH = None
_HELPER_CACHE = {"ts": 0.0, "count": -1, "batches": None}
_IO_CACHE = {"ts": 0.0, "count": -1, "batch": None}
_GRID_GPU_CACHE = {}       # role -> (cache_key, [(batch, width, color), ...])
_GRID3D_GPU_CACHE = {"step": -1, "batch": None}

# Live Block Tool preview box in world space: (mins_vec3, maxs_vec3) or None
_BLOCK_PREVIEW_BOX = None
# Live 2D Clipping Tool line: (p0, p1) or None
_CLIP_LINE = None


def set_clip_line(p0, p1):
    global _CLIP_LINE
    _CLIP_LINE = (tuple(p0), tuple(p1))


def clear_clip_line():
    global _CLIP_LINE
    _CLIP_LINE = None


def set_pointfile_points(pts):
    global _POINTFILE_PTS
    _POINTFILE_PTS = [tuple(p) for p in pts]


def clear_pointfile_points():
    global _POINTFILE_PTS
    _POINTFILE_PTS = []


def set_block_preview(mins, maxs):
    global _BLOCK_PREVIEW_BOX
    _BLOCK_PREVIEW_BOX = (tuple(mins), tuple(maxs))


def clear_block_preview():
    global _BLOCK_PREVIEW_BOX
    _BLOCK_PREVIEW_BOX = None


def classify_viewport(r3d):
    if r3d is None or r3d.view_perspective == "PERSP":
        return "camera"
    fwd = r3d.view_rotation @ Vector((0.0, 0.0, -1.0))
    ax, ay, az = abs(fwd.x), abs(fwd.y), abs(fwd.z)
    if az >= ax and az >= ay:
        return "top (x/y)"
    if ay >= ax and ay >= az:
        return "front (x/z)"
    return "side (y/z)"


def _box_wire_lines(mn, mx):
    x0, y0, z0 = mn
    x1, y1, z1 = mx
    return [
        (x0, y0, z0), (x1, y0, z0), (x1, y0, z0), (x1, y1, z0),
        (x1, y1, z0), (x0, y1, z0), (x0, y1, z0), (x0, y0, z0),
        (x0, y0, z1), (x1, y0, z1), (x1, y0, z1), (x1, y1, z1),
        (x1, y1, z1), (x0, y1, z1), (x0, y1, z1), (x0, y0, z1),
        (x0, y0, z0), (x0, y0, z1), (x1, y0, z0), (x1, y0, z1),
        (x1, y1, z0), (x1, y1, z1), (x0, y1, z0), (x0, y1, z1),
    ]


def _octahedron_lines(p, r):
    x, y, z = p
    top, bot = (x, y, z + r), (x, y, z - r)
    n, s, e, w = (x, y + r, z), (x, y - r, z), (x + r, y, z), (x - r, y, z)
    return [
        top, n, top, s, top, e, top, w,
        bot, n, bot, s, bot, e, bot, w,
        n, e, e, s, s, w, w, n,
    ]


def _spot_cone_lines(p, yaw_rad, pitch_rad, length=36.0, rad=14.0):
    cp = math.cos(pitch_rad)
    fwd = Vector((math.cos(yaw_rad) * cp, math.sin(yaw_rad) * cp, -math.sin(pitch_rad))).normalized()
    up = Vector((0.0, 0.0, 1.0)) if abs(fwd.z) < 0.95 else Vector((1.0, 0.0, 0.0))
    right = fwd.cross(up).normalized()
    up = right.cross(fwd).normalized()
    tip = Vector(p)
    base = tip + fwd * length
    ring = [base + (right * math.cos(a) + up * math.sin(a)) * rad for a in (0.0, 1.57, 3.14, 4.71)]
    out = []
    for i in range(4):
        out.extend((tuple(tip), tuple(ring[i]), tuple(ring[i]), tuple(ring[(i + 1) % 4])))
    return out


def _get_cached_entity_helper_batches(scene, shader):
    """Build and cache persistent VRAM GPUBatches for all entity helpers (zero per-frame VBO upload)."""
    now = time.monotonic()
    n_objs = len(scene.objects)
    if _HELPER_CACHE["batches"] is not None and _HELPER_CACHE["count"] == n_objs and (now - _HELPER_CACHE["ts"]) < 0.75:
        return _HELPER_CACHE["batches"]
    lines_player = []
    lines_light = []
    lines_cubemap = []
    lines_sound = []
    lines_logic = []
    node_points = []
    for obj in scene.objects:
        if obj.hide_viewport or obj.get("source_type") != "entity":
            continue
        if obj.get("source_has_mdl_mesh", False) or obj.get("source_is_editor_helper", False):
            continue
        p = obj.location
        cls = (obj.get("source_classname", "") or "").lower()
        if cls in ("light_spot", "light_environment"):
            # Authentic Hammer++: draw real directional cone/arrow using entity's actual angles & pitch!
            import json as _json
            try:
                kv = _json.loads(obj.get("source_kv_json", "{}"))
            except Exception:
                kv = {}
            ang_p = (kv.get("angles", "0 0 0") or "0 0 0").split()
            try:
                pitch_deg = float(kv.get("pitch", "") or (ang_p[0] if len(ang_p) >= 1 else "0"))
                yaw_deg = float(ang_p[1]) if len(ang_p) >= 2 else 0.0
            except Exception:
                pitch_deg, yaw_deg = -45.0, 0.0
            pr, yr = math.radians(pitch_deg), math.radians(yaw_deg)
            dx = math.cos(pr) * math.cos(yr)
            dy = math.cos(pr) * math.sin(yr)
            dz = math.sin(pr)
            if cls == "light_spot":
                lines_light.extend(_spot_cone_lines((p.x, p.y, p.z), yr, -pr, length=38.0, rad=14.0))
            else:
                # Sun direction arrow for light_environment
                lines_light.extend([(p.x, p.y, p.z), (p.x + dx * 48.0, p.y + dy * 48.0, p.z + dz * 48.0)])
        elif cls.startswith("info_node"):
            node_points.append((p.x, p.y, p.z))

    line_batches = []
    for verts, col in (
        (lines_player, (0.15, 0.92, 0.25, 0.95)),
        (lines_light, (1.0, 0.90, 0.20, 0.90)),
        (lines_cubemap, (0.45, 0.82, 1.0, 0.85)),
        (lines_sound, (0.20, 0.90, 0.85, 0.80)),
        (lines_logic, (0.65, 0.55, 0.85, 0.65)),
    ):
        if verts:
            line_batches.append((batch_for_shader(shader, "LINES", {"pos": verts}), col))
    pt_batch = batch_for_shader(shader, "POINTS", {"pos": node_points}) if node_points else None
    result = (line_batches, pt_batch)
    _HELPER_CACHE["ts"] = now
    _HELPER_CACHE["count"] = n_objs
    _HELPER_CACHE["batches"] = result
    return result


def _get_cached_io_batch(scene, shader):
    """Build and cache persistent VRAM GPUBatch for entity I/O connection lines."""
    now = time.monotonic()
    n_objs = len(scene.objects)
    if _IO_CACHE["count"] == n_objs and (now - _IO_CACHE["ts"]) < 1.0:
        return _IO_CACHE["batch"]
    import json as _json
    targets_by_name = {}
    for obj in scene.objects:
        kv_s = obj.get("source_kv_json", "")
        if kv_s:
            try:
                tn = _json.loads(kv_s).get("targetname", "")
                if tn:
                    targets_by_name[tn] = tuple(obj.location)
            except Exception:
                pass
    io_verts = []
    for obj in scene.objects:
        cs = obj.get("source_connections_json", "")
        if cs and cs != "[]":
            try:
                for _, val in _json.loads(cs):
                    sep = "\x1b" if "\x1b" in val else ","
                    tname = val.split(sep)[0]
                    if tname in targets_by_name:
                        io_verts.extend((tuple(obj.location), targets_by_name[tname]))
            except Exception:
                pass
    batch = batch_for_shader(shader, "LINES", {"pos": io_verts}) if io_verts else None
    _IO_CACHE["ts"] = now
    _IO_CACHE["count"] = n_objs
    _IO_CACHE["batch"] = batch
    return batch


def _get_cached_2d_grid_batches(role, loc, half_span, eff_step, shader):
    """Build and cache persistent VRAM GPUBatches for 2D Source grid per viewport."""
    if role == "top (x/y)":
        u_c, v_c = loc.x, loc.y
        make_pt = lambda u, v: (u, v, -16380.0)
    elif role == "front (x/z)":
        u_c, v_c = loc.x, loc.z
        make_pt = lambda u, v: (u, 16380.0, v)
    else:
        u_c, v_c = loc.y, loc.z
        make_pt = lambda u, v: (-16380.0, u, v)

    u_min = max(-16384, int(math.floor((u_c - half_span) / eff_step)) * eff_step)
    u_max = min(16384, int(math.ceil((u_c + half_span) / eff_step)) * eff_step)
    v_min = max(-16384, int(math.floor((v_c - half_span) / eff_step)) * eff_step)
    v_max = min(16384, int(math.ceil((v_c + half_span) / eff_step)) * eff_step)
    cache_key = (u_min, u_max, v_min, v_max, eff_step)

    cached = _GRID_GPU_CACHE.get(role)
    if cached is not None and cached[0] == cache_key:
        return cached[1]

    minor_verts = []
    major_verts = []
    super_verts = []
    axis_verts = []
    major_step = max(64, eff_step * 8)

    for u in range(u_min, u_max + 1, eff_step):
        p0, p1 = make_pt(u, v_min), make_pt(u, v_max)
        if u == 0:
            axis_verts.extend((p0, p1))
        elif u % 1024 == 0:
            super_verts.extend((p0, p1))
        elif u % major_step == 0:
            major_verts.extend((p0, p1))
        else:
            minor_verts.extend((p0, p1))

    for v in range(v_min, v_max + 1, eff_step):
        p0, p1 = make_pt(u_min, v), make_pt(u_max, v)
        if v == 0:
            axis_verts.extend((p0, p1))
        elif v % 1024 == 0:
            super_verts.extend((p0, p1))
        elif v % major_step == 0:
            major_verts.extend((p0, p1))
        else:
            minor_verts.extend((p0, p1))

    batches = []
    for verts, width, col in (
        (minor_verts, 1.0, (0.14, 0.14, 0.14, 1.0)),
        (major_verts, 1.0, (0.25, 0.25, 0.27, 1.0)),
        (super_verts, 1.0, (0.42, 0.24, 0.14, 1.0)),
        (axis_verts, 1.5, (0.0, 0.56, 0.56, 1.0)),
    ):
        if verts:
            batches.append((batch_for_shader(shader, "LINES", {"pos": verts}), width, col))

    _GRID_GPU_CACHE[role] = (cache_key, batches)
    return batches


def _draw_2d_and_3d_overlays():
    try:
        _draw_2d_and_3d_overlays_impl()
    except Exception:
        pass
    finally:
        gpu.state.depth_test_set("NONE")
        gpu.state.line_width_set(1.0)
        gpu.state.point_size_set(1.0)
        gpu.state.blend_set("NONE")


def _draw_2d_and_3d_overlays_impl():
    ctx = bpy.context
    r3d = ctx.region_data
    region = ctx.region
    if r3d is None or region is None:
        return

    st = ctx.scene.hammerpp
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")

    role = classify_viewport(r3d)

    # 1. Exact Hammer++ 2D Source Grid (cached GPU VBOs per viewport!)
    if role != "camera" and st.show_grid:
        step = max(1, int(st.grid_size))
        px_per_unit = region.width / max(1.0, r3d.view_distance * 2.0)
        eff_step = step
        while eff_step * px_per_unit < 7.0 and eff_step < 1024:
            eff_step *= 2

        half_span = max(2048.0, r3d.view_distance * 1.65)
        for batch, width, col in _get_cached_2d_grid_batches(role, r3d.view_location, half_span, eff_step, shader):
            gpu.state.line_width_set(width)
            shader.bind()
            shader.uniform_float("color", col)
            batch.draw(shader)

    # 1a. GPU-Batched 2D Scene Wireframe (all brushes/disps/props in <= 7 VRAM draw calls!)
    if role != "camera" and st.gpu_2d_batched:
        from . import gpu_2d_renderer
        gpu_2d_renderer.draw_gpu_2d_scene_wireframe(ctx, shader)

    # 1b. Optional 3D Floor Grid (cached GPU VBO)
    if role == "camera" and st.show_3d_grid:
        step = max(16, int(st.grid_size))
        if _GRID3D_GPU_CACHE["step"] != step or _GRID3D_GPU_CACHE["batch"] is None:
            grid_3d = []
            span = 2048
            for c in range(-span, span + 1, step):
                grid_3d.extend(((c, -span, 0.0), (c, span, 0.0), (-span, c, 0.0), (span, c, 0.0)))
            _GRID3D_GPU_CACHE["step"] = step
            _GRID3D_GPU_CACHE["batch"] = batch_for_shader(shader, "LINES", {"pos": grid_3d})
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.line_width_set(1.0)
        shader.bind()
        shader.uniform_float("color", (0.28, 0.28, 0.30, 0.55))
        _GRID3D_GPU_CACHE["batch"].draw(shader)

    # 2. Class-Specific Source Entity Helpers (persistent VRAM GPUBatches)
    hide_helpers_in_preview = (
        role == "camera" and st.viewport_3d_mode == "LIGHTING_PREVIEW" and st.preview_hide_toolbrushes
    )
    if st.show_helpers and not hide_helpers_in_preview:
        gpu.state.depth_test_set("LESS_EQUAL" if role == "camera" else "NONE")
        line_batches, pt_batch = _get_cached_entity_helper_batches(ctx.scene, shader)

        gpu.state.line_width_set(1.3)
        for batch, col in line_batches:
            shader.bind()
            shader.uniform_float("color", col)
            batch.draw(shader)

        if pt_batch is not None:
            gpu.state.point_size_set(4.0)
            shader.bind()
            shader.uniform_float("color", (0.25, 0.85, 0.35, 0.75))
            pt_batch.draw(shader)

    # 2b. Hammer++ Entity I/O Connection Lines (persistent VRAM GPUBatch)
    if st.show_io_lines:
        io_batch = _get_cached_io_batch(ctx.scene, shader)
        if io_batch is not None:
            gpu.state.line_width_set(1.8)
            shader.bind()
            shader.uniform_float("color", (1.0, 0.65, 0.10, 0.90))
            io_batch.draw(shader)

    gpu.state.depth_test_set("NONE")

    # 3. Hammer++ Red Selection Bounding Box + 8 White Drag Handles in 2D (uses cached selection!)
    if role != "camera":
        from . import gpu_2d_renderer
        sel = gpu_2d_renderer.get_selected_objects(ctx)
    else:
        sel = []
    if sel and role != "camera":
        all_pts = []
        for obj in sel:
            if obj.type == "MESH":
                all_pts.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
            else:
                p = obj.location
                all_pts.extend((p + Vector((-16, -16, -16)), p + Vector((16, 16, 16))))
        if all_pts:
            mn = (min(p.x for p in all_pts), min(p.y for p in all_pts), min(p.z for p in all_pts))
            mx = (max(p.x for p in all_pts), max(p.y for p in all_pts), max(p.z for p in all_pts))
            gpu.state.line_width_set(2.0)
            shader.bind()
            shader.uniform_float("color", (1.0, 0.12, 0.12, 1.0))
            batch_for_shader(shader, "LINES", {"pos": _box_wire_lines(mn, mx)}).draw(shader)

            # 8 corner & edge midpoint white square handles in 2D
            mid = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
            handles = [
                (mn[0], mn[1], mn[2]), (mx[0], mn[1], mn[2]), (mn[0], mx[1], mn[2]), (mx[0], mx[1], mn[2]),
                (mn[0], mn[1], mx[2]), (mx[0], mn[1], mx[2]), (mn[0], mx[1], mx[2]), (mx[0], mx[1], mx[2]),
                (mid[0], mn[1], mid[2]), (mid[0], mx[1], mid[2]), (mn[0], mid[1], mid[2]), (mx[0], mid[1], mid[2]),
            ]
            gpu.state.point_size_set(7.0)
            shader.bind()
            shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
            batch_for_shader(shader, "POINTS", {"pos": handles}).draw(shader)

    # 4. Active Block Tool Creation Preview Box (White Box)
    if _BLOCK_PREVIEW_BOX is not None:
        gpu.state.line_width_set(2.0)
        shader.bind()
        shader.uniform_float("color", (1.0, 1.0, 1.0, 0.95))
        batch_for_shader(shader, "LINES", {"pos": _box_wire_lines(*_BLOCK_PREVIEW_BOX)}).draw(shader)

    # 4b. Active 2D Clipping Tool Line (White/Cyan with endpoint handles)
    if _CLIP_LINE is not None:
        p0, p1 = _CLIP_LINE
        gpu.state.line_width_set(2.5)
        shader.bind()
        shader.uniform_float("color", (0.2, 1.0, 1.0, 1.0))
        batch_for_shader(shader, "LINES", {"pos": [p0, p1]}).draw(shader)
        gpu.state.point_size_set(8.0)
        shader.bind()
        shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
        batch_for_shader(shader, "POINTS", {"pos": [p0, p1]}).draw(shader)

    # 5. Pointfile (.lin) Red Leak Line
    if st.show_pointfile and len(_POINTFILE_PTS) >= 2:
        gpu.state.line_width_set(3.0)
        shader.bind()
        shader.uniform_float("color", (1.0, 0.08, 0.08, 1.0))
        batch_for_shader(shader, "LINE_STRIP", {"pos": _POINTFILE_PTS}).draw(shader)

    # 6. Gap & Void-Hole Finder Markers in 2D viewports (pre-baked VRAM batches!)
    if role != "camera":
        from ..tools import gap_finder as _gf, instances_and_extras as _ie
        if _gf.get_gaps():
            _gf.draw_gaps_overlay(shader, is_3d=False, xray=True)
        if getattr(st, "cordon_enabled", False):
            _ie.draw_multi_cordon_overlay(ctx.scene, shader)

    # 7. Polygon Tool live 2D outline + vertices preview
    if role != "camera":
        from ..tools import geometry_plus as _gp
        poly_pts, poly_hover = _gp.get_polygon_preview()
        if poly_pts:
            line_pts = list(poly_pts)
            if poly_hover is not None:
                line_pts.append(poly_hover)
            if len(line_pts) >= 2:
                gpu.state.line_width_set(2.5)
                shader.bind()
                shader.uniform_float("color", (0.25, 1.0, 0.45, 0.96))
                batch_for_shader(shader, "LINE_STRIP", {"pos": line_pts}).draw(shader)
            if len(poly_pts) >= 3:
                gpu.state.line_width_set(1.5)
                shader.uniform_float("color", (0.95, 1.0, 0.35, 0.70))
                batch_for_shader(shader, "LINES", {"pos": [poly_pts[-1], poly_pts[0]]}).draw(shader)
            gpu.state.point_size_set(8.0)
            shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
            batch_for_shader(shader, "POINTS", {"pos": poly_pts}).draw(shader)

    gpu.state.line_width_set(1.0)
    gpu.state.point_size_set(1.0)
    gpu.state.blend_set("NONE")


def _draw_viewport_corner_label():
    ctx = bpy.context
    r3d = ctx.region_data
    region = ctx.region
    if r3d is None or region is None:
        return
    label = classify_viewport(r3d)
    font_id = 0
    blf.size(font_id, 13)
    blf.color(font_id, 0.95, 0.95, 0.95, 1.0)
    blf.position(font_id, 10, region.height - 22, 0)
    blf.draw(font_id, label)

    if _BLOCK_PREVIEW_BOX is not None:
        mn, mx = _BLOCK_PREVIEW_BOX
        dims = f"Block: {int(abs(mx[0]-mn[0]))} x {int(abs(mx[1]-mn[1]))} x {int(abs(mx[2]-mn[2]))}  [Enter to Create, Esc to Cancel]"
        blf.color(font_id, 1.0, 0.95, 0.4, 1.0)
        blf.position(font_id, 10, 12, 0)
        blf.draw(font_id, dims)

    # Authentic Hammer++ 2D selection dimension labels (width / height along bbox edges) + classname!
    if r3d.view_perspective != "PERSP":
        from bpy_extras import view3d_utils
        from mathutils import Vector as _Vec
        from . import gpu_2d_renderer as _g2d
        sel = _g2d.get_selected_objects(ctx)
        if sel:
            mn = [1e18, 1e18, 1e18]
            mx = [-1e18, -1e18, -1e18]
            for obj in sel[:64]:
                if obj.type == "MESH" and obj.data is not None:
                    for corner in obj.bound_box:
                        wc = obj.matrix_world @ _Vec(corner)
                        for ax in range(3):
                            if wc[ax] < mn[ax]: mn[ax] = wc[ax]
                            if wc[ax] > mx[ax]: mx[ax] = wc[ax]
                else:
                    loc = obj.matrix_world.translation
                    for ax in range(3):
                        if loc[ax] - 8 < mn[ax]: mn[ax] = loc[ax] - 8
                        if loc[ax] + 8 > mx[ax]: mx[ax] = loc[ax] + 8

            if mn[0] < mx[0]:
                # Determine horizontal & vertical axes for this 2D view
                if label.startswith("top"):
                    h_ax, v_ax = 0, 1
                elif label.startswith("front"):
                    h_ax, v_ax = 0, 2
                else:
                    h_ax, v_ax = 1, 2
                w_hu = int(round(mx[h_ax] - mn[h_ax]))
                h_hu = int(round(mx[v_ax] - mn[v_ax]))

                p_min = view3d_utils.location_3d_to_region_2d(region, r3d, _Vec(mn))
                p_max = view3d_utils.location_3d_to_region_2d(region, r3d, _Vec(mx))
                if p_min is not None and p_max is not None:
                    sx0, sx1 = min(p_min.x, p_max.x), max(p_min.x, p_max.x)
                    sy0, sy1 = min(p_min.y, p_max.y), max(p_min.y, p_max.y)
                    blf.size(font_id, 11)
                    blf.color(font_id, 1.0, 0.96, 0.35, 0.98)
                    # Width label centered above top edge
                    w_txt = str(w_hu)
                    tw, _ = blf.dimensions(font_id, w_txt)
                    blf.position(font_id, (sx0 + sx1 - tw) * 0.5, sy1 + 6.0, 0.0)
                    blf.draw(font_id, w_txt)
                    # Height label centered to the right of right edge
                    h_txt = str(h_hu)
                    _, th = blf.dimensions(font_id, h_txt)
                    blf.position(font_id, sx1 + 6.0, (sy0 + sy1 - th) * 0.5, 0.0)
                    blf.draw(font_id, h_txt)
                    # Classname label below bottom-left corner
                    if len(sel) == 1:
                        cls_lbl = sel[0].get("source_classname", "") or sel[0].name
                        blf.color(font_id, 1.0, 0.90, 0.25, 0.92)
                        blf.position(font_id, sx0, sy0 - 14.0, 0.0)
                        blf.draw(font_id, cls_lbl)

    # Live 3D Gizmo / Hotkey Transform HUD indicator (Move / Rotate / Scale readout!)
    from ..tools import geometry_plus as _gp_hud
    hud_txt = _gp_hud.get_gizmo_state().get("hud_text", "")
    if hud_txt:
        blf.size(font_id, 15)
        tw, _ = blf.dimensions(font_id, hud_txt)
        blf.color(font_id, 1.0, 0.95, 0.20, 1.0)
        blf.position(font_id, (region.width - tw) * 0.5, region.height - 30.0, 0.0)
        blf.draw(font_id, hud_txt)

    # Active Gap / Hole Finder callout label in 3D & 2D
    from ..tools import gap_finder as _gf
    gaps = _gf.get_gaps()
    aidx = _gf.get_active_index()
    if gaps and 0 <= aidx < len(gaps):
        from bpy_extras import view3d_utils as _v3u
        from mathutils import Vector as _Vec2
        ag = gaps[aidx]
        p2 = _v3u.location_3d_to_region_2d(region, r3d, _Vec2(ag["center"]))
        if p2 is not None and 0 <= p2.x <= region.width and 0 <= p2.y <= region.height:
            blf.size(font_id, 12)
            blf.color(font_id, 0.15, 1.0, 1.0, 1.0)
            blf.position(font_id, p2.x + 12.0, p2.y + 8.0, 0.0)
            blf.draw(font_id, f"#{aidx + 1}/{len(gaps)} {ag['label']}")


def register():
    global _DRAW_HANDLE_VIEW, _DRAW_HANDLE_PIXEL
    if _DRAW_HANDLE_VIEW is None:
        _DRAW_HANDLE_VIEW = bpy.types.SpaceView3D.draw_handler_add(
            _draw_2d_and_3d_overlays, (), "WINDOW", "POST_VIEW"
        )
    if _DRAW_HANDLE_PIXEL is None:
        _DRAW_HANDLE_PIXEL = bpy.types.SpaceView3D.draw_handler_add(
            _draw_viewport_corner_label, (), "WINDOW", "POST_PIXEL"
        )


def clear_all_gpu_caches():
    global _POINTFILE_BATCH
    _GRID_GPU_CACHE.clear()
    _GRID3D_GPU_CACHE["step"] = -1
    _GRID3D_GPU_CACHE["batch"] = None
    _HELPER_CACHE["batches"] = None
    _HELPER_CACHE["count"] = -1
    _IO_CACHE["batch"] = None
    _IO_CACHE["count"] = -1
    _POINTFILE_BATCH = None


def unregister():
    global _DRAW_HANDLE_VIEW, _DRAW_HANDLE_PIXEL
    clear_all_gpu_caches()
    if _DRAW_HANDLE_VIEW is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLE_VIEW, "WINDOW")
        except Exception:
            pass
        _DRAW_HANDLE_VIEW = None
    if _DRAW_HANDLE_PIXEL is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLE_PIXEL, "WINDOW")
        except Exception:
            pass
        _DRAW_HANDLE_PIXEL = None
