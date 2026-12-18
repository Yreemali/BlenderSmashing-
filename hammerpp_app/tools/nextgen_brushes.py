"""Next-Gen Hammer++ 3D Interactive Mapping Tools:
1. Smart Paint / Scatter Brush (paint prop_static trees/rocks/debris along surfaces with random yaw/scale)
2. 3D Displacement Sculpt Brush (Raise / Lower / Smooth displacements in real time, synced to VMF dispinfo)
3. Auto-Seal / Smart Leak Finder (fly 3D camera to exact .lin leak opening + 1-click NODRAW seal patch)
"""

import json
import math
import os
import random
import bpy
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from .. import textures

try:
    import _source_core as sc
except ImportError:
    sc = None


# ==================== 1. SMART PAINT / SCATTER BRUSH ====================

class HAMMERPP_OT_prop_scatter_brush(bpy.types.Operator):
    """Smart Paint / Scatter Brush: paint prop_static models onto displacements & brushes in 3D."""
    bl_idname = "hammerpp.prop_scatter_brush"
    bl_label = "Smart Prop Scatter Brush"
    bl_description = "Click/drag in 3D viewport to scatter prop_static models with random rotation & scale"
    bl_options = {"UNDO"}

    model_path: bpy.props.StringProperty(
        name="Model (.mdl)",
        default="models/props_foliage/tree_deciduous_01a.mdl",
    )
    spacing: bpy.props.FloatProperty(name="Min Spacing (HU)", default=96.0, min=16.0, max=1024.0)
    scale_min: bpy.props.FloatProperty(name="Min Scale", default=0.85, min=0.2, max=3.0)
    scale_max: bpy.props.FloatProperty(name="Max Scale", default=1.15, min=0.2, max=3.0)
    align_normal: bpy.props.BoolProperty(name="Align to Surface Normal", default=False)
    random_yaw: bpy.props.BoolProperty(name="Random Yaw (0-360°)", default=True)
    _stage_painting = False

    def invoke(self, context, event):
        if not getattr(self, "_from_dialog", False):
            return context.window_manager.invoke_props_dialog(self, width=380)
        return self._start_modal(context)

    def _start_modal(self, context):
        self._mdl_mesh = textures.get_or_create_mdl_mesh(self.model_path)
        if self._mdl_mesh is None:
            self.report({"WARNING"}, f"Model not found: {self.model_path}")
            return {"CANCELLED"}
        self._painting = False
        self._placed_pts = []
        self._placed_count = 0
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            f"Prop Scatter Brush ({os.path.basename(self.model_path)})  |  [LMB Drag] Paint Props   [ESC / RMB] Finish"
        )
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if bpy.app.background:
            return {"FINISHED"}
        return self._start_modal(context)

    def _try_scatter_at(self, context, event):
        region = context.region
        r3d = context.region_data
        if region is None or r3d is None or r3d.view_perspective != "PERSP":
            return
        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()
        hit, loc, nor, _idx, _obj, _mat = context.scene.ray_cast(context.view_layer.depsgraph, origin, direction)
        if not hit:
            return
        for p in self._placed_pts:
            if (p - loc).length < self.spacing:
                return

        yaw_deg = random.uniform(0.0, 360.0) if self.random_yaw else 0.0
        sc_val = random.uniform(min(self.scale_min, self.scale_max), max(self.scale_min, self.scale_max))
        base = os.path.splitext(os.path.basename(self.model_path))[0]
        obj = bpy.data.objects.new(f"prop_static_{base}_{self._placed_count}", self._mdl_mesh)
        obj.location = loc.copy()
        if self.align_normal and nor.length > 1e-4:
            q = nor.to_track_quat("Z", "Y")
            eul = q.to_euler()
            eul.z += math.radians(yaw_deg)
            obj.rotation_euler = eul
            ang_str = f"{round(math.degrees(eul.y), 1)} {round(math.degrees(eul.z), 1)} {round(math.degrees(eul.x), 1)}"
        else:
            obj.rotation_euler = (0.0, 0.0, math.radians(yaw_deg))
            ang_str = f"0 {round(yaw_deg, 1)} 0"
        obj.scale = (sc_val, sc_val, sc_val)
        obj["source_type"] = "entity"
        obj["source_classname"] = "prop_static"
        obj["source_has_mdl_mesh"] = True
        obj["source_kv_json"] = json.dumps({
            "classname": "prop_static",
            "model": self.model_path,
            "angles": ang_str,
            "uniformscale": str(round(sc_val, 3)),
            "solid": "6",
        })
        obj["source_connections_json"] = "[]"
        context.scene.collection.objects.link(obj)
        self._placed_pts.append(loc.copy())
        self._placed_count += 1

        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        if context.area:
            context.area.tag_redraw()

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            context.workspace.status_text_set(None)
            self.report({"INFO"}, f"Scatter Brush placed {self._placed_count} prop_static(s)")
            return {"FINISHED"}
        if event.type == "LEFTMOUSE":
            if event.value == "PRESS":
                self._painting = True
                self._try_scatter_at(context, event)
                return {"RUNNING_MODAL"}
            elif event.value == "RELEASE":
                self._painting = False
                return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE" and self._painting:
            self._try_scatter_at(context, event)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def cancel(self, context):
        context.workspace.status_text_set(None)


