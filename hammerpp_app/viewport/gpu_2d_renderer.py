import time
import bpy
import gpu
import numpy as np
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import grid2d

# Persistent VRAM cache of all 2D wireframe geometry, grouped by Hammer++ color bucket.
# Rebuilt only when scene object count, visibility, or explicit invalidation occurs.
_WIRE_CACHE = {
    "dirty": True,
    "count": -1,
    "vis_sig": 0,
    "ts": 0.0,
    "batches": [],  # list of (GPUBatch, (r, g, b, a))
}

_SEL_CACHE = {
    "sel_sig": (),
    "batch": None,
}

# SDK 2013 2D Selection Hit-Stack for click-cycling and PageUp/PageDown
_LAST_2D_CLICK_POS = None   # (role, mx, my)
_LAST_2D_HIT_NAMES = []     # ordered list of object names
_LAST_2D_HIT_IDX = 0
_MARQUEE_2D_BOX = None      # (role, (u0, v0), (u1, v1)) or None


def set_marquee_2d(role, p0, p1):
    global _MARQUEE_2D_BOX
    _MARQUEE_2D_BOX = (role, p0, p1)


def clear_marquee_2d():
    global _MARQUEE_2D_BOX
    _MARQUEE_2D_BOX = None


_SEL_OBJS_CACHE = {"ts": 0.0, "active": "", "names": []}


def invalidate_selection_cache():
    _SEL_OBJS_CACHE["ts"] = 0.0


def get_selected_objects(context):
    """Fast cached list of selected objects in view_layer (eliminates per-frame 5000-object scans!)."""
    now = time.monotonic()
    act = context.view_layer.objects.active
    act_name = act.name if act is not None else ""
    if (now - _SEL_OBJS_CACHE["ts"]) < 0.20 and _SEL_OBJS_CACHE["active"] == act_name:
        res = []
        objs = bpy.data.objects
        for n in _SEL_OBJS_CACHE["names"]:
            o = objs.get(n)
            if o is not None:
                res.append(o)
        return res
    sel = [o for o in context.view_layer.objects if o.select_get()]
    _SEL_OBJS_CACHE["ts"] = now
    _SEL_OBJS_CACHE["active"] = act_name
    _SEL_OBJS_CACHE["names"] = [o.name for o in sel]
    return sel


def deselect_all_objects(context):
    for o in context.view_layer.objects:
        if o.select_get():
            o.select_set(False)
    invalidate_selection_cache()


def invalidate_2d_wire_cache():
    """Force rebuild of the GPU-batched 2D wireframe VBOs on the next redraw."""
    _WIRE_CACHE["dirty"] = True
    invalidate_selection_cache()


def _is_identity_matrix(mat) -> bool:
    return (
        abs(mat[0][0] - 1.0) < 1e-5
        and abs(mat[1][1] - 1.0) < 1e-5
        and abs(mat[2][2] - 1.0) < 1e-5
        and abs(mat[0][3]) < 1e-5
        and abs(mat[1][3]) < 1e-5
        and abs(mat[2][3]) < 1e-5
        and abs(mat[0][1]) < 1e-5
        and abs(mat[0][2]) < 1e-5
        and abs(mat[1][0]) < 1e-5
        and abs(mat[1][2]) < 1e-5
        and abs(mat[2][0]) < 1e-5
        and abs(mat[2][1]) < 1e-5
    )


