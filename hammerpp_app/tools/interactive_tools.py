import json
import bpy
from bpy_extras import view3d_utils
from mathutils import Vector
from . import vmf_bridge
from ..viewport import grid2d

try:
    import _source_core as sc
except ImportError:
    sc = None


def _snap(val: float, grid: float, enabled: bool) -> float:
    if not enabled or grid <= 0.0:
        return round(val, 2)
    return round(val / grid) * grid


def _mouse_to_2d_world(context, event):
    region = context.region
    r3d = context.region_data
    coord = (event.mouse_region_x, event.mouse_region_y)
    pt = view3d_utils.region_2d_to_location_3d(region, r3d, coord, Vector((0.0, 0.0, 0.0)))
    st = context.scene.hammerpp
    g = float(st.grid_size)
    return Vector((_snap(pt.x, g, st.snap_to_grid), _snap(pt.y, g, st.snap_to_grid), _snap(pt.z, g, st.snap_to_grid)))


class HAMMERPP_OT_interactive_block_drag(bpy.types.Operator):
    """Hammer++ Block Tool (Shift+B): drag in any 2D viewport to draw a box, press Enter to create."""
    bl_idname = "hammerpp.interactive_block_drag"
    bl_label = "Draw Block Brush"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "BLOCK":
            return {"PASS_THROUGH"}
        r3d = context.region_data
        role = grid2d.classify_viewport(r3d)
        if role == "camera":
            return {"PASS_THROUGH"}

        self.role = role
        self.start = _mouse_to_2d_world(context, event)
        self.end = self.start.copy()
        self.dragging = True
        self._update_preview(context)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _compute_bounds(self, context):
        g = max(16.0, float(context.scene.hammerpp.grid_size))
        s, e = self.start, self.end
        if self.role == "top (x/y)":
            mn = (min(s.x, e.x), min(s.y, e.y), 0.0)
            mx = (max(s.x, e.x), max(s.y, e.y), max(64.0, g))
        elif self.role == "front (x/z)":
            mn = (min(s.x, e.x), -64.0, min(s.z, e.z))
            mx = (max(s.x, e.x), 64.0, max(s.z, e.z))
        else:
            mn = (-64.0, min(s.y, e.y), min(s.z, e.z))
            mx = (64.0, max(s.y, e.y), max(s.z, e.z))
        # Ensure non-zero thickness
        mx = (
            mx[0] if mx[0] - mn[0] >= 1.0 else mn[0] + g,
            mx[1] if mx[1] - mn[1] >= 1.0 else mn[1] + g,
            mx[2] if mx[2] - mn[2] >= 1.0 else mn[2] + g,
        )
        return mn, mx

    def _update_preview(self, context):
        mn, mx = self._compute_bounds(context)
        grid2d.set_block_preview(mn, mx)
        for a in context.screen.areas:
            a.tag_redraw()

    def modal(self, context, event):
        if event.type == "MOUSEMOVE" and self.dragging:
            self.end = _mouse_to_2d_world(context, event)
            st = context.scene.hammerpp
            st.cursor_2d_x, st.cursor_2d_y, st.cursor_2d_z = self.end.x, self.end.y, self.end.z
            self._update_preview(context)
            return {"RUNNING_MODAL"}
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self.dragging = False
            return {"RUNNING_MODAL"}
        elif event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            mn, mx = self._compute_bounds(context)
            grid2d.clear_block_preview()
            if sc is not None:
                st = context.scene.hammerpp
                solid = sc.BrushSolid.create_box(
                    sc.Vec3(*mn), sc.Vec3(*mx), st.current_material, len(context.scene.objects) + 2, 1
                )
                obj = vmf_bridge._build_brush_object(solid, f"brush_{solid.id}", context.scene.collection)
                bpy.ops.object.select_all(action="DESELECT")
                obj.select_set(True)
                context.view_layer.objects.active = obj
            for a in context.screen.areas:
                a.tag_redraw()
            return {"FINISHED"}
        elif event.type in {"ESC", "RIGHTMOUSE"}:
            grid2d.clear_block_preview()
            for a in context.screen.areas:
                a.tag_redraw()
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


class HAMMERPP_OT_place_entity(bpy.types.Operator):
    """Hammer++ Entity Tool (Shift+E): click in 2D/3D viewport to place selected entity class."""
    bl_idname = "hammerpp.place_entity"
    bl_label = "Place Entity"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "ENTITY":
            return {"PASS_THROUGH"}
        pos = _mouse_to_2d_world(context, event)
        if grid2d.classify_viewport(context.region_data) == "top (x/y)":
            pos.z = 16.0
        st = context.scene.hammerpp
        cls = st.current_entity_class or "info_player_start"
        ent_id = len(context.scene.objects) + 10

        if cls in ("light", "light_spot", "light_environment"):
            ltype = "POINT" if cls == "light" else ("SPOT" if cls == "light_spot" else "SUN")
            ldata = bpy.data.lights.new(name=f"{cls}_{ent_id}", type=ltype)
            ldata.color = (1.0, 0.94, 0.80)
            ldata.energy = 2400.0 if ltype != "SUN" else 4.0
            obj = bpy.data.objects.new(f"{cls}_{ent_id}", ldata)
            kv = {"classname": cls, "_light": "255 240 200 200"}
        else:
            obj = bpy.data.objects.new(f"{cls}_{ent_id}", None)
            obj.empty_display_type = "CUBE"
            obj.empty_display_size = 16.0
            kv = {"classname": cls, "angles": "0 0 0"}

        obj.location = pos
        context.scene.collection.objects.link(obj)
        obj["source_type"] = "entity"
        obj["source_id"] = ent_id
        obj["source_classname"] = cls
        obj["source_kv_json"] = json.dumps(kv)
        obj["source_connections_json"] = "[]"

        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({"INFO"}, f"Placed {cls} at ({int(pos.x)}, {int(pos.y)}, {int(pos.z)})")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_interactive_block_drag,
    HAMMERPP_OT_place_entity,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
