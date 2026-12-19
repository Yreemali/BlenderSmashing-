"""Hammer++ Full Parity Tools:
1. 3D Single-Face Picking & Painting (LMB pick face/material, RMB paint single face, Alt+RMB UV wrap, N = NODRAW)
2. Displacement Tools: Sew, Subdivide, Invert Alpha, Destroy
3. Portal File Visualizer (Map -> Load Portal File .prt — pre-baked blue visleaf portals in 3D!)
4. Drop to Floor / Align to Ceiling (with optional Surface Normal alignment)
5. View .vmt Material Source (inspect shader text directly from disk/pakfile)
6. Real Rolling Autosave Timer + Crash Recovery (5 slots in ~/.cache/blendersmashing/autosaves/)
"""

import json
import math
import os
import re
import time
import bpy
import bmesh
import gpu
import numpy as np
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from .. import textures

try:
    import _source_core as sc
except ImportError:
    sc = None


_AUTOSAVE_DIR = os.path.expanduser("~/.cache/blendersmashing/autosaves")
_AUTOSAVE_SLOT = 0
_LAST_AUTOSAVE_TS = 0.0

# Pre-baked VRAM batches (ZERO per-frame allocations!)
_PORTAL_LINE_BATCH = None
_PORTAL_COUNT = 0

_PICKED_FACE_TRI_BATCH = None
_PICKED_FACE_LINE_BATCH = None
_PICKED_FACE_INFO = None  # (obj_name, poly_idx)


def clear_parity_gpu_caches():
    global _PORTAL_LINE_BATCH, _PORTAL_COUNT
    global _PICKED_FACE_TRI_BATCH, _PICKED_FACE_LINE_BATCH, _PICKED_FACE_INFO
    _PORTAL_LINE_BATCH = None
    _PORTAL_COUNT = 0
    _PICKED_FACE_TRI_BATCH = None
    _PICKED_FACE_LINE_BATCH = None
    _PICKED_FACE_INFO = None


def _tag_all_3d(context):
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()


def _invalidate_render(context):
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    _tag_all_3d(context)


# ==================== 1. 3D SINGLE-FACE PICKING & PAINTING ====================

def _set_picked_face_preview(obj, poly_idx: int):
    global _PICKED_FACE_TRI_BATCH, _PICKED_FACE_LINE_BATCH, _PICKED_FACE_INFO
    if obj is None or obj.type != "MESH" or obj.data is None or poly_idx < 0 or poly_idx >= len(obj.data.polygons):
        _PICKED_FACE_TRI_BATCH = None
        _PICKED_FACE_LINE_BATCH = None
        _PICKED_FACE_INFO = None
        return
    _PICKED_FACE_INFO = (obj.name, poly_idx)
    if bpy.app.background:
        return
    mesh = obj.data
    poly = mesh.polygons[poly_idx]
    mw = obj.matrix_world
    n_world = (mw.to_3x3() @ poly.normal).normalized() * 0.25
    verts = [(mw @ mesh.vertices[vi].co) + n_world for vi in poly.vertices]
    if len(verts) < 3:
        return
    tris = []
    for k in range(1, len(verts) - 1):
        tris.extend((tuple(verts[0]), tuple(verts[k]), tuple(verts[k + 1])))
    lines = []
    for k in range(len(verts)):
        lines.extend((tuple(verts[k]), tuple(verts[(k + 1) % len(verts)])))
    sh = gpu.shader.from_builtin("UNIFORM_COLOR")
    _PICKED_FACE_TRI_BATCH = batch_for_shader(sh, "TRIS", {"pos": tris})
    _PICKED_FACE_LINE_BATCH = batch_for_shader(sh, "LINES", {"pos": lines})


def draw_parity_3d_overlays(shader):
    """Draw pre-baked blue visleaf portals (.prt) and picked single-face highlight (0 per-frame allocations)."""
    if _PORTAL_LINE_BATCH is not None:
        shader.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(1.6)
        shader.uniform_float("color", (0.14, 0.56, 1.0, 0.88))
        _PORTAL_LINE_BATCH.draw(shader)

    if _PICKED_FACE_TRI_BATCH is not None or _PICKED_FACE_LINE_BATCH is not None:
        shader.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ALPHA")
        gpu.state.face_culling_set("NONE")
        if _PICKED_FACE_TRI_BATCH is not None:
            shader.uniform_float("color", (1.0, 0.22, 0.10, 0.34))
            _PICKED_FACE_TRI_BATCH.draw(shader)
        if _PICKED_FACE_LINE_BATCH is not None:
            gpu.state.line_width_set(2.5)
            shader.uniform_float("color", (1.0, 0.85, 0.15, 1.0))
            _PICKED_FACE_LINE_BATCH.draw(shader)
        gpu.state.line_width_set(1.0)


