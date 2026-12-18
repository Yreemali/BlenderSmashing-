import os
import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)


def _on_visgroup_toggle(self, context):
    want = self.name.strip().lower()
    vis = self.visible
    st = context.scene.hammerpp

    # Parent-group cascade: toggling any parent folder (Auto or User) toggles all its children!
    kids = [vg for vg in st.visgroups if vg.is_auto == self.is_auto and vg.parent_group == self.name]
    if kids:
        for vg in kids:
            if vg.visible != vis:
                vg.visible = vis
        if self.is_auto and want == "auto":
            return

    # Material-level Auto VisGroups toggle our native 3D renderer passes directly (0ms instant!)
    if self.is_auto:
        if want == "nodraw":
            st.show_nodraw_brushes = vis
            return
        if want == "sky":
            st.show_skybox_brushes = vis
            return
        if want == "water":
            st.show_water = vis
            return
        if want == "displacements":
            st.disp_draw_3d = vis
            return
        if want == "tool brushes":
            st.show_toolbrushes = vis
            return
        if want == "sprites & ropes":
            st.show_sprites = vis
            return

    for obj in context.scene.objects:
        cls = (obj.get("source_classname", "") or "").lower()
        stype = (obj.get("source_type", "") or "").lower()
        mats = [m.name.upper() for m in (obj.data.materials if obj.type == "MESH" and obj.data else []) if m]
        match = False
        if self.is_auto:
            if want == "world geometry" and cls == "worldspawn":
                match = True
            elif want == "black" and any("TOOLSBLACK" in m for m in mats):
                match = True
            elif want in ("world detail", "func detail") and cls == "func_detail":
                match = True
            elif want == "brushes" and stype == "brush":
                match = True
            elif want == "clip" and any("TOOLSCLIP" in m and "PLAYER" not in m and "NPC" not in m for m in mats):
                match = True
            elif want == "player clip" and any("PLAYERCLIP" in m for m in mats):
                match = True
            elif want == "npc clip" and any("NPCCLIP" in m or "NPC_CLIP" in m for m in mats):
                match = True
            elif want == "triggers" and (cls.startswith("trigger_") or any("TRIGGER" in m for m in mats)):
                match = True
            elif want == "hint / skip" and any("HINT" in m or "SKIP" in m for m in mats):
                match = True
            elif want == "areaportals / occluders" and (cls in ("func_areaportal", "func_occluder") or any("AREAPORTAL" in m or "OCCLUDER" in m for m in mats)):
                match = True
            elif want == "invisible" and any("INVISIBLE" in m for m in mats):
                match = True
            elif want == "entities" and stype == "entity":
                match = True
            elif want == "point entities" and stype == "entity" and not obj.get("source_sides_json"):
                match = True
            elif want == "brush entities" and stype == "brush" and cls != "worldspawn":
                match = True
            elif want == "lights" and cls.startswith("light"):
                match = True
            elif want == "props" and cls.startswith("prop_"):
                match = True
            elif want == "overlays & decals" and cls in ("info_overlay", "infodecal"):
                match = True
            elif want == "soundscapes" and "soundscape" in cls:
                match = True
            elif want == "ai nodes" and cls.startswith("info_node"):
                match = True
        else:
            if int(obj.get("source_visgroup_id", -1)) == self.visgroup_id:
                match = True
        if match:
            obj.hide_viewport = not vis
    from .viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()


_TOOL_MAT_TOKENS = (
    "TOOLS/", "TOOLS\\", "TRIGGER", "CLIP", "INVISIBLE", "HINT", "SKIP",
    "AREAPORTAL", "OCCLUDER", "BLOCKLIGHT", "BLOCKLOS", "BLOCKBULLETS", "FOG", "ORIGIN",
)


def _is_nodraw_mat(name: str) -> bool:
    return "NODRAW" in (name or "").upper()


def _is_tool_mat(name: str) -> bool:
    u = (name or "").upper()
    return any(tok in u for tok in _TOOL_MAT_TOKENS)


