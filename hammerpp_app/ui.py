import bpy


# ==================== TOP MENUS (File, Edit, Map, View, Tools, Instancing, Lighting, Window, Help) ====================

class HAMMERPP_MT_file(bpy.types.Menu):
    bl_label = "File"
    bl_idname = "HAMMERPP_MT_file"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.new_map", text="New")
        layout.operator("hammerpp.open_vmf", text="Open... (.vmf)")
        layout.operator("hammerpp.save_vmf", text="Save")
        layout.operator("hammerpp.save_vmf_as", text="Save As...")
        layout.operator("hammerpp.recover_autosave", text="Recover Autosave (.vmf)...", icon="FILE_BACKUP")
        layout.separator()
        layout.operator("hammerpp.run_map", text="Run Map... (F9)")
        layout.operator("hammerpp.compile_and_play_gmod", text="Compile & Play in Garry's Mod (Ctrl+F9)", icon="PLAY")
        layout.separator()
        layout.operator("wm.quit_blender", text="Exit")


class HAMMERPP_MT_edit(bpy.types.Menu):
    bl_label = "Edit"
    bl_idname = "HAMMERPP_MT_edit"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.safe_undo", text="Undo (Ctrl+Z)")
        layout.operator("hammerpp.safe_redo", text="Redo (Ctrl+Y)")
        layout.separator()
        layout.operator("hammerpp.cut_selected", text="Cut (Ctrl+X)")
        layout.operator("hammerpp.copy_selected", text="Copy (Ctrl+C)")
        layout.operator("hammerpp.paste_selected", text="Paste (Ctrl+V)")
        layout.operator("hammerpp.paste_special", text="Paste Special... (Ctrl+Shift+V)")
        layout.operator("hammerpp.select_all", text="Select All (Ctrl+A)")
        layout.operator("hammerpp.search_replace", text="Find & Replace... (Ctrl+Shift+F)")
        layout.separator()
        layout.operator("hammerpp.delete_selected", text="Delete (Del)")
        layout.operator("hammerpp.object_properties", text="Properties (Alt+Enter)")