def paint_single_brush_face(obj, poly_idx: int, mat_name: str, align_uv: bool = False) -> bool:
    """Apply mat_name to ONLY poly_idx of obj, syncing both Blender mesh and source_sides_json."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return False
    mesh = obj.data
    if poly_idx < 0 or poly_idx >= len(mesh.polygons):
        return False

    b_mat = textures.get_or_create_source_material(mat_name)
    mat_idx = -1
    for i, m in enumerate(mesh.materials):
        if m == b_mat:
            mat_idx = i
            break
    if mat_idx < 0:
        mesh.materials.append(b_mat)
        mat_idx = len(mesh.materials) - 1

    poly = mesh.polygons[poly_idx]
    poly.material_index = mat_idx

    if align_uv:
        if not mesh.uv_layers:
            mesh.uv_layers.new(name="UVMap")
        uv_layer = mesh.uv_layers.active.data
        n = poly.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for li in poly.loop_indices:
            v = mesh.vertices[mesh.loops[li].vertex_index].co
            if az >= ax and az >= ay:
                uv_layer[li].uv = (v.x / 128.0, -v.y / 128.0)
            elif ax >= ay:
                uv_layer[li].uv = (v.y / 128.0, v.z / 128.0)
            else:
                uv_layer[li].uv = (v.x / 128.0, v.z / 128.0)
    mesh.update()

    # Sync single face in source_sides_json
    try:
        smeta = json.loads(obj.get("source_sides_json", "[]") or "[]")
        if poly_idx < len(smeta):
            smeta[poly_idx]["material"] = mat_name
            obj["source_sides_json"] = json.dumps(smeta)
    except Exception:
        pass
    return True


class HAMMERPP_OT_face_pick_paint_3d(bpy.types.Operator):
    """Hammer++ 3D Face Edit Mode: LMB picks single face/material, RMB paints single face, Alt+RMB wraps UV, N = NODRAW."""
    bl_idname = "hammerpp.face_pick_paint_3d"
    bl_label = "3D Single-Face Paint Mode"
    bl_description = "Click LMB in 3D to pick a single brush face & texture, RMB to paint just that face, N for NODRAW"
    bl_options = {"UNDO"}

    def _ray_face(self, context, event):
        region = context.region
        r3d = context.region_data
        if region is None or r3d is None or r3d.view_perspective != "PERSP":
            return None, -1
        coord = (event.mouse_region_x, event.mouse_region_y)
        orig = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        dire = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()
        hit, _loc, _nor, poly_idx, obj, _mat = context.scene.ray_cast(context.view_layer.depsgraph, orig, dire)
        if not hit or obj is None or obj.type != "MESH":
            return None, -1
        return obj, poly_idx

    def invoke(self, context, event):
        if bpy.app.background:
            return {"FINISHED"}
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            f"3D Face Paint ({context.scene.hammerpp.current_material})  |  "
            "[LMB] Pick Face/Tex   [RMB] Paint Face   [Alt+RMB] Wrap UV   [N] Paint NODRAW   [ESC] Done"
        )
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC" and event.value == "PRESS":
            _set_picked_face_preview(None, -1)
            context.workspace.status_text_set(None)
            _tag_all_3d(context)
            return {"FINISHED"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            obj, pidx = self._ray_face(context, event)
            if obj is not None and pidx >= 0:
                _set_picked_face_preview(obj, pidx)
                mesh = obj.data
                poly = mesh.polygons[pidx]
                if poly.material_index < len(mesh.materials) and mesh.materials[poly.material_index]:
                    context.scene.hammerpp.current_material = mesh.materials[poly.material_index].name
                context.workspace.status_text_set(
                    f"3D Face Paint ({context.scene.hammerpp.current_material})  |  "
                    f"Picked {obj.name}[face #{pidx}]  |  [RMB] Paint   [N] NODRAW   [ESC] Done"
                )
                _tag_all_3d(context)
                return {"RUNNING_MODAL"}

        if event.type == "RIGHTMOUSE" and event.value == "PRESS":
            obj, pidx = self._ray_face(context, event)
            if obj is not None and pidx >= 0:
                mat_n = context.scene.hammerpp.current_material
                if paint_single_brush_face(obj, pidx, mat_n, align_uv=event.alt):
                    _set_picked_face_preview(obj, pidx)
                    _invalidate_render(context)
                    return {"RUNNING_MODAL"}

        if event.type == "N" and event.value == "PRESS":
            if _PICKED_FACE_INFO is not None:
                o = bpy.data.objects.get(_PICKED_FACE_INFO[0])
                if o is not None and paint_single_brush_face(o, _PICKED_FACE_INFO[1], "TOOLS/TOOLSNODRAW"):
                    _invalidate_render(context)
                    self.report({"INFO"}, f"Painted face #{_PICKED_FACE_INFO[1]} on {o.name} with NODRAW")
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


# ==================== 2. DISPLACEMENT TOOLS (SEW / SUBDIVIDE / INVERT ALPHA / DESTROY) ====================

class HAMMERPP_OT_disp_sew(bpy.types.Operator):
    """Sew edges of 2+ selected Source displacements so adjacent terrain tiles have zero seams/cracks."""
    bl_idname = "hammerpp.disp_sew"
    bl_label = "Displacement: Sew Edges"
    bl_description = "Stitch boundary vertices of selected adjacent displacements to eliminate terrain cracks"
    bl_options = {"UNDO"}

    tolerance: bpy.props.FloatProperty(name="Sew Tolerance (HU)", default=12.0, min=0.5, max=64.0)

    def execute(self, context):
        disps = [
            o for o in context.view_layer.objects
            if o is not None and o.select_get() and o.type == "MESH" and o.get("source_type") == "displacement"
        ]
        if len(disps) < 2:
            self.report({"WARNING"}, "Select at least 2 adjacent displacements to Sew")
            return {"CANCELLED"}

        sewn = 0
        tol2 = self.tolerance * self.tolerance
        for i in range(len(disps)):
            oi = disps[i]
            mwi = oi.matrix_world
            invi = mwi.inverted()
            mi = oi.data
            for j in range(i + 1, len(disps)):
                oj = disps[j]
                mwj = oj.matrix_world
                invj = mwj.inverted()
                mj = oj.data
                wj_pts = [mwj @ v.co for v in mj.vertices]
                for vi in mi.vertices:
                    wpi = mwi @ vi.co
                    best_k = -1
                    best_d2 = tol2
                    for k, wpj in enumerate(wj_pts):
                        d2 = (wpi - wpj).length_squared
                        if 1e-6 < d2 < best_d2:
                            best_d2 = d2
                            best_k = k
                    if best_k >= 0:
                        mid = (wpi + wj_pts[best_k]) * 0.5
                        vi.co = invi @ mid
                        mj.vertices[best_k].co = invj @ mid
                        wj_pts[best_k] = mid
                        sewn += 1
                mi.update()
                mj.update()

        for o in disps:
            try:
                dmeta = json.loads(o.get("source_disp_json", "{}") or "{}")
                dmeta["sculpted_z"] = [round(v.co.z, 3) for v in o.data.vertices]
                o["source_disp_json"] = json.dumps(dmeta)
            except Exception:
                pass
        _invalidate_render(context)
        self.report({"INFO"}, f"Sewed {sewn} boundary vertex pair(s) across {len(disps)} displacement(s)")
        return {"FINISHED"}


class HAMMERPP_OT_disp_subdivide(bpy.types.Operator):
    """Smooth/Subdivide selected displacements (preserving outer boundary edges)."""
    bl_idname = "hammerpp.disp_subdivide"
    bl_label = "Displacement: Subdivide (Smooth)"
    bl_description = "Smooth interior vertices of selected displacements (Hammer Subdivide) while keeping edges sewn"
    bl_options = {"UNDO"}

    iterations: bpy.props.IntProperty(name="Smooth Passes", default=2, min=1, max=8)

    def execute(self, context):
        disps = [
            o for o in context.view_layer.objects
            if o is not None and o.select_get() and o.type == "MESH" and o.get("source_type") == "displacement"
        ]
        if not disps:
            self.report({"WARNING"}, "Select one or more displacements first")
            return {"CANCELLED"}

        for o in disps:
            bm = bmesh.new()
            try:
                bm.from_mesh(o.data)
                interior = [v for v in bm.verts if not v.is_boundary]
                for _ in range(self.iterations):
                    new_pos = {}
                    for v in interior:
                        nbrs = [e.other_vert(v).co for e in v.link_edges]
                        if nbrs:
                            avg = sum(nbrs, Vector((0, 0, 0))) / len(nbrs)
                            new_pos[v] = v.co.lerp(avg, 0.5)
                    for v, p in new_pos.items():
                        v.co = p
                bm.normal_update()
                bm.to_mesh(o.data)
            finally:
                bm.free()
            o.data.update()
            try:
                dmeta = json.loads(o.get("source_disp_json", "{}") or "{}")
                dmeta["sculpted_z"] = [round(v.co.z, 3) for v in o.data.vertices]
                o["source_disp_json"] = json.dumps(dmeta)
            except Exception:
                pass

        _invalidate_render(context)
        self.report({"INFO"}, f"Subdivided/smoothed {len(disps)} displacement(s)")
        return {"FINISHED"}


class HAMMERPP_OT_disp_invert_alpha(bpy.types.Operator):
    """Invert texture blend alpha (255 - alpha) on selected displacements (Hammer++ feature)."""
    bl_idname = "hammerpp.disp_invert_alpha"
    bl_label = "Displacement: Invert Alpha"
    bl_description = "Invert vertex blend alpha (0..255 -> 255..0) on selected displacements"
    bl_options = {"UNDO"}

    def execute(self, context):
        disps = [
            o for o in context.view_layer.objects
            if o is not None and o.select_get() and o.type == "MESH" and o.get("source_type") == "displacement"
        ]
        if not disps:
            self.report({"WARNING"}, "Select one or more displacements first")
            return {"CANCELLED"}

        for o in disps:
            mesh = o.data
            nv = len(mesh.vertices)
            try:
                dmeta = json.loads(o.get("source_disp_json", "{}") or "{}")
            except Exception:
                dmeta = {}
            alphas = dmeta.get("alphas")
            if not isinstance(alphas, list) or len(alphas) != nv:
                alphas = [0.0] * nv
            inv = [round(max(0.0, min(255.0, 255.0 - float(a))), 1) for a in alphas]
            dmeta["alphas"] = inv
            o["source_disp_json"] = json.dumps(dmeta)

            ca = mesh.color_attributes.get("disp_alpha")
            if ca is None:
                ca = mesh.color_attributes.new(name="disp_alpha", type="BYTE_COLOR", domain="POINT")
            for i, a in enumerate(inv):
                f = a / 255.0
                ca.data[i].color = (f, f, f, 1.0)
            mesh.update()

        _invalidate_render(context)
        self.report({"INFO"}, f"Inverted blend alpha on {len(disps)} displacement(s)")
        return {"FINISHED"}


class HAMMERPP_OT_disp_destroy(bpy.types.Operator):
    """Destroy displacement on selected terrain object, reverting it to a flat brush."""
    bl_idname = "hammerpp.disp_destroy"
    bl_label = "Displacement: Destroy"
    bl_description = "Convert selected displacement(s) back to standard flat brush geometry"
    bl_options = {"UNDO"}

    def execute(self, context):
        disps = [
            o for o in context.view_layer.objects
            if o is not None and o.select_get() and o.type == "MESH" and o.get("source_type") == "displacement"
        ]
        if not disps:
            self.report({"WARNING"}, "Select one or more displacements first")
            return {"CANCELLED"}

        for o in disps:
            if o.data and len(o.data.vertices) > 0:
                avg_z = sum(v.co.z for v in o.data.vertices) / len(o.data.vertices)
                for v in o.data.vertices:
                    v.co.z = avg_z
                o.data.update()
            o["source_type"] = "brush"
            if "source_disp_json" in o:
                del o["source_disp_json"]

        _invalidate_render(context)
        self.report({"INFO"}, f"Destroyed displacement on {len(disps)} object(s)")
        return {"FINISHED"}


# ==================== 3. PORTAL FILE VISUALIZER (.PRT) ====================

def load_portal_file_to_gpu(prt_path: str) -> int:
    """Parse Valve PRT1 / PRT1-AM .prt file and pre-bake blue visleaf portal lines into VRAM."""
    global _PORTAL_LINE_BATCH, _PORTAL_COUNT
    if not prt_path or not os.path.isfile(prt_path):
        return 0
    lines_pts = []
    portal_cnt = 0
    coord_re = re.compile(r"\(\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*\)")
    with open(prt_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            pts = coord_re.findall(line)
            if len(pts) >= 3:
                poly = [(float(x), float(y), float(z)) for x, y, z in pts]
                n = len(poly)
                for i in range(n):
                    lines_pts.append(poly[i])
                    lines_pts.append(poly[(i + 1) % n])
                portal_cnt += 1

    _PORTAL_COUNT = portal_cnt
    if lines_pts and not bpy.app.background:
        sh = gpu.shader.from_builtin("UNIFORM_COLOR")
        _PORTAL_LINE_BATCH = batch_for_shader(sh, "LINES", {"pos": np.array(lines_pts, dtype=np.float32)})
    else:
        _PORTAL_LINE_BATCH = None
    return portal_cnt


class HAMMERPP_OT_load_portalfile(bpy.types.Operator):
    """Map -> Load Portal File (.prt): visualize VBSP blue visleaf portals in 3D for optimization."""
    bl_idname = "hammerpp.load_portalfile"
    bl_label = "Load Portal File (.prt)"
    bl_description = "Load a VBSP .prt portal file and display blue visleaf portals in the 3D viewport"

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="")

    def invoke(self, context, event):
        st = context.scene.hammerpp
        if st.current_vmf_path:
            cand = os.path.splitext(st.current_vmf_path)[0] + ".prt"
            if os.path.isfile(cand):
                self.filepath = cand
                return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        cnt = load_portal_file_to_gpu(self.filepath)
        if cnt == 0:
            self.report({"WARNING"}, f"No portals found in '{self.filepath}'")
            return {"CANCELLED"}
        _tag_all_3d(context)
        self.report({"INFO"}, f"Loaded {cnt} visleaf portal(s) from {os.path.basename(self.filepath)}")
        return {"FINISHED"}


class HAMMERPP_OT_unload_portalfile(bpy.types.Operator):
    bl_idname = "hammerpp.unload_portalfile"
    bl_label = "Unload Portal File"

    def execute(self, context):
        global _PORTAL_LINE_BATCH, _PORTAL_COUNT
        _PORTAL_LINE_BATCH = None
        _PORTAL_COUNT = 0
        _tag_all_3d(context)
        self.report({"INFO"}, "Unloaded Portal File")
        return {"FINISHED"}


# ==================== 4. DROP TO FLOOR / ALIGN TO CEILING ====================

class HAMMERPP_OT_drop_to_surface(bpy.types.Operator):
    """Hammer++ Move Objects: drop selected props/entities onto nearest floor or ceiling (with optional normal align)."""
    bl_idname = "hammerpp.drop_to_surface"
    bl_label = "Drop to Floor / Ceiling"
    bl_description = "Snap selected objects down to the nearest floor or up to the nearest ceiling"
    bl_options = {"UNDO"}

    direction: bpy.props.EnumProperty(
        name="Direction",
        items=[("FLOOR", "Floor (-Z)", "Drop down to floor"), ("CEILING", "Ceiling (+Z)", "Align up to ceiling")],
        default="FLOOR",
    )
    align_normal: bpy.props.BoolProperty(name="Align to Surface Normal", default=False)

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if not sel:
            self.report({"WARNING"}, "Select one or more objects first")
            return {"CANCELLED"}

        ray_dir = Vector((0.0, 0.0, -1.0)) if self.direction == "FLOOR" else Vector((0.0, 0.0, 1.0))
        moved = 0
        deps = context.view_layer.depsgraph

        for obj in sel:
            # Temporarily hide self so raycast doesn't hit itself
            was_hidden = obj.hide_viewport
            obj.hide_viewport = True
            context.view_layer.update()
            try:
                if obj.type == "MESH" and obj.data is not None:
                    pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
                    z_bottom = min(p.z for p in pts)
                    z_top = max(p.z for p in pts)
                    cx = (min(p.x for p in pts) + max(p.x for p in pts)) * 0.5
                    cy = (min(p.y for p in pts) + max(p.y for p in pts)) * 0.5
                    cz = (z_bottom + z_top) * 0.5
                    origin = Vector((cx, cy, cz))
                    offset_z = (obj.location.z - z_bottom) if self.direction == "FLOOR" else (obj.location.z - z_top)
                else:
                    origin = obj.matrix_world.translation.copy()
                    offset_z = 0.0

                hit, loc, nor, _idx, _hobj, _mat = context.scene.ray_cast(deps, origin, ray_dir)
                if hit:
                    obj.location.z = loc.z + offset_z
                    if self.align_normal and nor.length > 1e-4:
                        q = nor.to_track_quat("Z", "Y")
                        obj.rotation_euler = q.to_euler()
                    moved += 1
            finally:
                obj.hide_viewport = was_hidden

        _invalidate_render(context)
        self.report({"INFO"}, f"Snapped {moved} / {len(sel)} object(s) to {self.direction.lower()}")
        return {"FINISHED"}


# ==================== 5. VIEW .VMT MATERIAL SOURCE ====================

class HAMMERPP_OT_view_vmt_source(bpy.types.Operator):
    """Inspect the raw .vmt shader source of the current material (Hammer++ Texture Browser -> Open Source)."""
    bl_idname = "hammerpp.view_vmt_source"
    bl_label = "View Material Source (.vmt)"
    bl_description = "Inspect the raw Valve Material Type (.vmt) shader text of the active material"

    def invoke(self, context, event):
        mat_name = (context.scene.hammerpp.current_material or "").replace("\\", "/").strip("/")
        self._vmt_path = ""
        self._lines = []
        roots = textures._get_game_search_roots() if hasattr(textures, "_get_game_search_roots") else []
        for r in roots:
            cand = os.path.join(r, "materials", mat_name + ".vmt")
            if os.path.isfile(cand):
                self._vmt_path = cand
                try:
                    self._lines = open(cand, "r", encoding="utf-8", errors="ignore").read().splitlines()[:32]
                except Exception:
                    pass
                break
        if not self._lines:
            self._lines = [f"(No loose .vmt file found on disk for '{mat_name}' — may be inside a packed .vpk)"]
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        layout = self.layout
        layout.label(text=self._vmt_path or context.scene.hammerpp.current_material, icon="TEXT")
        box = layout.box()
        col = box.column(align=True)
        for ln in self._lines[:28]:
            col.label(text=ln[:100])

    def execute(self, context):
        return {"FINISHED"}


# ==================== 6. REAL ROLLING AUTOSAVE TIMER + RECOVERY ====================

def _autosave_timer_tick():
    """Periodic background autosave (rotates 5 .vmf recovery slots in ~/.cache/blendersmashing/autosaves/)."""
    global _AUTOSAVE_SLOT, _LAST_AUTOSAVE_TS
    try:
        ctx = bpy.context
        if ctx is None or ctx.scene is None or not hasattr(ctx.scene, "hammerpp"):
            return 60.0
        st = ctx.scene.hammerpp
        mins = max(1, int(getattr(st, "autosave_minutes", 10)))
        now = time.monotonic()
        if _LAST_AUTOSAVE_TS == 0.0:
            _LAST_AUTOSAVE_TS = now
            return 60.0
        if (now - _LAST_AUTOSAVE_TS) >= mins * 60.0 and len(ctx.scene.objects) > 0:
            os.makedirs(_AUTOSAVE_DIR, exist_ok=True)
            raw_base = os.path.splitext(os.path.basename(st.current_vmf_path or "untitled"))[0]
            base = re.sub(r"(_autosave(?:_\d+)?)+$", "", raw_base) or "untitled"
            _AUTOSAVE_SLOT = (_AUTOSAVE_SLOT % 5) + 1
            out_path = os.path.join(_AUTOSAVE_DIR, f"{base}_autosave_{_AUTOSAVE_SLOT}.vmf")
            from . import vmf_bridge
            old_path = st.current_vmf_path
            vmf_bridge.export_scene_to_vmf(ctx, out_path)
            st.current_vmf_path = old_path
            try:
                from .. import state as _state
                _state.update_hammerpp_window_title(ctx.scene)
            except Exception:
                pass
            _LAST_AUTOSAVE_TS = now
            print(f"[BlenderSmashing++] Autosaved recovery copy -> {out_path}")
    except Exception:
        pass
    return 60.0


class HAMMERPP_OT_recover_autosave(bpy.types.Operator):
    """Browse and restore a rolling autosave .vmf from ~/.cache/blendersmashing/autosaves/."""
    bl_idname = "hammerpp.recover_autosave"
    bl_label = "Recover Autosave (.vmf)"
    bl_description = "Open one of the automatic crash-recovery .vmf backups"

    def invoke(self, context, event):
        self._files = []
        if os.path.isdir(_AUTOSAVE_DIR):
            for fn in sorted(os.listdir(_AUTOSAVE_DIR), key=lambda f: os.path.getmtime(os.path.join(_AUTOSAVE_DIR, f)), reverse=True):
                if fn.lower().endswith(".vmf"):
                    self._files.append(os.path.join(_AUTOSAVE_DIR, fn))
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, context):
        layout = self.layout
        if not self._files:
            layout.label(text="No autosave files found yet.", icon="INFO")
        else:
            box = layout.box()
            col = box.column(align=True)
            for fp in self._files[:10]:
                op = col.operator("hammerpp.open_vmf", text=os.path.basename(fp), icon="FILE_BACKUP")
                op.filepath = fp

    def execute(self, context):
        return {"FINISHED"}


class HAMMERPP_OT_object_info(bpy.types.Operator):
    """Show detailed Source Engine information for the selected object (coords, HU size, materials, FGD, KeyValues)."""
    bl_idname = "hammerpp.object_info"
    bl_label = "Object Information"
    bl_description = "Display detailed coordinates, HU dimensions, geometry stats, materials, VisGroups, and KeyValues"

    def invoke(self, context, event):
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        obj = context.active_object if (context.active_object and context.active_object.select_get()) else (sel[0] if sel else None)
        if obj is None:
            self.report({"WARNING"}, "No object selected")
            return {"CANCELLED"}
        self._obj_name = obj.name
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        from .. import fgd_parser, i18n_ru
        layout = i18n_ru.wrap(self.layout)
        obj = bpy.data.objects.get(self._obj_name)
        if obj is None:
            layout.label(text="Object no longer exists", icon="ERROR")
            return

        cls_name = obj.get("source_classname", "") or "worldspawn"
        stype = obj.get("source_type", "object")
        sid = obj.get("source_id", 0)
        finfo = fgd_parser.get_class_info(cls_name)

        box = layout.box()
        col = box.column(align=True)
        col.label(text=f"Object: {obj.name}   [ID: {sid}]", icon="INFO")
        col.label(text=f"Class: {cls_name}   ({stype})")
        if finfo.get("desc"):
            col.label(text=finfo["desc"][:88])

        # World bounds & dimensions in HU
        if obj.type == "MESH" and obj.data is not None:
            pts = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            mn = (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
            mx = (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
            dims = (mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2])
        else:
            t = obj.matrix_world.translation
            mn = mx = (t.x, t.y, t.z)
            dims = (0.0, 0.0, 0.0)

        t = obj.matrix_world.translation
        rot_deg = tuple(round(math.degrees(a), 1) for a in obj.rotation_euler)
        b2 = layout.box()
        c2 = b2.column(align=True)
        c2.label(text=f"Origin: ({t.x:.1f}, {t.y:.1f}, {t.z:.1f}) HU")
        c2.label(text=f"Size (W x D x H): {dims[0]:.1f} x {dims[1]:.1f} x {dims[2]:.1f} HU")
        c2.label(text=f"Bounds: ({mn[0]:.0f}, {mn[1]:.0f}, {mn[2]:.0f}) -> ({mx[0]:.0f}, {mx[1]:.0f}, {mx[2]:.0f})")
        c2.label(text=f"Angles (deg): {rot_deg[0]}, {rot_deg[1]}, {rot_deg[2]}   |   Scale: ({obj.scale.x:.2f}, {obj.scale.y:.2f}, {obj.scale.z:.2f})")

        if obj.type == "MESH" and obj.data is not None:
            mesh = obj.data
            nv = len(mesh.vertices)
            nf = len(mesh.polygons)
            mats = [m.name for m in mesh.materials if m is not None]
            b3 = layout.box()
            c3 = b3.column(align=True)
            c3.label(text=f"Geometry: {nv} verts, {nf} faces", icon="MESH_DATA")
            if mats:
                c3.label(text="Materials: " + ", ".join(mats[:4]) + (" ..." if len(mats) > 4 else ""))

        kv = {}
        try:
            kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
        except Exception:
            pass
        conns = []
        try:
            conns = json.loads(obj.get("source_connections_json", "[]") or "[]")
        except Exception:
            pass
        vg = obj.get("source_visgroup", "") or "(None)"
        b4 = layout.box()
        c4 = b4.column(align=True)
        c4.label(text=f"VisGroup: {vg}   |   I/O Outputs: {len(conns)}", icon="OUTLINER")
        shown = 0
        for k, v in kv.items():
            if k == "classname":
                continue
            c4.label(text=f"  {k}: {str(v)[:64]}")
            shown += 1
            if shown >= 8:
                break

    def execute(self, context):
        return {"FINISHED"}


class HAMMERPP_OT_quick_place_source_preset(bpy.types.Operator):
    """1-Click placement of standard Source Engine tool brushes & volumes (Hint/Skip, Areaportal, Water, Clip, Trigger, etc.)."""
    bl_idname = "hammerpp.quick_place_source_preset"
    bl_label = "Place Standard Source Brush / Volume"
    bl_description = "Place a ready-to-compile Valve Source tool brush or entity volume in front of the 3D camera"
    bl_options = {"UNDO"}

    preset: bpy.props.EnumProperty(
        name="Preset",
        items=[
            ("HINT_SKIP", "Hint / Skip Brush (1 Hint + 5 Skip)", "Proper Valve visleaf hint brush: 1 face TOOLSHINT, 5 faces TOOLSSKIP"),
            ("AREAPORTAL", "Areaportal (func_areaportal)", "TOOLSAREAPORTAL brush tied to func_areaportal"),
            ("OCCLUDER", "Occluder (func_occluder)", "TOOLSOCCLUDER brush tied to func_occluder"),
            ("PLAYERCLIP", "Player Clip (Invisible Wall)", "TOOLSPLAYERCLIP brush blocking players"),
            ("CLIP", "Clip Brush (All)", "TOOLSCLIP brush blocking players & NPCs"),
            ("NPCCLIP", "NPC Clip Brush", "TOOLSNPCCLIP brush blocking NPCs"),
            ("TRIGGER_MULT", "Trigger Multiple", "TOOLSTRIGGER brush tied to trigger_multiple (Clients)"),
            ("TRIGGER_HURT", "Trigger Hurt", "TOOLSTRIGGER brush tied to trigger_hurt (Clients)"),
            ("WATER", "Water Volume (Top Water + 5 Nodraw)", "Proper Valve water brush: top face water, other 5 faces TOOLSNODRAW"),
            ("SKYBOX", "Skybox Brush (TOOLSSKYBOX)", "Sealing TOOLSSKYBOX brush"),
            ("NODRAW", "Nodraw Brush (TOOLSNODRAW)", "Sealing TOOLSNODRAW brush"),
            ("LADDER", "Ladder Brush (Invisible Ladder)", "TOOLSINVISIBLELADDER climbable brush"),
            ("BLOCKLIGHT", "Block Light Brush", "TOOLSBLOCKLIGHT shadow-casting brush"),
            ("CUBEMAP", "env_cubemap", "Place env_cubemap reflection probe"),
            ("LIGHT", "light (Point Light)", "Place omnidirectional Source light"),
            ("LIGHT_SPOT", "light_spot (Spotlight)", "Place directional Source spotlight"),
            ("LIGHT_ENV", "light_environment (Sun)", "Place Source sun light_environment"),
            ("FOG_CTRL", "env_fog_controller", "Place env_fog_controller"),
            ("SKY_CAM", "sky_camera (3D Skybox)", "Place 3D skybox sky_camera (scale 16)"),
        ],
        default="HINT_SKIP",
    )

    def execute(self, context):
        st = context.scene.hammerpp
        g = max(1.0, float(st.grid_size))

        # Place right in front of 3D camera (snapped to grid)
        center = Vector((0.0, 0.0, 64.0))
        if not bpy.app.background and context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D" and a.spaces.active.region_3d.view_perspective == "PERSP":
                    r3d = a.spaces.active.region_3d
                    center = r3d.view_location.copy()
                    break
        cx = round(center.x / g) * g
        cy = round(center.y / g) * g
        cz = round(center.z / g) * g

        # Point entity presets
        ent_presets = {
            "CUBEMAP": ("env_cubemap", {"classname": "env_cubemap", "cubemapsize": "0"}),
            "LIGHT": ("light", {"classname": "light", "_light": "255 240 210 250", "_quadratic_attn": "1"}),
            "LIGHT_SPOT": ("light_spot", {"classname": "light_spot", "_light": "255 245 220 400", "angles": "-45 0 0", "_inner_cone": "30", "_cone": "45"}),
            "LIGHT_ENV": ("light_environment", {"classname": "light_environment", "_light": "255 248 228 600", "_ambient": "140 165 200 180", "pitch": "-45", "angles": "0 135 0"}),
            "FOG_CTRL": ("env_fog_controller", {"classname": "env_fog_controller", "fogenable": "1", "fogcolor": "175 190 215", "fogstart": "512", "fogend": "4096", "fogmaxdensity": "0.85"}),
            "SKY_CAM": ("sky_camera", {"classname": "sky_camera", "scale": "16", "fogenable": "1"}),
        }
        if self.preset in ent_presets:
            cls_n, kv = ent_presets[self.preset]
            mesh = textures.get_or_create_editor_helper_mesh(cls_n)
            eobj = bpy.data.objects.new(f"{cls_n}_{int(cx)}_{int(cy)}", mesh)
            eobj.location = (cx, cy, cz)
            eobj["source_type"] = "entity"
            eobj["source_classname"] = cls_n
            eobj["source_kv_json"] = json.dumps(kv)
            eobj["source_connections_json"] = "[]"
            context.scene.collection.objects.link(eobj)
            for o in context.view_layer.objects:
                if o is not None: o.select_set(False)
            eobj.select_set(True)
            context.view_layer.objects.active = eobj
            _invalidate_render(context)
            self.report({"INFO"}, f"Placed {cls_n} at ({int(cx)}, {int(cy)}, {int(cz)})")
            return {"FINISHED"}

        # Brush / Volume presets
        if sc is None:
            self.report({"ERROR"}, "_source_core unavailable")
            return {"CANCELLED"}
        from . import vmf_bridge

        # (base_mat, top_or_front_mat, size_xyz, classname, extra_kv)
        brush_specs = {
            "HINT_SKIP": ("TOOLS/TOOLSSKIP", "TOOLS/TOOLSHINT", (16, 128, 128), "worldspawn", None, "FRONT"),
            "AREAPORTAL": ("TOOLS/TOOLSAREAPORTAL", None, (16, 96, 128), "func_areaportal", {"StartOpen": "1"}, None),
            "OCCLUDER": ("TOOLS/TOOLSOCCLUDER", None, (16, 128, 128), "func_occluder", {"StartActive": "1"}, None),
            "PLAYERCLIP": ("TOOLS/TOOLSPLAYERCLIP", None, (16, 128, 128), "worldspawn", None, None),
            "CLIP": ("TOOLS/TOOLSCLIP", None, (16, 128, 128), "worldspawn", None, None),
            "NPCCLIP": ("TOOLS/TOOLSNPCCLIP", None, (16, 128, 128), "worldspawn", None, None),
            "TRIGGER_MULT": ("TOOLS/TOOLSTRIGGER", None, (128, 128, 128), "trigger_multiple", {"spawnflags": "1", "wait": "1"}, None),
            "TRIGGER_HURT": ("TOOLS/TOOLSTRIGGER", None, (128, 128, 128), "trigger_hurt", {"spawnflags": "1", "damage": "10", "damagetype": "0"}, None),
            "WATER": ("TOOLS/TOOLSNODRAW", "NATURE/WATER_CANALS_WATER2", (256, 256, 64), "worldspawn", None, "TOP"),
            "SKYBOX": ("TOOLS/TOOLSSKYBOX", None, (256, 256, 32), "worldspawn", None, None),
            "NODRAW": ("TOOLS/TOOLSNODRAW", None, (128, 128, 32), "worldspawn", None, None),
            "LADDER": ("TOOLS/TOOLSINVISIBLELADDER", None, (8, 32, 128), "worldspawn", None, None),
            "BLOCKLIGHT": ("TOOLS/TOOLSBLOCKLIGHT", None, (16, 128, 128), "worldspawn", None, None),
        }
        base_mat, special_mat, (sx, sy, sz), cls_n, extra_kv, special_face = brush_specs[self.preset]
        hx, hy, hz = sx * 0.5, sy * 0.5, sz * 0.5
        solid = sc.BrushSolid.create_box(
            sc.Vec3(cx - hx, cy - hy, cz - hz),
            sc.Vec3(cx + hx, cy + hy, cz + hz),
            base_mat,
        )
        obj = vmf_bridge._build_brush_object(solid, f"{self.preset.lower()}_{int(cx)}_{int(cy)}", context.scene.collection)
        obj["source_classname"] = cls_n
        if extra_kv:
            kv = {"classname": cls_n, **extra_kv}
            obj["source_kv_json"] = json.dumps(kv)
            obj["source_connections_json"] = "[]"

        # Apply special face material (e.g., 1 HINT face on HINT_SKIP, or TOP water face on WATER!)
        if special_mat and special_face and obj.data is not None:
            best_idx = 0
            best_dot = -2.0
            target_n = Vector((0.0, 0.0, 1.0)) if special_face == "TOP" else Vector((1.0, 0.0, 0.0))
            for pi, poly in enumerate(obj.data.polygons):
                d = poly.normal.dot(target_n)
                if d > best_dot:
                    best_dot = d
                    best_idx = pi
            paint_single_brush_face(obj, best_idx, special_mat, align_uv=True)

        for o in context.view_layer.objects:
            if o is not None: o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        _invalidate_render(context)
        self.report({"INFO"}, f"Placed {self.preset} ({int(sx)}x{int(sy)}x{int(sz)} HU) at ({int(cx)}, {int(cy)}, {int(cz)})")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_face_pick_paint_3d,
    HAMMERPP_OT_disp_sew,
    HAMMERPP_OT_disp_subdivide,
    HAMMERPP_OT_disp_invert_alpha,
    HAMMERPP_OT_disp_destroy,
    HAMMERPP_OT_load_portalfile,
    HAMMERPP_OT_unload_portalfile,
    HAMMERPP_OT_drop_to_surface,
    HAMMERPP_OT_view_vmt_source,
    HAMMERPP_OT_recover_autosave,
    HAMMERPP_OT_object_info,
    HAMMERPP_OT_quick_place_source_preset,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(_autosave_timer_tick, first_interval=60.0)


def unregister():
    clear_parity_gpu_caches()
    if bpy.app.timers.is_registered(_autosave_timer_tick):
        bpy.app.timers.unregister(_autosave_timer_tick)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