def _on_display_filter_change(self, context):
    scene = context.scene
    st = scene.hammerpp
    for obj in scene.objects:
        if obj.get("source_quickhidden", False) or obj.get("source_has_disp", False):
            continue
        stype = (obj.get("source_type", "") or "").lower()
        cls = (obj.get("source_classname", "") or "").lower()
        if stype == "brush":
            mats = [m.name.upper() for m in (obj.data.materials if obj.data else []) if m]
            is_nodraw_only = bool(mats) and all(_is_nodraw_mat(m) for m in mats)
            is_tool_brush = (
                cls.startswith(("trigger_", "func_clip", "func_areaportal", "func_occluder"))
                or (bool(mats) and all(_is_tool_mat(m) or _is_nodraw_mat(m) for m in mats) and not is_nodraw_only)
            )
            if is_nodraw_only:
                obj.hide_viewport = not st.show_nodraw_brushes
            elif is_tool_brush:
                obj.hide_viewport = not st.show_toolbrushes
        elif stype == "displacement":
            obj.hide_viewport = not st.disp_draw_3d
        elif obj.get("source_is_editor_helper", False):
            obj.hide_viewport = not st.show_helpers

    # Also update per-material transparency for NODRAW & toolbrushes (works on mixed brushes in Material/Lighting modes!)
    try:
        from .tools import lighting_preview
        lighting_preview.sync_tool_and_nodraw_materials(
            hide_nodraw=not st.show_nodraw_brushes,
            hide_tools=not st.show_toolbrushes or (st.viewport_3d_mode == "LIGHTING_PREVIEW" and st.preview_hide_toolbrushes),
            hide_skybox=not st.show_skybox_brushes or (st.viewport_3d_mode == "LIGHTING_PREVIEW" and st.preview_hide_toolbrushes),
            hide_water=not st.show_water,
        )
    except Exception:
        pass

    from .viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    screen = getattr(context, "screen", None)
    if screen:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                r3d = space.region_3d
                if r3d and r3d.view_perspective == "PERSP":
                    space.show_gizmo = st.show_3d_gizmo
                area.tag_redraw()


_MODE_TITLES = {
    "WIREFRAME": "3D Wireframe",
    "FLAT": "3D Flat",
    "TEXTURED": "3D Textured",
    "SHADED": "Textured Shaded",
    "SHADED_ALPHA": "3D Textured (Real Alpha)",
    "LIGHTING_PREVIEW": "3D Lighting Preview",
}


def update_hammerpp_window_title(scene):
    """Sync OS window title and TopBar document title with current .vmf path and 3D mode."""
    if scene is None or not hasattr(scene, "hammerpp"):
        return
    st = scene.hammerpp
    mode_lbl = _MODE_TITLES.get(st.viewport_3d_mode, "Textured Shaded")
    vmf_path = (st.current_vmf_path or "").strip()
    if vmf_path:
        title = f"BlenderSmashing++ - 64 Bit - [{vmf_path} - {mode_lbl}]"
    else:
        title = f"BlenderSmashing++ - 64 Bit - [Unsaved - {mode_lbl}]"
    os.environ["HAMMERPP_WINDOW_TITLE"] = title
    try:
        wm = bpy.context.window_manager
        if wm and wm.windows:
            for win in wm.windows:
                win.workspace = win.workspace
    except Exception:
        pass


def _on_viewport_3d_mode_change(self, context):
    from .tools import lighting_preview
    lighting_preview.apply_3d_viewport_mode(context, self.viewport_3d_mode)
    update_hammerpp_window_title(context.scene)


def _on_lighting_option_change(self, context):
    if self.viewport_3d_mode == "LIGHTING_PREVIEW":
        from .tools import lighting_preview
        lighting_preview.apply_3d_viewport_mode(context, "LIGHTING_PREVIEW")
    _on_display_filter_change(self, context)


def _on_gpu_2d_toggle(self, context):
    from .viewport import gpu_2d_renderer, gpu_3d_renderer
    gpu_2d_renderer.invalidate_2d_wire_cache()
    gpu_3d_renderer.invalidate_3d_cache()
    gpu_2d_renderer.apply_gpu_2d_viewport_flags(getattr(context, "screen", None), self.gpu_2d_batched)


class HammerPPVisGroupItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="VisGroup")
    visgroup_id: IntProperty(name="ID", default=0)
    visible: BoolProperty(name="Visible", default=True, update=_on_visgroup_toggle)
    is_auto: BoolProperty(name="Auto", default=False)
    parent_group: StringProperty(name="Parent", default="")
    expanded: BoolProperty(name="Expanded", default=True)
    color_r: FloatProperty(default=0.7)
    color_g: FloatProperty(default=0.7)
    color_b: FloatProperty(default=0.7)


