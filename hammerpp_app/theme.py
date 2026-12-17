import bpy


def apply_hammerpp_dark_theme():
    """Apply authentic Hammer++ Dark Mode theme (flat charcoal UI, crisp 1px borders, pure black 2D)."""
    prefs = bpy.context.preferences
    prefs.view.show_splash = False
    prefs.view.use_save_prompt = False
    prefs.view.show_tooltips = True
    prefs.view.ui_scale = 1.0
    # Hammer++ UX: disable Blender's cursor edge-wrap teleportation & zoom to cursor
    prefs.inputs.use_mouse_continuous = False
    prefs.inputs.use_zoom_to_mouse = True

    # Prefer full GPU viewport acceleration (VBO caching, GPU subdivision, anisotropic filtering)
    sys_prefs = prefs.system
    if hasattr(sys_prefs, "use_gpu_subdivision"):
        sys_prefs.use_gpu_subdivision = True
    if hasattr(sys_prefs, "viewport_aa"):
        try:
            sys_prefs.viewport_aa = "FXAA"
        except Exception:
            pass
    if hasattr(sys_prefs, "anisotropic_filter"):
        try:
            sys_prefs.anisotropic_filter = "FILTER_8"
        except Exception:
            pass
    if hasattr(sys_prefs, "vbo_time_out"):
        sys_prefs.vbo_time_out = 240
    try:
        import gpu
        print(f"[Hammer++] Active GPU Renderer: {gpu.platform.renderer_get()} ({gpu.platform.vendor_get()})")
    except Exception:
        pass

    theme = prefs.themes[0]
    ui = theme.user_interface

    # Flat Hammer++ dark charcoal widget styling
    ui.wcol_regular.outline = (0.24, 0.24, 0.25, 1.0)
    ui.wcol_regular.inner = (0.17, 0.17, 0.18, 1.0)
    ui.wcol_regular.inner_sel = (0.22, 0.39, 0.62, 1.0)
    ui.wcol_regular.text = (0.88, 0.88, 0.88)
    ui.wcol_regular.text_sel = (1.0, 1.0, 1.0)
    ui.wcol_regular.roundness = 0.0

    for wcol in (
        ui.wcol_tool,
        ui.wcol_toolbar_item,
        ui.wcol_radio,
        ui.wcol_text,
        ui.wcol_option,
        ui.wcol_toggle,
        ui.wcol_num,
        ui.wcol_numslider,
        ui.wcol_menu,
        ui.wcol_pulldown,
        ui.wcol_menu_back,
        ui.wcol_menu_item,
    ):
        wcol.roundness = 0.0
        wcol.outline = (0.25, 0.25, 0.27, 1.0)
        wcol.inner = (0.16, 0.16, 0.17, 1.0)
        wcol.inner_sel = (0.23, 0.42, 0.66, 1.0)
        wcol.text = (0.87, 0.87, 0.88)
        wcol.text_sel = (1.0, 1.0, 1.0)

    ui.wcol_menu_back.inner = (0.13, 0.13, 0.14, 0.98)
    ui.wcol_menu_item.inner = (0.13, 0.13, 0.14, 0.0)
    ui.wcol_menu_item.inner_sel = (0.23, 0.42, 0.66, 1.0)
    ui.panel_roundness = 0.0

    # Topbar & Statusbar
    theme.topbar.space.header = (0.14, 0.14, 0.15, 1.0)
    theme.topbar.space.header_text = (0.88, 0.88, 0.88)
    theme.statusbar.space.header = (0.13, 0.13, 0.14, 1.0)
    theme.statusbar.space.header_text = (0.85, 0.85, 0.85)

    # 3D / 2D Viewports: Pure black background, Hammer++ red selection & crisp cyan/white wires
    v3d = theme.view_3d
    v3d.space.gradients.background_type = "SINGLE_COLOR"
    v3d.space.gradients.high_gradient = (0.0, 0.0, 0.0)
    v3d.space.gradients.gradient = (0.0, 0.0, 0.0)
    v3d.space.header = (0.14, 0.14, 0.15, 1.0)
    v3d.space.panelcolors.header = (0.18, 0.18, 0.19, 1.0)
    v3d.space.panelcolors.back = (0.14, 0.14, 0.15, 1.0)
    v3d.space.panelcolors.sub_back = (0.12, 0.12, 0.13, 1.0)
    v3d.wire = (0.0, 0.78, 0.78)        # Hammer++ cyan brush wireframe
    v3d.object_selected = (1.0, 0.15, 0.15)  # Hammer++ red selection highlight
    v3d.object_active = (1.0, 0.25, 0.25)
    v3d.grid = (0.18, 0.18, 0.18, 1.0)
    v3d.vertex = (1.0, 1.0, 1.0)
    v3d.vertex_select = (1.0, 1.0, 0.0)
    v3d.edge_select = (1.0, 0.2, 0.2)
    v3d.face_select = (1.0, 0.15, 0.15, 0.28)
