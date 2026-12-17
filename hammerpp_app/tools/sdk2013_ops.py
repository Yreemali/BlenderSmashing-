import json
import math
import random
import bpy
from bpy_extras import view3d_utils
from mathutils import Euler, Vector
from . import vmf_bridge
from ..viewport import grid2d

try:
    import _source_core as sc
except ImportError:
    sc = None


def _frame_location_in_all_viewports(context, target_loc: Vector):
    screen = getattr(context, "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type == "VIEW_3D":
            r3d = area.spaces.active.region_3d
            r3d.view_location = target_loc.copy()
            area.tag_redraw()


def _selection_bbox(objs):
    pts = []
    for obj in objs:
        if obj.type == "MESH":
            pts.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
        else:
            pts.append(obj.location.copy())
    if not pts:
        return None, None
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return mn, mx


# ==================== 1. TRANSFORM (Ctrl+M) ====================

class HAMMERPP_OT_transform_dialog(bpy.types.Operator):
    bl_idname = "hammerpp.transform_dialog"
    bl_label = "Transformation (Ctrl+M)"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[("ROTATE", "Rotate", ""), ("SCALE", "Scale", ""), ("MOVE", "Move", "")],
        default="ROTATE",
    )
    val_x: bpy.props.FloatProperty(name="X", default=0.0)
    val_y: bpy.props.FloatProperty(name="Y", default=0.0)
    val_z: bpy.props.FloatProperty(name="Z", default=90.0)

    def invoke(self, context, event):
        if not context.selected_objects:
            self.report({"WARNING"}, "No objects selected")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=300)

    def execute(self, context):
        sel = context.selected_objects
        mn, mx = _selection_bbox(sel)
        if mn is None:
            return {"CANCELLED"}
        center = (mn + mx) * 0.5

        if self.mode == "MOVE":
            delta = Vector((self.val_x, self.val_y, self.val_z))
            for obj in sel:
                obj.location += delta
        elif self.mode == "ROTATE":
            rot = Euler((math.radians(self.val_x), math.radians(self.val_y), math.radians(self.val_z)), "XYZ").to_matrix()
            for obj in sel:
                offset = obj.location - center
                obj.location = center + (rot @ offset)
                obj.rotation_euler.rotate(rot)
        elif self.mode == "SCALE":
            sx = self.val_x if abs(self.val_x) > 1e-4 else 1.0
            sy = self.val_y if abs(self.val_y) > 1e-4 else 1.0
            sz = self.val_z if abs(self.val_z) > 1e-4 else 1.0
            for obj in sel:
                offset = obj.location - center
                obj.location = center + Vector((offset.x * sx, offset.y * sy, offset.z * sz))
                obj.scale = Vector((obj.scale.x * sx, obj.scale.y * sy, obj.scale.z * sz))
        return {"FINISHED"}


# ==================== 2. MAKE HOLLOW ====================