class HAMMERPP_MT_map(bpy.types.Menu):
    bl_label = "Map"
    bl_idname = "HAMMERPP_MT_map"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.grid_smaller", text="Smaller Grid ([)")
        layout.operator("hammerpp.grid_larger", text="Larger Grid (])")
        layout.separator()
        layout.operator("hammerpp.entity_report", text="Entity Report...")
        layout.operator("hammerpp.check_problems", text="Check for Problems (Alt+P)")
        layout.operator("hammerpp.map_info", text="Show Information...")
        layout.separator()
        layout.operator("hammerpp.goto_brush_id", text="Go to Brush Number... (Ctrl+Shift+G)")
        layout.operator("hammerpp.goto_coordinates", text="Go to Coordinates...")
        layout.separator()
        layout.operator("hammerpp.load_pointfile", text="Load Pointfile (.lin)")
        layout.operator("hammerpp.smart_leak_finder", text="Auto-Seal / Smart Leak Finder...", icon="ZOOM_IN")
        layout.operator("hammerpp.gap_finder_dialog", text="Find Gaps & Holes...", icon="MOD_EXPLODE")
        layout.operator("hammerpp.unload_pointfile", text="Unload Pointfile")
        layout.separator()
        layout.operator("hammerpp.load_portalfile", text="Load Portal File (.prt)", icon="MESH_GRID")
        layout.operator("hammerpp.unload_portalfile", text="Unload Portal File")
        layout.separator()
        layout.operator("hammerpp.smart_auto_hint", text="Smart Auto-Hint Optimizer (Preview / Apply)...", icon="MOD_WIREFRAME")
        layout.operator("hammerpp.apply_hint_preview", text="Apply Hint Preview (Create Brushes)", icon="CHECKMARK")
        layout.operator("hammerpp.clear_auto_hints", text="Clear Auto-Hints & Preview", icon="X")
        layout.operator("hammerpp.smart_optimizer_dialog", text="Smart Map Optimizer (Preview / Rollback)...", icon="MODIFIER")
        layout.operator("hammerpp.smart_optimizer_rollback", text="Rollback Smart Optimization", icon="LOOP_BACK")
        layout.separator()
        layout.operator("hammerpp.map_properties", text="Map Properties (worldspawn)")


class HAMMERPP_MT_view(bpy.types.Menu):
    bl_label = "View"
    bl_idname = "HAMMERPP_MT_view"

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        layout.prop(st, "show_grid", text="Show 2D Grid")
        layout.prop(st, "show_3d_grid", text="Show 3D Grid")
        layout.prop(st, "snap_to_grid", text="Snap to Grid")
        layout.prop(st, "gpu_2d_batched", text="GPU-Batched 2D Viewports (Fast)")
        layout.separator()
        layout.operator("hammerpp.quickhide_selected", text="QuickHide Selected (H)")
        layout.operator("hammerpp.quickhide_unselected", text="QuickHide Unselected (Shift+H)")
        layout.operator("hammerpp.quickhide_unhide_all", text="Unhide All QuickHidden (U)")
        layout.operator("hammerpp.toggle_editor_only", text="Toggle Editor-Only Objects (Alt+O)", icon="HIDE_OFF")
        layout.separator()
        layout.operator("hammerpp.jumpman_mode", text="Jumpman Mode (Playtest in 3D)", icon="ARMATURE_DATA")
        layout.separator()
        layout.operator("hammerpp.center_on_map", text="Center Viewports on Map (Home)")
        layout.operator("hammerpp.toggle_maximize_viewport", text="Maximize / Restore Viewport (Shift+Z)")
        layout.operator("hammerpp.reset_quad_view", text="Reset 4-Viewport Layout")


class HAMMERPP_MT_tools(bpy.types.Menu):
    bl_label = "Tools"
    bl_idname = "HAMMERPP_MT_tools"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.group_selection", text="Group (Ctrl+G)")
        layout.operator("hammerpp.ungroup_selection", text="Ungroup (Ctrl+U)")
        layout.separator()
        layout.operator("hammerpp.tie_to_entity", text="Tie to Entity (Ctrl+T)")
        layout.operator("hammerpp.move_to_world", text="Move to World (Ctrl+Shift+W)")
        layout.separator()
        layout.operator("hammerpp.transform_dialog", text="Transform... (Ctrl+M)")
        layout.operator("hammerpp.make_hollow", text="Make Hollow...")
        layout.operator("hammerpp.merge_brushes", text="Merge Brushes (Ctrl+Shift+M)", icon="MOD_BOOLEAN")
        layout.operator("hammerpp.polygon_tool_2d", text="Polygon Tool (2D Draw)", icon="MESH_DATA")
        layout.operator("hammerpp.clip_3point", text="3-Point Clipping Tool", icon="SCULPTMODE_HLT")
        layout.operator("hammerpp.propper_export", text="Propper++ (Brushes to .mdl)...", icon="EXPORT")
        op_fx = layout.operator("hammerpp.flip_objects", text="Flip Horizontal (Ctrl+L)")
        op_fx.axis = "X"
        op_fy = layout.operator("hammerpp.flip_objects", text="Flip Vertical (Ctrl+I)")
        op_fy.axis = "Y"
        layout.separator()
        layout.operator("hammerpp.disp_create", text="Create Displacement...")
        layout.operator("hammerpp.disp_noise", text="Displacement Noise...")
        layout.operator("hammerpp.disp_sculpt_3d", text="3D Displacement Sculpt Brush", icon="SCULPTMODE_HLT")
        layout.operator("hammerpp.disp_paint_alpha_3d", text="3D Displacement Alpha Paint (4-Way)", icon="BRUSH_DATA")
        layout.operator("hammerpp.disp_sew", text="Displacement: Sew Edges", icon="AUTOMERGE_ON")
        layout.operator("hammerpp.disp_subdivide", text="Displacement: Subdivide (Smooth)", icon="MOD_SUBSURF")
        layout.operator("hammerpp.disp_invert_alpha", text="Displacement: Invert Alpha", icon="IMAGE_ALPHA")
        layout.operator("hammerpp.disp_destroy", text="Displacement: Destroy", icon="TRASH")
        layout.separator()
        layout.operator("hammerpp.face_pick_paint_3d", text="3D Single-Face Paint Mode", icon="BRUSH_DATA")
        op_fl = layout.operator("hammerpp.drop_to_surface", text="Drop to Floor (-Z)", icon="TRIA_DOWN")
        op_fl.direction = "FLOOR"
        op_cl = layout.operator("hammerpp.drop_to_surface", text="Align to Ceiling (+Z)", icon="TRIA_UP")
        op_cl.direction = "CEILING"
        layout.operator("hammerpp.view_vmt_source", text="View Material Source (.vmt)...", icon="TEXT")
        layout.separator()
        layout.operator("hammerpp.create_box_brush", text="Create Block Brush")
        layout.operator("hammerpp.prop_scatter_brush", text="Smart Prop Scatter Brush...", icon="PARTICLES")
        layout.operator("hammerpp.visual_texture_browser", text="Visual Texture Browser...", icon="TEXTURE")
        layout.operator("hammerpp.visual_model_browser", text="3D Model Browser (.mdl)...", icon="MESH_DATA")
        layout.operator("hammerpp.particle_browser", text="Particle Browser (.pcf)...", icon="PARTICLES")
        layout.operator("hammerpp.sound_browser", text="Sound Browser...", icon="SPEAKER")
        layout.operator("hammerpp.color_picker", text="Color Picker (C)...", icon="COLOR")
        layout.operator("hammerpp.command_palette", text="Command Palette (Ctrl+K)", icon="VIEWZOOM")
        layout.operator("hammerpp.quick_fix_selected", text="Quick-Fix Selected (All)", icon="TOOL_SETTINGS")
        layout.separator()
        layout.operator("hammerpp.keybinding_editor", text="Keybinding Editor...", icon="KEYINGSET")
        layout.operator("hammerpp.options_dialog", text="Options...")


class HAMMERPP_MT_instancing(bpy.types.Menu):
    bl_label = "Instancing"
    bl_idname = "HAMMERPP_MT_instancing"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.create_instance_from_selection", text="Create Instance from Selection...", icon="ADD")
        layout.operator("hammerpp.collapse_instances", text="Collapse Selection", icon="UNLINKED")


class HAMMERPP_MT_lighting(bpy.types.Menu):
    bl_label = "Lighting"
    bl_idname = "HAMMERPP_MT_lighting"

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        layout.prop(st, "glsl_source_lighting", text="Real-Time GLSL Source Lighting (Fast)")
        layout.separator()
        layout.operator("hammerpp.toggle_lighting_preview", text="Toggle EEVEE 3D Lighting Preview (F5)", icon="SHADING_RENDERED")
        layout.operator("hammerpp.open_ingame_preview_window", text="Open In-Game Preview Window (F6)", icon="WINDOW")
        layout.operator("hammerpp.rebuild_lighting_preview", text="Rebuild Lighting Preview", icon="FILE_REFRESH")
        layout.separator()
        layout.prop(st, "show_2d_skybox", text="2D Skybox Preview")
        layout.prop(st, "show_3d_skybox", text="3D Skybox Preview (sky_camera)")
        layout.prop(st, "show_fog", text="Fog Preview (env_fog_controller)")
        layout.separator()
        layout.operator("hammerpp.hot_reload_assets", text="Hot-Reload Models & Textures", icon="FILE_REFRESH")
        layout.prop(st, "preview_shadows", text="Realtime Shadows")
        layout.prop(st, "preview_hide_toolbrushes", text="Hide Toolbrushes / Skybox Brushes")


class HAMMERPP_MT_window(bpy.types.Menu):
    bl_label = "Window"
    bl_idname = "HAMMERPP_MT_window"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.reset_quad_view", text="Tile 4 Viewports")


class HAMMERPP_MT_quick_source_presets(bpy.types.Menu):
    """1-Click Standard Source Engine Tool Brushes, Volumes & Entities (Hint/Skip, Areaportal, Water, Clip, Trigger)."""
    bl_label = "Insert Standard Source Object"
    bl_idname = "HAMMERPP_MT_quick_source_presets"

    def draw(self, context):
        layout = self.layout
        presets = (
            ("HINT_SKIP", "Hint / Skip Brush (1 Hint + 5 Skip)", "MOD_WIREFRAME"),
            ("AREAPORTAL", "Areaportal (func_areaportal)", "MESH_PLANE"),
            ("OCCLUDER", "Occluder (func_occluder)", "HIDE_ON"),
            ("PLAYERCLIP", "Player Clip (Invisible Wall)", "LOCKED"),
            ("CLIP", "Clip Brush (All)", "LOCKED"),
            ("NPCCLIP", "NPC Clip Brush", "LOCKED"),
            None,
            ("TRIGGER_MULT", "Trigger Multiple", "MOD_PHYSICS"),
            ("TRIGGER_HURT", "Trigger Hurt", "ERROR"),
            ("WATER", "Water Volume (Top Water + 5 Nodraw)", "MOD_FLUID"),
            ("SKYBOX", "Skybox Brush (TOOLSSKYBOX)", "WORLD"),
            ("NODRAW", "Nodraw Brush (TOOLSNODRAW)", "MESH_CUBE"),
            ("LADDER", "Ladder Brush (Invisible Ladder)", "SORT_ASC"),
            ("BLOCKLIGHT", "Block Light Brush", "LIGHT"),
            None,
            ("LIGHT", "light (Point Light)", "LIGHT_POINT"),
            ("LIGHT_SPOT", "light_spot (Spotlight)", "LIGHT_SPOT"),
            ("LIGHT_ENV", "light_environment (Sun)", "LIGHT_SUN"),
            ("CUBEMAP", "env_cubemap", "SHADING_RENDERED"),
            ("FOG_CTRL", "env_fog_controller", "VOLUME_DATA"),
            ("SKY_CAM", "sky_camera (3D Skybox)", "CAMERA_DATA"),
        )
        for item in presets:
            if item is None:
                layout.separator()
            else:
                pid, lbl, ico = item
                op = layout.operator("hammerpp.quick_place_source_preset", text=lbl, icon=ico)
                op.preset = pid


class HAMMERPP_MT_context_menu(bpy.types.Menu):
    """Authentic SDK 2013 / Hammer++ Right-Click Context Menu (IDR_POPUPS)."""
    bl_label = "BlenderSmashing++ Object"
    bl_idname = "HAMMERPP_MT_context_menu"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = "INVOKE_DEFAULT"
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if sel:
            layout.operator("hammerpp.delete_selected", text="Delete   (Del)", icon="TRASH")
            layout.operator("hammerpp.paste_special", text="Paste Special...   (Ctrl+Shift+V)", icon="PASTEDOWN")
            layout.separator()
            layout.operator("hammerpp.safe_undo", text="Undo   (Ctrl+Z)", icon="LOOP_BACK")
            layout.operator("hammerpp.safe_redo", text="Redo   (Ctrl+Y)", icon="LOOP_FORWARDS")
            layout.separator()
            op_gm = layout.operator("hammerpp.gizmo_set_mode", text="Move (3D Gizmo)", icon="OBJECT_ORIGIN")
            op_gm.mode = "MOVE"
            op_gm.toggle_local = False
            op_gr = layout.operator("hammerpp.gizmo_set_mode", text="Rotate (3D Gizmo)", icon="DRIVER_ROTATIONAL_DIFFERENCE")
            op_gr.mode = "ROTATE"
            op_gr.toggle_local = False
            op_gs = layout.operator("hammerpp.gizmo_set_mode", text="Scale / Resize (3D Gizmo)", icon="FULLSCREEN_ENTER")
            op_gs.mode = "SCALE"
            op_gs.toggle_local = False
            layout.operator("hammerpp.transform_dialog", text="Transform...   (Ctrl+M)", icon="ORIENTATION_GIMBAL")
            layout.separator()
            layout.operator("hammerpp.make_hollow", text="Make Hollow...", icon="MOD_SOLIDIFY")
            layout.operator("hammerpp.merge_brushes", text="Merge Brushes   (Ctrl+Shift+M)", icon="MOD_BOOLEAN")
            layout.operator("hammerpp.propper_export", text="Propper++ (Brushes to .mdl)...", icon="EXPORT")
            layout.separator()
            layout.operator("hammerpp.group_selection", text="Group   (Ctrl+G)", icon="GROUP")
            layout.operator("hammerpp.ungroup_selection", text="Ungroup   (Ctrl+U)", icon="OUTLINER_OB_GROUP_INSTANCE")
            layout.separator()
            layout.operator("hammerpp.tie_to_entity", text="Tie to Entity   (Ctrl+T)", icon="LINKED")
            layout.operator("hammerpp.move_to_world", text="Move to World   (Ctrl+Shift+W)", icon="UNLINKED")
            layout.separator()
            layout.operator("hammerpp.snap_vertices_to_grid", text="Snap to Grid", icon="SNAP_GRID")
            layout.operator("hammerpp.quick_fix_selected", text="Quick-Fix Selected (All)", icon="TOOL_SETTINGS")
            layout.operator("hammerpp.quick_fix_close_gaps", text="Close Gaps (Selected)", icon="MOD_BUILD")
            op_ce = layout.operator("hammerpp.center_views_on_selection", text="Center Views on Selection   (Ctrl+E)", icon="PIVOT_CURSOR")
            op_ce.mode_3d = False
            op_fx = layout.operator("hammerpp.flip_objects", text="Flip Horizontally   (Ctrl+L)", icon="MOD_MIRROR")
            op_fx.axis = "X"
            op_fy = layout.operator("hammerpp.flip_objects", text="Flip Vertically   (Ctrl+I)", icon="MOD_MIRROR")
            op_fy.axis = "Y"
            layout.separator()
            layout.operator("hammerpp.apply_current_texture", text="Apply Current Texture", icon="BRUSH_DATA")
            layout.operator("hammerpp.face_pick_paint_3d", text="3D Single-Face Paint Mode", icon="BRUSH_DATA")
            layout.operator("hammerpp.face_edit_sheet", text="Face Edit Sheet...   (Shift+A)", icon="UV")
            op_df = layout.operator("hammerpp.drop_to_surface", text="Drop to Floor (-Z)", icon="TRIA_DOWN")
            op_df.direction = "FLOOR"
            layout.separator()
            layout.operator("hammerpp.quickhide_selected", text="QuickHide Selected   (H)", icon="HIDE_ON")
            layout.operator("hammerpp.color_picker", text="Color Picker...   (C)", icon="COLOR")
            layout.operator("hammerpp.object_info", text="Object Information...", icon="INFO")
            layout.operator("hammerpp.object_properties", text="Properties   (Alt+Enter)", icon="PROPERTIES")
        else:
            layout.operator("hammerpp.safe_undo", text="Undo   (Ctrl+Z)", icon="LOOP_BACK")
            layout.operator("hammerpp.safe_redo", text="Redo   (Ctrl+Y)", icon="LOOP_FORWARDS")
            layout.separator()
            layout.operator("hammerpp.create_box_brush", text="Create Block Brush", icon="MESH_CUBE")
            layout.menu("HAMMERPP_MT_quick_source_presets", text="Insert Standard Source Object", icon="ADD")
            layout.operator("hammerpp.model_browser", text="Insert Model...", icon="OUTLINER_OB_MESH")
            layout.separator()
            layout.operator("hammerpp.center_on_map", text="Center Viewports on Map   (Home)", icon="VIEW_CAMERA")
            layout.operator("hammerpp.quickhide_unhide_all", text="Unhide All QuickHidden   (U)", icon="HIDE_OFF")
            layout.separator()
            layout.operator("hammerpp.map_properties", text="Map Properties...", icon="WORLD")
            layout.operator("hammerpp.check_problems", text="Check for Problems...   (Alt+P)", icon="CHECKMARK")


class HAMMERPP_OT_open_context_menu(bpy.types.Operator):
    """Open Hammer++ Right-Click Context Menu in 2D/3D viewports."""
    bl_idname = "hammerpp.open_context_menu"
    bl_label = "BlenderSmashing++ Context Menu"
    bl_description = "Open the BlenderSmashing++ right-click context menu"

    def invoke(self, context, event):
        st = context.scene.hammerpp
        if st.active_tool == "MAGNIFY":
            return {"PASS_THROUGH"}
        bpy.ops.wm.call_menu(name="HAMMERPP_MT_context_menu")
        return {"FINISHED"}


class HAMMERPP_MT_help(bpy.types.Menu):
    bl_label = "Help"
    bl_idname = "HAMMERPP_MT_help"

    def draw(self, context):
        layout = self.layout
        layout.operator("hammerpp.toggle_language", text="Language: Русский / English", icon="WORLD")
        layout.separator()
        layout.operator("hammerpp.about", text="About BlenderSmashing++")


# ==================== TOPBAR (Menu Bar + Hammer++ Top Toolbar) ====================

def draw_hammerpp_topbar(self, context):
    from . import i18n_ru
    layout = i18n_ru.wrap(self.layout)
    st = context.scene.hammerpp
    region = context.region

    if region is not None and region.alignment == "RIGHT":
        # Right half of Menu Bar: 3D Mode + Quick Diagnostics
        tb = layout.row(align=True)
        tb.operator_context = "INVOKE_DEFAULT"
        tb.prop(st, "viewport_3d_mode", text="")
        tb.operator("hammerpp.open_ingame_preview_window", text="Preview (F6)", icon="WINDOW")
        tb.separator()
        tb.operator("hammerpp.command_palette", text="Ctrl+K", icon="VIEWZOOM")
        tb.operator("hammerpp.check_problems", text="Alt+P", icon="CHECKMARK")
        tb.operator("hammerpp.run_map", text="Run Map (F9)", icon="PLAY")
        tb.operator("hammerpp.show_compile_log", text="", icon="CONSOLE")
    else:
        # Left half of Menu Bar: Classic Hammer++ menus
        row = layout.row(align=True)
        row.menu("HAMMERPP_MT_file", text="File")
        row.menu("HAMMERPP_MT_edit", text="Edit")
        row.menu("HAMMERPP_MT_map", text="Map")
        row.menu("HAMMERPP_MT_view", text="View")
        row.menu("HAMMERPP_MT_tools", text="Tools")
        row.menu("HAMMERPP_MT_instancing", text="Instancing")
        row.menu("HAMMERPP_MT_lighting", text="Lighting")
        row.menu("HAMMERPP_MT_window", text="Window")
        row.menu("HAMMERPP_MT_help", text="Help")
        row.separator(factor=2.0)
        import os as _os
        vmf_name = _os.path.basename(st.current_vmf_path) if st.current_vmf_path else "Unsaved.vmf"
        status_tag = "Saved" if st.current_vmf_path else "Unsaved"
        row.label(text=f"BlenderSmashing++  —  [{vmf_name}  ({status_tag})]", icon="FILE_3D")


# ==================== ROW 2 FULL-WIDTH HAMMER++ ICON TOOLBAR (Native INFO_HT_header, All 10 Groups) ====================

def draw_hammerpp_row2_toolbar(self, context):
    from . import i18n_ru
    layout = i18n_ru.wrap(self.layout)
    st = context.scene.hammerpp
    row = layout.row(align=True)
    row.operator_context = "INVOKE_DEFAULT"

    # 1. Grid & Window State (IDR_MAPDOC_VALVE)
    g1 = row.row(align=True)
    g1.prop(st, "show_grid", text="", icon="GRID", toggle=True)
    g1.prop(st, "show_3d_grid", text="3D", toggle=True)
    g1.operator("hammerpp.grid_smaller", text="", icon="REMOVE")
    g1.operator("hammerpp.grid_larger", text="", icon="ADD")
    g1.operator("hammerpp.load_window_state", text="L", icon="WINDOW")
    g1.operator("hammerpp.save_window_state", text="S", icon="FILE_TICK")

    row.separator(factor=0.6)

    # 2. Undo / Redo (Safe Hammer++ Undo)
    g2 = row.row(align=True)
    g2.operator("hammerpp.safe_undo", text="", icon="LOOP_BACK")
    g2.operator("hammerpp.safe_redo", text="", icon="LOOP_FORWARDS")

    row.separator(factor=0.6)

    # 2b. 3D Transform Gizmo: Move / Rotate / Scale / Transform Dialog
    g2b = row.row(align=True)
    op_mv = g2b.operator("hammerpp.gizmo_set_mode", text="Move", icon="OBJECT_ORIGIN")
    op_mv.mode = "MOVE"
    op_mv.toggle_local = False
    op_rt = g2b.operator("hammerpp.gizmo_set_mode", text="Rot", icon="DRIVER_ROTATIONAL_DIFFERENCE")
    op_rt.mode = "ROTATE"
    op_rt.toggle_local = False
    op_sc = g2b.operator("hammerpp.gizmo_set_mode", text="Scale", icon="FULLSCREEN_ENTER")
    op_sc.mode = "SCALE"
    op_sc.toggle_local = False
    g2b.operator("hammerpp.transform_dialog", text="", icon="ORIENTATION_GIMBAL")

    row.separator(factor=0.6)

    # 3. Group / Ungroup / Ignore Groups
    g3 = row.row(align=True)
    g3.operator("hammerpp.group_selection", text="", icon="LINKED")
    g3.operator("hammerpp.ungroup_selection", text="", icon="UNLINKED")
    g3.prop(st, "ignore_groups", text="ig", toggle=True)

    row.separator(factor=0.6)

    # 4. Hide / QuickHide
    g4 = row.row(align=True)
    g4.operator("hammerpp.quickhide_selected", text="", icon="HIDE_ON")
    g4.operator("hammerpp.quickhide_unselected", text="", icon="RESTRICT_VIEW_OFF")
    g4.operator("hammerpp.quickhide_unhide_all", text="", icon="HIDE_OFF")

    row.separator(factor=0.6)

    # 5. Clipboard (Copy / Paste)
    g5 = row.row(align=True)
    g5.operator("view3d.copybuffer", text="", icon="COPYDOWN")
    g5.operator("view3d.pastebuffer", text="", icon="PASTEDOWN")

    row.separator(factor=0.6)

    # 6. Cordon & Radius Culling
    g6 = row.row(align=True)
    g6.prop(st, "cordon_enabled", text="", icon="MOD_WIREFRAME", toggle=True)
    g6.operator("hammerpp.edit_cordon", text="", icon="MOD_BUILD")
    g6.prop(st, "radius_culling", text="", icon="PROP_CON", toggle=True)

    row.separator(factor=0.6)

    # 7. Selection & Texture Locks
    g7 = row.row(align=True)
    g7.prop(st, "select_by_handles", text="", icon="PIVOT_BOUNDBOX", toggle=True)
    g7.prop(st, "infinite_select", text="", icon="SELECT_SET", toggle=True)
    g7.prop(st, "texture_lock", text="tl", toggle=True)
    g7.prop(st, "texture_scale_lock", text="<tl>", toggle=True)
    g7.prop(st, "align_world_face", text="")

    row.separator(factor=0.6)

    # 8. Displacement Draw Toggles
    g8 = row.row(align=True)
    g8.prop(st, "disp_solid_draw", text="DS", toggle=True)
    g8.prop(st, "disp_draw_3d", text="3D", toggle=True)
    g8.prop(st, "disp_walkable", text="W", toggle=True)

    row.separator(factor=0.6)

    # 9. Run Map & SDK 2013 Display Filters
    g9 = row.row(align=True)
    g9.operator_context = "INVOKE_DEFAULT"
    g9.operator("hammerpp.run_map", text="", icon="PLAY")
    g9.prop(st, "show_helpers", text="", icon="OUTLINER_OB_EMPTY", toggle=True)
    g9.prop(st, "show_models_2d", text="2M", toggle=True)
    g9.prop(st, "collision_wireframe", text="CM", toggle=True)
    g9.prop(st, "show_detail_props", text="", icon="OUTLINER_OB_CURVES", toggle=True)
    g9.prop(st, "show_nodraw_brushes", text="ND", toggle=True)

    row.separator(factor=0.6)

    # 10. Hammer++ Exclusive Toggles (Particles, Sprites, Skybox, Fog, Lighting, Gizmo, Tools, I/O, Pointfile)
    g10 = row.row(align=True)
    g10.prop(st, "show_particles", text="", icon="PARTICLES", toggle=True)
    g10.prop(st, "show_sprites", text="FX", toggle=True)
    g10.prop(st, "show_2d_skybox", text="2S", toggle=True)
    g10.prop(st, "show_3d_skybox", text="3S", toggle=True)
    g10.prop(st, "show_fog", text="Fog", toggle=True)
    g10.operator("hammerpp.toggle_lighting_preview", text="", icon="SHADING_RENDERED")
    g10.prop(st, "show_3d_gizmo", text="", icon="GIZMO", toggle=True)
    g10.prop(st, "show_toolbrushes", text="TB", toggle=True)
    g10.prop(st, "show_io_lines", text="IO", toggle=True)
    g10.prop(st, "show_pointfile", text="", icon="CURVE_PATH", toggle=True)


# ==================== VIEW3D HEADER (Minimal Hammer++ Viewport Bar) ====================

def draw_hammerpp_view3d_header(self, context):
    layout = self.layout
    st = context.scene.hammerpp
    r3d = context.region_data
    if r3d and r3d.view_perspective == "PERSP":
        layout.label(text="camera", icon="CAMERA_DATA")
        layout.prop(st, "viewport_3d_mode", text="")
    else:
        layout.label(text=f"2D Ortho  |  Grid: {st.grid_size}")


# ==================== LEFT FULL-HEIGHT DOCK (MapTools) ====================

class HAMMERPP_PT_maptools(bpy.types.Panel):
    bl_label = "MapTools"
    bl_idname = "HAMMERPP_PT_maptools"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_options = {"HIDE_HEADER"}

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width < 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        col = layout.column(align=True)
        col.scale_y = 1.45
        tools = [
            ("SELECT", "", "RESTRICT_SELECT_OFF"),
            ("MAGNIFY", "", "VIEWZOOM"),
            ("CAMERA", "", "CAMERA_DATA"),
            ("ENTITY", "", "LIGHT_POINT"),
            ("BLOCK", "", "MESH_CUBE"),
            ("FACE_EDIT", "", "UV"),
            ("APPLY_TEXTURE", "", "BRUSH_DATA"),
            ("DECAL", "", "TEXTURE"),
            ("OVERLAY", "", "IMAGE_DATA"),
            ("CLIP", "", "MOD_BOOLEAN"),
            ("VERTEX", "", "VERTEXSEL"),
            ("PHYSICS", "", "PHYSICS"),
        ]
        for ident, label, icon in tools:
            op = col.operator(
                "hammerpp.set_tool",
                text=label,
                icon=icon,
                depress=(st.active_tool == ident),
            )
            op.tool = ident


# ==================== RIGHT FULL-HEIGHT DOCK (Exact Hammer++ Order) ====================

class HAMMERPP_PT_select_group(bpy.types.Panel):
    bl_label = "Select:"
    bl_idname = "HAMMERPP_PT_select_group"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_order = 0

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        col = layout.column(align=True)
        col.prop(st, "select_mode", expand=True)


class HAMMERPP_PT_texture_group(bpy.types.Panel):
    bl_label = "Current Texture:"
    bl_idname = "HAMMERPP_PT_texture_group"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        layout.prop(st, "current_material", text="")
        row = layout.row(align=False)
        mat = bpy.data.materials.get(st.current_material.upper())
        left = row.column()
        box = left.box()
        if mat is not None:
            box.prop(mat, "diffuse_color", text="")
        else:
            box.label(text="[Tex]")
        right = row.column(align=True)
        right.label(text="512x512")
        right.operator("hammerpp.visual_texture_browser", text="Browse...")
        right.operator("hammerpp.texture_replace", text="Replace...")


class HAMMERPP_PT_filter_control(bpy.types.Panel):
    bl_label = "VisGroups:"
    bl_idname = "HAMMERPP_PT_filter_control"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_order = 2

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        row = layout.row(align=True)
        row.prop(st, "visgroup_tab", expand=True)

        box = layout.box()
        col = box.column(align=True)
        if st.visgroup_tab == "CORDON":
            from .tools import instances_and_extras as _ie
            col.prop(st, "cordon_enabled", text="Cordon Active (Alt+C)")
            r_add = col.row(align=True)
            r_add.operator("hammerpp.cordon_add", text="Add Cordon", icon="ADD")
            r_add.operator("hammerpp.edit_cordon", text="Edit Bounds")
            cordons = _ie.get_cordons(context.scene)
            if not cordons:
                col.label(text="(No Multi-Cordon zones)")
            else:
                for ci, c in enumerate(cordons):
                    rc = col.row(align=True)
                    op_t = rc.operator(
                        "hammerpp.cordon_toggle_item",
                        text=c.get("name", f"Cordon {ci + 1}"),
                        icon="CHECKBOX_HLT" if c.get("enabled", True) else "CHECKBOX_DEHLT",
                    )
                    op_t.index = ci
                    op_x = rc.operator("hammerpp.cordon_remove_item", text="", icon="X")
                    op_x.index = ci
        elif st.visgroup_tab == "AUTO":
            # Authentic Classic Hammer / Hammer++ collapsible directory tree!
            auto_items = [vg for vg in st.visgroups if vg.is_auto]
            by_parent = {}
            for vg in auto_items:
                by_parent.setdefault(vg.parent_group, []).append(vg)

            def _draw_tree(parent_name, depth):
                for vg in by_parent.get(parent_name, []):
                    has_kids = bool(by_parent.get(vg.name))
                    r = col.row(align=True)
                    if depth > 0:
                        r.separator(factor=depth * 1.4)
                    if has_kids:
                        icon = "TRIA_DOWN" if vg.expanded else "TRIA_RIGHT"
                        r.prop(vg, "expanded", text="", icon=icon, emboss=False)
                    else:
                        r.separator(factor=1.6)
                    r.prop(vg, "visible", text=vg.name)
                    if has_kids and vg.expanded:
                        _draw_tree(vg.name, depth + 1)

            _draw_tree("", 0)
        else:
            # Authentic Hammer++ collapsible directory tree for User VisGroups too!
            user_items = [vg for vg in st.visgroups if not vg.is_auto]
            if not user_items:
                col.label(text="(No User VisGroups)")
            else:
                by_parent = {}
                for vg in user_items:
                    by_parent.setdefault(vg.parent_group, []).append(vg)

                def _draw_utree(parent_name, depth):
                    for vg in by_parent.get(parent_name, []):
                        has_kids = bool(by_parent.get(vg.name))
                        r = col.row(align=True)
                        if depth > 0:
                            r.separator(factor=depth * 1.4)
                        if has_kids:
                            icon = "TRIA_DOWN" if vg.expanded else "TRIA_RIGHT"
                            r.prop(vg, "expanded", text="", icon=icon, emboss=False)
                        else:
                            r.separator(factor=1.6)
                        r.prop(vg, "visible", text=vg.name)
                        if has_kids and vg.expanded:
                            _draw_utree(vg.name, depth + 1)

                _draw_utree("", 0)

        row = layout.row(align=True)
        row.operator("hammerpp.quickhide_unhide_all", text="Show")
        row.operator("hammerpp.visgroup_edit_dialog", text="Edit")
        row.operator("hammerpp.visgroup_mark", text="Mark")
        row.operator("hammerpp.visgroup_purge", text="Purge")
        op_up = row.operator("hammerpp.visgroup_reorder", text="", icon="TRIA_UP")
        op_up.direction = -1
        op_dn = row.operator("hammerpp.visgroup_reorder", text="", icon="TRIA_DOWN")
        op_dn.direction = 1


class HAMMERPP_PT_display_filters(bpy.types.Panel):
    bl_label = "Toolbrushes & Display:"
    bl_idname = "HAMMERPP_PT_display_filters"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_order = 4

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        col = layout.column(align=True)
        col.prop(st, "show_nodraw_brushes", text="Show NODRAW")
        col.prop(st, "show_toolbrushes", text="Show Toolbrushes (Trigger/Clip/Hint)")
        col.prop(st, "show_skybox_brushes", text="Show Skybox Brushes")
        col.prop(st, "show_water", text="Show Water")
        col.prop(st, "show_helpers", text="Show Helpers & Sprites")
        col.prop(st, "disp_draw_3d", text="Show Displacements")
        col.separator()
        col.prop(st, "glsl_source_lighting", text="GLSL Source Lighting")
        col.prop(st, "show_3d_gizmo", text="3D Transform Gizmo")
        if st.show_3d_gizmo:
            gr = col.row(align=True)
            op_m = gr.operator("hammerpp.gizmo_set_mode", text="Move")
            op_m.mode = "MOVE"
            op_m.toggle_local = False
            op_r = gr.operator("hammerpp.gizmo_set_mode", text="Rot")
            op_r.mode = "ROTATE"
            op_r.toggle_local = False
            op_s = gr.operator("hammerpp.gizmo_set_mode", text="Scale")
            op_s.mode = "SCALE"
            op_s.toggle_local = False
            op_l = gr.operator("hammerpp.gizmo_set_mode", text="Loc/Glb")
            op_l.toggle_local = True
        col.prop(st, "show_io_lines", text="3D I/O Connection Curves")
        col.prop(st, "show_heatmap", text="Optimization Heatmap + HUD")


class HAMMERPP_PT_new_objects(bpy.types.Panel):
    bl_label = "New Objects:"
    bl_idname = "HAMMERPP_PT_new_objects"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_order = 3

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        # Authentic Hammer++ "Move selected: [toWorld] [toEntity]" row
        mrow = layout.row(align=True)
        mrow.label(text="Move selected:")
        mrow.operator("hammerpp.move_to_world", text="toWorld")
        mrow.operator("hammerpp.tie_to_entity", text="toEntity")
        layout.separator()
        layout.prop(st, "new_object_category", text="Categories")
        if st.active_tool == "ENTITY":
            layout.prop(st, "current_entity_class", text="Objects")
        else:
            layout.prop(st, "new_object_type", text="Objects")
            layout.prop(st, "new_object_faces", text="Faces")
        brow = layout.row(align=True)
        brow.operator("hammerpp.create_primitive", text="Create Object")
        brow.operator("hammerpp.create_prefab", text="Create Prefab")
        layout.separator()
        layout.label(text="Quick Source Brushes:")
        q1 = layout.row(align=True)
        for pid, lbl in (("HINT_SKIP", "Hint/Skip"), ("AREAPORTAL", "Portal"), ("PLAYERCLIP", "PClip")):
            op = q1.operator("hammerpp.quick_place_source_preset", text=lbl)
            op.preset = pid
        q2 = layout.row(align=True)
        for pid, lbl in (("TRIGGER_MULT", "Trigger"), ("WATER", "Water"), ("SKYBOX", "Sky")):
            op = q2.operator("hammerpp.quick_place_source_preset", text=lbl)
            op.preset = pid
        q3 = layout.row(align=True)
        for pid, lbl in (("NODRAW", "Nodraw"), ("LADDER", "Ladder"), ("LIGHT", "Light")):
            op = q3.operator("hammerpp.quick_place_source_preset", text=lbl)
            op.preset = pid
        if st.active_tool == "FACE_EDIT":
            layout.operator("hammerpp.face_edit_sheet", text="Face Edit Sheet (Shift+A)")
        elif st.active_tool == "APPLY_TEXTURE":
            layout.operator("hammerpp.apply_current_texture", text="Apply to Selection")
        elif st.active_tool == "CLIP":
            layout.operator("hammerpp.clip_brush", text="Clip Selection (Shift+X)")
        elif st.active_tool == "VERTEX":
            layout.operator("hammerpp.snap_vertices_to_grid", text="Snap to Grid")
        elif st.active_tool == "PHYSICS":
            layout.operator("hammerpp.simulate_physics", text="Run Physics Simulation")


class HAMMERPP_PT_gap_finder(bpy.types.Panel):
    bl_label = "Gap & Hole Finder:"
    bl_idname = "HAMMERPP_PT_gap_finder"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_options = {"DEFAULT_CLOSED"}
    bl_order = 5

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        from .tools import gap_finder as _gf

        row = layout.row(align=True)
        row.prop(st, "gap_max_hu", text="Max Gap (HU)")
        row.prop(st, "gap_xray", text="X-Ray", toggle=True)

        row2 = layout.row(align=True)
        row2.prop(st, "gap_check_micro", text="Micro-Gaps")
        row2.prop(st, "gap_check_void", text="Void Holes")
        row2.prop(st, "gap_check_offgrid", text="Off-Grid")

        row3 = layout.row(align=True)
        row3.operator("hammerpp.scan_gaps", text="Scan Map", icon="VIEWZOOM")
        row3.operator("hammerpp.gap_clear", text="Clear", icon="X")

        gaps = _gf.get_gaps()
        if gaps:
            s = _gf.get_scan_stats()
            aidx = _gf.get_active_index()
            layout.label(
                text=f"#{aidx + 1}/{len(gaps)}  (H:{s['void']} G:{s['micro']} O:{s['offgrid']})",
                icon="ERROR",
            )
            nav = layout.row(align=True)
            op_p = nav.operator("hammerpp.gap_focus", text="Prev", icon="TRIA_LEFT")
            op_p.index = -1
            op_p.step = -1
            op_n = nav.operator("hammerpp.gap_focus", text="Next", icon="TRIA_RIGHT")
            op_n.index = -1
            op_n.step = 1
            layout.operator("hammerpp.gap_auto_fix", text="Auto-Patch Active", icon="MOD_BUILD")
            layout.operator("hammerpp.gap_finder_dialog", text="Open Gap List...", icon="PREFERENCES")


class HAMMERPP_PT_quick_fix(bpy.types.Panel):
    bl_label = "Quick-Fix Selected:"
    bl_idname = "HAMMERPP_PT_quick_fix"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_options = {"DEFAULT_CLOSED"}
    bl_order = 6

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.height > 80 and context.area.width >= 140

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.operator("hammerpp.quick_fix_selected", text="Quick-Fix Selected (All)", icon="TOOL_SETTINGS")
        col.separator()
        col.operator("hammerpp.quick_fix_close_gaps", text="Close Gaps (Selected)", icon="MOD_BUILD")
        col.operator("hammerpp.quick_fix_patch_selected_gaps", text="Patch Gaps on Selected", icon="MESH_CUBE")
        row = col.row(align=True)
        op_int = row.operator("hammerpp.quick_fix_snap_grid", text="Snap 1 HU", icon="SNAP_ON")
        op_int.use_active_grid = False
        op_grd = row.operator("hammerpp.quick_fix_snap_grid", text="Snap Grid", icon="SNAP_GRID")
        op_grd.use_active_grid = True
        col.operator("hammerpp.quick_fix_invalid", text="Repair Invalid Brushes", icon="CHECKMARK")
        col.operator("hammerpp.quick_fix_nodraw_hidden", text="Auto-NODRAW Hidden Faces", icon="HIDE_ON")


# ==================== BOTTOM STATUS BAR ====================

def draw_hammerpp_statusbar(self, context):
    layout = self.layout
    st = context.scene.hammerpp
    from .viewport import gpu_2d_renderer as _g2d
    sel = _g2d.get_selected_objects(context)
    if not sel:
        sel_text = "No selection."
    elif len(sel) == 1:
        obj = sel[0]
        d = obj.dimensions
        cls_name = obj.get("source_classname", "") or obj.name
        sid = obj.get("source_id", 0)
        # Compute distance from 3D camera eye to selected object (like original Hammer++ statusbar!)
        dist_str = ""
        if context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    r3d = a.spaces.active.region_3d
                    if r3d and r3d.view_perspective == "PERSP":
                        from mathutils import Vector as _Vec
                        fwd = r3d.view_rotation @ _Vec((0.0, 0.0, -1.0))
                        eye = r3d.view_location - fwd * r3d.view_distance
                        dist = (obj.matrix_world.translation - eye).length
                        dist_str = f" [dist: {dist:.1f}]"
                        break
        sel_text = f"{cls_name} [ID: {sid}]{dist_str}   ({int(round(d.x))}w x {int(round(d.y))}l x {int(round(d.z))}h)"
    else:
        sel_text = f"{len(sel)} objects selected"

    layout.label(text=sel_text)
    if st.compile_status:
        layout.separator()
        layout.operator("hammerpp.show_compile_log", text=st.compile_status, icon="CONSOLE")
    layout.separator_spacer()
    layout.label(text=f"@{int(st.cursor_2d_x)}, {int(st.cursor_2d_y)}, {int(st.cursor_2d_z)}")
    layout.separator()
    snap_str = "On" if st.snap_to_grid else "Off"
    layout.label(text=f"Snap: {snap_str}  Grid: {st.grid_size}")
    layout.separator()
    layout.label(text=f"FPS: {int(st.fps_display)}")


# ==================== BASIC OPERATORS (Extended in Stage 4) ====================

class HAMMERPP_OT_grid_smaller(bpy.types.Operator):
    bl_idname = "hammerpp.grid_smaller"
    bl_label = "Smaller Grid"

    def execute(self, context):
        st = context.scene.hammerpp
        st.grid_size = max(1, st.grid_size // 2)
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_grid_larger(bpy.types.Operator):
    bl_idname = "hammerpp.grid_larger"
    bl_label = "Larger Grid"

    def execute(self, context):
        st = context.scene.hammerpp
        st.grid_size = min(512, st.grid_size * 2)
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_set_tool(bpy.types.Operator):
    bl_idname = "hammerpp.set_tool"
    bl_label = "Set MapTool"
    tool: bpy.props.StringProperty(default="SELECT")

    def execute(self, context):
        context.scene.hammerpp.active_tool = self.tool
        if self.tool == "APPLY_TEXTURE" and context.selected_objects:
            bpy.ops.hammerpp.apply_current_texture()
        return {"FINISHED"}


class HAMMERPP_OT_reset_quad_view(bpy.types.Operator):
    bl_idname = "hammerpp.reset_quad_view"
    bl_label = "Reset 4-Viewport Layout"

    def execute(self, context):
        from .layout import setup_hammerpp_quad_layout
        setup_hammerpp_quad_layout()
        return {"FINISHED"}


class HAMMERPP_OT_new_map(bpy.types.Operator):
    bl_idname = "hammerpp.new_map"
    bl_label = "New Map"

    def execute(self, context):
        for obj in list(context.scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        context.scene.hammerpp.current_vmf_path = ""
        return {"FINISHED"}


class HAMMERPP_OT_placeholder(bpy.types.Operator):
    bl_idname = "hammerpp.about"
    bl_label = "About BlenderSmashing++"

    def execute(self, context):
        self.report({"INFO"}, "BlenderSmashing++ Native Linux (Blender 4.5 LTS Fork + libsource_core)")
        return {"FINISHED"}


def _make_stub_op(idname, label):
    def execute(self, context):
        self.report({"INFO"}, f"{label} triggered")
        return {"FINISHED"}

    return type(
        f"HAMMERPP_OT_{idname.split('.')[1]}",
        (bpy.types.Operator,),
        {"bl_idname": idname, "bl_label": label, "execute": execute},
    )


STUB_OPS = []


CLASSES = (
    HAMMERPP_MT_file,
    HAMMERPP_MT_edit,
    HAMMERPP_MT_map,
    HAMMERPP_MT_view,
    HAMMERPP_MT_tools,
    HAMMERPP_MT_instancing,
    HAMMERPP_MT_lighting,
    HAMMERPP_MT_window,
    HAMMERPP_MT_help,
    HAMMERPP_MT_quick_source_presets,
    HAMMERPP_MT_context_menu,
    HAMMERPP_OT_open_context_menu,
    HAMMERPP_PT_maptools,
    HAMMERPP_PT_select_group,
    HAMMERPP_PT_texture_group,
    HAMMERPP_PT_filter_control,
    HAMMERPP_PT_display_filters,
    HAMMERPP_PT_new_objects,
    HAMMERPP_PT_gap_finder,
    HAMMERPP_PT_quick_fix,
    HAMMERPP_OT_grid_smaller,
    HAMMERPP_OT_grid_larger,
    HAMMERPP_OT_set_tool,
    HAMMERPP_OT_reset_quad_view,
    HAMMERPP_OT_new_map,
    HAMMERPP_OT_placeholder,
    *STUB_OPS,
)


def _strip_default_blender_ui():
    """Remove standard Blender UI headers/panels so ONLY Hammer++ UI is visible."""
    if hasattr(bpy.types, "TOPBAR_HT_upper_bar"):
        bpy.types.TOPBAR_HT_upper_bar.draw = draw_hammerpp_topbar
    if hasattr(bpy.types, "INFO_HT_header"):
        bpy.types.INFO_HT_header.draw = draw_hammerpp_row2_toolbar
    if hasattr(bpy.types, "STATUSBAR_HT_header"):
        bpy.types.STATUSBAR_HT_header.draw = draw_hammerpp_statusbar
    if hasattr(bpy.types, "VIEW3D_HT_header"):
        bpy.types.VIEW3D_HT_header.draw = draw_hammerpp_view3d_header
    if hasattr(bpy.types, "VIEW3D_HT_tool_header"):
        bpy.types.VIEW3D_HT_tool_header.draw = lambda self, context: None

    # Unregister ALL default Blender VIEW_3D and PROPERTIES panels so docks show ONLY Hammer++
    for cls_name in list(dir(bpy.types)):
        if cls_name.startswith("HAMMERPP_") or cls_name == "PROPERTIES_PT_options":
            continue
        cls = getattr(bpy.types, cls_name, None)
        if cls is None or not isinstance(cls, type) or not issubclass(cls, bpy.types.Panel):
            continue
        space = getattr(cls, "bl_space_type", "")
        if space in ("VIEW_3D", "PROPERTIES"):
            try:
                bpy.utils.unregister_class(cls)
            except Exception:
                pass


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _strip_default_blender_ui()


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