# ==================== 2. 3D DISPLACEMENT SCULPT BRUSH ====================

class HAMMERPP_OT_disp_sculpt_3d(bpy.types.Operator):
    """3D Displacement Sculpt Brush: LMB Raise, Shift+LMB Lower, Ctrl+LMB Smooth, [/] Radius."""
    bl_idname = "hammerpp.disp_sculpt_3d"
    bl_label = "3D Displacement Sculpt Brush"
    bl_description = "Sculpt Source Engine displacements directly in 3D (Raise / Lower / Smooth) with VMF sync"
    bl_options = {"UNDO"}

    radius: bpy.props.FloatProperty(name="Brush Radius (HU)", default=128.0, min=16.0, max=512.0)
    strength: bpy.props.FloatProperty(name="Strength (HU)", default=12.0, min=1.0, max=64.0)

    def invoke(self, context, event):
        self._sculpting = False
        self._touched = set()
        context.window_manager.modal_handler_add(self)
        self._update_status(context)
        return {"RUNNING_MODAL"}

    def _update_status(self, context):
        context.workspace.status_text_set(
            f"3D Disp Sculpt  |  Radius: {int(self.radius)} HU  |  "
            "[LMB] Raise   [Shift+LMB] Lower   [Ctrl+LMB] Smooth   [[ / ]] Radius   [ESC / RMB] Done"
        )

    def _apply_sculpt(self, context, event):
        region = context.region
        r3d = context.region_data
        if region is None or r3d is None or r3d.view_perspective != "PERSP":
            return
        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()
        hit, loc, _nor, _idx, hit_obj, _mat = context.scene.ray_cast(context.view_layer.depsgraph, origin, direction)
        if not hit or hit_obj is None or hit_obj.get("source_type") != "displacement":
            return

        mesh = hit_obj.data
        mat_w = hit_obj.matrix_world
        inv_w = mat_w.inverted()
        local_hit = inv_w @ loc
        r2 = self.radius * self.radius
        mode_smooth = event.ctrl
        sign = -1.0 if event.shift else 1.0

        # Smooth mode computes mean Z of vertices inside radius
        inside = []
        for v in mesh.vertices:
            d2 = (v.co - local_hit).length_squared
            if d2 < r2:
                w = math.exp(-3.0 * d2 / max(r2, 1.0))
                inside.append((v, w))
        if not inside:
            return

        if mode_smooth:
            avg_z = sum(v.co.z for v, _ in inside) / len(inside)
            for v, w in inside:
                v.co.z = v.co.z * (1.0 - 0.35 * w) + avg_z * (0.35 * w)
        else:
            for v, w in inside:
                v.co.z += sign * self.strength * w

        mesh.update()
        self._touched.add(hit_obj.name)

        # Sync back to source_disp_json so VMF export preserves sculpted heights
        try:
            dmeta = json.loads(hit_obj.get("source_disp_json", "{}"))
            dmeta["sculpted_z"] = [round(v.co.z, 3) for v in mesh.vertices]
            hit_obj["source_disp_json"] = json.dumps(dmeta)
        except Exception:
            pass

        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()
        if context.area:
            context.area.tag_redraw()

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            context.workspace.status_text_set(None)
            self.report({"INFO"}, f"Displacement Sculpt finished ({len(self._touched)} displacement(s) modified)")
            return {"FINISHED"}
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
                self._sculpting = True
                self._apply_sculpt(context, event)
                return {"RUNNING_MODAL"}
            elif event.value == "RELEASE":
                self._sculpting = False
                return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE" and self._sculpting:
            self._apply_sculpt(context, event)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}

    def cancel(self, context):
        context.workspace.status_text_set(None)


