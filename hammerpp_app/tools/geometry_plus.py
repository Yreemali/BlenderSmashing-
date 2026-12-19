"""Hammer++ Advanced Geometry & Editing Suite (Пункт 1):
1. Polygon Tool (2D point-by-point convex polygon brush drawer)
2. Merge Brushes (Ctrl+Shift+M — combine selected brushes into 1 convex Source solid)
3. 3-Point Clipping Tool (toggle 2-point/3-point via C, cycle keep-side via Shift+X, live 3D plane + red cut preview)
4. Interactive 3D Transform Gizmo (Move / Rotate / Scale along X/Y/Z in Local or Global space with grid snap)
5. Propper++ (convert selected brushes to Source .smd + _phys.smd + .qc + auto-compile .mdl + replace with prop_static)
6. 3D Displacement Alpha / 4-Way Blend Paint (LMB paint up, Shift+LMB paint down, 1-4 channel, synced to VMF alphas)
"""

import json
import math
import os
import shutil
import subprocess
import bpy
import bmesh
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from .. import textures

try:
    import _source_core as sc
except ImportError:
    sc = None


# Shared live preview state read by grid2d.py & gpu_3d_renderer.py (0 per-frame allocations when idle)
_POLY_PREVIEW_PTS = []       # list of (x, y, z)
_POLY_PREVIEW_HOVER = None   # (x, y, z) or None

_CLIP3_PTS = []              # 2 or 3 Vector points defining the clipping plane
_CLIP3_NORMAL = None         # Vector plane normal
_CLIP3_KEEP_MODE = 0         # 0 = Front, 1 = Back, 2 = Both
_CLIP3_ACTIVE = False

_GIZMO_ACTIVE_AXIS = -1      # -1 none, 0 X, 1 Y, 2 Z
_GIZMO_MODE = "MOVE"         # "MOVE", "ROTATE", "SCALE"
_GIZMO_LOCAL = False
_GIZMO_HUD_TEXT = ""         # live drag indicator shown in 3D viewport!
_GIZMO_GUIDE_LINE = None     # (p0_tuple, p1_tuple) along active drag axis


def get_polygon_preview():
    return _POLY_PREVIEW_PTS, _POLY_PREVIEW_HOVER


def get_clip3_preview():
    if not _CLIP3_ACTIVE or not _CLIP3_PTS:
        return None
    return {
        "pts": list(_CLIP3_PTS),
        "normal": _CLIP3_NORMAL,
        "keep_mode": _CLIP3_KEEP_MODE,
    }


def get_gizmo_state():
    return {
        "axis": _GIZMO_ACTIVE_AXIS,
        "mode": _GIZMO_MODE,
        "local": _GIZMO_LOCAL,
        "hud_text": _GIZMO_HUD_TEXT,
        "guide_line": _GIZMO_GUIDE_LINE,
    }


def _tag_all_3d(context):
    if not bpy.app.background and context.screen:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _invalidate_render_caches(context):
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    _tag_all_3d(context)


def _apply_world_box_uvs(mesh, tex_scale: float = 0.25, tex_size: float = 512.0):
    """Apply clean Valve 220-compatible world-axis planar UV projection to every polygon."""
    if not mesh.uv_layers:
        mesh.uv_layers.new(name="UVMap")
    uv_layer = mesh.uv_layers.active.data
    denom = max(1.0, tex_scale * tex_size)
    for poly in mesh.polygons:
        n = poly.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for li in poly.loop_indices:
            v = mesh.vertices[mesh.loops[li].vertex_index].co
            if az >= ax and az >= ay:
                u, w = v.x / denom, -v.y / denom
            elif ax >= ay:
                u, w = v.y / denom, v.z / denom
            else:
                u, w = v.x / denom, v.z / denom
            uv_layer[li].uv = (u, w)


def _sync_sides_json_from_mesh(obj, mat_name: str):
    """Populate source_sides_json with exact face planes & vertices_plus for lossless VMF export."""
    mesh = obj.data
    sides = []
    for poly in mesh.polygons:
        if len(poly.vertices) < 3:
            continue
        verts = [list(mesh.vertices[vi].co) for vi in poly.vertices]
        p_mat = mat_name
        if poly.material_index < len(mesh.materials) and mesh.materials[poly.material_index]:
            p_mat = mesh.materials[poly.material_index].name
        # Source planes use clockwise winding looking from outside (reverse of Blender CCW)
        pts_cw = [verts[0], verts[2], verts[1]]
        sides.append({
            "pts": [[round(c, 4) for c in p] for p in pts_cw],
            "vertices_plus": [[round(c, 4) for c in v] for v in verts],
            "material": p_mat,
            "lightmapscale": 16,
            "smoothing_groups": 0,
        })
    obj["source_sides_json"] = json.dumps(sides)


