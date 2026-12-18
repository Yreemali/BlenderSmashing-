import json
import os
import tempfile
import bpy
from mathutils import Vector
from . import vmf_bridge

try:
    import _source_core as sc
except ImportError:
    sc = None


class HAMMERPP_OT_clip_brush(bpy.types.Operator):
    bl_idname = "hammerpp.clip_brush"
    bl_label = "Clip Brush (Shift+X)"
    bl_options = {"REGISTER", "UNDO"}

    axis: bpy.props.EnumProperty(
        name="Clip Plane Axis",
        items=[
            ("X", "X Plane", "Slice along X"),
            ("Y", "Y Plane", "Slice along Y"),
            ("Z", "Z Plane", "Slice along Z"),
            ("DIAG", "Diagonal XY", "45-degree diagonal slice"),
        ],
        default="DIAG",
    )
    offset: bpy.props.FloatProperty(name="Plane Offset", default=0.0)
    keep_mode: bpy.props.EnumProperty(
        name="Keep",
        items=[
            ("BACK", "Keep Back", "Keep back half"),
            ("FRONT", "Keep Front", "Keep front half"),
            ("BOTH", "Keep Both", "Split into two convex solids"),
        ],
        default="BACK",
    )

    def execute(self, context):
        if sc is None:
            self.report({"ERROR"}, "_source_core not available")
            return {"CANCELLED"}
        obj = context.active_object
        if obj is None or obj.get("source_type") != "brush":
            self.report({"WARNING"}, "Select a Source brush to clip")
            return {"CANCELLED"}

        smeta = json.loads(obj.get("source_sides_json", "[]"))
        if not smeta:
            self.report({"WARNING"}, "Brush has no Source plane metadata")
            return {"CANCELLED"}

        def make_solid():
            sol = sc.BrushSolid()
            sol.id = int(obj.get("source_id", 1))
            mw = obj.matrix_world
            sides_list = []
            for sm in smeta:
                s = sc.BrushSide()
                s.id = int(sm["id"])
                pw = [mw @ Vector(p) for p in sm["pts"]]
                s.plane = sc.Plane.from_points(
                    sc.Vec3(pw[0].x, pw[0].y, pw[0].z),
                    sc.Vec3(pw[1].x, pw[1].y, pw[1].z),
                    sc.Vec3(pw[2].x, pw[2].y, pw[2].z),
                )
                s.material = sm["material"]
                s.uv.align_to_world(s.plane.normal)
                sides_list.append(s)
            sol.sides = sides_list
            sol.build_windings()
            return sol

        c = obj.matrix_world @ (sum((Vector(b) for b in obj.bound_box), Vector()) / 8.0)
        o = self.offset
        if self.axis == "X":
            p0, p1, p2 = sc.Vec3(c.x + o, 0, 0), sc.Vec3(c.x + o, 0, 64), sc.Vec3(c.x + o, 64, 64)
        elif self.axis == "Y":
            p0, p1, p2 = sc.Vec3(0, c.y + o, 0), sc.Vec3(64, c.y + o, 0), sc.Vec3(64, c.y + o, 64)
        elif self.axis == "Z":
            p0, p1, p2 = sc.Vec3(0, 64, c.z + o), sc.Vec3(64, 64, c.z + o), sc.Vec3(64, 0, c.z + o)
        else:
            p0, p1, p2 = (
                sc.Vec3(c.x + 64 + o, c.y - 64, 0),
                sc.Vec3(c.x - 64 + o, c.y + 64, 0),
                sc.Vec3(c.x - 64 + o, c.y + 64, 64),
            )

        plane_back = sc.Plane.from_points(p0, p1, p2)
        plane_front = sc.Plane.from_points(p2, p1, p0)

        cls = obj.get("source_classname", "worldspawn")
        ent_id = int(obj.get("source_entity_id", 0))
        created = []

        if self.keep_mode in ("BACK", "BOTH"):
            sb = make_solid()
            if sb.clip_by_plane(plane_back, "TOOLS/TOOLSNODRAW"):
                created.append(vmf_bridge._build_brush_object(sb, f"{obj.name}_clipA", context.scene.collection, cls, ent_id))
        if self.keep_mode in ("FRONT", "BOTH"):
            sf = make_solid()
            if sf.clip_by_plane(plane_front, "TOOLS/TOOLSNODRAW"):
                created.append(vmf_bridge._build_brush_object(sf, f"{obj.name}_clipB", context.scene.collection, cls, ent_id))

        if not created:
            self.report({"WARNING"}, "Clip plane did not intersect brush")
            return {"CANCELLED"}

        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.ops.object.select_all(action="DESELECT")
        for nobj in created:
            nobj.select_set(True)
        context.view_layer.objects.active = created[0]
        self.report({"INFO"}, f"Clipped into {len(created)} valid convex brush(es)")
        return {"FINISHED"}