def _extract_mesh_edge_points(obj) -> np.ndarray | None:
    """Fast vectorized extraction of world-space edge endpoints (2*E, 3) float32 for GPU VBO upload."""
    mesh = obj.data
    if mesh is None:
        return None
    n_v = len(mesh.vertices)
    n_e = len(mesh.edges)
    if n_v == 0 or n_e == 0:
        return None

    co = np.empty(n_v * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape((n_v, 3))

    mw = obj.matrix_world
    if not _is_identity_matrix(mw):
        m = np.array(mw, dtype=np.float32)
        co = co @ m[:3, :3].T + m[:3, 3]

    eidx = np.empty(n_e * 2, dtype=np.int32)
    mesh.edges.foreach_get("vertices", eidx)
    return co[eidx]


def _classify_color_bucket(obj) -> str:
    stype = (obj.get("source_type", "") or "").lower()
    cls = (obj.get("source_classname", "") or "").lower()
    if obj.get("source_is_error_model", False):
        return "error"
    if obj.get("source_is_editor_helper", False):
        return "entity_brush"
    if obj.get("source_has_mdl_mesh", False):
        return "prop"
    if stype == "displacement":
        return "disp"
    if cls == "func_detail":
        return "detail"
    if cls.startswith("trigger_") or cls.startswith("func_"):
        return "entity_brush"
    return "world"


_BUCKET_COLORS = {
    "world": (0.08, 0.72, 0.76, 0.92),        # Classic Hammer++ cyan world brushes
    "detail": (0.15, 0.85, 0.45, 0.92),       # Hammer++ green func_detail
    "disp": (0.12, 0.88, 0.58, 0.92),         # Displacements
    "entity_brush": (0.85, 0.78, 0.18, 0.90), # Yellow/gold brush entities & triggers
    "prop": (0.20, 0.88, 0.95, 0.85),         # Light-cyan prop_static models
    "error": (1.0, 0.12, 0.12, 0.95),         # Bright red ERROR models
}


def get_or_build_2d_wire_batches(scene, shader):
    """Pack every visible mesh in the map into 7 persistent GPU VRAM VBOs (O(1) per-frame cache check!)."""
    from . import loading_overlay
    if loading_overlay.is_loading():
        return {}
    objs = scene.objects
    n_objs = len(objs)

    # O(1) cache hit: only rebuild when explicitly invalidated or object count changes
    if not _WIRE_CACHE["dirty"] and _WIRE_CACHE["count"] == n_objs and _WIRE_CACHE["batches"]:
        return _WIRE_CACHE["batches"]

    buckets = {k: [] for k in _BUCKET_COLORS}
    center_pts = []
    show_models_2d = scene.hammerpp.show_models_2d

    for obj in objs:
        if obj.type != "MESH" or obj.hide_viewport:
            continue
        if not show_models_2d and obj.get("source_has_mdl_mesh", False):
            continue
        pts = _extract_mesh_edge_points(obj)
        if pts is not None and len(pts) > 0:
            buckets[_classify_color_bucket(obj)].append(pts)
            # SDK 2013 center X handle position for every brush solid
            if obj.get("source_type") == "brush":
                c = np.mean(pts, axis=0)
                center_pts.append((float(c[0]), float(c[1]), float(c[2])))

    batches = []
    for key, col in _BUCKET_COLORS.items():
        parts = buckets[key]
        if parts:
            arr = np.ascontiguousarray(np.concatenate(parts, axis=0), dtype=np.float32)
            batches.append(("LINES", batch_for_shader(shader, "LINES", {"pos": arr}), col))
    if center_pts:
        carr = np.ascontiguousarray(center_pts, dtype=np.float32)
        batches.append(("POINTS", batch_for_shader(shader, "POINTS", {"pos": carr}), (0.75, 0.78, 0.80, 0.65)))

    _WIRE_CACHE["dirty"] = False
    _WIRE_CACHE["count"] = n_objs
    _WIRE_CACHE["batches"] = batches
    return batches


def get_or_build_selection_wire_batch(selected_objects, shader):
    """Build GPU VBO for currently selected meshes (drawn in bright Hammer++ red)."""
    if not selected_objects:
        _SEL_CACHE["sel_sig"] = ()
        _SEL_CACHE["batch"] = None
        return None
    sig = tuple(
        (o.name, round(o.location.x, 2), round(o.location.y, 2), round(o.location.z, 2))
        for o in selected_objects
        if o.type == "MESH"
    )
    if sig == _SEL_CACHE["sel_sig"] and _SEL_CACHE["batch"] is not None:
        return _SEL_CACHE["batch"]
    parts = []
    for o in selected_objects:
        if o.type == "MESH" and not o.hide_viewport:
            pts = _extract_mesh_edge_points(o)
            if pts is not None and len(pts) > 0:
                parts.append(pts)
    if parts:
        arr = np.ascontiguousarray(np.concatenate(parts, axis=0), dtype=np.float32)
        batch = batch_for_shader(shader, "LINES", {"pos": arr})
    else:
        batch = None
    _SEL_CACHE["sel_sig"] = sig
    _SEL_CACHE["batch"] = batch
    return batch


def draw_gpu_2d_scene_wireframe(context, shader):
    """Draw the entire map's 2D wireframe + center handles + marquee box in <= 8 GPU VBO draw calls."""
    batches = get_or_build_2d_wire_batches(context.scene, shader)
    for kind, batch, col in batches:
        if kind == "POINTS":
            gpu.state.point_size_set(4.0)
        else:
            gpu.state.line_width_set(1.0)
        shader.bind()
        shader.uniform_float("color", col)
        batch.draw(shader)

    sel_batch = get_or_build_selection_wire_batch(get_selected_objects(context), shader)
    if sel_batch is not None:
        gpu.state.line_width_set(1.6)
        shader.bind()
        shader.uniform_float("color", (1.0, 0.14, 0.14, 1.0))
        sel_batch.draw(shader)

    # SDK 2013 Yellow 2D Marquee Selection Box
    if _MARQUEE_2D_BOX is not None:
        m_role, (u0, v0), (u1, v1) = _MARQUEE_2D_BOX
        r3d = context.region_data
        if r3d is not None and grid2d.classify_viewport(r3d) == m_role:
            if m_role == "top (x/y)":
                pts = [(u0, v0, 0), (u1, v0, 0), (u1, v0, 0), (u1, v1, 0), (u1, v1, 0), (u0, v1, 0), (u0, v1, 0), (u0, v0, 0)]
            elif m_role == "front (x/z)":
                pts = [(u0, 0, v0), (u1, 0, v0), (u1, 0, v0), (u1, 0, v1), (u1, 0, v1), (u0, 0, v1), (u0, 0, v1), (u0, 0, v0)]
            else:
                pts = [(0, u0, v0), (0, u1, v0), (0, u1, v0), (0, u1, v1), (0, u1, v1), (0, u0, v1), (0, u0, v1), (0, u0, v0)]
            gpu.state.line_width_set(1.8)
            shader.bind()
            shader.uniform_float("color", (1.0, 0.92, 0.15, 0.95))
            batch_for_shader(shader, "LINES", {"pos": pts}).draw(shader)


def apply_gpu_2d_viewport_flags(screen, enabled: bool):
    """Toggle Blender's per-object CPU draw off in 2D viewports when GPU-batched 2D mode is active."""
    if screen is None:
        return
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        space = area.spaces.active
        r3d = space.region_3d
        if r3d is None:
            continue
        if r3d.view_perspective == "PERSP":
            # 3D viewport always renders full GPU meshes/textures/EEVEE
            space.show_object_viewport_mesh = True
            space.show_object_viewport_light = True
            space.show_object_viewport_empty = True
        else:
            # 2D orthographic viewports: skip per-object CPU draw when GPU-batched 2D renderer is active!
            space.show_object_viewport_mesh = not enabled
            space.show_object_viewport_light = False
            space.show_object_viewport_empty = False
        area.tag_redraw()


def _is_pure_skybox_brush(obj) -> bool:
    if obj.type != "MESH" or obj.data is None or not obj.data.materials:
        return False
    mats = [m.name.upper() for m in obj.data.materials if m]
    return bool(mats) and all("SKYBOX" in m or "NODRAW" in m for m in mats) and any("SKYBOX" in m for m in mats)


def _min_edge_pixel_dist_2d(obj, region, r3d, mx: float, my: float) -> float:
    """Exact screen-space pixel distance from mouse (mx, my) to the closest projected 2D edge of `obj`."""
    pts = _extract_mesh_edge_points(obj)
    if pts is None or len(pts) < 2:
        return 1e9
    # Vectorized 3D -> exact viewport pixel (px, py) via r3d.perspective_matrix
    pmat = np.array(r3d.perspective_matrix, dtype=np.float32)
    ones = np.ones((pts.shape[0], 1), dtype=np.float32)
    pts_h = np.concatenate((pts, ones), axis=1)
    clip = pts_h @ pmat.T
    w = np.where(np.abs(clip[:, 3]) > 1e-6, clip[:, 3], 1.0)
    px = (clip[:, 0] / w * 0.5 + 0.5) * float(region.width)
    py = (clip[:, 1] / w * 0.5 + 0.5) * float(region.height)

    x0, y0 = px[0::2], py[0::2]
    x1, y1 = px[1::2], py[1::2]
    dx = x1 - x0
    dy = y1 - y0
    len_sq = dx * dx + dy * dy
    t = np.where(len_sq > 1e-6, ((mx - x0) * dx + (my - y0) * dy) / np.maximum(len_sq, 1e-6), 0.0)
    t = np.clip(t, 0.0, 1.0)
    cx = x0 + t * dx
    cy = y0 + t * dy
    dist_sq = (mx - cx) * (mx - cx) + (my - cy) * (my - cy)
    return float(np.sqrt(np.min(dist_sq)))


def _project_pt_to_px(pt: Vector, region, r3d):
    p2d = view3d_utils.location_3d_to_region_2d(region, r3d, pt)
    if p2d is None:
        return None
    return float(p2d.x), float(p2d.y)


class HAMMERPP_OT_select_2d(bpy.types.Operator):
    """Exact SDK 2013 2D selection in screen pixels: center X handle or exact edge hit (skyboxes never steal clicks!)."""
    bl_idname = "hammerpp.select_2d"
    bl_label = "Hammer++ 2D Select (SDK 2013)"
    bl_description = "SDK 2013 2D select: click brush center X handle or exact edge (within 4px); click again or PageUp/PageDown to cycle"

    def invoke(self, context, event):
        global _LAST_2D_CLICK_POS, _LAST_2D_HIT_NAMES, _LAST_2D_HIT_IDX
        st = context.scene.hammerpp
        if st.active_tool != "SELECT":
            return {"PASS_THROUGH"}
        r3d = context.region_data
        region = context.region
        if r3d is None or region is None or r3d.view_perspective == "PERSP":
            return {"PASS_THROUGH"}

        role = grid2d.classify_viewport(r3d)
        mx, my = float(event.mouse_region_x), float(event.mouse_region_y)

        # SDK 2013 exact pixel tolerances (independent of zoom!)
        HANDLE_PX = 6.0
        EDGE_PX = 4.0

        if role == "top (x/y)":
            ax_depth, depth_sign = 2, -1.0   # highest Z first
        elif role == "front (x/z)":
            ax_depth, depth_sign = 1, 1.0    # lowest Y first
        else:
            ax_depth, depth_sign = 0, -1.0   # highest X first

        # SDK 2013 click-cycling: clicking the same pixel (<6px) cycles through overlapping hits
        if (
            not event.ctrl
            and _LAST_2D_CLICK_POS is not None
            and _LAST_2D_CLICK_POS[0] == role
            and abs(_LAST_2D_CLICK_POS[1] - mx) <= 6.0
            and abs(_LAST_2D_CLICK_POS[2] - my) <= 6.0
            and len(_LAST_2D_HIT_NAMES) > 1
        ):
            _LAST_2D_HIT_IDX = (_LAST_2D_HIT_IDX + 1) % len(_LAST_2D_HIT_NAMES)
            hit = bpy.data.objects.get(_LAST_2D_HIT_NAMES[_LAST_2D_HIT_IDX])
            if hit is not None and not hit.hide_viewport:
                deselect_all_objects(context)
                hit.select_set(True)
                context.view_layer.objects.active = hit
                for area in context.screen.areas:
                    if area.type == "VIEW_3D":
                        area.tag_redraw()
                return {"FINISHED"}

        candidates = []
        handles_only = bool(st.select_by_handles)

        for obj in context.scene.objects:
            if obj.hide_viewport:
                continue
            if obj.type == "MESH":
                corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
                # Fast screen-space AABB reject
                px_pts = []
                for c in corners:
                    sp = _project_pt_to_px(c, region, r3d)
                    if sp is not None:
                        px_pts.append(sp)
                if not px_pts:
                    continue
                x0 = min(p[0] for p in px_pts)
                x1 = max(p[0] for p in px_pts)
                y0 = min(p[1] for p in px_pts)
                y1 = max(p[1] for p in px_pts)
                if mx < (x0 - HANDLE_PX) or mx > (x1 + HANDLE_PX) or my < (y0 - HANDLE_PX) or my > (y1 + HANDLE_PX):
                    continue

                center_w = sum(corners, Vector((0.0, 0.0, 0.0))) / 8.0
                c_px = _project_pt_to_px(center_w, region, r3d)
                is_sky = 1 if _is_pure_skybox_brush(obj) else 0
                px_area = max(1.0, (x1 - x0) * (y1 - y0))
                depth_key = center_w[ax_depth] * depth_sign

                # 1. SDK 2013 Center X Handle check (exact 6px)
                if c_px is not None:
                    hdist = ((mx - c_px[0]) ** 2 + (my - c_px[1]) ** 2) ** 0.5
                    if hdist <= HANDLE_PX:
                        candidates.append(((is_sky, 0, round(hdist, 1), px_area, depth_key), obj))
                        continue

                # 2. SDK 2013 Exact Edge check (exact 4px — NEVER matches hollow interior!)
                if not handles_only:
                    edist = _min_edge_pixel_dist_2d(obj, region, r3d, mx, my)
                    if edist <= EDGE_PX:
                        candidates.append(((is_sky, 1, round(edist, 1), px_area, depth_key), obj))
            elif obj.get("source_type") == "entity" and st.show_helpers:
                e_px = _project_pt_to_px(obj.location, region, r3d)
                if e_px is not None:
                    edist = ((mx - e_px[0]) ** 2 + (my - e_px[1]) ** 2) ** 0.5
                    if edist <= HANDLE_PX + 2.0:
                        candidates.append(((0, 0, round(edist, 1), 64.0, obj.location[ax_depth] * depth_sign), obj))

        if not event.ctrl and not event.shift:
            deselect_all_objects(context)

        if candidates:
            candidates.sort(key=lambda item: item[0])
            _LAST_2D_CLICK_POS = (role, mx, my)
            _LAST_2D_HIT_NAMES = [item[1].name for item in candidates]
            _LAST_2D_HIT_IDX = 0
            hit = candidates[0][1]
            if event.ctrl and hit.select_get():
                hit.select_set(False)
            else:
                hit.select_set(True)
                context.view_layer.objects.active = hit
        else:
            _LAST_2D_CLICK_POS = None
            _LAST_2D_HIT_NAMES = []
            _LAST_2D_HIT_IDX = 0

        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_cycle_2d_selection(bpy.types.Operator):
    """SDK 2013 PageUp / PageDown: cycle through overlapping 2D objects under the last click."""
    bl_idname = "hammerpp.cycle_2d_selection"
    bl_label = "Cycle 2D Selection (PageUp/PageDown)"
    bl_description = "Cycle through overlapping brushes/entities under the last 2D click (SDK 2013)"

    step: bpy.props.IntProperty(default=1)

    def execute(self, context):
        global _LAST_2D_HIT_IDX
        if not _LAST_2D_HIT_NAMES:
            return {"CANCELLED"}
        _LAST_2D_HIT_IDX = (_LAST_2D_HIT_IDX + self.step) % len(_LAST_2D_HIT_NAMES)
        hit = bpy.data.objects.get(_LAST_2D_HIT_NAMES[_LAST_2D_HIT_IDX])
        if hit is not None and not hit.hide_viewport:
            for o in context.selected_objects:
                o.select_set(False)
            hit.select_set(True)
            context.view_layer.objects.active = hit
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_select_3d_entity(bpy.types.Operator):
    """Make all 3D Source entity helpers (cubemaps, sounds, lights, logic) directly clickable in 3D."""
    bl_idname = "hammerpp.select_3d_entity"
    bl_label = "Hammer++ 3D Entity Helper Select"
    bl_description = "Select Source point entity helpers by clicking them in the 3D viewport"

    def invoke(self, context, event):
        st = context.scene.hammerpp
        if st.active_tool != "SELECT" or not st.show_helpers:
            return {"PASS_THROUGH"}
        r3d = context.region_data
        region = context.region
        if r3d is None or region is None or r3d.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        if st.viewport_3d_mode == "LIGHTING_PREVIEW" and st.preview_hide_toolbrushes:
            return {"PASS_THROUGH"}

        coord = (event.mouse_region_x, event.mouse_region_y)
        ray_orig = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        ray_dir = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()

        # Find nearest mesh hit distance so we don't pick entities hidden behind solid walls
        max_dist = 32768.0
        try:
            hit_ok, hit_loc, _norm, _idx, _obj, _mat = context.scene.ray_cast(
                context.view_layer.depsgraph, ray_orig, ray_dir, distance=max_dist
            )
            if hit_ok:
                max_dist = (hit_loc - ray_orig).length + 8.0
        except Exception:
            pass

        best_obj = None
        best_t = max_dist
        for obj in context.scene.objects:
            if obj.hide_viewport or obj.get("source_type") != "entity":
                continue
            if obj.get("source_has_mdl_mesh", False):
                continue
            cls = (obj.get("source_classname", "") or "").lower()
            center = obj.location.copy()
            if cls.startswith("info_player_"):
                center.z += 36.0
                radius = 24.0
            else:
                radius = 14.0
            oc = center - ray_orig
            t = oc.dot(ray_dir)
            if t < 4.0 or t > best_t:
                continue
            perp_sq = oc.length_squared - t * t
            if perp_sq <= radius * radius:
                best_t = t
                best_obj = obj

        if best_obj is None:
            return {"PASS_THROUGH"}

        if not event.ctrl and not event.shift:
            deselect_all_objects(context)
        if event.ctrl and best_obj.select_get():
            best_obj.select_set(False)
        else:
            best_obj.select_set(True)
            context.view_layer.objects.active = best_obj

        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
        return {"FINISHED"}


CLASSES = (HAMMERPP_OT_select_2d, HAMMERPP_OT_cycle_2d_selection, HAMMERPP_OT_select_3d_entity)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def clear_all_gpu_caches():
    global _MARQUEE_2D_BOX
    _WIRE_CACHE["batches"] = []
    _WIRE_CACHE["dirty"] = True
    _WIRE_CACHE["count"] = -1
    _SEL_CACHE["batch"] = None
    _SEL_CACHE["sel_sig"] = ()
    _MARQUEE_2D_BOX = None


def unregister():
    clear_all_gpu_caches()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
