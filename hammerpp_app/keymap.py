import bpy

_ADDON_KEYMAPS = []

# Blender default operators that hijack Hammer++ keys (especially in 'Object Mode' which runs BEFORE '3D View'!)
_BLOCKED_BLENDER_OPS = {
    "transform.translate",
    "transform.rotate",
    "transform.resize",
    "transform.mirror",
    "transform.tosphere",
    "object.mode_set",
    "object.mode_set_or_submode",
    "object.delete",
    "object.duplicate_move",
    "object.duplicate_move_linked",
    "object.select_all",
    "object.hide_view_set",
    "object.hide_view_clear",
    "object.track_set",
    "object.parent_set",
    "object.move_to_collection",
    "object.link_to_collection",
    "collection.create",
    "view3d.rotate",
    "view3d.object_mode_pie_or_toggle",
    "view3d.snap_cursor_to_center",
    "view3d.view_all",
    "wm.save_mainfile",
    "wm.save_as_mainfile",
    "wm.open_mainfile",
    "wm.read_homefile",
    "wm.read_factory_settings",
    "view3d.copybuffer",
    "view3d.pastebuffer",
    "mesh.primitive_cube_add",
    "object.add",
    "screen.screen_full_area",
    "screen.workspace_cycle",
    "wm.toolbar_fallback_pie",
    "wm.toolbar",
    "screen.userpref_show",
}

# Specific keys in Object Mode / 3D View where Blender menus/pies conflict with Hammer++
_BLOCKED_KEYS_IN_OBJECT_AND_VIEW3D = {
    "W", "A", "S", "D", "E", "Q", "Z", "G", "R", "X", "H", "U", "TAB",
    "DEL", "BACK_SPACE", "ESC", "RIGHTMOUSE",
    "LEFT_BRACKET", "RIGHT_BRACKET",
    "PAGE_UP", "PAGE_DOWN", "HOME",
    "LEFT_ARROW", "RIGHT_ARROW", "UP_ARROW", "DOWN_ARROW",
    "F5", "F6", "F9",
}


def disable_conflicting_blender_keymaps():
    """Disable Blender's built-in Object Mode / 3D View / Window hotkeys that override Hammer++."""
    wm = bpy.context.window_manager
    if wm is None:
        return
    for kc_name in ("default", "active", "user"):
        kc = getattr(wm.keyconfigs, kc_name, None)
        if kc is None:
            continue
        for km_name in ("Object Mode", "Object Non-modal", "3D View", "3D View Generic", "Window", "Screen"):
            km = kc.keymaps.get(km_name)
            if km is None:
                continue
            for kmi in km.keymap_items:
                if not kmi.active:
                    continue
                if kmi.idname.startswith("hammerpp."):
                    continue
                # Always disable known conflicting Blender transform/mode/file ops
                if kmi.idname in _BLOCKED_BLENDER_OPS:
                    kmi.active = False
                    continue
                # Disable Blender's wm.call_menu / wm.call_menu_pie on Hammer++ keys
                if km_name in ("Object Mode", "Object Non-modal", "3D View", "3D View Generic"):
                    if kmi.idname in ("wm.call_menu", "wm.call_menu_pie", "wm.context_toggle", "wm.tool_set_by_id"):
                        if kmi.type in _BLOCKED_KEYS_IN_OBJECT_AND_VIEW3D or (kmi.shift and kmi.type in ("A", "S", "D", "C", "E", "B", "G", "O", "X", "V", "W", "R", "L")):
                            kmi.active = False
                            continue
                    # Disable plain S/W/A/D/E/Q/Z/H/U/Tab/G/R/X/Esc/Del/RMB in Object Mode so Hammer++ owns them 100%
                    if km_name in ("Object Mode", "Object Non-modal") and kmi.type in _BLOCKED_KEYS_IN_OBJECT_AND_VIEW3D:
                        kmi.active = False
                        continue
                    # Disable Blender 3D View mouse wheel zoom so our 3D dolly handles PERSP (and passes through for 2D)
                    if km_name == "3D View" and kmi.type == "RIGHTMOUSE" and not kmi.shift and not kmi.ctrl and not kmi.alt:
                        kmi.active = False
                        continue