def _convex_hull_2d(points):
    """Monotone chain 2D convex hull returning CCW list of (u, v) points."""
    pts = sorted(set((round(p[0], 3), round(p[1], 3)) for p in points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 1e-5:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 1e-5:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def build_polygon_brush(context, pts_2d, role: str = "top (x/y)", depth_min: float = 0.0, depth_max: float = 128.0, mat_name: str = ""):
    """Build a guaranteed-convex extruded polygon Source brush from 2D points."""
    hull = _convex_hull_2d(pts_2d)
    if len(hull) < 3:
        return None
    st = context.scene.hammerpp
    material = mat_name or st.current_material or "DEV/DEV_MEASUREGENERIC01B"

    def to_3d(u, v, d):
        if role.startswith("top"):
            return (u, v, d)
        elif role.startswith("front"):
            return (u, d, v)
        else:
            return (d, u, v)

    bm = bmesh.new()
    try:
        bottom = [bm.verts.new(to_3d(u, v, depth_min)) for (u, v) in hull]
        top = [bm.verts.new(to_3d(u, v, depth_max)) for (u, v) in hull]
        bm.verts.ensure_lookup_table()
        # Bottom face (reversed) & top face
        bm.faces.new(list(reversed(bottom)))
        bm.faces.new(top)
        n = len(hull)
        for i in range(n):
            j = (i + 1) % n
            bm.faces.new((bottom[i], bottom[j], top[j], top[i]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        mesh = bpy.data.meshes.new(f"poly_brush_{len(hull)}sides")
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mat = textures.get_or_create_source_material(material)
    mesh.materials.append(mat)
    _apply_world_box_uvs(mesh)
    mesh.update()

    obj = bpy.data.objects.new(f"brush_poly_{len(hull)}", mesh)
    obj["source_type"] = "brush"
    obj["source_classname"] = "worldspawn"
    _sync_sides_json_from_mesh(obj, material)
    context.scene.collection.objects.link(obj)

    for o in context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    _invalidate_render_caches(context)
    return obj


# ==================== 1. POLYGON TOOL (2D) ====================

class HAMMERPP_OT_polygon_tool_2d(bpy.types.Operator):
    """Hammer++ Polygon Tool: click points in 2D viewport to draw a custom convex polygon brush."""
    bl_idname = "hammerpp.polygon_tool_2d"
    bl_label = "Polygon Tool"
    bl_description = "Click points in a 2D viewport to draw a custom convex Source brush (Enter to create, Backspace undo point)"
    bl_options = {"UNDO"}

    extrude_height: bpy.props.FloatProperty(name="Extrude Depth (HU)", default=128.0, min=8.0, max=4096.0)

    def _mouse_to_2d_snapped(self, context, event):
        region = context.region
        r3d = context.region_data
        st = context.scene.hammerpp
        p = view3d_utils.region_2d_to_location_3d(
            region, r3d, (event.mouse_region_x, event.mouse_region_y), r3d.view_location
        )
        if st.snap_to_grid:
            g = max(1.0, float(st.grid_size))
            p.x = round(p.x / g) * g
            p.y = round(p.y / g) * g
            p.z = round(p.z / g) * g
        return p

    def invoke(self, context, event):
        global _POLY_PREVIEW_PTS, _POLY_PREVIEW_HOVER
        from ..viewport import grid2d
        if bpy.app.background:
            return {"FINISHED"}
        r3d = getattr(context, "region_data", None)
        if r3d is None or r3d.view_perspective == "PERSP":
            # Switch active tool to POLYGON so user can click directly in any 2D viewport
            self.report({"INFO"}, "Hover over a 2D viewport (Top/Front/Side) and click to place polygon vertices")
            self._role = "top (x/y)"
        else:
            self._role = grid2d.classify_viewport(r3d)
        self._pts_2d = []
        _POLY_PREVIEW_PTS = []
        _POLY_PREVIEW_HOVER = None
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            "Polygon Tool  |  [LMB] Add Vertex   [Backspace] Undo Vertex   [Enter] Create Brush   [ESC/RMB] Cancel"
        )
        _tag_all_3d(context)
        return {"RUNNING_MODAL"}

    def _finish_polygon(self, context):
        global _POLY_PREVIEW_PTS, _POLY_PREVIEW_HOVER
        context.workspace.status_text_set(None)
        pts = list(self._pts_2d)
        _POLY_PREVIEW_PTS = []
        _POLY_PREVIEW_HOVER = None
        if len(pts) < 3:
            _tag_all_3d(context)
            self.report({"WARNING"}, "Need at least 3 points to create a polygon brush")
            return {"CANCELLED"}
        obj = build_polygon_brush(context, pts, role=self._role, depth_min=0.0, depth_max=self.extrude_height)
        if obj is None:
            self.report({"WARNING"}, "Polygon points are collinear — cannot build convex brush")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Created convex polygon brush '{obj.name}' ({len(obj.data.polygons)} faces)")
        return {"FINISHED"}

    def modal(self, context, event):
        global _POLY_PREVIEW_PTS, _POLY_PREVIEW_HOVER
        from ..viewport import grid2d

        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            _POLY_PREVIEW_PTS = []
            _POLY_PREVIEW_HOVER = None
            context.workspace.status_text_set(None)
            _tag_all_3d(context)
            return {"CANCELLED"}

        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            return self._finish_polygon(context)

        if event.type == "BACK_SPACE" and event.value == "PRESS":
            if self._pts_2d:
                self._pts_2d.pop()
                _POLY_PREVIEW_PTS.pop()
                _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        r3d = getattr(context, "region_data", None)
        if r3d is None or r3d.view_perspective == "PERSP":
            return {"PASS_THROUGH"}

        if event.type == "MOUSEMOVE":
            p = self._mouse_to_2d_snapped(context, event)
            _POLY_PREVIEW_HOVER = (p.x, p.y, p.z)
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if not self._pts_2d:
                self._role = grid2d.classify_viewport(r3d)
            p = self._mouse_to_2d_snapped(context, event)
            if self._role.startswith("top"):
                uv = (p.x, p.y)
            elif self._role.startswith("front"):
                uv = (p.x, p.z)
            else:
                uv = (p.y, p.z)

            # Clicking back on the starting vertex closes the polygon immediately!
            if len(self._pts_2d) >= 3:
                d0 = math.hypot(uv[0] - self._pts_2d[0][0], uv[1] - self._pts_2d[0][1])
                if d0 <= max(8.0, float(context.scene.hammerpp.grid_size) * 0.75):
                    return self._finish_polygon(context)

            self._pts_2d.append(uv)
            _POLY_PREVIEW_PTS.append((p.x, p.y, p.z))
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


# ==================== 2. MERGE BRUSHES (Ctrl+Shift+M) ====================

class HAMMERPP_OT_merge_brushes(bpy.types.Operator):
    """Hammer++ Merge Tool (Ctrl+Shift+M): merge 2+ selected brushes into a single convex brush."""
    bl_idname = "hammerpp.merge_brushes"
    bl_label = "Merge Brushes (Ctrl+Shift+M)"
    bl_description = "Combine 2 or more selected brushes into a single guaranteed-convex Source brush"
    bl_options = {"UNDO"}

    def execute(self, context):
        sel = [
            o for o in context.view_layer.objects
            if o.select_get() and o.type == "MESH" and o.data is not None and o.get("source_type", "") in ("brush", "")
        ]
        if len(sel) < 2:
            self.report({"WARNING"}, "Select at least 2 brushes to merge")
            return {"CANCELLED"}

        st = context.scene.hammerpp
        primary_mat = st.current_material or "DEV/DEV_MEASUREGENERIC01B"
        if sel[0].data.materials and sel[0].data.materials[0]:
            primary_mat = sel[0].data.materials[0].name

        bm = bmesh.new()
        try:
            for obj in sel:
                mw = obj.matrix_world
                for v in obj.data.vertices:
                    bm.verts.new(mw @ v.co)
            bm.verts.ensure_lookup_table()
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.05)
            if len(bm.verts) < 4:
                self.report({"WARNING"}, "Not enough unique vertices to form a solid brush")
                return {"CANCELLED"}
            res = bmesh.ops.convex_hull(bm, input=bm.verts[:])
            # Delete interior verts/edges/faces not on the outer convex hull
            interior = [e for e in res.get("geom_interior", []) if e.is_valid]
            if interior:
                bmesh.ops.delete(bm, geom=interior, context="VERTS")
            bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(0.5), verts=bm.verts[:], edges=bm.edges[:])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            mesh = bpy.data.meshes.new("merged_brush")
            bm.to_mesh(mesh)
        finally:
            bm.free()

        mat = textures.get_or_create_source_material(primary_mat)
        mesh.materials.append(mat)
        _apply_world_box_uvs(mesh)
        mesh.update()

        cls = sel[0].get("source_classname", "worldspawn") or "worldspawn"
        new_obj = bpy.data.objects.new(f"brush_merged_{len(sel)}", mesh)
        new_obj["source_type"] = "brush"
        new_obj["source_classname"] = cls
        _sync_sides_json_from_mesh(new_obj, primary_mat)
        context.scene.collection.objects.link(new_obj)

        for o in sel:
            bpy.data.objects.remove(o, do_unlink=True)
        context.view_layer.update()

        for o in context.view_layer.objects:
            if o is not None:
                o.select_set(False)
        new_obj.select_set(True)
        context.view_layer.objects.active = new_obj
        _invalidate_render_caches(context)
        self.report({"INFO"}, f"Merged {len(sel)} brushes into 1 convex solid ({len(mesh.polygons)} faces)")
        return {"FINISHED"}


# ==================== 3. 3-POINT CLIPPING TOOL ====================

def clip_selected_by_plane(context, plane_co: Vector, plane_no: Vector, keep_mode: int = 0) -> int:
    """Slice selected brushes by arbitrary 3D plane (keep_mode: 0=Front, 1=Back, 2=Both)."""
    sel = [
        o for o in context.view_layer.objects
        if o.select_get() and o.type == "MESH" and o.data is not None and o.get("source_type", "") in ("brush", "")
    ]
    if not sel or plane_no.length < 1e-5:
        return 0
    n_world = plane_no.normalized()
    created = []

    def _bisect_copy(src_obj, normal_dir: Vector, suffix: str):
        mw = src_obj.matrix_world
        inv = mw.inverted()
        local_co = inv @ plane_co
        local_no = (inv.to_3x3().transposed().inverted() @ normal_dir).normalized() if abs(mw.determinant()) > 1e-6 else normal_dir

        bm = bmesh.new()
        try:
            bm.from_mesh(src_obj.data)
            geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
            bmesh.ops.bisect_plane(
                bm,
                geom=geom,
                dist=0.01,
                plane_co=local_co,
                plane_no=local_no,
                clear_inner=True,
                clear_outer=False,
            )
            # Cap the open cut loop
            open_edges = [e for e in bm.edges if len(e.link_faces) == 1]
            if open_edges:
                bmesh.ops.contextual_create(bm, geom=open_edges)
            if len(bm.faces) < 4:
                return None
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            mesh = bpy.data.meshes.new(f"{src_obj.name}_{suffix}")
            bm.to_mesh(mesh)
        finally:
            bm.free()

        for m in src_obj.data.materials:
            mesh.materials.append(m)
        _apply_world_box_uvs(mesh)
        mesh.update()
        new_obj = bpy.data.objects.new(f"{src_obj.name}_{suffix}", mesh)
        new_obj.matrix_world = mw.copy()
        new_obj["source_type"] = "brush"
        new_obj["source_classname"] = src_obj.get("source_classname", "worldspawn") or "worldspawn"
        mat_name = mesh.materials[0].name if mesh.materials and mesh.materials[0] else "DEV/DEV_MEASUREGENERIC01B"
        _sync_sides_json_from_mesh(new_obj, mat_name)
        context.scene.collection.objects.link(new_obj)
        return new_obj

    to_remove = []
    for obj in sel:
        parts = []
        if keep_mode in (0, 2):
            p = _bisect_copy(obj, n_world, "front")
            if p is not None:
                parts.append(p)
        if keep_mode in (1, 2):
            p = _bisect_copy(obj, -n_world, "back")
            if p is not None:
                parts.append(p)
        if parts:
            created.extend(parts)
            to_remove.append(obj)

    for o in to_remove:
        bpy.data.objects.remove(o, do_unlink=True)
    context.view_layer.update()
    for o in context.view_layer.objects:
        if o is not None:
            o.select_set(False)
    for o in created:
        o.select_set(True)
    if created:
        context.view_layer.objects.active = created[0]
    _invalidate_render_caches(context)
    return len(created)


class HAMMERPP_OT_clip_3point(bpy.types.Operator):
    """Hammer++ 3-Point / 2-Point Clipping Tool: pick 3 points in 3D/2D (C toggles 2/3-pt, Shift+X cycles keep side)."""
    bl_idname = "hammerpp.clip_3point"
    bl_label = "3-Point Clipping Tool"
    bl_description = "Click 3 points in 3D or 2D to define a custom 3D clipping plane with live red cut-away preview"
    bl_options = {"UNDO"}

    def _update_status(self, context):
        modes = ("Keep Front", "Keep Back", "Keep Both")
        pts_need = 3 if self._three_pt else 2
        context.workspace.status_text_set(
            f"Clip Tool ({'3-Point' if self._three_pt else '2-Point'}: {len(_CLIP3_PTS)}/{pts_need})  |  "
            f"Mode: {modes[_CLIP3_KEEP_MODE]}  |  "
            "[LMB] Place Point   [C] Toggle 2/3-Pt   [Shift+X] Cycle Side   [Enter] Cut   [ESC] Cancel"
        )

    def _recompute_normal(self, r3d):
        global _CLIP3_NORMAL
        if len(_CLIP3_PTS) >= 3:
            e1 = _CLIP3_PTS[1] - _CLIP3_PTS[0]
            e2 = _CLIP3_PTS[2] - _CLIP3_PTS[0]
            n = e1.cross(e2)
            _CLIP3_NORMAL = n.normalized() if n.length > 1e-4 else Vector((0, 0, 1))
        elif len(_CLIP3_PTS) == 2:
            d = _CLIP3_PTS[1] - _CLIP3_PTS[0]
            vdir = r3d.view_rotation @ Vector((0, 0, -1)) if r3d else Vector((0, 0, -1))
            n = d.cross(vdir)
            _CLIP3_NORMAL = n.normalized() if n.length > 1e-4 else Vector((1, 0, 0))
        else:
            _CLIP3_NORMAL = None

    def invoke(self, context, event):
        global _CLIP3_PTS, _CLIP3_NORMAL, _CLIP3_KEEP_MODE, _CLIP3_ACTIVE
        sel = [o for o in context.view_layer.objects if o.select_get() and o.type == "MESH"]
        if not sel:
            self.report({"WARNING"}, "Select one or more brushes to clip")
            return {"CANCELLED"}
        self._three_pt = True
        _CLIP3_PTS = []
        _CLIP3_NORMAL = None
        _CLIP3_KEEP_MODE = 0
        _CLIP3_ACTIVE = True
        context.window_manager.modal_handler_add(self)
        self._update_status(context)
        _tag_all_3d(context)
        return {"RUNNING_MODAL"}

    def _clear(self, context):
        global _CLIP3_PTS, _CLIP3_NORMAL, _CLIP3_ACTIVE
        _CLIP3_PTS = []
        _CLIP3_NORMAL = None
        _CLIP3_ACTIVE = False
        context.workspace.status_text_set(None)
        _tag_all_3d(context)

    def modal(self, context, event):
        global _CLIP3_KEEP_MODE
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._clear(context)
            return {"CANCELLED"}

        if event.type == "C" and event.value == "PRESS":
            self._three_pt = not self._three_pt
            if not self._three_pt and len(_CLIP3_PTS) > 2:
                _CLIP3_PTS[:] = _CLIP3_PTS[:2]
            self._recompute_normal(context.region_data)
            self._update_status(context)
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        if event.type == "X" and event.shift and event.value == "PRESS":
            _CLIP3_KEEP_MODE = (_CLIP3_KEEP_MODE + 1) % 3
            self._update_status(context)
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            need = 3 if self._three_pt else 2
            if len(_CLIP3_PTS) < need or _CLIP3_NORMAL is None:
                self.report({"WARNING"}, f"Place {need} clipping points first")
                return {"RUNNING_MODAL"}
            p0 = _CLIP3_PTS[0].copy()
            n0 = _CLIP3_NORMAL.copy()
            km = _CLIP3_KEEP_MODE
            self._clear(context)
            cnt = clip_selected_by_plane(context, p0, n0, keep_mode=km)
            self.report({"INFO"}, f"Clipped into {cnt} valid convex brush(es)")
            return {"FINISHED"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            region = context.region
            r3d = context.region_data
            if region is None or r3d is None:
                return {"PASS_THROUGH"}
            coord = (event.mouse_region_x, event.mouse_region_y)
            if r3d.view_perspective == "PERSP":
                orig = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
                dire = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()
                hit, loc, _nor, _idx, _obj, _mat = context.scene.ray_cast(context.view_layer.depsgraph, orig, dire)
                pt = loc if hit else (orig + dire * 256.0)
            else:
                pt = view3d_utils.region_2d_to_location_3d(region, r3d, coord, r3d.view_location)

            st = context.scene.hammerpp
            if st.snap_to_grid:
                g = max(1.0, float(st.grid_size))
                pt = Vector((round(pt.x / g) * g, round(pt.y / g) * g, round(pt.z / g) * g))

            need = 3 if self._three_pt else 2
            if len(_CLIP3_PTS) >= need:
                _CLIP3_PTS.pop(0)
            _CLIP3_PTS.append(pt)
            self._recompute_normal(r3d)
            self._update_status(context)
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


# ==================== 4. INTERACTIVE 3D TRANSFORM GIZMO ====================

def _gizmo_origin_and_axes(sel, local: bool = False):
    """Compute exact bounding-box center of selection so the 3D gizmo is centered cleanly on the object."""
    mn = [1e18, 1e18, 1e18]
    mx = [-1e18, -1e18, -1e18]
    for o in sel:
        if o.type == "MESH" and o.data is not None:
            mw = o.matrix_world
            for c in o.bound_box:
                wc = mw @ Vector(c)
                for ax in range(3):
                    if wc[ax] < mn[ax]: mn[ax] = wc[ax]
                    if wc[ax] > mx[ax]: mx[ax] = wc[ax]
        else:
            t = o.matrix_world.translation
            for ax in range(3):
                if t[ax] < mn[ax]: mn[ax] = t[ax]
                if t[ax] > mx[ax]: mx[ax] = t[ax]
    if mn[0] < 1e17:
        center = Vector(((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5))
    else:
        center = Vector((0.0, 0.0, 0.0))

    if local and len(sel) == 1:
        rot = sel[0].matrix_world.to_3x3().normalized()
        axes = (rot @ Vector((1, 0, 0)), rot @ Vector((0, 1, 0)), rot @ Vector((0, 0, 1)))
    else:
        axes = (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
    return center, axes


def hit_test_gizmo_axis(context, mouse_x: float, mouse_y: float):
    """Return 0 (X), 1 (Y), 2 (Z) if mouse is over the 3D gizmo arrow shaft, else -1."""
    region = context.region
    r3d = context.region_data
    if region is None or r3d is None or r3d.view_perspective != "PERSP":
        return -1
    sel = [o for o in context.view_layer.objects if o.select_get()]
    if not sel:
        return -1

    center, axes = _gizmo_origin_and_axes(sel, _GIZMO_LOCAL)
    fwd = r3d.view_rotation @ Vector((0, 0, -1))
    eye = r3d.view_location - fwd * r3d.view_distance
    arm = max(24.0, (center - eye).length * 0.16)

    p0 = view3d_utils.location_3d_to_region_2d(region, r3d, center)
    if p0 is None:
        return -1

    best_axis = -1
    best_dist = 14.0  # pixels
    m = Vector((mouse_x, mouse_y))
    for ax_i, ax_v in enumerate(axes):
        p1 = view3d_utils.location_3d_to_region_2d(region, r3d, center + ax_v * arm)
        if p1 is None:
            continue
        seg = p1 - p0
        seg_len2 = seg.length_squared
        if seg_len2 < 4.0:
            continue
        t = max(0.15, min(1.15, (m - p0).dot(seg) / seg_len2))
        closest = p0 + seg * t
        d = (m - closest).length
        if d < best_dist:
            best_dist = d
            best_axis = ax_i
    return best_axis


class HAMMERPP_OT_gizmo_drag_3d(bpy.types.Operator):
    """Interactive Hammer++ 3D Transform Gizmo (drag RGB X/Y/Z handles in 3D for Move/Rotate/Scale)."""
    bl_idname = "hammerpp.gizmo_drag_3d"
    bl_label = "3D Gizmo Transform"
    bl_description = "Drag RGB 3D Gizmo axes to Move, Rotate, or Scale selection in 3D viewport"
    bl_options = {"UNDO"}

    axis: bpy.props.IntProperty(default=-1, min=-1, max=2)

    def invoke(self, context, event):
        global _GIZMO_ACTIVE_AXIS, _GIZMO_HUD_TEXT, _GIZMO_GUIDE_LINE
        st = context.scene.hammerpp
        if not getattr(st, "show_3d_gizmo", True) or st.active_tool != "SELECT":
            return {"PASS_THROUGH"}
        if context.region_data is None or context.region_data.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if not sel:
            return {"PASS_THROUGH"}

        ax = self.axis if self.axis >= 0 else hit_test_gizmo_axis(context, event.mouse_region_x, event.mouse_region_y)
        if ax < 0:
            return {"PASS_THROUGH"}

        self._axis = ax
        self._sel = sel
        self._orig_locs = [o.location.copy() for o in sel]
        self._orig_rots = [o.rotation_euler.copy() for o in sel]
        self._orig_scales = [o.scale.copy() for o in sel]
        self._center, self._axes = _gizmo_origin_and_axes(sel, _GIZMO_LOCAL)
        self._axis_vec = self._axes[ax]
        self._start_mouse = Vector((event.mouse_region_x, event.mouse_region_y))

        p0 = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, self._center)
        p1 = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, self._center + self._axis_vec * 64.0)
        if p0 is None or p1 is None or (p1 - p0).length < 1.0:
            self._screen_dir = Vector((1.0, 0.0))
            self._hu_per_px = 1.0
        else:
            d = p1 - p0
            self._screen_dir = d.normalized()
            self._hu_per_px = 64.0 / d.length

        _GIZMO_ACTIVE_AXIS = ax
        _GIZMO_GUIDE_LINE = (tuple(self._center - self._axis_vec * 2048.0), tuple(self._center + self._axis_vec * 2048.0))
        _GIZMO_HUD_TEXT = f"{_GIZMO_MODE} {'XYZ'[ax]}: 0"
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            f"3D Gizmo ({_GIZMO_MODE} {'XYZ'[ax]})  |  [G] Move   [R] Rotate   [S] Scale   [L] Local/Global   [Alt] Free   [LMB Release] Apply"
        )
        _tag_all_3d(context)
        return {"RUNNING_MODAL"}

    def _end(self, context):
        global _GIZMO_ACTIVE_AXIS, _GIZMO_HUD_TEXT, _GIZMO_GUIDE_LINE
        _GIZMO_ACTIVE_AXIS = -1
        _GIZMO_HUD_TEXT = ""
        _GIZMO_GUIDE_LINE = None
        context.workspace.status_text_set(None)
        _invalidate_render_caches(context)

    def modal(self, context, event):
        global _GIZMO_MODE, _GIZMO_LOCAL, _GIZMO_HUD_TEXT
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            for o, l, r, s in zip(self._sel, self._orig_locs, self._orig_rots, self._orig_scales):
                o.location = l
                o.rotation_euler = r
                o.scale = s
            self._end(context)
            return {"CANCELLED"}

        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self._end(context)
            return {"FINISHED"}

        if event.type == "G" and event.value == "PRESS":
            _GIZMO_MODE = "MOVE"
        elif event.type == "R" and event.value == "PRESS":
            _GIZMO_MODE = "ROTATE"
        elif event.type == "S" and event.value == "PRESS":
            _GIZMO_MODE = "SCALE"
        elif event.type == "L" and event.value == "PRESS":
            _GIZMO_LOCAL = not _GIZMO_LOCAL

        if event.type == "MOUSEMOVE":
            cur = Vector((event.mouse_region_x, event.mouse_region_y))
            delta_px = (cur - self._start_mouse).dot(self._screen_dir)
            st = context.scene.hammerpp
            g = max(1.0, float(st.grid_size))
            ax_ch = "XYZ"[self._axis]

            if _GIZMO_MODE == "MOVE":
                dist = delta_px * self._hu_per_px
                if st.snap_to_grid and not event.alt:
                    dist = round(dist / g) * g
                off = self._axis_vec * dist
                for o, l in zip(self._sel, self._orig_locs):
                    o.location = l + off
                _GIZMO_HUD_TEXT = f"Move {ax_ch}: {dist:+.1f} HU"
            elif _GIZMO_MODE == "ROTATE":
                deg = delta_px * 0.5
                if st.snap_to_grid and not event.alt:
                    deg = round(deg / 15.0) * 15.0
                rad = math.radians(deg)
                for o, r in zip(self._sel, self._orig_rots):
                    nr = r.copy()
                    nr[self._axis] += rad
                    o.rotation_euler = nr
                _GIZMO_HUD_TEXT = f"Rotate {ax_ch}: {deg:+.1f}°"
            elif _GIZMO_MODE == "SCALE":
                fac = max(0.1, 1.0 + delta_px * 0.005)
                if st.snap_to_grid and not event.alt:
                    fac = max(0.125, round(fac * 8.0) / 8.0)
                for o, s in zip(self._sel, self._orig_scales):
                    ns = s.copy()
                    ns[self._axis] = s[self._axis] * fac
                    o.scale = ns
                _GIZMO_HUD_TEXT = f"Scale {ax_ch}: {fac:.2f}x"

            _invalidate_render_caches(context)
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


class HAMMERPP_OT_hotkey_transform(bpy.types.Operator):
    """Hotkey Move (G), Rotate (R), or Scale (Alt+S) for selected objects with X/Y/Z axis lock & live HUD."""
    bl_idname = "hammerpp.hotkey_transform"
    bl_label = "Transform Selected (G / R / Alt+S)"
    bl_description = "Interactively Move (G), Rotate (R), or Scale (Alt+S) selected objects (press X/Y/Z to lock axis)"
    bl_options = {"UNDO"}

    mode: bpy.props.EnumProperty(
        items=[("MOVE", "Move", ""), ("ROTATE", "Rotate", ""), ("SCALE", "Scale", "")],
        default="MOVE",
    )

    def invoke(self, context, event):
        global _GIZMO_ACTIVE_AXIS, _GIZMO_HUD_TEXT, _GIZMO_GUIDE_LINE
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if not sel or context.region_data is None:
            return {"PASS_THROUGH"}
        self._sel = sel
        self._orig_locs = [o.location.copy() for o in sel]
        self._orig_rots = [o.rotation_euler.copy() for o in sel]
        self._orig_scales = [o.scale.copy() for o in sel]
        self._center, _ = _gizmo_origin_and_axes(sel, False)
        self._start_mouse = Vector((event.mouse_region_x, event.mouse_region_y))
        self._lock_axis = -1  # -1 free/Z, 0 X, 1 Y, 2 Z
        self._r3d = context.region_data
        self._region = context.region

        _GIZMO_ACTIVE_AXIS = -1
        _GIZMO_GUIDE_LINE = None
        _GIZMO_HUD_TEXT = f"{self.mode} (press X/Y/Z to lock axis)"
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            f"{self.mode}  |  [X / Y / Z] Lock Axis   [Alt] Free   [LMB / Enter] Confirm   [RMB / ESC] Cancel"
        )
        _tag_all_3d(context)
        return {"RUNNING_MODAL"}

    def _end(self, context):
        global _GIZMO_ACTIVE_AXIS, _GIZMO_HUD_TEXT, _GIZMO_GUIDE_LINE
        _GIZMO_ACTIVE_AXIS = -1
        _GIZMO_HUD_TEXT = ""
        _GIZMO_GUIDE_LINE = None
        context.workspace.status_text_set(None)
        _invalidate_render_caches(context)

    def modal(self, context, event):
        global _GIZMO_ACTIVE_AXIS, _GIZMO_HUD_TEXT, _GIZMO_GUIDE_LINE
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            for o, l, r, s in zip(self._sel, self._orig_locs, self._orig_rots, self._orig_scales):
                o.location = l
                o.rotation_euler = r
                o.scale = s
            self._end(context)
            return {"CANCELLED"}

        if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            self._end(context)
            return {"FINISHED"}

        if event.type in {"X", "Y", "Z"} and event.value == "PRESS":
            ax = {"X": 0, "Y": 1, "Z": 2}[event.type]
            self._lock_axis = -1 if self._lock_axis == ax else ax
            _GIZMO_ACTIVE_AXIS = self._lock_axis
            if self._lock_axis >= 0:
                av = Vector((1 if ax == 0 else 0, 1 if ax == 1 else 0, 1 if ax == 2 else 0))
                _GIZMO_GUIDE_LINE = (tuple(self._center - av * 2048.0), tuple(self._center + av * 2048.0))
            else:
                _GIZMO_GUIDE_LINE = None
            _tag_all_3d(context)
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            st = context.scene.hammerpp
            g = max(1.0, float(st.grid_size))
            dx = event.mouse_region_x - self._start_mouse.x
            dy = event.mouse_region_y - self._start_mouse.y

            if self.mode == "MOVE":
                p0 = view3d_utils.region_2d_to_location_3d(self._region, self._r3d, self._start_mouse, self._center)
                p1 = view3d_utils.region_2d_to_location_3d(self._region, self._r3d, (event.mouse_region_x, event.mouse_region_y), self._center)
                off = p1 - p0
                if self._lock_axis >= 0:
                    off = Vector((off.x if self._lock_axis == 0 else 0.0,
                                  off.y if self._lock_axis == 1 else 0.0,
                                  off.z if self._lock_axis == 2 else 0.0))
                if st.snap_to_grid and not event.alt:
                    off = Vector((round(off.x / g) * g, round(off.y / g) * g, round(off.z / g) * g))
                for o, l in zip(self._sel, self._orig_locs):
                    o.location = l + off
                _GIZMO_HUD_TEXT = f"Move: ({off.x:+.0f}, {off.y:+.0f}, {off.z:+.0f}) HU"
            elif self.mode == "ROTATE":
                ax = self._lock_axis if self._lock_axis >= 0 else 2
                deg = dx * 0.5
                if st.snap_to_grid and not event.alt:
                    deg = round(deg / 15.0) * 15.0
                rad = math.radians(deg)
                for o, r in zip(self._sel, self._orig_rots):
                    nr = r.copy()
                    nr[ax] += rad
                    o.rotation_euler = nr
                _GIZMO_HUD_TEXT = f"Rotate {'XYZ'[ax]}: {deg:+.1f}°"
            elif self.mode == "SCALE":
                fac = max(0.1, 1.0 + (dx + dy) * 0.004)
                if st.snap_to_grid and not event.alt:
                    fac = max(0.125, round(fac * 8.0) / 8.0)
                for o, s in zip(self._sel, self._orig_scales):
                    if self._lock_axis >= 0:
                        ns = s.copy()
                        ns[self._lock_axis] = s[self._lock_axis] * fac
                        o.scale = ns
                    else:
                        o.scale = s * fac
                ax_s = "XYZ"[self._lock_axis] if self._lock_axis >= 0 else "ALL"
                _GIZMO_HUD_TEXT = f"Scale {ax_s}: {fac:.2f}x"

            _invalidate_render_caches(context)
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


