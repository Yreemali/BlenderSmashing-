import json
import bpy
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from .. import textures
from ..viewport import grid2d


# ==================== 1. MAP PROPERTIES (worldspawn) ====================

class HAMMERPP_OT_map_properties(bpy.types.Operator):
    bl_idname = "hammerpp.map_properties"
    bl_label = "Map Properties (worldspawn)"
    bl_options = {"REGISTER", "UNDO"}

    skyname: bpy.props.StringProperty(name="SkyBox Texture Name", default="sky_day01_01")
    detailvbsp: bpy.props.StringProperty(name="Detail .vbsp file", default="detail.vbsp")
    detailmaterial: bpy.props.StringProperty(name="Detail material file", default="detail/detailsprites")
    maxpropscreenwidth: bpy.props.StringProperty(name="Max Prop Screen Width", default="-1")
    coldworld: bpy.props.BoolProperty(name="Cold World", default=False)

    def invoke(self, context, event):
        kv = json.loads(context.scene.get("source_worldspawn_kv", "{}"))
        self.skyname = kv.get("skyname", "sky_day01_01")
        self.detailvbsp = kv.get("detailvbsp", "detail.vbsp")
        self.detailmaterial = kv.get("detailmaterial", "detail/detailsprites")
        self.maxpropscreenwidth = kv.get("maxpropscreenwidth", "-1")
        self.coldworld = kv.get("coldworld", "0") == "1"
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        kv = json.loads(context.scene.get("source_worldspawn_kv", "{}"))
        kv["skyname"] = self.skyname
        kv["detailvbsp"] = self.detailvbsp
        kv["detailmaterial"] = self.detailmaterial
        kv["maxpropscreenwidth"] = self.maxpropscreenwidth
        kv["coldworld"] = "1" if self.coldworld else "0"
        context.scene["source_worldspawn_kv"] = json.dumps(kv)
        self.report({"INFO"}, f"Updated worldspawn (skyname={self.skyname})")
        return {"FINISHED"}


# ==================== 2. VISGROUP MARK & PURGE ====================