class HAMMERPP_OT_make_hollow(bpy.types.Operator):
    bl_idname = "hammerpp.make_hollow"
    bl_label = "Make Hollow"
    bl_options = {"REGISTER", "UNDO"}

    thickness: bpy.props.FloatProperty(name="Wall Thickness", default=16.0, min=-512.0, max=512.0)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=280)

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        brushes = [o for o in context.selected_objects if o.get("source_type") == "brush"]
        if not brushes:
            self.report({"WARNING"}, "Select a brush to make hollow")
            return {"CANCELLED"}

        t = self.thickness
        if abs(t) < 1.0:
            return {"CANCELLED"}

        st = context.scene.hammerpp
        created = []
        next_id = len(context.scene.objects) + 10

        for obj in brushes:
            mn, mx = _selection_bbox([obj])
            if mn is None:
                continue
            mat = st.current_material
            if obj.data and obj.data.materials and obj.data.materials[0]:
                mat = obj.data.materials[0].name

            if t > 0:
                x0, y0, z0 = mn.x, mn.y, mn.z
                x1, y1, z1 = mx.x, mx.y, mx.z
                ix0, iy0, iz0 = x0 + t, y0 + t, z0 + t
                ix1, iy1, iz1 = x1 - t, y1 - t, z1 - t
                if ix0 >= ix1 or iy0 >= iy1 or iz0 >= iz1:
                    self.report({"WARNING"}, "Thickness exceeds brush dimensions")
                    continue
                boxes = [
                    ((x0, y0, z0), (x1, y1, iz0)),      # Floor
                    ((x0, y0, iz1), (x1, y1, z1)),      # Ceiling
                    ((x0, y0, iz0), (ix0, y1, iz1)),    # West
                    ((ix1, y0, iz0), (x1, y1, iz1)),    # East
                    ((ix0, y0, iz0), (ix1, iy0, iz1)),  # South
                    ((ix0, iy1, iz0), (ix1, y1, iz1)),  # North
                ]
            else:
                at = abs(t)
                x0, y0, z0 = mn.x, mn.y, mn.z
                x1, y1, z1 = mx.x, mx.y, mx.z
                ox0, oy0, oz0 = x0 - at, y0 - at, z0 - at
                ox1, oy1, oz1 = x1 + at, y1 + at, z1 + at
                boxes = [
                    ((ox0, oy0, oz0), (ox1, oy1, z0)),  # Floor
                    ((ox0, oy0, z1), (ox1, oy1, oz1)),  # Ceiling
                    ((ox0, oy0, z0), (x0, oy1, z1)),    # West
                    ((x1, oy0, z0), (ox1, oy1, z1)),    # East
                    ((x0, oy0, z0), (x1, y0, z1)),      # South
                    ((x0, y1, z0), (x1, oy1, z1)),      # North
                ]

            for bmin, bmax in boxes:
                sol = sc.BrushSolid.create_box(sc.Vec3(*bmin), sc.Vec3(*bmax), mat, next_id, 1)
                next_id += 1
                created.append(vmf_bridge._build_brush_object(sol, f"hollow_{sol.id}", context.scene.collection))
            bpy.data.objects.remove(obj, do_unlink=True)

        bpy.ops.object.select_all(action="DESELECT")
        for o in created:
            o.select_set(True)
        if created:
            context.view_layer.objects.active = created[0]
        self.report({"INFO"}, f"Created {len(created)} hollow wall brushes")
        return {"FINISHED"}


# ==================== 3. FLIP OBJECTS (Ctrl+L / Ctrl+I) ====================

class HAMMERPP_OT_flip_objects(bpy.types.Operator):
    bl_idname = "hammerpp.flip_objects"
    bl_label = "Flip Objects"
    bl_options = {"REGISTER", "UNDO"}

    axis: bpy.props.EnumProperty(
        items=[("X", "Horizontal (X)", ""), ("Y", "Vertical (Y)", ""), ("Z", "Z Axis", "")],
        default="X",
    )

    def execute(self, context):
        sel = context.selected_objects
        mn, mx = _selection_bbox(sel)
        if mn is None:
            return {"CANCELLED"}
        center = (mn + mx) * 0.5
        idx = 0 if self.axis == "X" else (1 if self.axis == "Y" else 2)
        for obj in sel:
            loc = obj.location.copy()
            loc[idx] = 2.0 * center[idx] - loc[idx]
            obj.location = loc
            sc_v = obj.scale.copy()
            sc_v[idx] *= -1.0
            obj.scale = sc_v
        return {"FINISHED"}


# ==================== 4. PASTE SPECIAL (Ctrl+Shift+V) ====================

class HAMMERPP_OT_paste_special(bpy.types.Operator):
    bl_idname = "hammerpp.paste_special"
    bl_label = "Paste Special (Ctrl+Shift+V)"
    bl_options = {"REGISTER", "UNDO"}

    copies: bpy.props.IntProperty(name="Number of Copies", default=3, min=1, max=100)
    offset_x: bpy.props.FloatProperty(name="Offset X", default=64.0)
    offset_y: bpy.props.FloatProperty(name="Offset Y", default=0.0)
    offset_z: bpy.props.FloatProperty(name="Offset Z", default=0.0)
    rot_z: bpy.props.FloatProperty(name="Rotation Z (deg)", default=0.0)
    unique_names: bpy.props.BoolProperty(name="Make Entity Names Unique", default=True)

    def invoke(self, context, event):
        if not context.selected_objects:
            self.report({"WARNING"}, "Select objects to duplicate with Paste Special")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=320)

    def execute(self, context):
        orig_sel = list(context.selected_objects)
        if not orig_sel:
            return {"CANCELLED"}
        delta = Vector((self.offset_x, self.offset_y, self.offset_z))
        created_all = []
        for i in range(1, self.copies + 1):
            for obj in orig_sel:
                dup = obj.copy()
                if obj.data:
                    dup.data = obj.data.copy()
                dup.location = obj.location + delta * i
                if abs(self.rot_z) > 1e-4:
                    dup.rotation_euler.z += math.radians(self.rot_z * i)
                if self.unique_names and dup.get("source_kv_json"):
                    try:
                        kv = json.loads(dup["source_kv_json"])
                        if kv.get("targetname"):
                            kv["targetname"] = f"{kv['targetname']}_{i}"
                            dup["source_kv_json"] = json.dumps(kv)
                    except Exception:
                        pass
                context.scene.collection.objects.link(dup)
                created_all.append(dup)
        bpy.ops.object.select_all(action="DESELECT")
        for o in created_all:
            o.select_set(True)
        self.report({"INFO"}, f"Paste Special created {len(created_all)} object(s)")
        return {"FINISHED"}