class HAMMERPP_OT_face_edit_sheet(bpy.types.Operator):
    bl_idname = "hammerpp.face_edit_sheet"
    bl_label = "Face Edit Sheet (Shift+A)"
    bl_options = {"UNDO"}

    material: bpy.props.StringProperty(name="Material", default="DEV/DEV_MEASUREGENERIC01B")
    apply_nodraw: bpy.props.BoolProperty(name="Quick Apply TOOLS/TOOLSNODRAW", default=False)
    randomize_shift: bpy.props.BoolProperty(name="Randomize X/Y Shift", default=False)
    treat_as_one: bpy.props.BoolProperty(name="Treat as One", default=False)
    scale_u: bpy.props.FloatProperty(name="Scale X", default=0.25, min=0.01, max=64.0)
    scale_v: bpy.props.FloatProperty(name="Scale Y", default=0.25, min=0.01, max=64.0)
    shift_u: bpy.props.FloatProperty(name="Shift X", default=0.0)
    shift_v: bpy.props.FloatProperty(name="Shift Y", default=0.0)
    rotation: bpy.props.FloatProperty(name="Rotation", default=0.0)
    lightmap_scale: bpy.props.IntProperty(name="Lightmap Scale", default=16, min=1, max=128)
    align_mode: bpy.props.EnumProperty(
        name="Align",
        items=[("WORLD", "World", "Align to world"), ("FACE", "Face", "Align to face")],
        default="WORLD",
    )
    justify_mode: bpy.props.EnumProperty(
        name="Justify",
        items=[
            ("NONE", "None", "No justify"),
            ("FIT", "Fit", "Fit texture to face"),
            ("LEFT", "Left", "Left"),
            ("RIGHT", "Right", "Right"),
            ("TOP", "Top", "Top"),
            ("BOTTOM", "Bottom", "Bottom"),
            ("CENTER", "Center", "Center"),
        ],
        default="NONE",
    )

    def invoke(self, context, event):
        self.material = context.scene.hammerpp.current_material
        self.apply_nodraw = False
        self.randomize_shift = False
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        row = layout.row(align=True)
        row.prop(self, "material")
        layout.prop(self, "apply_nodraw", toggle=True, icon="HIDE_ON")

        box = layout.box()
        r1 = box.row(align=True)
        r1.prop(self, "scale_u")
        r1.prop(self, "scale_v")
        r2 = box.row(align=True)
        r2.prop(self, "shift_u")
        r2.prop(self, "shift_v")
        r3 = box.row(align=True)
        r3.prop(self, "rotation")
        r3.prop(self, "lightmap_scale")

        r4 = layout.row(align=True)
        r4.prop(self, "randomize_shift", toggle=True)
        r4.prop(self, "treat_as_one", toggle=True)
        layout.prop(self, "align_mode", expand=True)
        layout.prop(self, "justify_mode")

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        import random
        from .. import textures
        sel_brushes = [
            o for o in context.view_layer.objects
            if o is not None and o.select_get() and o.get("source_type") == "brush"
        ]
        if not sel_brushes and context.active_object and context.active_object.get("source_type") == "brush":
            sel_brushes = [context.active_object]
        if not sel_brushes:
            self.report({"WARNING"}, "Select a brush for Face Edit Sheet")
            return {"CANCELLED"}

        target_mat = "TOOLS/TOOLSNODRAW" if self.apply_nodraw else self.material
        su = random.uniform(-256.0, 256.0) if self.randomize_shift else self.shift_u
        sv = random.uniform(-256.0, 256.0) if self.randomize_shift else self.shift_v
        b_mat = textures.get_or_create_source_material(target_mat)

        for obj in sel_brushes:
            smeta = json.loads(obj.get("source_sides_json", "[]"))
            for sm in smeta:
                sm["material"] = target_mat
                sm["rotation"] = self.rotation
                sm["lightmapscale"] = self.lightmap_scale
                pts = sm["pts"]
                pl = sc.Plane.from_points(sc.Vec3(*pts[0]), sc.Vec3(*pts[1]), sc.Vec3(*pts[2]))
                uv = sc.Valve220UV()
                if self.align_mode == "WORLD":
                    uv.align_to_world(pl.normal)
                else:
                    uv.align_to_face(pl.normal)
                uv.uaxis.scale = self.scale_u
                uv.vaxis.scale = self.scale_v
                uv.uaxis.offset = su if self.treat_as_one else (random.uniform(-256.0, 256.0) if self.randomize_shift else self.shift_u)
                uv.vaxis.offset = sv if self.treat_as_one else (random.uniform(-256.0, 256.0) if self.randomize_shift else self.shift_v)
                if abs(self.rotation) > 1e-4:
                    uv.apply_rotation(pl.normal, self.rotation)
                sm["uaxis"] = uv.uaxis.format()
                sm["vaxis"] = uv.vaxis.format()
            obj["source_sides_json"] = json.dumps(smeta)
            if obj.data is not None:
                obj.data.materials.clear()
                obj.data.materials.append(b_mat)
                obj.data.update()

        context.scene.hammerpp.current_material = target_mat
        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()
        self.report({"INFO"}, f"Applied Valve 220 UV & material '{target_mat}' to {len(sel_brushes)} brush(es)")
        return {"FINISHED"}