class HammerPPState(bpy.types.PropertyGroup):
    active_tool: EnumProperty(
        name="Active MapTool",
        items=[
            ("SELECT", "Selection Tool", "Select objects/solids (Shift+S)", "RESTRICT_SELECT_OFF", 0),
            ("MAGNIFY", "Magnify Tool", "Zoom 2D viewports (Shift+G)", "VIEWZOOM", 1),
            ("CAMERA", "Camera Tool", "Place/edit 3D cameras (Shift+C)", "CAMERA_DATA", 2),
            ("ENTITY", "Entity Tool", "Place point entities (Shift+E)", "LIGHT_POINT", 3),
            ("BLOCK", "Block Tool", "Create convex brushes (Shift+B)", "MESH_CUBE", 4),
            ("FACE_EDIT", "Face Edit Sheet", "Valve 220 UV & Displacements (Shift+A)", "UV", 5),
            ("APPLY_TEXTURE", "Apply Current Texture", "Apply current material to selection", "BRUSH_DATA", 6),
            ("DECAL", "Decal Tool", "Place infodecal (Shift+D)", "TEXTURE", 7),
            ("OVERLAY", "Overlay Tool", "Place info_overlay (Shift+O)", "IMAGE_DATA", 8),
            ("CLIP", "Clipping Tool", "Slice brushes with plane (Shift+X)", "MOD_BOOLEAN", 9),
            ("VERTEX", "Vertex Tool", "Manipulate brush vertices safely (Shift+V)", "VERTEXSEL", 10),
            ("PHYSICS", "Physics Tool", "Simulate prop physics with Bullet", "PHYSICS", 11),
        ],
        default="SELECT",
    )

    grid_size: IntProperty(name="Grid Size", default=16, min=1, max=512)
    show_grid: BoolProperty(name="Show Grid", default=True)
    snap_to_grid: BoolProperty(name="Snap to Grid", default=True)

    select_mode: EnumProperty(
        name="Selection Mode",
        items=[
            ("GROUPS", "Groups", "Select grouped objects"),
            ("OBJECTS", "Objects", "Select individual entities/objects"),
            ("SOLIDS", "Solids", "Select individual brush solids"),
        ],
        default="GROUPS",
    )
    ignore_groups: BoolProperty(name="Ignore Groups", default=False)
    texture_lock: BoolProperty(name="Texture Lock", default=True)
    texture_scale_lock: BoolProperty(name="Texture Scale Lock", default=False)
    cordon_enabled: BoolProperty(name="Cordon", default=False)
    radius_culling: BoolProperty(name="Radius Culling", default=False)
    radius_culling_dist: FloatProperty(name="Cull Radius", default=2048.0, min=128.0, max=32768.0)

    # Full Hammer++ Top Toolbar Toggles (SDK 2013 + Hammer++ exclusives)
    show_3d_grid: BoolProperty(name="3D Grid", default=False, update=_on_display_filter_change)
    select_by_handles: BoolProperty(
        name="Select by Handles",
        description="Only select brushes by their center X handle in 2D viewports (SDK 2013)",
        default=False,
    )
    infinite_select: BoolProperty(name="Auto-Select / Infinite Select", default=False)
    align_world_face: EnumProperty(
        name="Texture Alignment",
        items=[("WORLD", "W", "Align textures to World"), ("FACE", "F", "Align textures to Face")],
        default="WORLD",
    )
    disp_solid_draw: BoolProperty(name="Disp Solid Draw", default=True, update=_on_display_filter_change)
    disp_draw_3d: BoolProperty(name="Disp 3D Draw", default=True, update=_on_display_filter_change)
    disp_walkable: BoolProperty(name="Disp Walkable", default=False, update=_on_display_filter_change)
    disp_removed_verts: BoolProperty(name="Disp Removed Verts", default=False, update=_on_display_filter_change)

    show_helpers: BoolProperty(name="Show Helpers", default=True, update=_on_display_filter_change)
    show_models_2d: BoolProperty(name="Show Models in 2D", default=True, update=_on_display_filter_change)
    preview_model_fade: BoolProperty(name="Preview Model Fade", default=False, update=_on_display_filter_change)
    collision_wireframe: BoolProperty(name="Collision Wireframe (CM)", default=False, update=_on_display_filter_change)
    show_detail_props: BoolProperty(name="Show Detail Props", default=True, update=_on_display_filter_change)
    show_nodraw_brushes: BoolProperty(name="Show Nodraw Brushes", default=True, update=_on_display_filter_change)
    show_skybox_brushes: BoolProperty(name="Show Skybox Brushes", default=True, update=_on_display_filter_change)
    show_water: BoolProperty(name="Show Water", default=True, update=_on_display_filter_change)

    # Hammer++ Exclusive Right-Side Toolbar Toggles
    show_particles: BoolProperty(name="Toggle Particles", default=True, update=_on_display_filter_change)
    show_sprites: BoolProperty(name="Toggle Sprites/FX", default=True, update=_on_display_filter_change)
    show_2d_skybox: BoolProperty(name="2D Skybox Preview", default=True, update=_on_lighting_option_change)
    show_3d_skybox: BoolProperty(name="3D Skybox Preview", default=True, update=_on_lighting_option_change)
    show_fog: BoolProperty(name="Toggle Fog", default=False, update=_on_lighting_option_change)
    preview_shadows: BoolProperty(name="Preview Realtime Shadows", default=True, update=_on_lighting_option_change)
    preview_hide_toolbrushes: BoolProperty(
        name="Hide Toolbrushes in Lighting Preview",
        default=True,
        update=_on_lighting_option_change,
    )
    skyname: StringProperty(name="Skybox Texture Name", default="sky_day01_01")
    show_3d_gizmo: BoolProperty(name="Toggle 3D Gizmo", default=False, update=_on_display_filter_change)
    show_toolbrushes: BoolProperty(name="Toggle Toolbrushes", default=True, update=_on_display_filter_change)
    show_io_lines: BoolProperty(name="Toggle I/O Connection Lines", default=False, update=_on_display_filter_change)
    show_heatmap: BoolProperty(name="Optimization Heatmap", default=False, update=_on_display_filter_change)
    glsl_source_lighting: BoolProperty(
        name="GLSL Source Lighting Preview",
        description="Real-time Source Engine lighting (light_environment + 32 nearest lights/spots) in our 200 FPS GLSL 3D renderer",
        default=False,
        update=_on_display_filter_change,
    )
    show_pointfile: BoolProperty(name="Toggle Pointfile", default=True, update=_on_display_filter_change)
    gap_max_hu: FloatProperty(
        name="Max Gap (HU)",
        description="Maximum hairline gap distance between structural brushes (Hammer Units)",
        default=4.0,
        min=0.25,
        max=32.0,
    )
    gap_check_micro: BoolProperty(name="Check Micro-Gaps", default=True)
    gap_check_void: BoolProperty(name="Check Void Holes", default=True)
    gap_check_offgrid: BoolProperty(name="Check Off-Grid Vertices", default=True)
    gap_xray: BoolProperty(
        name="Gap X-Ray (Through Walls)",
        description="Render gap and void-hole markers through walls so every crack is visible across the map",
        default=True,
        update=_on_display_filter_change,
    )
    gpu_2d_batched: BoolProperty(
        name="GPU-Batched 2D Viewports",
        description="Render all 2D viewports via single persistent GPU VRAM VBOs instead of per-object CPU draws",
        default=True,
        update=_on_gpu_2d_toggle,
    )

    viewport_3d_mode: EnumProperty(
        name="3D Viewport Mode",
        items=[
            ("WIREFRAME", "3D Wireframe", "Wireframe view"),
            ("FLAT", "3D Flat", "Flat shaded view"),
            ("TEXTURED", "3D Textured", "Textured polygons"),
            ("SHADED", "3D Shaded Textured Polygons", "Fast Hammer 2013 shaded textured polygons"),
            ("SHADED_ALPHA", "3D Textured (Real Alpha)", "GPU shaded polygons with true alpha on foliage, glass, triggers & hidden nodraw"),
            ("LIGHTING_PREVIEW", "3D Lighting Preview", "Eevee Source Lighting Preview (F5)"),
        ],
        default="SHADED",
        update=_on_viewport_3d_mode_change,
    )

    current_material: StringProperty(
        name="Current Material",
        default="DEV/DEV_MEASUREGENERIC01B",
    )
    current_entity_class: StringProperty(
        name="Entity Class",
        default="info_player_start",
    )
    color_palette_json: StringProperty(
        name="Map Color Palette JSON",
        default="",
    )
    cordons_json: StringProperty(
        name="Multi-Cordon Zones JSON",
        default="",
    )

    new_object_category: EnumProperty(
        name="Categories",
        items=[
            ("PRIMITIVES", "Primitives", "Primitive brush shapes"),
            ("PREFABS", "Prefabs", "Reusable VMF prefabs"),
        ],
        default="PRIMITIVES",
    )
    new_object_type: EnumProperty(
        name="Objects",
        items=[
            ("BLOCK", "block", "Box brush"),
            ("WEDGE", "wedge", "Wedge brush"),
            ("CYLINDER", "cylinder", "Convex cylinder brush"),
            ("SPIKE", "spike", "Pyramid/spike brush"),
            ("SPHERE", "sphere", "Convex sphere brush"),
            ("ARCH", "arch", "Arch brush group"),
            ("TORUS", "torus", "Torus brush group"),
        ],
        default="BLOCK",
    )
    new_object_faces: IntProperty(name="Faces", default=8, min=3, max=32)

    visgroup_tab: EnumProperty(
        name="VisGroup Tab",
        items=[
            ("USER", "User", "User VisGroups"),
            ("AUTO", "Auto", "Auto VisGroups"),
            ("CORDON", "Cordon", "Cordon Bounds"),
        ],
        default="AUTO",
    )
    visgroups: CollectionProperty(type=HammerPPVisGroupItem)
    active_visgroup_index: IntProperty(default=0)

    current_vmf_path: StringProperty(name="Current VMF", default="")
    fly_camera_active: BoolProperty(name="3D Fly Camera", default=False)
    autosave_enabled: BoolProperty(name="Autosave", default=True)
    autosave_interval_min: IntProperty(name="Autosave Minutes", default=5, min=1, max=60)
    fps_display: FloatProperty(name="FPS", default=60.0)
    cursor_2d_x: FloatProperty(default=0.0)
    cursor_2d_y: FloatProperty(default=0.0)
    cursor_2d_z: FloatProperty(default=0.0)
    compile_status: StringProperty(name="Compile Status", default="")
    last_compile_log: StringProperty(name="Compile Log", default="")