# ==================== 5. ENTITY REPORT / GO TO BRUSH ID / GO TO COORDS / MAP INFO ====================

class HAMMERPP_OT_goto_brush_id(bpy.types.Operator):
    bl_idname = "hammerpp.goto_brush_id"
    bl_label = "Go to Brush Number (Ctrl+Shift+G)"

    brush_id: bpy.props.IntProperty(name="Brush ID", default=2, min=1)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def execute(self, context):
        for obj in context.scene.objects:
            if int(obj.get("source_id", -1)) == self.brush_id:
                bpy.ops.object.select_all(action="DESELECT")
                obj.hide_viewport = False
                obj.select_set(True)
                context.view_layer.objects.active = obj
                mn, mx = _selection_bbox([obj])
                if mn is not None:
                    _frame_location_in_all_viewports(context, (mn + mx) * 0.5)
                self.report({"INFO"}, f"Found brush/entity id={self.brush_id}: {obj.name}")
                return {"FINISHED"}
        self.report({"WARNING"}, f"Brush ID {self.brush_id} not found")
        return {"CANCELLED"}


class HAMMERPP_OT_goto_coordinates(bpy.types.Operator):
    bl_idname = "hammerpp.goto_coordinates"
    bl_label = "Go to Coordinates"

    x: bpy.props.FloatProperty(name="X", default=0.0)
    y: bpy.props.FloatProperty(name="Y", default=0.0)
    z: bpy.props.FloatProperty(name="Z", default=64.0)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def execute(self, context):
        _frame_location_in_all_viewports(context, Vector((self.x, self.y, self.z)))
        return {"FINISHED"}


class HAMMERPP_OT_entity_report(bpy.types.Operator):
    bl_idname = "hammerpp.entity_report"
    bl_label = "Entity Report"

    filter_class: bpy.props.StringProperty(name="Class Filter", default="")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "filter_class", icon="VIEWZOOM")
        box = layout.box()
        col = box.column(align=True)
        flt = self.filter_class.lower()
        shown = 0
        for obj in context.scene.objects:
            if obj.get("source_type") != "entity":
                continue
            cls = obj.get("source_classname", "")
            if flt and flt not in cls.lower() and flt not in obj.name.lower():
                continue
            op = col.operator("hammerpp.select_by_name", text=f"{cls}  ({obj.name})", icon="OBJECT_DATA")
            op.object_name = obj.name
            shown += 1
            if shown >= 18:
                col.label(text="... (narrow filter to see more)")
                break
        if shown == 0:
            col.label(text="No matching entities found.")

    def execute(self, context):
        return {"FINISHED"}


class HAMMERPP_OT_select_by_name(bpy.types.Operator):
    bl_idname = "hammerpp.select_by_name"
    bl_label = "Select Object"
    object_name: bpy.props.StringProperty()

    def execute(self, context):
        obj = bpy.data.objects.get(self.object_name)
        if obj is not None:
            bpy.ops.object.select_all(action="DESELECT")
            obj.hide_viewport = False
            obj.select_set(True)
            context.view_layer.objects.active = obj
            _frame_location_in_all_viewports(context, obj.location)
        return {"FINISHED"}