class HAMMERPP_OT_gizmo_set_mode(bpy.types.Operator):
    """Switch 3D Gizmo mode (MOVE / ROTATE / SCALE) or toggle Local/Global orientation."""
    bl_idname = "hammerpp.gizmo_set_mode"
    bl_label = "Set 3D Gizmo Mode"

    mode: bpy.props.StringProperty(default="MOVE")
    toggle_local: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        global _GIZMO_MODE, _GIZMO_LOCAL
        st = context.scene.hammerpp
        st.show_3d_gizmo = True
        if self.toggle_local:
            _GIZMO_LOCAL = not _GIZMO_LOCAL
        elif self.mode in ("MOVE", "ROTATE", "SCALE"):
            _GIZMO_MODE = self.mode
        _tag_all_3d(context)
        self.report({"INFO"}, f"3D Gizmo: {_GIZMO_MODE} ({'Local' if _GIZMO_LOCAL else 'Global'})")
        return {"FINISHED"}


# ==================== 5. PROPPER++ (BRUSHES -> .SMD/.QC/.MDL) ====================

def export_brushes_to_smd_qc(objs, output_dir: str, model_rel_name: str, surfaceprop: str = "concrete"):
    """Write clean Source Engine reference .smd, collision _phys.smd, and .qc file from selected brushes."""
    os.makedirs(output_dir, exist_ok=True)
    clean_name = model_rel_name.replace("\\", "/").strip("/")
    if clean_name.endswith(".mdl"):
        clean_name = clean_name[:-4]
    base = os.path.basename(clean_name) or "custom_prop"

    # Compute combined pivot center (bottom-center of AABB like Source props)
    all_pts = []
    for o in objs:
        mw = o.matrix_world
        all_pts.extend(mw @ Vector(c) for c in o.bound_box)
    pivot = Vector((
        (min(p.x for p in all_pts) + max(p.x for p in all_pts)) * 0.5,
        (min(p.y for p in all_pts) + max(p.y for p in all_pts)) * 0.5,
        min(p.z for p in all_pts),
    ))

    ref_smd_path = os.path.join(output_dir, f"{base}.smd")
    phys_smd_path = os.path.join(output_dir, f"{base}_phys.smd")
    qc_path = os.path.join(output_dir, f"{base}.qc")

    cdmaterials = set()
    ref_lines = [
        "version 1",
        "nodes",
        '0 "static_prop" -1',
        "end",
        "skeleton",
        "time 0",
        "0 0.000000 0.000000 0.000000 0.000000 0.000000 0.000000",
        "end",
        "triangles",
    ]
    phys_lines = list(ref_lines)

    tri_count = 0
    for o in objs:
        mesh = o.data
        mw = o.matrix_world
        rot = mw.to_3x3()
        mesh.calc_loop_triangles()
        uv_layer = mesh.uv_layers.active.data if mesh.uv_layers.active else None

        for tri in mesh.loop_triangles:
            mat_name = "dev/dev_measuregeneric01b"
            if tri.material_index < len(mesh.materials) and mesh.materials[tri.material_index]:
                mat_name = mesh.materials[tri.material_index].name.replace("\\", "/")
            if "nodraw" in mat_name.lower():
                continue
            mat_dir = os.path.dirname(mat_name)
            if mat_dir:
                cdmaterials.add(mat_dir + "/")
            mat_base = os.path.basename(mat_name)

            ref_lines.append(mat_base)
            phys_lines.append("phys")
            for li in tri.loops:
                vi = mesh.loops[li].vertex_index
                wp = (mw @ mesh.vertices[vi].co) - pivot
                wn = (rot @ mesh.vertices[vi].normal).normalized()
                if uv_layer is not None:
                    u, v = uv_layer[li].uv.x, uv_layer[li].uv.y
                else:
                    u, v = 0.0, 0.0
                row = f"0 {wp.x:.4f} {wp.y:.4f} {wp.z:.4f} {wn.x:.4f} {wn.y:.4f} {wn.z:.4f} {u:.4f} {v:.4f}"
                ref_lines.append(row)
                phys_lines.append(row)
            tri_count += 1

    ref_lines.append("end\n")
    phys_lines.append("end\n")

    with open(ref_smd_path, "w", encoding="utf-8") as f:
        f.write("\n".join(ref_lines))
    with open(phys_smd_path, "w", encoding="utf-8") as f:
        f.write("\n".join(phys_lines))

    if not cdmaterials:
        cdmaterials.add("dev/")
    qc_lines = [
        f'$modelname "{clean_name}.mdl"',
        "$staticprop",
        "$origin 0 0 0 0",
        f'$body "Body" "{base}.smd"',
        f'$surfaceprop "{surfaceprop}"',
        *[f'$cdmaterials "{d}"' for d in sorted(cdmaterials)],
        f'$sequence "idle" "{base}.smd" fps 1',
        f'$collisionmodel "{base}_phys.smd" {{',
        "    $concave",
        "    $maxconvexpieces 32",
        "}",
    ]
    with open(qc_path, "w", encoding="utf-8") as f:
        f.write("\n".join(qc_lines) + "\n")

    return {
        "qc": qc_path,
        "smd": ref_smd_path,
        "phys_smd": phys_smd_path,
        "pivot": pivot,
        "tris": tri_count,
        "mdl_rel": f"models/{clean_name}.mdl",
    }


