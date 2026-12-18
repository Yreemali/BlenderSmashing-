"""Quick-Fix Module for Selected Objects (Модуль быстрого исправления выделенных) in BlenderSmashing++.

Provides 1-click surgical fixes for currently selected brushes & entities:
  1. Smart Quick-Fix All Selected — snaps micro off-grid vertices, closes narrow gaps between
     selected brushes by extending facing faces, fixes inverted normals & degenerate geometry.
  2. Close Gaps Between Selected  — pulls/extends facing vertices of selected brushes across
     micro-gaps (<= gap_max_hu) so seams become 100% airtight without adding extra brushes.
  3. Snap Selected to Integer / Grid — snaps brush vertices to clean integer HU (or active grid).
  4. Fix Invalid / Inverted Brushes — fixes negative scale, inverted normals, degenerate edges,
     and enforces Source-valid convexity.
  5. Patch Detected Gaps on Selected — places NODRAW sealing brushes on all detected gaps/holes
     touching any currently selected object.
  6. Auto-NODRAW Hidden Faces — applies TOOLS/TOOLSNODRAW to completely buried faces between
     adjacent selected brushes for cleaner VVIS/VRAD compilation.
"""

import math
import bpy
import bmesh
from mathutils import Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


def _get_selected_brushes(context):
    return [
        o for o in context.view_layer.objects
        if o.select_get() and o.type == "MESH" and o.data is not None and o.get("source_type", "") in ("brush", "")
    ]


def _world_aabb(obj):
    mw = obj.matrix_world
    pts = [mw @ Vector(c) for c in obj.bound_box]
    return (
        (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)),
        (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)),
    )


def _refresh_viewports(context):
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    from . import gap_finder
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if gap_finder.get_gaps():
        st = context.scene.hammerpp
        gap_finder.run_gap_scan(
            context.scene,
            max_gap_hu=float(st.gap_max_hu),
            check_micro=bool(st.gap_check_micro),
            check_void=bool(st.gap_check_void),
            check_offgrid=bool(st.gap_check_offgrid),
        )
    if not bpy.app.background and context.screen:
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _snap_brush_vertices(obj, step: float = 1.0, only_micro_offgrid: bool = False) -> int:
    """Snap vertices of a brush mesh in world space to multiples of `step` HU."""
    mesh = obj.data
    mw = obj.matrix_world
    inv = mw.inverted()
    moved = 0
    for v in mesh.vertices:
        wp = mw @ v.co
        nx = round(wp.x / step) * step
        ny = round(wp.y / step) * step
        nz = round(wp.z / step) * step
        dx, dy, dz = abs(wp.x - nx), abs(wp.y - ny), abs(wp.z - nz)
        if only_micro_offgrid:
            if max(dx, dy, dz) > 0.48 or max(dx, dy, dz) < 0.001:
                continue
        else:
            if max(dx, dy, dz) < 1e-4:
                continue
        v.co = inv @ Vector((nx, ny, nz))
        moved += 1
    if moved:
        mesh.update()
    return moved