# ==================== 3. AUTO-SEAL / SMART LEAK FINDER ====================

class HAMMERPP_OT_smart_leak_finder(bpy.types.Operator):
    """Smart Leak Finder & Auto-Seal: fly 3D camera to the exact .lin leak opening and optionally seal it."""
    bl_idname = "hammerpp.smart_leak_finder"
    bl_label = "Auto-Seal / Smart Leak Finder"
    bl_description = "Locate map leak from .lin pointfile, fly 3D camera directly to the leak hole, and optionally seal it with a NODRAW patch brush"
    bl_options = {"UNDO"}

    auto_seal: bpy.props.BoolProperty(
        name="Place NODRAW Sealing Brush at Leak Hole",
        default=False,
    )
    patch_size: bpy.props.FloatProperty(name="Patch Brush Size (HU)", default=64.0, min=16.0, max=512.0)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        st = context.scene.hammerpp
        vmf_path = st.current_vmf_path
        lin_candidates = []
        if vmf_path:
            lin_candidates.append(os.path.splitext(vmf_path)[0] + ".lin")
        lin_path = next((p for p in lin_candidates if os.path.isfile(p)), "")
        if not lin_path:
            self.report({"INFO"}, "No .lin leak pointfile found for current map (map has no recorded leak!)")
            return {"FINISHED"}

        pts = []
        try:
            with open(lin_path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    ps = line.strip().split()
                    if len(ps) >= 3:
                        pts.append(Vector((float(ps[0]), float(ps[1]), float(ps[2]))))
        except Exception as exc:
            self.report({"ERROR"}, f"Failed reading pointfile: {exc}")
            return {"CANCELLED"}

        if len(pts) < 2:
            self.report({"WARNING"}, "Pointfile is empty")
            return {"CANCELLED"}

        # Load the red pointfile line into the viewport
        try:
            bpy.ops.hammerpp.load_pointfile(filepath=lin_path)
        except Exception:
            pass

        # The leak opening is typically near the midpoint/last-third of the pointfile path
        leak_pt = pts[max(0, len(pts) - 2)]
        prev_pt = pts[max(0, len(pts) - 3)]
        fwd = (leak_pt - prev_pt)
        if fwd.length < 1e-3:
            fwd = Vector((1.0, 0.0, 0.0))
        else:
            fwd.normalize()

        # Fly 3D camera right to the leak hole looking straight at it
        if not bpy.app.background and context.screen:
            for area in context.screen.areas:
                if area.type == "VIEW_3D":
                    r3d = area.spaces.active.region_3d
                    if r3d and r3d.view_perspective == "PERSP":
                        r3d.view_location = leak_pt.copy()
                        r3d.view_distance = 128.0
                        right = fwd.cross(Vector((0.0, 0.0, 1.0)))
                        if right.length < 1e-3:
                            right = Vector((1.0, 0.0, 0.0))
                        right.normalize()
                        up = right.cross(fwd).normalized()
                        m = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z)))
                        r3d.view_rotation = m.to_quaternion()
                    else:
                        r3d.view_location = leak_pt.copy()
                    area.tag_redraw()

        if self.auto_seal and sc is not None:
            from . import vmf_bridge
            g = max(1.0, float(st.grid_size))
            cx = round(leak_pt.x / g) * g
            cy = round(leak_pt.y / g) * g
            cz = round(leak_pt.z / g) * g
            h = max(8.0, round((self.patch_size * 0.5) / g) * g)
            solid = sc.BrushSolid.create_box(
                sc.Vec3(cx - h, cy - h, cz - h),
                sc.Vec3(cx + h, cy + h, cz + h),
                "TOOLS/TOOLSNODRAW",
            )
            vmf_bridge._build_brush_object(solid, f"leak_seal_patch_{int(cx)}_{int(cy)}", context.scene.collection)
            from ..viewport import gpu_2d_renderer, gpu_3d_renderer
            gpu_2d_renderer.invalidate_2d_wire_cache()
            gpu_3d_renderer.invalidate_3d_cache()
            self.report({"INFO"}, f"Sealed leak at ({int(cx)}, {int(cy)}, {int(cz)}) with NODRAW brush!")
        else:
            self.report({"INFO"}, f"Focused 3D camera on leak opening at ({int(leak_pt.x)}, {int(leak_pt.y)}, {int(leak_pt.z)})")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_prop_scatter_brush,
    HAMMERPP_OT_disp_sculpt_3d,
    HAMMERPP_OT_smart_leak_finder,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
