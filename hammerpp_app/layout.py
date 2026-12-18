import os
import bpy
from mathutils import Euler, Vector


def _configure_view3d_area(win, area, role: str):
    area.type = "VIEW_3D"
    with bpy.context.temp_override(window=win, area=area):
        space = area.spaces.active
        space.clip_start = 1.0
        space.clip_end = 65536.0
        space.lens = 35.0
        space.show_gizmo = False
        space.show_region_toolbar = False
        space.show_region_ui = False
        space.show_region_header = False
        try:
            space.show_region_tool_header = False
        except Exception:
            pass

        ov = space.overlay
        ov.show_floor = False
        ov.show_ortho_grid = False
        ov.show_axis_x = False
        ov.show_axis_y = False
        ov.show_axis_z = False
        ov.show_cursor = False
        ov.show_text = False
        ov.show_stats = False
        ov.show_relationship_lines = False
        ov.show_object_origins = False
        ov.show_extras = False

        r3d = space.region_3d
        if role == "3D":
            # Native Hammer++ 4-pass OpenGL/GLSL 3D renderer draws all meshes (disable Blender's Workbench mesh pass!)
            space.show_object_viewport_mesh = False
            space.shading.type = "SOLID"
            space.shading.light = "STUDIO"
            space.shading.color_type = "TEXTURE"
            space.shading.show_backface_culling = True
            if hasattr(space.shading, "show_specular_highlight"):
                space.shading.show_specular_highlight = False
            if hasattr(space.shading, "show_cavity"):
                space.shading.show_cavity = False
            if hasattr(space.shading, "show_shadows"):
                space.shading.show_shadows = False
            if hasattr(space.shading, "show_object_outline"):
                space.shading.show_object_outline = False
            space.shading.background_type = "VIEWPORT"
            space.shading.background_color = (0.0, 0.0, 0.0)
            # Pre-configure fast neutral World + EEVEE Next so switching to Real Alpha / Lighting Preview has zero magenta
            scn = bpy.context.scene
            if scn is not None:
                if scn.world is None:
                    scn.world = bpy.data.worlds.new("HammerPP_World")
                scn.world.use_nodes = True
                wnt = scn.world.node_tree
                if wnt and not any(n.type == "BACKGROUND" for n in wnt.nodes):
                    wnt.nodes.clear()
                    bg = wnt.nodes.new("ShaderNodeBackground")
                    bg.inputs["Color"].default_value = (0.78, 0.82, 0.88, 1.0)
                    bg.inputs["Strength"].default_value = 1.15
                    wout = wnt.nodes.new("ShaderNodeOutputWorld")
                    wnt.links.new(bg.outputs["Background"], wout.inputs["Surface"])
                if hasattr(scn, "eevee"):
                    if hasattr(scn.eevee, "use_raytracing"):
                        scn.eevee.use_raytracing = False
                    if hasattr(scn.eevee, "use_shadows"):
                        scn.eevee.use_shadows = False
                    if hasattr(scn.eevee, "taa_samples"):
                        scn.eevee.taa_samples = 1
            r3d.view_perspective = "PERSP"
            r3d.lock_rotation = False
            r3d.view_location = Vector((0.0, 0.0, 80.0))
            r3d.view_distance = 360.0
            r3d.view_rotation = Euler((1.22, 0.0, 0.72), "XYZ").to_quaternion()
        else:
            space.shading.type = "WIREFRAME"
            space.shading.show_xray_wireframe = False
            space.shading.wireframe_color_type = "OBJECT"
            space.shading.background_type = "VIEWPORT"
            space.shading.background_color = (0.0, 0.0, 0.0)
            # GPU-batched 2D viewports: skip Blender per-object CPU draw in 2D
            space.show_object_viewport_mesh = False
            space.show_object_viewport_light = False
            space.show_object_viewport_empty = False
            r3d.view_perspective = "ORTHO"
            r3d.lock_rotation = True
            r3d.view_location = Vector((0.0, 0.0, 64.0))
            r3d.view_distance = 768.0
            if role == "TOP":
                r3d.view_location = Vector((0.0, 0.0, 0.0))
                r3d.view_rotation = Euler((0.0, 0.0, 0.0), "XYZ").to_quaternion()
            elif role == "FRONT":
                r3d.view_rotation = Euler((1.5707963, 0.0, 0.0), "XYZ").to_quaternion()
            elif role == "SIDE":
                r3d.view_rotation = Euler((1.5707963, 0.0, 1.5707963), "XYZ").to_quaternion()


def _configure_dock_area(win, area):
    area.type = "PROPERTIES"
    with bpy.context.temp_override(window=win, area=area):
        space = area.spaces.active
        space.show_region_header = False
        try:
            space.show_region_navigation_bar = False
        except Exception:
            pass
        try:
            space.show_region_tool_header = False
        except Exception:
            pass