class HAMMERPP_OT_visgroup_mark(bpy.types.Operator):
    bl_idname = "hammerpp.visgroup_mark"
    bl_label = "Mark VisGroup Objects"

    def execute(self, context):
        st = context.scene.hammerpp
        want_auto = (st.visgroup_tab == "AUTO")
        active_vgs = [vg for vg in st.visgroups if vg.is_auto == want_auto and vg.visible]
        bpy.ops.object.select_all(action="DESELECT")
        marked = 0
        for obj in context.scene.objects:
            if obj.hide_viewport:
                continue
            if not want_auto:
                vg_id = int(obj.get("source_visgroup_id", -1))
                if any(vg.visgroup_id == vg_id for vg in active_vgs):
                    obj.select_set(True)
                    marked += 1
            else:
                obj.select_set(True)
                marked += 1
        self.report({"INFO"}, f"Marked {marked} object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_visgroup_purge(bpy.types.Operator):
    bl_idname = "hammerpp.visgroup_purge"
    bl_label = "Purge Empty VisGroups"

    def execute(self, context):
        st = context.scene.hammerpp
        used_ids = {int(o.get("source_visgroup_id", -1)) for o in context.scene.objects}
        removed = 0
        for idx in range(len(st.visgroups) - 1, -1, -1):
            vg = st.visgroups[idx]
            if not vg.is_auto and vg.visgroup_id not in used_ids:
                st.visgroups.remove(idx)
                removed += 1
        self.report({"INFO"}, f"Purged {removed} empty User VisGroup(s)")
        return {"FINISHED"}


# ==================== 3. APPLY CURRENT TEXTURE (1-Click MapTool) ====================

class HAMMERPP_OT_apply_current_texture(bpy.types.Operator):
    bl_idname = "hammerpp.apply_current_texture"
    bl_label = "Apply Current Texture"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat_name = context.scene.hammerpp.current_material
        mat = textures.get_or_create_source_material(mat_name)
        count = 0
        for obj in context.selected_objects:
            if obj.get("source_type") != "brush":
                continue
            if obj.data and hasattr(obj.data, "materials"):
                obj.data.materials.clear()
                obj.data.materials.append(mat)
            smeta_s = obj.get("source_sides_json", "")
            if smeta_s:
                smeta = json.loads(smeta_s)
                for sm in smeta:
                    sm["material"] = mat.name
                obj["source_sides_json"] = json.dumps(smeta)
            count += 1
        self.report({"INFO"}, f"Applied '{mat.name}' to {count} brush(es)")
        return {"FINISHED"}


# ==================== 4. MAGNIFY TOOL (Shift+G) ====================

class HAMMERPP_OT_magnify_2d(bpy.types.Operator):
    bl_idname = "hammerpp.magnify_2d"
    bl_label = "Magnify 2D Viewport"

    zoom_out: bpy.props.BoolProperty(default=False)

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "MAGNIFY":
            return {"PASS_THROUGH"}
        r3d = context.region_data
        if grid2d.classify_viewport(r3d) == "camera":
            return {"PASS_THROUGH"}
        pt = view3d_utils.region_2d_to_location_3d(
            context.region, r3d, (event.mouse_region_x, event.mouse_region_y), r3d.view_location
        )
        r3d.view_location = pt
        if self.zoom_out or event.type == "RIGHTMOUSE":
            r3d.view_distance = min(32768.0, r3d.view_distance * 2.0)
        else:
            r3d.view_distance = max(32.0, r3d.view_distance * 0.5)
        context.area.tag_redraw()
        return {"FINISHED"}


# ==================== 5. CAMERA TOOL (Shift+C) ====================

class HAMMERPP_OT_camera_place_2d(bpy.types.Operator):
    bl_idname = "hammerpp.camera_place_2d"
    bl_label = "Place 3D Camera in 2D"

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "CAMERA":
            return {"PASS_THROUGH"}
        r3d = context.region_data
        if grid2d.classify_viewport(r3d) == "camera":
            return {"PASS_THROUGH"}
        self.region = context.region
        self.r3d = r3d
        self.p0 = view3d_utils.region_2d_to_location_3d(
            self.region, self.r3d, (event.mouse_region_x, event.mouse_region_y), Vector((0.0, 0.0, 64.0))
        )
        if grid2d.classify_viewport(r3d) == "top (x/y)":
            self.p0.z = 64.0
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            p1 = view3d_utils.region_2d_to_location_3d(
                self.region, self.r3d, (event.mouse_region_x, event.mouse_region_y), self.p0
            )
            if grid2d.classify_viewport(self.r3d) == "top (x/y)":
                p1.z = 64.0
            fwd = p1 - self.p0
            if fwd.length < 1.0:
                fwd = Vector((1.0, 0.0, 0.0))
            fwd.normalize()
            right = fwd.cross(Vector((0.0, 0.0, 1.0)))
            if right.length < 1e-4:
                right = Vector((1.0, 0.0, 0.0))
            right.normalize()
            up = right.cross(fwd).normalized()
            m = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z)))
            for area in context.screen.areas:
                if area.type == "VIEW_3D" and area.spaces.active.region_3d.view_perspective == "PERSP":
                    cam = area.spaces.active.region_3d
                    cam.view_rotation = m.to_quaternion()
                    cam.view_distance = 128.0
                    cam.view_location = self.p0 + fwd * 128.0
                    area.tag_redraw()
            return {"FINISHED"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


# ==================== 6. PHYSICS PROP SIMULATION (Bullet) ====================

class HAMMERPP_OT_simulate_physics(bpy.types.Operator):
    bl_idname = "hammerpp.simulate_physics"
    bl_label = "Simulate Prop Physics (Bullet)"
    bl_options = {"REGISTER", "UNDO"}

    steps: bpy.props.IntProperty(name="Simulation Frames", default=24, min=1, max=120)

    def execute(self, context):
        sel = [o for o in context.selected_objects if o.type == "MESH"]
        if not sel:
            self.report({"WARNING"}, "Select mesh prop(s) to simulate physics")
            return {"CANCELLED"}
        scene = context.scene
        if scene.rigidbody_world is None:
            bpy.ops.rigidbody.world_add()

        # Make selected props ACTIVE and world brushes PASSIVE
        added_passive = []
        for o in scene.objects:
            if o.get("source_type") == "brush" and o not in sel and o.rigid_body is None:
                with context.temp_override(object=o, selected_objects=[o], active_object=o):
                    bpy.ops.rigidbody.object_add(type="PASSIVE")
                added_passive.append(o)
        for o in sel:
            if o.rigid_body is None:
                with context.temp_override(object=o, selected_objects=[o], active_object=o):
                    bpy.ops.rigidbody.object_add(type="ACTIVE")

        orig_frame = scene.frame_current
        for f in range(1, self.steps + 1):
            scene.frame_set(f)

        # Bake final world transforms & clean up temporary rigidbody state
        baked = {o.name: o.matrix_world.copy() for o in sel}
        scene.frame_set(orig_frame)
        for o in sel:
            if o.rigid_body is not None:
                with context.temp_override(object=o, selected_objects=[o], active_object=o):
                    bpy.ops.rigidbody.object_remove()
            o.matrix_world = baked[o.name]
        for o in added_passive:
            if o.rigid_body is not None:
                with context.temp_override(object=o, selected_objects=[o], active_object=o):
                    bpy.ops.rigidbody.object_remove()

        self.report({"INFO"}, f"Simulated Bullet physics on {len(sel)} prop(s)")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_map_properties,
    HAMMERPP_OT_visgroup_mark,
    HAMMERPP_OT_visgroup_purge,
    HAMMERPP_OT_apply_current_texture,
    HAMMERPP_OT_magnify_2d,
    HAMMERPP_OT_camera_place_2d,
    HAMMERPP_OT_simulate_physics,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