# (name, default_visible, parent_group_name) — Exact Classic Hammer / Hammer++ Auto VisGroup Tree
DEFAULT_AUTO_VISGROUPS = [
    ("Auto", True, ""),
    ("World Geometry", True, "Auto"),
    ("Nodraw", True, "World Geometry"),
    ("Sky", True, "World Geometry"),
    ("Black", True, "World Geometry"),
    ("Water", True, "World Geometry"),
    ("Displacements", True, "World Geometry"),
    ("World Detail", True, "World Geometry"),
    ("Tool Brushes", True, "Auto"),
    ("Clip", True, "Tool Brushes"),
    ("Player Clip", True, "Tool Brushes"),
    ("NPC Clip", True, "Tool Brushes"),
    ("Triggers", True, "Tool Brushes"),
    ("Hint / Skip", True, "Tool Brushes"),
    ("Areaportals / Occluders", True, "Tool Brushes"),
    ("Invisible", True, "Tool Brushes"),
    ("Entities", True, "Auto"),
    ("Point Entities", True, "Entities"),
    ("Brush Entities", True, "Entities"),
    ("Lights", True, "Entities"),
    ("Props", True, "Entities"),
    ("Overlays & Decals", True, "Entities"),
    ("Sprites & Ropes", True, "Entities"),
    ("Soundscapes", True, "Entities"),
    ("AI Nodes", True, "Entities"),
]


def ensure_default_visgroups(scene):
    st = scene.hammerpp
    if not any(v.is_auto and v.name == "Auto" for v in st.visgroups):
        # Clear any old flat auto visgroups and populate the authentic collapsible tree
        for idx in range(len(st.visgroups) - 1, -1, -1):
            if st.visgroups[idx].is_auto:
                st.visgroups.remove(idx)
        for name, vis, parent in DEFAULT_AUTO_VISGROUPS:
            item = st.visgroups.add()
            item.name = name
            item.visible = vis
            item.is_auto = True
            item.parent_group = parent
            item.expanded = (name in ("Auto", "World Geometry", "Tool Brushes"))


CLASSES = (HammerPPVisGroupItem, HammerPPState)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.hammerpp = bpy.props.PointerProperty(type=HammerPPState)


def unregister():
    del bpy.types.Scene.hammerpp
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