def _close_gaps_between_brushes(objs, max_gap_hu: float = 4.0, min_overlap_hu: float = 2.0) -> int:
    """Close narrow gaps between pairs of selected brushes by snapping their facing vertices to meet."""
    if len(objs) < 2:
        return 0

    closed = 0
    aabbs = [_world_aabb(o) for o in objs]
    n = len(objs)

    for i in range(n):
        mn_i, mx_i = aabbs[i]
        for j in range(i + 1, n):
            mn_j, mx_j = aabbs[j]
            gx = max(mn_j[0] - mx_i[0], mn_i[0] - mx_j[0])
            gy = max(mn_j[1] - mx_i[1], mn_i[1] - mx_j[1])
            gz = max(mn_j[2] - mx_i[2], mn_i[2] - mx_j[2])
            gaps = (gx, gy, gz)

            gap_axis = -1
            for ax in range(3):
                if 0.005 <= gaps[ax] <= max_gap_hu:
                    o1, o2 = (ax + 1) % 3, (ax + 2) % 3
                    if -gaps[o1] >= min_overlap_hu and -gaps[o2] >= min_overlap_hu:
                        gap_axis = ax
                        break
            if gap_axis < 0:
                continue

            # Determine which side of i faces j along gap_axis
            if mx_i[gap_axis] <= mn_j[gap_axis]:
                lo_obj, hi_obj = objs[i], objs[j]
                lo_edge, hi_edge = mx_i[gap_axis], mn_j[gap_axis]
            else:
                lo_obj, hi_obj = objs[j], objs[i]
                lo_edge, hi_edge = mx_j[gap_axis], mn_i[gap_axis]

            # Meet cleanly at integer midpoint (or nearest clean coordinate)
            meet = round((lo_edge + hi_edge) * 0.5)
            if not (lo_edge - 0.5 <= meet <= hi_edge + 0.5):
                meet = (lo_edge + hi_edge) * 0.5

            tol = 0.35
            for obj, target_edge in ((lo_obj, lo_edge), (hi_obj, hi_edge)):
                mw = obj.matrix_world
                inv = mw.inverted()
                changed = False
                for v in obj.data.vertices:
                    wp = mw @ v.co
                    if abs(wp[gap_axis] - target_edge) <= tol:
                        wp[gap_axis] = meet
                        v.co = inv @ wp
                        changed = True
                if changed:
                    obj.data.update()

            aabbs[i] = _world_aabb(objs[i])
            aabbs[j] = _world_aabb(objs[j])
            closed += 1

    return closed


def _fix_invalid_brush(obj) -> bool:
    """Fix negative scale, inverted normals, degenerate faces/edges, and non-convexity on a brush."""
    fixed = False
    # 1. Bake negative scale into mesh so winding isn't inverted
    if obj.scale.x < 0 or obj.scale.y < 0 or obj.scale.z < 0:
        sx, sy, sz = obj.scale
        for v in obj.data.vertices:
            v.co.x *= sx
            v.co.y *= sy
            v.co.z *= sz
        obj.scale = (1.0, 1.0, 1.0)
        obj.data.update()
        fixed = True

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        before_v = len(bm.verts)
        before_f = len(bm.faces)

        # 2. Remove duplicate vertices & degenerate zero-area geometry
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.01)
        bmesh.ops.dissolve_degenerate(bm, dist=0.01, edges=bm.edges[:])

        # 3. Ensure outward-facing normals
        bm.normal_update()
        vol = bm.calc_volume(signed=True)
        if vol < 0.0:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            fixed = True

        # 4. Enforce convex hull if any edge is concave (angle < -1 deg)
        is_concave = False
        for e in bm.edges:
            if len(e.link_faces) == 2:
                ang = e.calc_face_angle_signed(0.0)
                if ang < -0.02:
                    is_concave = True
                    break
        if is_concave and len(bm.verts) >= 4:
            bmesh.ops.convex_hull(bm, input=bm.verts[:])
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
            fixed = True

        if len(bm.verts) != before_v or len(bm.faces) != before_f:
            fixed = True

        if fixed:
            bm.to_mesh(obj.data)
            obj.data.update()
    finally:
        bm.free()

    return fixed


def _auto_nodraw_hidden_faces(objs) -> int:
    """Apply TOOLS/TOOLSNODRAW to faces of selected brushes completely touching another selected brush."""
    if len(objs) < 2:
        return 0
    from .. import textures
    nodraw_mat = textures.get_or_create_source_material("TOOLS/TOOLSNODRAW")
    aabbs = [_world_aabb(o) for o in objs]
    changed_faces = 0

    for i, obj in enumerate(objs):
        mesh = obj.data
        mw = obj.matrix_world
        rot = mw.to_3x3()
        mat_idx = -1
        for idx, m in enumerate(mesh.materials):
            if m is not None and "nodraw" in m.name.lower():
                mat_idx = idx
                break

        for poly in mesh.polygons:
            cur_m = mesh.materials[poly.material_index] if poly.material_index < len(mesh.materials) else None
            if cur_m is not None and "nodraw" in cur_m.name.lower():
                continue
            center = mw @ poly.center
            normal = (rot @ poly.normal).normalized()
            probe = center + normal * 0.25

            # Check if probe point is strictly inside another selected brush's AABB
            buried = False
            for j, (mn_j, mx_j) in enumerate(aabbs):
                if j == i:
                    continue
                if (mn_j[0] - 0.1 <= probe.x <= mx_j[0] + 0.1 and
                        mn_j[1] - 0.1 <= probe.y <= mx_j[1] + 0.1 and
                        mn_j[2] - 0.1 <= probe.z <= mx_j[2] + 0.1):
                    buried = True
                    break
            if buried:
                if mat_idx < 0:
                    mesh.materials.append(nodraw_mat)
                    mat_idx = len(mesh.materials) - 1
                poly.material_index = mat_idx
                changed_faces += 1
        if changed_faces:
            mesh.update()

    return changed_faces