class HAMMERPP_OT_map_info(bpy.types.Operator):
    bl_idname = "hammerpp.map_info"
    bl_label = "Show Map Information"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        layout = self.layout
        solids = sum(1 for o in context.scene.objects if o.get("source_type") == "brush")
        disps = sum(1 for o in context.scene.objects if o.get("source_type") == "displacement")
        ents = sum(1 for o in context.scene.objects if o.get("source_type") == "entity")
        faces = sum(len(o.data.polygons) for o in context.scene.objects if o.get("source_type") == "brush" and o.data)
        mats = len([m for m in bpy.data.materials if not m.name.startswith("HAMMERPP_")])
        col = layout.column(align=True)
        col.label(text=f"Solids (Brushes): {solids}")
        col.label(text=f"Brush Faces: {faces}")
        col.label(text=f"Displacements: {disps}")
        col.label(text=f"Point Entities: {ents}")
        col.label(text=f"Unique Textures: {mats}")

    def execute(self, context):
        return {"FINISHED"}


# ==================== 6. DISPLACEMENT CREATE / NOISE / DESTROY ====================

class HAMMERPP_OT_disp_create(bpy.types.Operator):
    bl_idname = "hammerpp.disp_create"
    bl_label = "Create Displacement"
    bl_options = {"REGISTER", "UNDO"}

    power: bpy.props.EnumProperty(
        name="Power",
        items=[("2", "Power 2 (5x5)", ""), ("3", "Power 3 (9x9)", ""), ("4", "Power 4 (17x17)", "")],
        default="3",
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        obj = context.active_object
        if obj is None or obj.get("source_type") != "brush":
            self.report({"WARNING"}, "Select a brush to create a displacement on its top face")
            return {"CANCELLED"}
        mn, mx = _selection_bbox([obj])
        if mn is None:
            return {"CANCELLED"}
        quad = [
            sc.Vec3(mn.x, mn.y, mx.z),
            sc.Vec3(mn.x, mx.y, mx.z),
            sc.Vec3(mx.x, mx.y, mx.z),
            sc.Vec3(mx.x, mn.y, mx.z),
        ]
        disp = sc.Displacement()
        disp.init_flat(int(self.power), quad[0])
        mat = context.scene.hammerpp.current_material
        if obj.data and obj.data.materials and obj.data.materials[0]:
            mat = obj.data.materials[0].name
        uv = sc.Valve220UV()
        uv.align_to_world(sc.Vec3(0.0, 0.0, 1.0))
        dobj = vmf_bridge._build_disp_object(
            disp, quad, sc.Vec3(0.0, 0.0, 1.0), f"disp_{obj.name}", mat, context.scene.collection, side_uv=uv
        )
        bpy.ops.object.select_all(action="DESELECT")
        dobj.select_set(True)
        context.view_layer.objects.active = dobj
        self.report({"INFO"}, f"Created Power {self.power} displacement")
        return {"FINISHED"}


class HAMMERPP_OT_disp_noise(bpy.types.Operator):
    bl_idname = "hammerpp.disp_noise"
    bl_label = "Displacement Noise"
    bl_options = {"REGISTER", "UNDO"}

    min_z: bpy.props.FloatProperty(name="Min", default=-16.0)
    max_z: bpy.props.FloatProperty(name="Max", default=16.0)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=260)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.get("source_type") != "displacement" or not obj.data:
            self.report({"WARNING"}, "Select a displacement object")
            return {"CANCELLED"}
        for v in obj.data.vertices:
            v.co.z += random.uniform(self.min_z, self.max_z)
        obj.data.update()
        return {"FINISHED"}


# ==================== 7. INTERACTIVE 2D CLIPPING TOOL (Shift+X) ====================

