"""Next-Gen Hammer++ Browsers & Command Palette:
1. Visual Texture Browser with real VTF thumbnail grid, tag filters & live search
2. 3D Model Browser with live rotating 3D .mdl turntable preview & 1-click prop_static placement
3. Modern Ctrl+K Command Palette (fuzzy search across actions, entities, targetnames & materials)
"""

import json
import math
import os
import bpy
from mathutils import Vector
from .. import textures


# ==================== 1. VISUAL TEXTURE BROWSER ====================

class HAMMERPP_OT_pick_texture_item(bpy.types.Operator):
    """Select a texture from the Visual Texture Browser (and optionally apply to selected brushes)."""
    bl_idname = "hammerpp.pick_texture_item"
    bl_label = "Pick Texture"
    bl_options = {"UNDO"}

    mat_name: bpy.props.StringProperty()
    apply_now: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        context.scene.hammerpp.current_material = self.mat_name
        if self.apply_now:
            try:
                bpy.ops.hammerpp.apply_current_texture()
            except Exception:
                pass
        self.report({"INFO"}, f"Active material: {self.mat_name}")
        return {"FINISHED"}


class HAMMERPP_OT_visual_texture_browser(bpy.types.Operator):
    """Visual Texture Browser with real VTF thumbnails, tag filters, and live search."""
    bl_idname = "hammerpp.visual_texture_browser"
    bl_label = "Visual Texture Browser"
    bl_description = "Browse loaded & Source textures with live thumbnail previews and tag filters"

    search: bpy.props.StringProperty(name="Search", default="")
    tag: bpy.props.EnumProperty(
        name="Tag",
        items=[
            ("ALL", "All", ""),
            ("DEV", "Dev", ""),
            ("TOOLS", "Tools", ""),
            ("GLASS", "Glass", ""),
            ("METAL", "Metal", ""),
            ("WOOD", "Wood", ""),
            ("SNOW", "Snow", ""),
            ("GROUND", "Ground", ""),
            ("BRICK", "Brick", ""),
            ("WATER", "Water", ""),
        ],
        default="ALL",
    )
    page: bpy.props.IntProperty(name="Page", default=0, min=0)
    apply_on_click: bpy.props.BoolProperty(name="Apply to Selected on Click", default=True)

    def invoke(self, context, event):
        # Ensure common dev/tool textures exist so browser is never empty on a new map
        for base_mat in (
            "DEV/DEV_MEASUREGENERIC01B",
            "DEV/DEV_MEASUREWALL01A",
            "TOOLS/TOOLSNODRAW",
            "TOOLS/TOOLSSKYBOX",
            "TOOLS/TOOLSTRIGGER",
            "TOOLS/TOOLSPLAYERCLIP",
            "TOOLS/TOOLSCLIP",
            "TOOLS/TOOLSHINT",
        ):
            textures.get_or_create_source_material(base_mat)
        self.page = 0
        return context.window_manager.invoke_props_dialog(self, width=740)

    def _filtered_materials(self):
        q = self.search.strip().upper()
        tag = self.tag
        out = []
        for mat in sorted(bpy.data.materials, key=lambda m: m.name):
            name_u = mat.name.upper()
            if name_u.startswith(("HAMMERPP_", "EDITOR_")):
                continue
            if tag != "ALL" and tag not in name_u:
                continue
            if q and q not in name_u:
                continue
            out.append(mat)
        return out

    def draw(self, context):
        layout = self.layout
        top = layout.row(align=True)
        top.prop(self, "search", text="", icon="VIEWZOOM")
        top.prop(self, "apply_on_click", text="Apply on Click", toggle=True)

        trow = layout.row(align=True)
        trow.prop(self, "tag", expand=True)

        mats = self._filtered_materials()
        per_page = 16
        max_page = max(0, (len(mats) - 1) // per_page)
        cur_page = min(self.page, max_page)
        slice_mats = mats[cur_page * per_page : (cur_page + 1) * per_page]

        nav = layout.row(align=True)
        nav.label(text=f"Showing {len(slice_mats)} of {len(mats)} materials  (Page {cur_page + 1}/{max_page + 1})")
        nav.prop(self, "page", text="Page")

        grid = layout.grid_flow(row_major=True, columns=4, even_columns=True, even_rows=True, align=False)
        for mat in slice_mats:
            box = grid.box()
            col = box.column(align=True)
            img = None
            if mat.use_nodes and mat.node_tree:
                for n in mat.node_tree.nodes:
                    if n.type == "TEX_IMAGE" and n.image is not None:
                        img = n.image
                        break
            icon_id = 0
            if img is not None:
                try:
                    prev = img.preview_ensure()
                    if prev is not None:
                        icon_id = prev.icon_id
                except Exception:
                    icon_id = 0
            if icon_id:
                col.template_icon(icon_value=icon_id, scale=4.5)
            else:
                col.label(text="[No Preview]", icon="TEXTURE")
            w, h = textures.get_material_tex_size(mat)
            short = mat.name.split("/")[-1][:18]
            op = col.operator("hammerpp.pick_texture_item", text=f"{short} ({w}x{h})")
            op.mat_name = mat.name
            op.apply_now = self.apply_on_click

    def execute(self, context):
        return {"FINISHED"}


# ==================== 2. 3D MODEL BROWSER WITH ROTATING .MDL PREVIEW ====================

_MODEL_LIST_CACHE = []


def _collect_available_models(scene):
    global _MODEL_LIST_CACHE
    found = set()
    # 1. All models already used in scene or cached in bpy.data.meshes
    for m in bpy.data.meshes:
        if m.name.startswith("MDL_") and m.name != "MDL_HAMMERPP_ERROR":
            found.add(m.name[4:])
    for obj in scene.objects:
        kv_raw = obj.get("source_kv_json", "")
        if kv_raw and ".mdl" in kv_raw.lower():
            try:
                mp = json.loads(kv_raw).get("model", "")
                if mp.lower().endswith(".mdl"):
                    found.add(mp.replace("\\", "/").lower())
            except Exception:
                pass
    # 2. Common Valve / GMod / HL2 props
    for common in (
        "models/props_c17/oildrum001.mdl",
        "models/props_c17/oildrum001_explosive.mdl",
        "models/props_c17/door01_left.mdl",
        "models/props_c17/bench01a.mdl",
        "models/props_c17/chair02a.mdl",
        "models/props_c17/fence01a.mdl",
        "models/props_c17/lamppost03a_off.mdl",
        "models/props_junk/wood_crate001a.mdl",
        "models/props_junk/trashbin01a.mdl",
        "models/props_vehicles/car002a_physics.mdl",
        "models/props_foliage/tree_deciduous_01a.mdl",
        "models/props_rooftop/roof_dish001.mdl",
        "models/editor/playerstart.mdl",
    ):
        found.add(common)
    _MODEL_LIST_CACHE = sorted(found)
    return _MODEL_LIST_CACHE


class HAMMERPP_OT_mdl_turntable_preview(bpy.types.Operator):
    """Live 3D Rotating Turntable Preview of a Source .mdl directly in the 3D viewport (Enter/LMB to place, Esc to cancel)."""
    bl_idname = "hammerpp.mdl_turntable_preview"
    bl_label = "3D Model Turntable Preview"
    bl_options = {"UNDO"}

    model_path: bpy.props.StringProperty(default="models/props_c17/oildrum001.mdl")

    def invoke(self, context, event):
        mdl_mesh = textures.get_or_create_mdl_mesh(self.model_path)
        if mdl_mesh is None:
            self.report({"WARNING"}, f"Could not load model: {self.model_path}")
            return {"CANCELLED"}

        # Place rotating preview 160 HU in front of the 3D camera
        place_pos = Vector((0.0, 0.0, 32.0))
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                r3d = area.spaces.active.region_3d
                if r3d and r3d.view_perspective == "PERSP":
                    fwd = (r3d.view_rotation @ Vector((0.0, 0.0, -1.0))).normalized()
                    eye = r3d.view_location - fwd * r3d.view_distance
                    place_pos = eye + fwd * 180.0
                    break

        obj = bpy.data.objects.new(f"__MDL_PREVIEW_{os.path.basename(self.model_path)}", mdl_mesh)
        obj.location = place_pos
        obj["source_has_mdl_mesh"] = True
        context.scene.collection.objects.link(obj)
        self._preview_obj = obj
        self._angle = 0.0

        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()

        self._timer = context.window_manager.event_timer_add(0.025, window=context.window)
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            f"3D Preview: {self.model_path}  |  [ENTER / LMB] Place prop_static   [ESC / RMB] Cancel"
        )
        return {"RUNNING_MODAL"}

    def _cleanup_timer(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        context.workspace.status_text_set(None)

    def modal(self, context, event):
        if event.type == "TIMER":
            if self._preview_obj is not None and self._preview_obj.name in bpy.data.objects:
                self._angle += 0.06
                self._preview_obj.rotation_euler = (0.0, 0.0, self._angle)
                from ..viewport import gpu_3d_renderer
                gpu_3d_renderer.invalidate_3d_cache()
                for a in context.screen.areas:
                    if a.type == "VIEW_3D":
                        a.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"} and event.value == "PRESS":
            # Commit as a real prop_static entity!
            self._cleanup_timer(context)
            obj = self._preview_obj
            if obj is not None:
                obj.name = f"prop_static_{os.path.splitext(os.path.basename(self.model_path))[0]}"
                yaw_deg = round(math.degrees(self._angle) % 360.0, 1)
                obj["source_type"] = "entity"
                obj["source_classname"] = "prop_static"
                obj["source_kv_json"] = json.dumps({
                    "classname": "prop_static",
                    "model": self.model_path,
                    "angles": f"0 {yaw_deg} 0",
                    "solid": "6",
                })
                obj["source_connections_json"] = "[]"
                from ..viewport import gpu_2d_renderer, gpu_3d_renderer
                gpu_2d_renderer.invalidate_2d_wire_cache()
                gpu_3d_renderer.invalidate_3d_cache()
                self.report({"INFO"}, f"Placed prop_static: {self.model_path}")
            return {"FINISHED"}

        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self._cleanup_timer(context)
            if self._preview_obj is not None and self._preview_obj.name in bpy.data.objects:
                bpy.data.objects.remove(self._preview_obj, do_unlink=True)
                from ..viewport import gpu_3d_renderer
                gpu_3d_renderer.invalidate_3d_cache()
            return {"CANCELLED"}

        return {"PASS_THROUGH"}

    def cancel(self, context):
        self._cleanup_timer(context)


class HAMMERPP_OT_visual_model_browser(bpy.types.Operator):
    """3D Model Browser with search, mesh stats, and live rotating 3D turntable preview."""
    bl_idname = "hammerpp.visual_model_browser"
    bl_label = "3D Model Browser (.mdl)"
    bl_description = "Search Source .mdl models and launch a live rotating 3D preview to place them"

    search: bpy.props.StringProperty(name="Search .mdl", default="")
    page: bpy.props.IntProperty(name="Page", default=0, min=0)

    def invoke(self, context, event):
        _collect_available_models(context.scene)
        self.page = 0
        return context.window_manager.invoke_props_dialog(self, width=620)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "search", text="", icon="VIEWZOOM")
        q = self.search.strip().lower()
        items = [m for m in _MODEL_LIST_CACHE if not q or q in m]
        per_page = 14
        max_page = max(0, (len(items) - 1) // per_page)
        cur = min(self.page, max_page)
        nav = layout.row(align=True)
        nav.label(text=f"{len(items)} models found  (Page {cur + 1}/{max_page + 1})")
        nav.prop(self, "page", text="Page")

        box = layout.box()
        col = box.column(align=True)
        for mp in items[cur * per_page : (cur + 1) * per_page]:
            row = col.row(align=True)
            row.label(text=mp, icon="MESH_DATA")
            op = row.operator("hammerpp.mdl_turntable_preview", text="3D Preview & Place", icon="ORIENTATION_GIMBAL")
            op.model_path = mp

    def execute(self, context):
        return {"FINISHED"}


# ==================== 3. CTRL+K COMMAND PALETTE ====================

_PALETTE_ACTIONS = [
    ("Toggle GLSL Source Lighting (Real-time 32 lights)", "TOGGLE", "glsl_source_lighting"),
    ("Toggle 2D Skybox Preview (GLSL)", "TOGGLE", "show_2d_skybox"),
    ("Toggle 3D Skybox Preview (sky_camera)", "TOGGLE", "show_3d_skybox"),
    ("Toggle Fog Preview (env_fog_controller)", "TOGGLE", "show_fog"),
    ("Hot-Reload Models & Textures", "OP", "hammerpp.hot_reload_assets"),
    ("Toggle Optimization Heatmap + Map Metrics HUD", "TOGGLE", "show_heatmap"),
    ("Toggle 3D I/O Connection Curves", "TOGGLE", "show_io_lines"),
    ("Toggle Show NODRAW", "TOGGLE", "show_nodraw_brushes"),
    ("Toggle Show Toolbrushes (Trigger/Clip/Hint)", "TOGGLE", "show_toolbrushes"),
    ("Toggle Show Skybox Brushes", "TOGGLE", "show_skybox_brushes"),
    ("Toggle Show Water", "TOGGLE", "show_water"),
    ("Visual Texture Browser (Thumbnails)", "OP", "hammerpp.visual_texture_browser"),
    ("3D Model Browser (Rotating Preview)", "OP", "hammerpp.visual_model_browser"),
    ("Particle Browser (.pcf)", "OP", "hammerpp.particle_browser"),
    ("Sound Browser (.wav / .mp3 / .ogg)", "OP", "hammerpp.sound_browser"),
    ("Color Picker + Map Palette (C)", "OP", "hammerpp.color_picker"),
    ("Keybinding Editor...", "OP", "hammerpp.keybinding_editor"),
    ("Create Instance from Selection...", "OP", "hammerpp.create_instance_from_selection"),
    ("Add Multi-Cordon Zone", "OP", "hammerpp.cordon_add"),
    ("Toggle Editor-Only Objects (Alt+O / Ctrl+Shift+F2)", "OP", "hammerpp.toggle_editor_only"),
    ("Jumpman Mode (Playtest in 3D)", "OP", "hammerpp.jumpman_mode"),
    ("3D Single-Face Paint Mode (Pick/Paint 1 Face)", "OP", "hammerpp.face_pick_paint_3d"),
    ("Load Portal File (.prt Visleafs)", "OP", "hammerpp.load_portalfile"),
    ("Smart Auto-Hint Optimizer (3D Preview / Apply)", "OP", "hammerpp.smart_auto_hint"),
    ("Apply Hint Preview (Create HINT/SKIP Brushes)", "OP", "hammerpp.apply_hint_preview"),
    ("Clear Auto-Hints & 3D Hint Preview", "OP", "hammerpp.clear_auto_hints"),
    ("Smart Map Optimizer (5-in-1 Preview + Rollback)", "OP", "hammerpp.smart_optimizer_dialog"),
    ("Rollback Smart Optimization", "OP", "hammerpp.smart_optimizer_rollback"),
    ("Displacement: Sew Edges", "OP", "hammerpp.disp_sew"),
    ("Displacement: Subdivide (Smooth)", "OP", "hammerpp.disp_subdivide"),
    ("Displacement: Invert Alpha", "OP", "hammerpp.disp_invert_alpha"),
    ("Displacement: Destroy", "OP", "hammerpp.disp_destroy"),
    ("Drop to Floor (-Z)", "OP", "hammerpp.drop_to_surface"),
    ("View Material Source (.vmt)", "OP", "hammerpp.view_vmt_source"),
    ("Recover Autosave (.vmf)", "OP", "hammerpp.recover_autosave"),
    ("Smart Prop Scatter Brush (Paint Props)", "OP", "hammerpp.prop_scatter_brush"),
    ("3D Displacement Sculpt Brush", "OP", "hammerpp.disp_sculpt_3d"),
    ("3D Displacement Alpha Paint (4-Way Blend)", "OP", "hammerpp.disp_paint_alpha_3d"),
    ("Polygon Tool (Draw Convex 2D Brush)", "OP", "hammerpp.polygon_tool_2d"),
    ("Merge Brushes (Ctrl+Shift+M)", "OP", "hammerpp.merge_brushes"),
    ("3-Point Clipping Tool (3D/2D)", "OP", "hammerpp.clip_3point"),
    ("Propper++ (Convert Brushes to .mdl)", "OP", "hammerpp.propper_export"),
    ("Toggle 3D Transform Gizmo", "TOGGLE", "show_3d_gizmo"),
    ("Auto-Seal / Smart Leak Finder", "OP", "hammerpp.smart_leak_finder"),
    ("Find Gaps & Holes (Cracks / Void Leaks)", "OP", "hammerpp.gap_finder_dialog"),
    ("Quick-Fix Selected (All: Gaps + Grid + Normals)", "OP", "hammerpp.quick_fix_selected"),
    ("Close Gaps Between Selected Brushes", "OP", "hammerpp.quick_fix_close_gaps"),
    ("Auto-NODRAW Hidden Faces (Selected)", "OP", "hammerpp.quick_fix_nodraw_hidden"),
    ("Run Map / Compile + Auto-Packer (F9)", "OP", "hammerpp.run_map"),
    ("Compile & Play in Garry's Mod (Ctrl+F9)", "OP", "hammerpp.compile_and_play_gmod"),
    ("Check for Problems (Alt+P)", "OP", "hammerpp.check_problems"),
    ("Face Edit Sheet (Shift+A)", "OP", "hammerpp.face_edit_sheet"),
    ("Object Properties (Alt+Enter)", "OP", "hammerpp.object_properties"),
    ("Object Information (Size / Coords / Materials / FGD)", "OP", "hammerpp.object_info"),
    ("Open In-Game Preview Window (F6)", "OP", "hammerpp.open_ingame_preview_window"),
    ("Center Viewports on Map (Home)", "OP", "hammerpp.center_on_map"),
    ("Maximize / Restore Viewport (Shift+Z)", "OP", "hammerpp.toggle_maximize_viewport"),
    ("Entity Report...", "OP", "hammerpp.entity_report"),
    ("Go to Brush Number... (Ctrl+Shift+G)", "OP", "hammerpp.goto_brush_id"),
    ("Go to Coordinates...", "OP", "hammerpp.goto_coordinates"),
]


class HAMMERPP_OT_run_palette_item(bpy.types.Operator):
    bl_idname = "hammerpp.run_palette_item"
    bl_label = "Run Command"

    kind: bpy.props.StringProperty()
    target: bpy.props.StringProperty()

    def execute(self, context):
        st = context.scene.hammerpp
        if self.kind == "TOGGLE":
            cur = bool(getattr(st, self.target, False))
            setattr(st, self.target, not cur)
            self.report({"INFO"}, f"{self.target} = {not cur}")
        elif self.kind == "OP":
            mod_name, op_name = self.target.split(".", 1)
            fn = getattr(getattr(bpy.ops, mod_name), op_name)
            fn("INVOKE_DEFAULT")
        elif self.kind == "JUMP_OBJ":
            obj = bpy.data.objects.get(self.target)
            if obj is not None:
                for o in context.view_layer.objects:
                    o.select_set(False)
                obj.select_set(True)
                context.view_layer.objects.active = obj
                try:
                    bpy.ops.hammerpp.center_views_on_selection(mode_3d=True)
                except Exception:
                    pass
                self.report({"INFO"}, f"Focused: {obj.name}")
        return {"FINISHED"}


class HAMMERPP_OT_command_palette(bpy.types.Operator):
    """Modern Ctrl+K Command Palette: fuzzy search across all tools, toggles, entities & targetnames."""
    bl_idname = "hammerpp.command_palette"
    bl_label = "Command Palette (Ctrl+K)"
    bl_description = "Quickly search and run any BlenderSmashing++ tool, toggle, or jump to any entity"

    query: bpy.props.StringProperty(name="Command or Entity", default="")

    def invoke(self, context, event):
        self.query = ""
        return context.window_manager.invoke_props_dialog(self, width=540)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "query", text="", icon="VIEWZOOM")
        q = self.query.strip().lower()

        box = layout.box()
        col = box.column(align=True)
        shown = 0
        for label, kind, target in _PALETTE_ACTIONS:
            if not q or q in label.lower() or q in target.lower():
                op = col.operator("hammerpp.run_palette_item", text=label, icon="PLAY" if kind == "OP" else "CHECKBOX_HLT")
                op.kind = kind
                op.target = target
                shown += 1
                if shown >= 12:
                    break

        if q and shown < 14:
            col.separator()
            col.label(text="Matching Entities / Targetnames:")
            for obj in context.scene.objects:
                if shown >= 16:
                    break
                cls = obj.get("source_classname", "") or ""
                kv = obj.get("source_kv_json", "") or ""
                if q in obj.name.lower() or q in cls.lower() or q in kv.lower():
                    op = col.operator("hammerpp.run_palette_item", text=f"Jump -> {obj.name} ({cls})", icon="VIEW_CAMERA")
                    op.kind = "JUMP_OBJ"
                    op.target = obj.name
                    shown += 1

    def execute(self, context):
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_pick_texture_item,
    HAMMERPP_OT_visual_texture_browser,
    HAMMERPP_OT_mdl_turntable_preview,
    HAMMERPP_OT_visual_model_browser,
    HAMMERPP_OT_run_palette_item,
    HAMMERPP_OT_command_palette,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