# ==================== OPERATORS ====================

class HAMMERPP_OT_quick_fix_selected(bpy.types.Operator):
    """Smart 1-Click Quick-Fix for Selected Objects: snap micro off-grid, close gaps, fix normals/convexity."""
    bl_idname = "hammerpp.quick_fix_selected"
    bl_label = "Quick-Fix Selected (All)"
    bl_description = "Snap off-grid vertices, close narrow gaps between selected brushes, and fix invalid/inverted geometry"
    bl_options = {"UNDO"}

    def execute(self, context):
        objs = _get_selected_brushes(context)
        if not objs:
            self.report({"WARNING"}, "Select one or more brushes first")
            return {"CANCELLED"}

        st = context.scene.hammerpp
        snapped_v = sum(_snap_brush_vertices(o, step=1.0, only_micro_offgrid=True) for o in objs)
        closed_g = _close_gaps_between_brushes(objs, max_gap_hu=float(st.gap_max_hu))
        fixed_b = sum(1 for o in objs if _fix_invalid_brush(o))

        _refresh_viewports(context)
        self.report(
            {"INFO"},
            f"Quick-Fix ({len(objs)} obj): {closed_g} gap(s) closed, {snapped_v} off-grid vert(s) snapped, {fixed_b} brush(es) repaired",
        )
        return {"FINISHED"}


class HAMMERPP_OT_quick_fix_close_gaps(bpy.types.Operator):
    """Close narrow gaps between selected brushes by extending their facing vertices cleanly."""
    bl_idname = "hammerpp.quick_fix_close_gaps"
    bl_label = "Close Gaps (Selected)"
    bl_description = "Extend facing vertices of selected brushes to seal narrow cracks between them"
    bl_options = {"UNDO"}

    def execute(self, context):
        objs = _get_selected_brushes(context)
        if len(objs) < 2:
            self.report({"WARNING"}, "Select at least 2 brushes to close gaps between them")
            return {"CANCELLED"}
        st = context.scene.hammerpp
        closed = _close_gaps_between_brushes(objs, max_gap_hu=float(st.gap_max_hu))
        _refresh_viewports(context)
        self.report({"INFO"}, f"Closed {closed} gap(s) between {len(objs)} selected brushes")
        return {"FINISHED"}


class HAMMERPP_OT_quick_fix_snap_grid(bpy.types.Operator):
    """Snap all vertices of selected brushes to integer HU or active grid step."""
    bl_idname = "hammerpp.quick_fix_snap_grid"
    bl_label = "Snap Selected to Grid"
    bl_description = "Snap vertices of selected brushes cleanly to integer HU or active grid size"
    bl_options = {"UNDO"}

    use_active_grid: bpy.props.BoolProperty(name="Use Active Grid Size", default=False)

    def execute(self, context):
        objs = _get_selected_brushes(context)
        if not objs:
            self.report({"WARNING"}, "Select one or more brushes first")
            return {"CANCELLED"}
        st = context.scene.hammerpp
        step = max(1.0, float(st.grid_size)) if self.use_active_grid else 1.0
        moved = sum(_snap_brush_vertices(o, step=step, only_micro_offgrid=False) for o in objs)
        _refresh_viewports(context)
        self.report({"INFO"}, f"Snapped {moved} vertex(es) across {len(objs)} brush(es) to {int(step)} HU grid")
        return {"FINISHED"}


