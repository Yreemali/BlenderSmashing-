import json
import bpy
from mathutils import Vector
from . import vmf_bridge

try:
    import _source_core as sc
except ImportError:
    sc = None


class HAMMERPP_OT_open_vmf(bpy.types.Operator):
    bl_idname = "hammerpp.open_vmf"
    bl_label = "Open VMF"
    bl_options = {"UNDO"}
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        try:
            vmf_bridge.import_vmf_into_scene(context, self.filepath)
            try:
                bpy.ops.ed.undo_push(message=f"Open VMF: {self.filepath}")
            except Exception:
                pass
            self.report({"INFO"}, f"Loaded VMF: {self.filepath}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class HAMMERPP_OT_save_vmf(bpy.types.Operator):
    bl_idname = "hammerpp.save_vmf"
    bl_label = "Save VMF"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="")

    def execute(self, context):
        path = self.filepath or context.scene.hammerpp.current_vmf_path
        if not path:
            return bpy.ops.hammerpp.save_vmf_as("INVOKE_DEFAULT")
        try:
            vmf_bridge.export_scene_to_vmf(context, path)
            self.report({"INFO"}, f"Saved VMF: {path}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class HAMMERPP_OT_save_vmf_as(bpy.types.Operator):
    bl_idname = "hammerpp.save_vmf_as"
    bl_label = "Save VMF As"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        try:
            vmf_bridge.export_scene_to_vmf(context, self.filepath)
            self.report({"INFO"}, f"Saved VMF: {self.filepath}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class HAMMERPP_OT_create_box_brush(bpy.types.Operator):
    bl_idname = "hammerpp.create_box_brush"
    bl_label = "Create Convex Block Brush"
    bl_options = {"REGISTER", "UNDO"}

    size_x: bpy.props.FloatProperty(name="Width (X)", default=128.0, min=1.0)
    size_y: bpy.props.FloatProperty(name="Length (Y)", default=128.0, min=1.0)
    size_z: bpy.props.FloatProperty(name="Height (Z)", default=64.0, min=1.0)

    def execute(self, context):
        if sc is None:
            self.report({"ERROR"}, "_source_core not available")
            return {"CANCELLED"}
        st = context.scene.hammerpp
        grid = float(st.grid_size) if st.snap_to_grid else 1.0
        hx = round((self.size_x * 0.5) / grid) * grid
        hy = round((self.size_y * 0.5) / grid) * grid
        hz = round(self.size_z / grid) * grid
        solid = sc.BrushSolid.create_box(
            sc.Vec3(-hx, -hy, 0.0),
            sc.Vec3(hx, hy, max(grid, hz)),
            st.current_material,
            len(context.scene.objects) + 2,
            1,
        )
        obj = vmf_bridge._build_brush_object(solid, f"brush_{solid.id}", context.scene.collection)
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({"INFO"}, f"Created convex brush ({int(hx*2)}x{int(hy*2)}x{int(hz)})")
        return {"FINISHED"}


class HAMMERPP_OT_tie_to_entity(bpy.types.Operator):
    bl_idname = "hammerpp.tie_to_entity"
    bl_label = "Tie to Entity (Ctrl+T)"
    bl_options = {"REGISTER", "UNDO"}
    classname: bpy.props.StringProperty(name="Classname", default="func_detail")

    def execute(self, context):
        count = 0
        for obj in context.selected_objects:
            if obj.get("source_type") == "brush":
                obj["source_classname"] = self.classname
                count += 1
        self.report({"INFO"}, f"Tied {count} brush(es) to {self.classname}")
        return {"FINISHED"}


class HAMMERPP_OT_move_to_world(bpy.types.Operator):
    bl_idname = "hammerpp.move_to_world"
    bl_label = "Move to World (Ctrl+Shift+W)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        count = 0
        for obj in context.selected_objects:
            if obj.get("source_type") == "brush":
                obj["source_classname"] = "worldspawn"
                count += 1
        self.report({"INFO"}, f"Moved {count} brush(es) to worldspawn")
        return {"FINISHED"}


class HAMMERPP_OT_object_properties(bpy.types.Operator):
    bl_idname = "hammerpp.object_properties"
    bl_label = "Object Properties (Alt+Enter)"
    bl_options = {"UNDO"}

    tab: bpy.props.EnumProperty(
        name="Tab",
        items=[("CLASS", "Class Info", ""), ("FLAGS", "Flags", ""), ("OUTPUTS", "Outputs", "")],
        default="CLASS",
    )
    classname: bpy.props.StringProperty(name="Class")
    targetname: bpy.props.StringProperty(name="Name (targetname)")
    angles: bpy.props.StringProperty(name="Pitch Yaw Roll (Y Z X)")
    model: bpy.props.StringProperty(name="World Model")
    light_rgbi: bpy.props.StringProperty(name="Brightness (_light)")
    spawnflags: bpy.props.IntProperty(name="Spawnflags", default=0, min=0)
    flag_bits: bpy.props.BoolVectorProperty(name="Flag Bits", size=12, default=(False,) * 12)
    reset_defaults: bpy.props.BoolProperty(name="Reset KeyValues to Defaults", default=False)
    extra_kv: bpy.props.StringProperty(name="All KeyValues (JSON)")

    # Structured Output adder
    add_output_enable: bpy.props.BoolProperty(name="Add New Output", default=False)
    out_event: bpy.props.StringProperty(name="My output named", default="OnTrigger")
    out_target: bpy.props.StringProperty(name="Targets entities named", default="")
    out_input: bpy.props.StringProperty(name="Via this input", default="Trigger")
    out_param: bpy.props.StringProperty(name="With parameter", default="")
    out_delay: bpy.props.FloatProperty(name="After delay (s)", default=0.0, min=0.0)
    out_once: bpy.props.BoolProperty(name="Fire once only", default=False)

    def invoke(self, context, event):
        obj = context.active_object
        if obj is None:
            self.report({"WARNING"}, "No active object selected")
            return {"CANCELLED"}
        self.classname = obj.get("source_classname", "worldspawn")
        kv = json.loads(obj.get("source_kv_json", "{}"))
        self.targetname = kv.get("targetname", "")
        self.angles = kv.get("angles", "0 0 0")
        self.model = kv.get("model", "")
        self.light_rgbi = kv.get("_light", "")
        try:
            self.spawnflags = int(kv.get("spawnflags", "0"))
        except Exception:
            self.spawnflags = 0
        self.flag_bits = tuple(bool(self.spawnflags & (1 << b)) for b in range(12))
        self.reset_defaults = False
        self.extra_kv = json.dumps(kv)
        self.add_output_enable = False
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        from .. import fgd_parser
        layout = self.layout
        row = layout.row(align=True)
        row.prop(self, "tab", expand=True)
        obj = context.active_object
        finfo = fgd_parser.get_class_info(self.classname)

        if self.tab == "CLASS":
            layout.prop(self, "classname")
            if finfo.get("desc"):
                layout.label(text=finfo["desc"][:92], icon="INFO")
            layout.prop(self, "targetname")
            layout.prop(self, "angles")
            if self.model or self.classname.startswith("prop_"):
                layout.prop(self, "model")
            if self.light_rgbi or self.classname.startswith("light"):
                r_col = layout.row(align=True)
                r_col.prop(self, "light_rgbi")
                r_col.operator("hammerpp.color_picker", text="", icon="COLOR")
            layout.separator()
            layout.prop(self, "extra_kv")
            layout.prop(self, "reset_defaults", toggle=True, icon="LOOP_BACK")
        elif self.tab == "FLAGS":
            layout.prop(self, "spawnflags")
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Spawnflags (FGD + Hammer++ Bit Numbers):")
            f_map = finfo.get("flags", {})
            for b in range(12):
                bit_val = 1 << b
                lbl = f_map.get(bit_val, f"Flag Bit {b}")
                col.prop(self, "flag_bits", index=b, text=f"[{bit_val}]  {lbl}")
        elif self.tab == "OUTPUTS":
            box = layout.box()
            col = box.column(align=True)
            conns = json.loads(obj.get("source_connections_json", "[]")) if obj else []
            if conns:
                for ev, val in conns:
                    col.label(text=f"{ev}  ->  {val}")
            else:
                col.label(text="(No outputs defined)")
            if finfo.get("outputs"):
                layout.label(text="FGD Outputs: " + ", ".join(finfo["outputs"][:8]), icon="LINKED")
            layout.separator()
            layout.prop(self, "add_output_enable")
            if self.add_output_enable:
                layout.prop(self, "out_event")
                layout.prop(self, "out_target")
                layout.prop(self, "out_input")
                layout.prop(self, "out_param")
                layout.prop(self, "out_delay")
                layout.prop(self, "out_once")

    def execute(self, context):
        obj = context.active_object
        if obj:
            obj["source_classname"] = self.classname
            try:
                kv = json.loads(self.extra_kv) if self.extra_kv else {}
            except Exception:
                kv = {}
            if self.reset_defaults:
                kv = {"classname": self.classname, "angles": "0 0 0"}
                if self.classname.startswith("light"):
                    kv["_light"] = "255 255 255 200"
                self.spawnflags = 0
            else:
                if self.targetname:
                    kv["targetname"] = self.targetname
                if self.angles:
                    kv["angles"] = self.angles
                if self.model:
                    kv["model"] = self.model
                if self.light_rgbi:
                    kv["_light"] = self.light_rgbi
                # Sync explicit numbered flag checkboxes into spawnflags bitmask
                bit_mask = self.spawnflags & ~((1 << 12) - 1)
                for b in range(12):
                    if self.flag_bits[b]:
                        bit_mask |= (1 << b)
                if bit_mask:
                    kv["spawnflags"] = str(bit_mask)
                elif "spawnflags" in kv:
                    del kv["spawnflags"]
            obj["source_kv_json"] = json.dumps(kv)

            if self.add_output_enable and self.out_target and self.out_input:
                conns = json.loads(obj.get("source_connections_json", "[]"))
                refire = "1" if self.out_once else "-1"
                conns.append([self.out_event, f"{self.out_target},{self.out_input},{self.out_param},{self.out_delay:g},{refire}"])
                obj["source_connections_json"] = json.dumps(conns)
        return {"FINISHED"}


class HAMMERPP_OT_toggle_lighting_preview(bpy.types.Operator):
    bl_idname = "hammerpp.toggle_lighting_preview"
    bl_label = "Toggle 3D Lighting Preview (F5)"
    bl_description = "Toggle Hammer++ 3D Lighting & In-Game Preview (Eevee lights, 2D skybox, fog, hidden toolbrushes)"

    def execute(self, context):
        st = context.scene.hammerpp
        if st.viewport_3d_mode == "LIGHTING_PREVIEW":
            st.viewport_3d_mode = "SHADED"
        else:
            st.viewport_3d_mode = "LIGHTING_PREVIEW"
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_open_vmf,
    HAMMERPP_OT_save_vmf,
    HAMMERPP_OT_save_vmf_as,
    HAMMERPP_OT_create_box_brush,
    HAMMERPP_OT_tie_to_entity,
    HAMMERPP_OT_move_to_world,
    HAMMERPP_OT_object_properties,
    HAMMERPP_OT_toggle_lighting_preview,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