class HAMMERPP_OT_interactive_clip_2d(bpy.types.Operator):
    """Hammer++ Clipping Tool (Shift+X): drag a 2-point cut line in 2D, press Enter to slice."""
    bl_idname = "hammerpp.interactive_clip_2d"
    bl_label = "Interactive 2D Clipping"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "CLIP":
            return {"PASS_THROUGH"}
        role = grid2d.classify_viewport(context.region_data)
        if role == "camera" or context.active_object is None or context.active_object.get("source_type") != "brush":
            return {"PASS_THROUGH"}

        self.role = role
        self.region = context.region
        self.r3d = context.region_data
        g = float(context.scene.hammerpp.grid_size)
        snap = context.scene.hammerpp.snap_to_grid

        def to_pt(ev):
            p = view3d_utils.region_2d_to_location_3d(self.region, self.r3d, (ev.mouse_region_x, ev.mouse_region_y), Vector((0, 0, 0)))
            if snap:
                return Vector((round(p.x / g) * g, round(p.y / g) * g, round(p.z / g) * g))
            return p

        self._to_pt = to_pt
        self.p0 = to_pt(event)
        self.p1 = self.p0.copy()
        self.dragging = True
        self.keep_modes = ["BACK", "FRONT", "BOTH"]
        self.keep_idx = 0
        grid2d.set_clip_line(self.p0, self.p1)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "MOUSEMOVE" and self.dragging:
            self.p1 = self._to_pt(event)
            grid2d.set_clip_line(self.p0, self.p1)
            for a in context.screen.areas:
                a.tag_redraw()
            return {"RUNNING_MODAL"}
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self.dragging = False
            return {"RUNNING_MODAL"}
        elif event.type == "X" and event.value == "PRESS" and event.shift:
            self.keep_idx = (self.keep_idx + 1) % 3
            self.report({"INFO"}, f"Clip mode: {self.keep_modes[self.keep_idx]}")
            return {"RUNNING_MODAL"}
        elif event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            grid2d.clear_clip_line()
            if sc is not None and (self.p1 - self.p0).length > 1.0:
                obj = context.active_object
                if obj and obj.get("source_sides_json"):
                    if self.role == "top (x/y)":
                        ext = Vector((0.0, 0.0, 64.0))
                    elif self.role == "front (x/z)":
                        ext = Vector((0.0, 64.0, 0.0))
                    else:
                        ext = Vector((64.0, 0.0, 0.0))
                    p2 = self.p1 + ext
                    pl_back = sc.Plane.from_points(sc.Vec3(*self.p0), sc.Vec3(*self.p1), sc.Vec3(*p2))
                    pl_front = sc.Plane.from_points(sc.Vec3(*p2), sc.Vec3(*self.p1), sc.Vec3(*self.p0))

                    smeta = json.loads(obj["source_sides_json"])
                    mw = obj.matrix_world

                    def rebuild():
                        sol = sc.BrushSolid()
                        sol.id = int(obj.get("source_id", 1))
                        sides = []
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
                            sides.append(s)
                        sol.sides = sides
                        sol.build_windings()
                        return sol

                    cls = obj.get("source_classname", "worldspawn")
                    eid = int(obj.get("source_entity_id", 0))
                    mode = self.keep_modes[self.keep_idx]
                    out_objs = []
                    if mode in ("BACK", "BOTH"):
                        sb = rebuild()
                        if sb.clip_by_plane(pl_back, "TOOLS/TOOLSNODRAW"):
                            out_objs.append(vmf_bridge._build_brush_object(sb, f"{obj.name}_A", context.scene.collection, cls, eid))
                    if mode in ("FRONT", "BOTH"):
                        sf = rebuild()
                        if sf.clip_by_plane(pl_front, "TOOLS/TOOLSNODRAW"):
                            out_objs.append(vmf_bridge._build_brush_object(sf, f"{obj.name}_B", context.scene.collection, cls, eid))
                    if out_objs:
                        bpy.data.objects.remove(obj, do_unlink=True)
                        bpy.ops.object.select_all(action="DESELECT")
                        for o in out_objs:
                            o.select_set(True)
                        context.view_layer.objects.active = out_objs[0]
            for a in context.screen.areas:
                a.tag_redraw()
            return {"FINISHED"}
        elif event.type in {"ESC", "RIGHTMOUSE"}:
            grid2d.clear_clip_line()
            for a in context.screen.areas:
                a.tag_redraw()
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


CLASSES = (
    HAMMERPP_OT_transform_dialog,
    HAMMERPP_OT_make_hollow,
    HAMMERPP_OT_flip_objects,
    HAMMERPP_OT_paste_special,
    HAMMERPP_OT_goto_brush_id,
    HAMMERPP_OT_goto_coordinates,
    HAMMERPP_OT_entity_report,
    HAMMERPP_OT_select_by_name,
    HAMMERPP_OT_map_info,
    HAMMERPP_OT_disp_create,
    HAMMERPP_OT_disp_noise,
    HAMMERPP_OT_interactive_clip_2d,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