class HAMMERPP_OT_propper_export(bpy.types.Operator):
    """Propper++: convert selected brushes into a Source Engine .smd/.qc/.mdl static prop."""
    bl_idname = "hammerpp.propper_export"
    bl_label = "Propper++ (Brushes to .mdl)"
    bl_description = "Convert selected brushes into Source Engine .smd + _phys.smd + .qc (and compile .mdl if studiomdl is found)"
    bl_options = {"UNDO"}

    model_name: bpy.props.StringProperty(
        name="Model Name",
        default="props_custom/my_prop",
        description="Relative model path under models/ (without .mdl)",
    )
    surfaceprop: bpy.props.StringProperty(name="Surfaceprop", default="concrete")
    output_dir: bpy.props.StringProperty(
        name="Output Folder",
        default=os.path.expanduser("~/blendersmashing_propper"),
        subtype="DIR_PATH",
    )
    replace_with_prop: bpy.props.BoolProperty(
        name="Replace Brushes with prop_static",
        default=False,
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=440)

    def execute(self, context):
        sel = [
            o for o in context.view_layer.objects
            if o.select_get() and o.type == "MESH" and o.data is not None
        ]
        if not sel:
            self.report({"WARNING"}, "Select one or more brushes to convert with Propper++")
            return {"CANCELLED"}

        info = export_brushes_to_smd_qc(sel, self.output_dir, self.model_name, self.surfaceprop)

        # Optional automatic studiomdl compilation if present in PATH
        studiomdl = shutil.which("studiomdl") or shutil.which("studiomdl.exe")
        compiled = False
        if studiomdl:
            try:
                rc = subprocess.run([studiomdl, "-nop4", info["qc"]], capture_output=True, timeout=30)
                compiled = (rc.returncode == 0)
            except Exception:
                compiled = False

        if self.replace_with_prop:
            # Merge visual mesh into a single prop_static object at pivot
            bm = bmesh.new()
            try:
                for o in sel:
                    mw = o.matrix_world
                    tmp = o.data.copy()
                    tmp.transform(mw)
                    bm.from_mesh(tmp)
                    bpy.data.meshes.remove(tmp)
                for v in bm.verts:
                    v.co -= info["pivot"]
                pmesh = bpy.data.meshes.new(os.path.basename(self.model_name))
                bm.to_mesh(pmesh)
            finally:
                bm.free()
            for m in sel[0].data.materials:
                pmesh.materials.append(m)
            pmesh.update()
            pobj = bpy.data.objects.new(f"prop_static_{os.path.basename(self.model_name)}", pmesh)
            pobj.location = info["pivot"]
            pobj["source_type"] = "entity"
            pobj["source_classname"] = "prop_static"
            pobj["source_has_mdl_mesh"] = True
            pobj["source_kv_json"] = json.dumps({
                "classname": "prop_static",
                "model": info["mdl_rel"],
                "angles": "0 0 0",
                "solid": "6",
            })
            pobj["source_connections_json"] = "[]"
            context.scene.collection.objects.link(pobj)
            for o in sel:
                bpy.data.objects.remove(o, do_unlink=True)
            pobj.select_set(True)
            context.view_layer.objects.active = pobj
            _invalidate_render_caches(context)

        status = "compiled .mdl!" if compiled else f"exported .qc + .smd ({info['tris']} tris) -> {info['qc']}"
        self.report({"INFO"}, f"Propper++ {status}")
        return {"FINISHED"}