def _bind_hammerpp_viewport_keys(km):
    """Bind the complete Hammer / Hammer++ keyboard & mouse layout to a keymap."""
    # 1. Hammer++ MapTools hotkeys (exact Hammer layout: Shift+S/G/C/E/B/A/D/O/X/V)
    tool_bindings = [
        ("S", "SELECT"),
        ("G", "MAGNIFY"),
        ("C", "CAMERA"),
        ("E", "ENTITY"),
        ("B", "BLOCK"),
        ("D", "DECAL"),
        ("O", "OVERLAY"),
        ("X", "CLIP"),
        ("V", "VERTEX"),
    ]
    for key, tool in tool_bindings:
        kmi = km.keymap_items.new("hammerpp.set_tool", key, "PRESS", shift=True)
        kmi.properties.tool = tool
        _ADDON_KEYMAPS.append((km, kmi))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.face_edit_sheet", "A", "PRESS", shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.merge_brushes", "M", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.color_picker", "C", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.toggle_editor_only", "O", "PRESS", alt=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.toggle_editor_only", "F2", "PRESS", ctrl=True, shift=True)))

    # 2. Hammer++ Grid & Toggles: [ ] Grid Size, Shift+W Snap, Shift+R Show Grid, Shift+L Texture Lock
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.grid_smaller", "LEFT_BRACKET", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.grid_larger", "RIGHT_BRACKET", "PRESS")))
    for key, prop in (("W", "snap_to_grid"), ("R", "show_grid"), ("L", "texture_lock")):
        kmi_t = km.keymap_items.new("hammerpp.toggle_hammer_option", key, "PRESS", shift=True)
        kmi_t.properties.prop_name = prop
        _ADDON_KEYMAPS.append((km, kmi_t))

    # 3. Hammer++ 3D Navigation: WASD+EQ fly, Z toggle mouse-look, RMB / Space+LMB hold mouse-look, Wheel dolly
    for key, direction in (
        ("W", "FORWARD"),
        ("S", "BACK"),
        ("A", "LEFT"),
        ("D", "RIGHT"),
        ("E", "UP"),
        ("Q", "DOWN"),
    ):
        kmi_w = km.keymap_items.new("hammerpp.fly_step_3d", key, "PRESS")
        kmi_w.properties.direction = direction
        kmi_w.properties.fast = False
        _ADDON_KEYMAPS.append((km, kmi_w))

    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.fly_camera", "Z", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mouselook_3d", "RIGHTMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.open_context_menu", "RIGHTMOUSE", "CLICK")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mouselook_3d", "LEFTMOUSE", "PRESS", key_modifier="SPACE")))

    for wkey, wdir in (("WHEELUPMOUSE", 1), ("WHEELDOWNMOUSE", -1)):
        for shift_mod, ctrl_mod in ((False, False), (True, False), (False, True)):
            kmi_wh = km.keymap_items.new("hammerpp.wheel_3d_dolly", wkey, "PRESS", shift=shift_mod, ctrl=ctrl_mod)
            kmi_wh.properties.direction = wdir
            _ADDON_KEYMAPS.append((km, kmi_wh))

    # 4. Hammer++ 2D/3D MMB Navigation (also intercept Shift+MMB & Ctrl+MMB so holding Shift/Ctrl while flying never hijacks MMB!)
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mmb_pan_2d", "MIDDLEMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mmb_pan_2d", "MIDDLEMOUSE", "PRESS", shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mmb_pan_2d", "MIDDLEMOUSE", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.mmb_pan_2d", "MIDDLEMOUSE", "PRESS", shift=True, ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("view3d.move", "LEFTMOUSE", "PRESS", key_modifier="SPACE")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("view3d.move", "RIGHTMOUSE", "PRESS", key_modifier="SPACE")))

    # 5. Interactive MapTools & 3D Transform Gizmo LMB Press (passes through if not hitting a gizmo arrow!)
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.gizmo_drag_3d", "LEFTMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.interactive_block_drag", "LEFTMOUSE", "PRESS")))
    # Hotkey Transform: G = Move, R = Rotate, Alt+S = Scale (with X/Y/Z axis lock!)
    kmi_mv = km.keymap_items.new("hammerpp.hotkey_transform", "G", "PRESS")
    kmi_mv.properties.mode = "MOVE"
    _ADDON_KEYMAPS.append((km, kmi_mv))
    kmi_rt = km.keymap_items.new("hammerpp.hotkey_transform", "R", "PRESS")
    kmi_rt.properties.mode = "ROTATE"
    _ADDON_KEYMAPS.append((km, kmi_rt))
    kmi_sc = km.keymap_items.new("hammerpp.hotkey_transform", "S", "PRESS", alt=True)
    kmi_sc.properties.mode = "SCALE"
    _ADDON_KEYMAPS.append((km, kmi_sc))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.interactive_clip_2d", "LEFTMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.place_decal_or_overlay", "LEFTMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.place_entity", "LEFTMOUSE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.camera_place_2d", "LEFTMOUSE", "PRESS")))
    kmi_mag_in = km.keymap_items.new("hammerpp.magnify_2d", "LEFTMOUSE", "PRESS")
    kmi_mag_in.properties.zoom_out = False
    _ADDON_KEYMAPS.append((km, kmi_mag_in))
    kmi_mag_out = km.keymap_items.new("hammerpp.magnify_2d", "RIGHTMOUSE", "PRESS")
    kmi_mag_out.properties.zoom_out = True
    _ADDON_KEYMAPS.append((km, kmi_mag_out))

    # 6. SDK 2013 2D Selection (Click + Ctrl+Click + PageUp/PageDown) & 3D Raycast Selection
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_2d", "LEFTMOUSE", "CLICK")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_2d", "LEFTMOUSE", "CLICK", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_3d", "LEFTMOUSE", "CLICK")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_3d", "LEFTMOUSE", "CLICK", ctrl=True)))
    kmi_pu = km.keymap_items.new("hammerpp.cycle_2d_selection", "PAGE_UP", "PRESS")
    kmi_pu.properties.step = -1
    _ADDON_KEYMAPS.append((km, kmi_pu))
    kmi_pd = km.keymap_items.new("hammerpp.cycle_2d_selection", "PAGE_DOWN", "PRESS")
    kmi_pd.properties.step = 1
    _ADDON_KEYMAPS.append((km, kmi_pd))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_3d_entity", "LEFTMOUSE", "CLICK")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_3d_entity", "LEFTMOUSE", "CLICK", ctrl=True)))

    # 3D Ctrl+Click multi-select for brushes/props (Hammer uses Ctrl, not Blender's Shift)
    kmi_sel3d = km.keymap_items.new("view3d.select", "LEFTMOUSE", "CLICK", ctrl=True)
    kmi_sel3d.properties.toggle = True
    _ADDON_KEYMAPS.append((km, kmi_sel3d))

    # 7. Direct 2D Drag Move / Shift+Drag Clone / Marquee Box Select
    kmi_drag = km.keymap_items.new("hammerpp.drag_move_2d", "LEFTMOUSE", "CLICK_DRAG")
    kmi_drag.properties.clone = False
    _ADDON_KEYMAPS.append((km, kmi_drag))
    kmi_clone = km.keymap_items.new("hammerpp.drag_move_2d", "LEFTMOUSE", "CLICK_DRAG", shift=True)
    kmi_clone.properties.clone = True
    _ADDON_KEYMAPS.append((km, kmi_clone))

    # 8. Arrow-key 1-grid nudge, Esc/Shift+Q deselect, Delete immediate, Shift+Z Maximize Viewport
    for key, direction in (
        ("LEFT_ARROW", "LEFT"),
        ("RIGHT_ARROW", "RIGHT"),
        ("UP_ARROW", "UP"),
        ("DOWN_ARROW", "DOWN"),
    ):
        kmi_n = km.keymap_items.new("hammerpp.nudge_selection", key, "PRESS")
        kmi_n.properties.direction = direction
        _ADDON_KEYMAPS.append((km, kmi_n))

    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.deselect_all", "ESC", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.deselect_all", "Q", "PRESS", shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.delete_selected", "DEL", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.delete_selected", "BACK_SPACE", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.toggle_maximize_viewport", "Z", "PRESS", shift=True)))

    # 8b. Classic Hammer 2D Zoom Keys (1..9 presets & +/-)
    for idx, num_key in enumerate(("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE"), start=1):
        kmi_z = km.keymap_items.new("hammerpp.zoom_2d", num_key, "PRESS")
        kmi_z.properties.preset_level = idx
        _ADDON_KEYMAPS.append((km, kmi_z))
    for k_in in ("EQUAL", "NUMPAD_PLUS"):
        kmi_zi = km.keymap_items.new("hammerpp.zoom_2d", k_in, "PRESS")
        kmi_zi.properties.factor = 0.72
        _ADDON_KEYMAPS.append((km, kmi_zi))
    for k_out in ("MINUS", "NUMPAD_MINUS"):
        kmi_zo = km.keymap_items.new("hammerpp.zoom_2d", k_out, "PRESS")
        kmi_zo.properties.factor = 1.38
        _ADDON_KEYMAPS.append((km, kmi_zo))

    # 9. Hammer & Hammer++ Complete Command Shortcuts (from Valve Wiki & Hammer++ docs)
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.copy_selected", "C", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.cut_selected", "X", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.paste_selected", "V", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.select_all", "A", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.object_properties", "RET", "PRESS", alt=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.tie_to_entity", "T", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.move_to_world", "W", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.group_selection", "G", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.ungroup_selection", "U", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.transform_dialog", "M", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.make_hollow", "H", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.snap_vertices_to_grid", "B", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.snap_vertices_to_grid", "B", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.paste_special", "V", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.goto_brush_id", "G", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.search_replace", "F", "PRESS", ctrl=True, shift=True)))
    # Hammer++ exclusive toggles: X / Ctrl+J (3D Gizmo), Alt+O (Helpers), Ctrl+Shift+F2 (Toolbrushes), Alt+C (Cordon), C (Radius Culling)
    for k_t, kw_t, prop_t in (
        ("X", {}, "show_3d_gizmo"),
        ("J", {"ctrl": True}, "show_3d_gizmo"),
        ("O", {"alt": True}, "show_helpers"),
        ("F2", {"ctrl": True, "shift": True}, "show_toolbrushes"),
        ("C", {"alt": True}, "cordon_enabled"),
        ("C", {}, "radius_culling"),
    ):
        kmi_ht = km.keymap_items.new("hammerpp.toggle_hammer_option", k_t, "PRESS", **kw_t)
        kmi_ht.properties.prop_name = prop_t
        _ADDON_KEYMAPS.append((km, kmi_ht))
    kmi_ce2 = km.keymap_items.new("hammerpp.center_views_on_selection", "E", "PRESS", ctrl=True)
    kmi_ce2.properties.mode_3d = False
    _ADDON_KEYMAPS.append((km, kmi_ce2))
    kmi_ce3 = km.keymap_items.new("hammerpp.center_views_on_selection", "E", "PRESS", ctrl=True, shift=True)
    kmi_ce3.properties.mode_3d = True
    _ADDON_KEYMAPS.append((km, kmi_ce3))
    kmi_fx = km.keymap_items.new("hammerpp.flip_objects", "L", "PRESS", ctrl=True)
    kmi_fx.properties.axis = "X"
    _ADDON_KEYMAPS.append((km, kmi_fx))
    kmi_fy = km.keymap_items.new("hammerpp.flip_objects", "I", "PRESS", ctrl=True)
    kmi_fy.properties.axis = "Y"
    _ADDON_KEYMAPS.append((km, kmi_fy))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.quickhide_selected", "H", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.quickhide_unselected", "H", "PRESS", shift=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.quickhide_unhide_all", "U", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.check_problems", "P", "PRESS", alt=True)))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.toggle_lighting_preview", "F5", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.open_ingame_preview_window", "F6", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.center_on_map", "HOME", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.run_map", "F9", "PRESS")))
    _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.compile_and_play_gmod", "F9", "PRESS", ctrl=True)))

    # 10. Suppress leaked Blender-only shortcuts (Tab Edit Mode, G Grab, R Rotate, N/T sidebars)
    for leak_key in ("TAB", "G", "R", "N", "T"):
        _ADDON_KEYMAPS.append((km, km.keymap_items.new("hammerpp.noop", leak_key, "PRESS")))