def setup_hammerpp_quad_layout():
    """Step-by-step deterministic 6-pane Hammer++ layout builder (each step waits for Blender redraw)."""
    wm = bpy.context.window_manager
    if not wm.windows:
        return
    win = wm.windows[0]
    screen = win.screen
    win.scene.unit_settings.system = "NONE"

    # Step 0: Collapse all areas to 1 single VIEW_3D
    for _ in range(16):
        if len(screen.areas) <= 1:
            break
        target = min(screen.areas, key=lambda a: a.width * a.height)
        try:
            with bpy.context.temp_override(window=win, area=target):
                bpy.ops.screen.area_close()
        except Exception:
            break

    if len(screen.areas) > 1:
        main = max(screen.areas, key=lambda a: a.width * a.height)
        for a in list(screen.areas):
            if a != main:
                try:
                    with bpy.context.temp_override(window=win, area=main):
                        bpy.ops.screen.area_join(cursor=(a.x + 2, a.y + 2))
                except Exception:
                    pass

    screen.areas[0].type = "VIEW_3D"

    step = [0]

    def _layout_tick():
        wm_cur = bpy.context.window_manager
        if not wm_cur.windows:
            return None
        w = wm_cur.windows[0]
        scr = w.screen
        s = step[0]
        step[0] += 1

        if s == 0:
            # Split off full-width Hammer++ Row 2 Top Icon Toolbar (~3.8% height at top)
            root = max(scr.areas, key=lambda a: a.width * a.height)
            with bpy.context.temp_override(window=w, area=root):
                bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.96)
            return 0.03

        if s == 1:
            # Split off compact Left MapTools strip (~3.4% width, no Blender nav bar)
            main_ws = max(scr.areas, key=lambda a: a.height)
            with bpy.context.temp_override(window=w, area=main_ws):
                bpy.ops.screen.area_split(direction="VERTICAL", factor=0.034)
            return 0.03

        if s == 2:
            # Split widest tall area into Center (82%) + Right Dock (18%)
            tall_areas = [a for a in scr.areas if a.height > 100]
            widest = max(tall_areas, key=lambda a: a.width)
            with bpy.context.temp_override(window=w, area=widest):
                bpy.ops.screen.area_split(direction="VERTICAL", factor=0.82)
            return 0.03

        if s == 3:
            # Split Center area vertically 50/50 -> Center-Left + Center-Right
            tall_areas = [a for a in scr.areas if a.height > 100]
            widest = max(tall_areas, key=lambda a: a.width)
            with bpy.context.temp_override(window=w, area=widest):
                bpy.ops.screen.area_split(direction="VERTICAL", factor=0.5)
            return 0.03

        if s == 4:
            # Split Center-Left and Center-Right horizontally 50/50 -> 4 quad viewports
            tall_areas = sorted([a for a in scr.areas if a.height > 100], key=lambda a: a.x)
            if len(tall_areas) >= 4:
                c_left, c_right = tall_areas[1], tall_areas[2]
                with bpy.context.temp_override(window=w, area=c_left):
                    bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.5)
                with bpy.context.temp_override(window=w, area=c_right):
                    bpy.ops.screen.area_split(direction="HORIZONTAL", factor=0.5)
            return 0.03

        # Step 5: Assign exact Hammer++ roles to all 7 panes (Top Toolbar + Left + 4 Viewports + Right)!
        all_areas = list(scr.areas)
        top_toolbar = min(all_areas, key=lambda a: a.height)
        body_areas = [a for a in all_areas if a != top_toolbar]
        left_dock = min(body_areas, key=lambda a: a.x)
        right_dock = max(body_areas, key=lambda a: a.x)
        center_areas = [a for a in body_areas if a not in (left_dock, right_dock)]

        # Row 2 Full-Width Hammer++ Icon Toolbar uses native INFO header (zero breadcrumb, zero clipping!)
        top_toolbar.type = "INFO"
        with bpy.context.temp_override(window=w, area=top_toolbar):
            top_toolbar.spaces.active.show_region_header = True

        _configure_dock_area(w, left_dock)
        _configure_dock_area(w, right_dock)

        if len(center_areas) >= 4:
            xs = sorted(a.x for a in center_areas)
            ys = sorted(a.y for a in center_areas)
            mid_x = (xs[0] + xs[-1]) * 0.5
            mid_y = (ys[0] + ys[-1]) * 0.5
            for a in center_areas:
                is_left = a.x <= mid_x
                is_top = a.y >= mid_y
                role = (
                    "3D"
                    if (is_left and is_top)
                    else ("TOP" if ((not is_left) and is_top) else ("FRONT" if is_left else "SIDE"))
                )
                _configure_view3d_area(w, a, role)

        # Load starter Source Engine room if scene is empty / default Blender cube
        scene = w.scene
        if not any(obj.get("source_type") for obj in scene.objects):
            for obj in list(scene.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            starter_vmf = os.path.join(root_dir, "tests", "fixtures", "hammerpp_sample.vmf")
            if os.path.exists(starter_vmf):
                try:
                    from .tools import vmf_bridge
                    vmf_bridge.import_vmf_into_scene(bpy.context, starter_vmf)
                except Exception as exc:
                    print(f"[Hammer++] Starter map load warning: {exc}")

        for a in scr.areas:
            a.tag_redraw()
        return None

    bpy.app.timers.register(_layout_tick, first_interval=0.03)
