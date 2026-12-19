import json
import bpy
from .. import textures

_SAVED_WINDOW_STATE = {}


class HAMMERPP_OT_group_selection(bpy.types.Operator):
    bl_idname = "hammerpp.group_selection"
    bl_label = "Group (Ctrl+G)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sel = context.selected_objects
        if len(sel) < 2:
            self.report({"WARNING"}, "Select at least 2 objects to group")
            return {"CANCELLED"}
        max_gid = max((int(o.get("source_group_id", 0)) for o in context.scene.objects), default=0)
        gid = max_gid + 1
        for obj in sel:
            obj["source_group_id"] = gid
        self.report({"INFO"}, f"Grouped {len(sel)} objects (group id={gid})")
        return {"FINISHED"}


class HAMMERPP_OT_ungroup_selection(bpy.types.Operator):
    bl_idname = "hammerpp.ungroup_selection"
    bl_label = "Ungroup (Ctrl+U)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        count = 0
        for obj in context.selected_objects:
            if "source_group_id" in obj:
                del obj["source_group_id"]
                count += 1
        self.report({"INFO"}, f"Ungrouped {count} object(s)")
        return {"FINISHED"}


def _refresh_hide_viewports(context):
    from ..viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()


class HAMMERPP_OT_quickhide_selected(bpy.types.Operator):
    bl_idname = "hammerpp.quickhide_selected"
    bl_label = "QuickHide Selected (H)"
    bl_options = {"UNDO"}

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        count = 0
        for obj in sel:
            obj["source_quickhidden"] = True
            obj.hide_viewport = True
            obj.select_set(False)
            count += 1
        _refresh_hide_viewports(context)
        self.report({"INFO"}, f"QuickHid {count} object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_quickhide_unselected(bpy.types.Operator):
    bl_idname = "hammerpp.quickhide_unselected"
    bl_label = "QuickHide Unselected (Shift+H)"
    bl_options = {"UNDO"}

    def execute(self, context):
        sel = {o for o in context.view_layer.objects if o is not None and o.select_get()}
        count = 0
        for obj in context.scene.objects:
            if obj not in sel and not obj.hide_viewport:
                obj["source_quickhidden"] = True
                obj.hide_viewport = True
                count += 1
        _refresh_hide_viewports(context)
        self.report({"INFO"}, f"QuickHid {count} unselected object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_quickhide_unhide_all(bpy.types.Operator):
    bl_idname = "hammerpp.quickhide_unhide_all"
    bl_label = "Unhide All QuickHidden (U)"
    bl_options = {"UNDO"}

    def execute(self, context):
        count = 0
        for obj in context.scene.objects:
            if obj.get("source_quickhidden", False) or obj.hide_viewport:
                obj["source_quickhidden"] = False
                obj.hide_viewport = False
                count += 1
        _refresh_hide_viewports(context)
        self.report({"INFO"}, f"Unhid {count} QuickHidden object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_edit_cordon(bpy.types.Operator):
    bl_idname = "hammerpp.edit_cordon"
    bl_label = "Edit Cordon Bounds"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cordon = bpy.data.objects.get("HAMMERPP_CORDON_BOUNDS")
        if cordon is None:
            bpy.ops.mesh.primitive_cube_add(size=1024.0, location=(0.0, 0.0, 256.0))
            cordon = context.active_object
            cordon.name = "HAMMERPP_CORDON_BOUNDS"
            cordon.display_type = "WIRE"
            cordon.color = (1.0, 0.15, 0.15, 1.0)
            cordon["source_type"] = "cordon"
        else:
            bpy.ops.object.select_all(action="DESELECT")
            cordon.select_set(True)
            context.view_layer.objects.active = cordon
        self.report({"INFO"}, "Selected Cordon bounds box for editing")
        return {"FINISHED"}


class HAMMERPP_OT_save_window_state(bpy.types.Operator):
    bl_idname = "hammerpp.save_window_state"
    bl_label = "Save Window State"

    def execute(self, context):
        _SAVED_WINDOW_STATE.clear()
        for idx, area in enumerate(context.screen.areas):
            if area.type == "VIEW_3D":
                r3d = area.spaces.active.region_3d
                _SAVED_WINDOW_STATE[idx] = (
                    r3d.view_location.copy(),
                    r3d.view_rotation.copy(),
                    r3d.view_distance,
                )
        self.report({"INFO"}, f"Saved window state ({len(_SAVED_WINDOW_STATE)} viewports)")
        return {"FINISHED"}


class HAMMERPP_OT_load_window_state(bpy.types.Operator):
    bl_idname = "hammerpp.load_window_state"
    bl_label = "Load Window State"

    def execute(self, context):
        if not _SAVED_WINDOW_STATE:
            self.report({"WARNING"}, "No saved window state yet")
            return {"CANCELLED"}
        for idx, area in enumerate(context.screen.areas):
            if area.type == "VIEW_3D" and idx in _SAVED_WINDOW_STATE:
                loc, rot, dist = _SAVED_WINDOW_STATE[idx]
                r3d = area.spaces.active.region_3d
                r3d.view_location = loc.copy()
                r3d.view_rotation = rot.copy()
                r3d.view_distance = dist
                area.tag_redraw()
        self.report({"INFO"}, "Restored window state")
        return {"FINISHED"}


class HAMMERPP_OT_texture_browse(bpy.types.Operator):
    bl_idname = "hammerpp.texture_browse"
    bl_label = "Texture Browser"

    search_filter: bpy.props.StringProperty(name="Filter", default="")
    chosen_material: bpy.props.StringProperty(name="Material Path", default="DEV/DEV_MEASUREGENERIC01B")

    def invoke(self, context, event):
        self.chosen_material = context.scene.hammerpp.current_material
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "search_filter", icon="VIEWZOOM")
        layout.prop(self, "chosen_material")
        box = layout.box()
        col = box.column(align=True)
        flt = self.search_filter.lower()
        shown = 0
        for mat in bpy.data.materials:
            if mat.name.startswith("HAMMERPP_"):
                continue
            if flt and flt not in mat.name.lower():
                continue
            op = col.operator("hammerpp.pick_material", text=mat.name, icon="MATERIAL")
            op.material_name = mat.name
            shown += 1
            if shown >= 15:
                break
        if shown == 0:
            col.label(text="Type any Source material path above (e.g. concrete/concretefloor001a)")

    def execute(self, context):
        if self.chosen_material:
            textures.get_or_create_source_material(self.chosen_material)
            context.scene.hammerpp.current_material = self.chosen_material.upper()
        return {"FINISHED"}


class HAMMERPP_OT_pick_material(bpy.types.Operator):
    bl_idname = "hammerpp.pick_material"
    bl_label = "Pick Material"
    material_name: bpy.props.StringProperty()

    def execute(self, context):
        context.scene.hammerpp.current_material = self.material_name
        return {"FINISHED"}


class HAMMERPP_OT_texture_replace(bpy.types.Operator):
    bl_idname = "hammerpp.texture_replace"
    bl_label = "Replace Textures"
    bl_options = {"REGISTER", "UNDO"}

    find_material: bpy.props.StringProperty(name="Find", default="DEV/DEV_MEASUREGENERIC01B")
    replace_material: bpy.props.StringProperty(name="Replace With", default="CONCRETE/CONCRETEFLOOR001A")
    selection_only: bpy.props.BoolProperty(name="In Selection Only", default=False)

    def invoke(self, context, event):
        self.find_material = context.scene.hammerpp.current_material
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        find_u = self.find_material.upper()
        rep_mat = textures.get_or_create_source_material(self.replace_material)
        targets = context.selected_objects if self.selection_only else context.scene.objects
        replaced = 0
        for obj in targets:
            if obj.get("source_type") != "brush":
                continue
            smeta_str = obj.get("source_sides_json", "")
            if smeta_str:
                smeta = json.loads(smeta_str)
                changed = False
                for sm in smeta:
                    if sm.get("material", "").upper() == find_u:
                        sm["material"] = rep_mat.name
                        changed = True
                        replaced += 1
                if changed:
                    obj["source_sides_json"] = json.dumps(smeta)
            if obj.data and hasattr(obj.data, "materials"):
                for i, m in enumerate(obj.data.materials):
                    if m and m.name.upper() == find_u:
                        obj.data.materials[i] = rep_mat
        self.report({"INFO"}, f"Replaced {replaced} face(s) with {rep_mat.name}")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_group_selection,
    HAMMERPP_OT_ungroup_selection,
    HAMMERPP_OT_quickhide_selected,
    HAMMERPP_OT_quickhide_unselected,
    HAMMERPP_OT_quickhide_unhide_all,
    HAMMERPP_OT_edit_cordon,
    HAMMERPP_OT_save_window_state,
    HAMMERPP_OT_load_window_state,
    HAMMERPP_OT_texture_browse,
    HAMMERPP_OT_pick_material,
    HAMMERPP_OT_texture_replace,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