class HAMMERPP_OT_snap_vertices_to_grid(bpy.types.Operator):
    bl_idname = "hammerpp.snap_vertices_to_grid"
    bl_label = "Snap Brush Planes to Grid"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        grid = float(context.scene.hammerpp.grid_size)
        snapped_count = 0
        for obj in context.selected_objects:
            if obj.get("source_type") != "brush":
                continue
            smeta = json.loads(obj.get("source_sides_json", "[]"))
            for sm in smeta:
                sm["pts"] = [[round(c / grid) * grid for c in p] for p in sm["pts"]]
            obj["source_sides_json"] = json.dumps(smeta)
            snapped_count += 1
        self.report({"INFO"}, f"Snapped {snapped_count} brush(es) to grid {int(grid)}")
        return {"FINISHED"}


def _autosave_timer():
    try:
        scene = bpy.context.scene
        if scene and scene.hammerpp.autosave_enabled and len(scene.objects) > 0:
            base = scene.hammerpp.current_vmf_path or os.path.join(tempfile.gettempdir(), "hammerpp_map.vmf")
            autosave_path = os.path.splitext(base)[0] + "_autosave.vmf"
            vmf_bridge.export_scene_to_vmf(bpy.context, autosave_path)
            return float(scene.hammerpp.autosave_interval_min * 60)
    except Exception:
        pass
    return 300.0


CLASSES = (
    HAMMERPP_OT_clip_brush,
    HAMMERPP_OT_face_edit_sheet,
    HAMMERPP_OT_snap_vertices_to_grid,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(_autosave_timer, first_interval=300.0)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