# ==================== 6. 3D DISPLACEMENT ALPHA / 4-WAY BLEND PAINT ====================

class HAMMERPP_OT_disp_paint_alpha_3d(bpy.types.Operator):
    """3D Displacement Alpha / 4-Way Blend Paint Brush (LMB Paint Up, Shift+LMB Paint Down, 1-4 Channel)."""
    bl_idname = "hammerpp.disp_paint_alpha_3d"
    bl_label = "3D Displacement Alpha Paint"
    bl_description = "Paint texture blend alpha (WorldVertexTransition / 4-way blend) directly on displacements in 3D"
    bl_options = {"UNDO"}

    radius: bpy.props.FloatProperty(name="Brush Radius (HU)", default=128.0, min=16.0, max=512.0)
    strength: bpy.props.FloatProperty(name="Alpha Step (0-255)", default=36.0, min=4.0, max=255.0)
    channel: bpy.props.IntProperty(name="Blend Channel (1-4)", default=1, min=1, max=4)

    def _update_status(self, context):
        context.workspace.status_text_set(
            f"Disp Alpha Paint  |  Channel: {self.channel}/4   Radius: {int(self.radius)} HU  |  "
            "[LMB] Paint +   [Shift+LMB] Paint -   [1-4] Channel   [[ / ]] Radius   [ESC/RMB] Done"
        )

    def invoke(self, context, event):
        self._painting = False
        self._touched = set()
        context.window_manager.modal_handler_add(self)
        self._update_status(context)
        return {"RUNNING_MODAL"}

    def _apply_alpha_at(self, context, event):
        region = context.region
        r3d = context.region_data
        if region is None or r3d is None or r3d.view_perspective != "PERSP":
            return
        coord = (event.mouse_region_x, event.mouse_region_y)
        orig = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        dire = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()
        hit, loc, _nor, _idx, hit_obj, _mat = context.scene.ray_cast(context.view_layer.depsgraph, orig, dire)
        if not hit or hit_obj is None or hit_obj.get("source_type") != "displacement":
            return

        mesh = hit_obj.data
        nv = len(mesh.vertices)
        if nv == 0:
            return
        inv_w = hit_obj.matrix_world.inverted()
        local_hit = inv_w @ loc
        r2 = self.radius * self.radius
        sign = -1.0 if event.shift else 1.0

        # Read or initialize per-vertex alpha array (0..255) in source_disp_json
        try:
            dmeta = json.loads(hit_obj.get("source_disp_json", "{}"))
        except Exception:
            dmeta = {}
        key = "alphas" if self.channel == 1 else f"alphas_ch{self.channel}"
        alphas = dmeta.get(key)
        if not isinstance(alphas, list) or len(alphas) != nv:
            alphas = [0.0] * nv

        changed = False
        for i, v in enumerate(mesh.vertices):
            d2 = (v.co - local_hit).length_squared
            if d2 < r2:
                w = math.exp(-3.0 * d2 / max(r2, 1.0))
                alphas[i] = max(0.0, min(255.0, alphas[i] + sign * self.strength * w))
                changed = True

        if not changed:
            return

        dmeta[key] = [round(a, 1) for a in alphas]
        hit_obj["source_disp_json"] = json.dumps(dmeta)

        # Store in Blender vertex color attribute so viewport & exporters can visualize it
        ca = mesh.color_attributes.get("disp_alpha")
        if ca is None:
            ca = mesh.color_attributes.new(name="disp_alpha", type="BYTE_COLOR", domain="POINT")
        for i, a in enumerate(alphas):
            f = a / 255.0
            ca.data[i].color = (f, f, f, 1.0)
        mesh.update()
        self._touched.add(hit_obj.name)
        _invalidate_render_caches(context)

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            context.workspace.status_text_set(None)
            self.report({"INFO"}, f"Displacement Alpha Paint finished ({len(self._touched)} displacement(s) painted)")
            return {"FINISHED"}
        if event.type in {"ONE", "TWO", "THREE", "FOUR"} and event.value == "PRESS":
            self.channel = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4}[event.type]
            self._update_status(context)
            return {"RUNNING_MODAL"}
        if event.type == "LEFT_BRACKET" and event.value == "PRESS":
            self.radius = max(16.0, self.radius * 0.8)
            self._update_status(context)
            return {"RUNNING_MODAL"}
        if event.type == "RIGHT_BRACKET" and event.value == "PRESS":
            self.radius = min(512.0, self.radius * 1.25)
            self._update_status(context)
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE":
            if event.value == "PRESS":
                self._painting = True
                self._apply_alpha_at(context, event)
                return {"RUNNING_MODAL"}
            elif event.value == "RELEASE":
                self._painting = False
                return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE" and self._painting:
            self._apply_alpha_at(context, event)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def cancel(self, context):
        context.workspace.status_text_set(None)


CLASSES = (
    HAMMERPP_OT_polygon_tool_2d,
    HAMMERPP_OT_merge_brushes,
    HAMMERPP_OT_clip_3point,
    HAMMERPP_OT_gizmo_drag_3d,
    HAMMERPP_OT_hotkey_transform,
    HAMMERPP_OT_gizmo_set_mode,
    HAMMERPP_OT_propper_export,
    HAMMERPP_OT_disp_paint_alpha_3d,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