class HAMMERPP_OT_quick_fix_invalid(bpy.types.Operator):
    """Fix inverted normals, negative scale, degenerate faces, and non-convex geometry on selected brushes."""
    bl_idname = "hammerpp.quick_fix_invalid"
    bl_label = "Repair Invalid Brushes"
    bl_description = "Fix inverted normals, negative scale, degenerate faces, and enforce convexity on selected brushes"
    bl_options = {"UNDO"}

    def execute(self, context):
        objs = _get_selected_brushes(context)
        if not objs:
            self.report({"WARNING"}, "Select one or more brushes first")
            return {"CANCELLED"}
        fixed = sum(1 for o in objs if _fix_invalid_brush(o))
        _refresh_viewports(context)
        self.report({"INFO"}, f"Repaired {fixed} / {len(objs)} selected brush(es)")
        return {"FINISHED"}


class HAMMERPP_OT_quick_fix_nodraw_hidden(bpy.types.Operator):
    """Apply TOOLS/TOOLSNODRAW to completely buried faces between selected brushes."""
    bl_idname = "hammerpp.quick_fix_nodraw_hidden"
    bl_label = "Auto-NODRAW Hidden Faces"
    bl_description = "Apply TOOLS/TOOLSNODRAW to faces hidden inside adjacent selected brushes"
    bl_options = {"UNDO"}

    def execute(self, context):
        objs = _get_selected_brushes(context)
        if len(objs) < 2:
            self.report({"WARNING"}, "Select at least 2 touching brushes")
            return {"CANCELLED"}
        n = _auto_nodraw_hidden_faces(objs)
        _refresh_viewports(context)
        self.report({"INFO"}, f"Applied TOOLS/TOOLSNODRAW to {n} hidden face(s)")
        return {"FINISHED"}


class HAMMERPP_OT_quick_fix_patch_selected_gaps(bpy.types.Operator):
    """Auto-patch all detected gaps/holes touching any currently selected object."""
    bl_idname = "hammerpp.quick_fix_patch_selected_gaps"
    bl_label = "Patch Gaps on Selected"
    bl_description = "Place NODRAW sealing brushes on all detected gaps touching the selected objects"
    bl_options = {"UNDO"}

    def execute(self, context):
        if sc is None:
            self.report({"ERROR"}, "_source_core module unavailable")
            return {"CANCELLED"}
        sel_names = {o.name for o in context.view_layer.objects if o.select_get()}
        if not sel_names:
            self.report({"WARNING"}, "Select one or more objects first")
            return {"CANCELLED"}

        from . import gap_finder, vmf_bridge
        if not gap_finder.get_gaps():
            st = context.scene.hammerpp
            gap_finder.run_gap_scan(context.scene, max_gap_hu=float(st.gap_max_hu))

        patched = 0
        for g in list(gap_finder.get_gaps()):
            if g["obj_a"] not in sel_names and g.get("obj_b", "") not in sel_names:
                continue
            if g["kind"] == "OFF_GRID":
                obj = bpy.data.objects.get(g["obj_a"])
                if obj is not None and obj.type == "MESH":
                    _snap_brush_vertices(obj, step=1.0, only_micro_offgrid=False)
                    patched += 1
            else:
                mn = list(g["box_min"])
                mx = list(g["box_max"])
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
                    f"sel_gap_seal_{int(mn[0])}_{int(mn[1])}_{int(mn[2])}",
                    context.scene.collection,
                )
                patched += 1

        _refresh_viewports(context)
        self.report({"INFO"}, f"Patched {patched} gap(s)/issue(s) touching selection")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_quick_fix_selected,
    HAMMERPP_OT_quick_fix_close_gaps,
    HAMMERPP_OT_quick_fix_snap_grid,
    HAMMERPP_OT_quick_fix_invalid,
    HAMMERPP_OT_quick_fix_nodraw_hidden,
    HAMMERPP_OT_quick_fix_patch_selected_gaps,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
