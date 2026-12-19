import atexit
import gc
import os
import sys
import bpy

# Ensure _source_core C++20 pybind11 module is discoverable
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_SOURCE_CORE_BUILD = os.path.join(_ROOT, "build", "source_core")
if os.path.isdir(_SOURCE_CORE_BUILD) and _SOURCE_CORE_BUILD not in sys.path:
    sys.path.insert(0, _SOURCE_CORE_BUILD)

from . import state, theme, layout, ui, keymap, i18n_ru
from .viewport import grid2d, gpu_2d_renderer, gpu_3d_renderer, loading_overlay
from .tools import editing_tools, face_edit_and_clip, interactive_tools, hammer_controls, toolbar_ops, sdk2013_ops, priority_b_ops, final_polish_ops, lighting_preview, nextgen_browsers, nextgen_brushes, gap_finder, quick_fix, geometry_plus, browsers_plus, instances_and_extras, hammer_parity_ops, smart_hint, smart_optimizer
from .diagnostics import tools as diag_tools

try:
    import _source_core as source_core
except ImportError:
    source_core = None


def _deferred_workspace_init():
    try:
        theme.apply_hammerpp_dark_theme()
        layout.setup_hammerpp_quad_layout()
        keymap.disable_conflicting_blender_keymaps()
        if bpy.context.scene:
            state.ensure_default_visgroups(bpy.context.scene)
    except Exception as exc:
        print(f"[Hammer++] Deferred init warning: {exc}")
    return None  # run once


_OP_DESCRIPTIONS = {
    "HAMMERPP_OT_new_map": "Create a new empty Source Engine map",
    "HAMMERPP_OT_open_vmf": "Open a Valve Map Format (.vmf) file",
    "HAMMERPP_OT_save_vmf": "Save the current map to .vmf",
    "HAMMERPP_OT_save_vmf_as": "Save the current map to a new .vmf file",
    "HAMMERPP_OT_run_map": "Compile map with vbsp, vvis, and vrad (F9)",
    "HAMMERPP_OT_check_problems": "Check map for invalid solids, leaks, and broken I/O (Alt+P)",
    "HAMMERPP_OT_load_pointfile": "Load .lin pointfile to visualize map leaks",
    "HAMMERPP_OT_unload_pointfile": "Unload active leak pointfile",
    "HAMMERPP_OT_grid_smaller": "Halve 2D/3D grid step size ([)",
    "HAMMERPP_OT_grid_larger": "Double 2D/3D grid step size (])",
    "HAMMERPP_OT_set_tool": "Switch active Hammer++ MapTool",
    "HAMMERPP_OT_reset_quad_view": "Reset 4-viewport Hammer++ layout",
    "HAMMERPP_OT_create_box_brush": "Create a guaranteed-convex Source box brush",
    "HAMMERPP_OT_create_primitive": "Create the selected convex primitive brush or entity",
    "HAMMERPP_OT_tie_to_entity": "Tie selected brushes to a brush entity (Ctrl+T)",
    "HAMMERPP_OT_move_to_world": "Move selected brush entity solids back to worldspawn (Ctrl+Shift+W)",
    "HAMMERPP_OT_object_properties": "Edit entity Class Info, Spawnflags, and I/O Outputs (Alt+Enter)",
    "HAMMERPP_OT_toggle_lighting_preview": "Toggle Eevee 3D Lighting Preview",
    "HAMMERPP_OT_clip_brush": "Slice selected brush with a convex clipping plane (Shift+X)",
    "HAMMERPP_OT_face_edit_sheet": "Edit Valve 220 UV projection, material, and lightmap scale (Shift+A)",
    "HAMMERPP_OT_snap_vertices_to_grid": "Snap selected brush planes to current grid size",
    "HAMMERPP_OT_group_selection": "Group selected objects together (Ctrl+G)",
    "HAMMERPP_OT_ungroup_selection": "Ungroup selected objects (Ctrl+U)",
    "HAMMERPP_OT_quickhide_selected": "QuickHide selected objects (H)",
    "HAMMERPP_OT_quickhide_unselected": "QuickHide all unselected objects (Shift+H)",
    "HAMMERPP_OT_quickhide_unhide_all": "Unhide all QuickHidden objects (U)",
    "HAMMERPP_OT_edit_cordon": "Select and edit the Cordon bounds box",
    "HAMMERPP_OT_save_window_state": "Save current 4-viewport camera positions and zoom",
    "HAMMERPP_OT_load_window_state": "Restore saved 4-viewport camera positions and zoom",
    "HAMMERPP_OT_texture_browse": "Browse and pick Source Engine materials",
    "HAMMERPP_OT_texture_replace": "Find and replace materials across brushes",
    "HAMMERPP_OT_transform_dialog": "Rotate, scale, or move selection precisely (Ctrl+M)",
    "HAMMERPP_OT_make_hollow": "Hollow selected brush into 6 valid convex walls",
    "HAMMERPP_OT_flip_objects": "Mirror selection horizontally or vertically (Ctrl+L / Ctrl+I)",
    "HAMMERPP_OT_paste_special": "Create arrayed copies with offset, rotation, and unique names (Ctrl+Shift+V)",
    "HAMMERPP_OT_goto_brush_id": "Find and focus a brush or entity by its VMF ID (Ctrl+Shift+G)",
    "HAMMERPP_OT_goto_coordinates": "Center all viewports on specific X Y Z world coordinates",
    "HAMMERPP_OT_entity_report": "Search and jump to entities in the map",
    "HAMMERPP_OT_map_info": "Show map statistics (solids, faces, entities, displacements, textures)",
    "HAMMERPP_OT_disp_create": "Create a Power 2/3/4 displacement on the selected brush",
    "HAMMERPP_OT_disp_noise": "Apply terrain elevation noise to the selected displacement",
    "HAMMERPP_OT_search_replace": "Find and replace strings across entity KeyValues and I/O (Ctrl+Shift+F)",
    "HAMMERPP_OT_model_browser": "Browse and place Source .mdl prop_static models",
    "HAMMERPP_OT_collapse_instances": "Collapse selected func_instance entities into world geometry",
    "HAMMERPP_OT_place_decal_or_overlay": "Place infodecal (Shift+D) or info_overlay (Shift+O) on clicked face",
    "HAMMERPP_OT_options_dialog": "Configure extra game content directories and autosave",
    "HAMMERPP_OT_map_properties": "Edit worldspawn properties (skybox, detail sprites, etc.)",
    "HAMMERPP_OT_visgroup_mark": "Select all objects in visible VisGroups",
    "HAMMERPP_OT_visgroup_purge": "Remove unused empty User VisGroups",
    "HAMMERPP_OT_apply_current_texture": "Apply current material to all selected brushes",
    "HAMMERPP_OT_magnify_2d": "Zoom in (LMB) or out (RMB) in 2D viewports (Shift+G)",
    "HAMMERPP_OT_camera_place_2d": "Drag in 2D to position and aim the 3D camera (Shift+C)",
    "HAMMERPP_OT_simulate_physics": "Run Bullet rigid-body physics drop simulation on selected props",
    "HAMMERPP_OT_placeholder": "About BlenderSmashing++ Native Linux",
}