def register():
    wm = bpy.context.window_manager
    kc = wm.keyconfigs.addon
    if kc is None:
        return

    # Bind in BOTH 'Object Mode' (highest priority!) and '3D View' so Blender can NEVER override Hammer++!
    km_obj = kc.keymaps.new(name="Object Mode", space_type="EMPTY")
    _bind_hammerpp_viewport_keys(km_obj)

    km_v3d = kc.keymaps.new(name="3D View", space_type="VIEW_3D")
    _bind_hammerpp_viewport_keys(km_v3d)

    # Global Window shortcuts: VMF File I/O + Safe Undo/Redo + Clipboard (prevent Blender Ctrl+X/Ctrl+N/Ctrl+Z resets!)
    km_win = kc.keymaps.new(name="Window", space_type="EMPTY")
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.new_map", "N", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.open_vmf", "O", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.save_vmf", "S", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.save_vmf_as", "S", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.command_palette", "K", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.safe_undo", "Z", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.safe_redo", "Y", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.safe_redo", "Z", "PRESS", ctrl=True, shift=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.copy_selected", "C", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.cut_selected", "X", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.paste_selected", "V", "PRESS", ctrl=True)))
    _ADDON_KEYMAPS.append((km_win, km_win.keymap_items.new("hammerpp.select_all", "A", "PRESS", ctrl=True)))

    disable_conflicting_blender_keymaps()


def unregister():
    for km, kmi in _ADDON_KEYMAPS:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _ADDON_KEYMAPS.clear()