def _populate_operator_descriptions():
    """Ensure every Hammer++ operator has a clean tooltip so Blender never shows '(undocumented operator)'."""
    for mod in (editing_tools, face_edit_and_clip, interactive_tools, hammer_controls, toolbar_ops, sdk2013_ops, priority_b_ops, final_polish_ops, lighting_preview, gpu_2d_renderer, diag_tools, ui):
        for cls in getattr(mod, "CLASSES", ()):
            if isinstance(cls, type) and issubclass(cls, bpy.types.Operator):
                if not getattr(cls, "bl_description", ""):
                    cls.bl_description = _OP_DESCRIPTIONS.get(
                        cls.__name__,
                        (cls.__doc__ or getattr(cls, "bl_label", "Hammer++ Tool")).strip(),
                    )


def register():
    _populate_operator_descriptions()
    state.register()
    i18n_ru.register()
    editing_tools.register()
    face_edit_and_clip.register()
    interactive_tools.register()
    hammer_controls.register()
    toolbar_ops.register()
    sdk2013_ops.register()
    priority_b_ops.register()
    final_polish_ops.register()
    lighting_preview.register()
    nextgen_browsers.register()
    nextgen_brushes.register()
    gap_finder.register()
    quick_fix.register()
    geometry_plus.register()
    browsers_plus.register()
    instances_and_extras.register()
    hammer_parity_ops.register()
    smart_hint.register()
    smart_optimizer.register()
    diag_tools.register()
    ui.register()
    i18n_ru.apply_language(i18n_ru.get_saved_language())
    gpu_2d_renderer.register()
    gpu_3d_renderer.register()
    loading_overlay.register()
    grid2d.register()
    keymap.register()
    browsers_plus.apply_saved_keybindings()
    if not bpy.app.background:
        bpy.app.timers.register(_deferred_workspace_init, first_interval=0.05)
    else:
        scn = getattr(bpy.context, "scene", None)
        if scn is not None:
            state.ensure_default_visgroups(scn)


def _atexit_cleanup():
    try:
        smart_optimizer.clear_optimizer_preview()
        hammer_parity_ops.clear_parity_gpu_caches()
        gap_finder.clear_gaps()
        grid2d.clear_all_gpu_caches()
        gpu_2d_renderer.clear_all_gpu_caches()
        gpu_3d_renderer.clear_3d_cache()
        gc.collect()
    except Exception:
        pass


atexit.register(_atexit_cleanup)


def unregister():
    keymap.unregister()
    grid2d.unregister()
    loading_overlay.unregister()
    gpu_3d_renderer.unregister()
    gpu_2d_renderer.unregister()
    ui.unregister()
    diag_tools.unregister()
    smart_optimizer.unregister()
    smart_hint.unregister()
    hammer_parity_ops.unregister()
    instances_and_extras.unregister()
    browsers_plus.unregister()
    geometry_plus.unregister()
    quick_fix.unregister()
    gap_finder.unregister()
    nextgen_brushes.unregister()
    nextgen_browsers.unregister()
    lighting_preview.unregister()
    final_polish_ops.unregister()
    priority_b_ops.unregister()
    sdk2013_ops.unregister()
    toolbar_ops.unregister()
    hammer_controls.unregister()
    interactive_tools.unregister()
    face_edit_and_clip.unregister()
    editing_tools.unregister()
    i18n_ru.unregister()
    state.unregister()
    gc.collect()
