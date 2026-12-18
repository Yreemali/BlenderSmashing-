import json
import math
import bpy
import numpy as np
from mathutils import Vector

from .. import textures


TOOL_MAT_KEYWORDS = (
    "TOOLS/TOOLSSKYBOX",
    "TOOLS/TOOLSNODRAW",
    "TOOLS/TOOLSTRIGGER",
    "TOOLS/TOOLSCLIP",
    "TOOLS/TOOLSPLAYERCLIP",
    "TOOLS/TOOLSNPC_CLIP",
    "TOOLS/TOOLSHINT",
    "TOOLS/TOOLSSKIP",
    "TOOLS/TOOLSINVISIBLE",
    "TOOLS/TOOLSAREAPORTAL",
    "TOOLS/TOOLSOCCLUDER",
    "TOOLS/TOOLSBLOCKLIGHT",
    "TOOLS/TOOLSBLOCKLOS",
    "TOOLS/TOOLSBLOCKBULLETS",
    "TOOLS/TOOLSFOG",
    "TOOLS/TOOLSORIGIN",
)


def is_tool_material_name(name: str) -> bool:
    u = (name or "").replace("\\", "/").upper()
    return any(k in u for k in TOOL_MAT_KEYWORDS)


def _parse_rgb_brightness(val: str, default_rgb=(1.0, 1.0, 1.0), default_bright=200.0):
    parts = (val or "").split()
    try:
        r = float(parts[0]) / 255.0 if len(parts) >= 1 else default_rgb[0]
        g = float(parts[1]) / 255.0 if len(parts) >= 2 else default_rgb[1]
        b = float(parts[2]) / 255.0 if len(parts) >= 3 else default_rgb[2]
        bright = float(parts[3]) if len(parts) >= 4 else default_bright
        return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b))), max(0.0, bright)
    except Exception:
        return default_rgb, default_bright


def source_angles_to_blender_light_euler(angles_str: str, pitch_override: str = ""):
    """Convert Source Engine (pitch yaw roll) + optional pitch override to Blender -Z light Euler."""
    parts = (angles_str or "0 0 0").split()
    try:
        pitch = float(parts[0]) if len(parts) >= 1 else 0.0
        yaw = float(parts[1]) if len(parts) >= 2 else 0.0
    except Exception:
        pitch, yaw = 0.0, 0.0
    if pitch_override:
        try:
            pitch = float(pitch_override)
        except Exception:
            pass
    p = math.radians(pitch)
    y = math.radians(yaw)
    # Source forward vector for light travel: pitch < 0 points downward (-Z)
    dx = math.cos(p) * math.cos(y)
    dy = math.cos(p) * math.sin(y)
    dz = math.sin(p)
    vec = Vector((dx, dy, dz))
    if vec.length < 1e-6:
        vec = Vector((0.0, 0.0, -1.0))
    else:
        vec.normalize()
    return vec.to_track_quat("-Z", "Y").to_euler()


def _load_skybox_equirect(skyname: str):
    """Load 6 Source skybox VTF faces (ft/bk/lf/rt/up/dn) and stitch into an equirectangular image."""
    skyname = (skyname or "").strip()
    if not skyname:
        return None
    img_key = f"SKYBOX_EQUIRECT_{skyname.lower()}"
    existing = bpy.data.images.get(img_key)
    if existing is not None:
        return existing

    mgr = textures._get_asset_manager()
    if mgr is None:
        return None

    face_suffixes = ("ft", "bk", "lf", "rt", "up", "dn")
    faces = {}
    for suf in face_suffixes:
        mat_path = f"skybox/{skyname}{suf}"
        vmt = None
        try:
            vmt = mgr.load_vmt(mat_path)
        except Exception:
            pass
        candidates = []
        if vmt:
            if vmt.basetexture:
                candidates.append(vmt.basetexture)
        candidates.append(mat_path)
        vtf = None
        for c in candidates:
            try:
                vtf = mgr.load_vtf(c)
                if vtf is not None and vtf.width > 0 and vtf.height > 0:
                    break
            except Exception:
                pass
        if vtf is None:
            return None
        w, h = int(vtf.width), int(vtf.height)
        raw = np.frombuffer(vtf.rgba_bytes(), dtype=np.uint8).reshape((h, w, 4)).astype(np.float32) / 255.0
        faces[suf] = raw

    # Stitch cubemap -> 512x256 equirectangular using vectorized NumPy
    W, H = 512, 256
    u_grid = (np.arange(W, dtype=np.float32) + 0.5) / W  # 0..1
    v_grid = (np.arange(H, dtype=np.float32) + 0.5) / H  # 0..1 (bottom to top in Blender)
    lon = (u_grid - 0.5) * (2.0 * math.pi)
    lat = (v_grid - 0.5) * math.pi

    cos_lat = np.cos(lat)[:, None]
    sin_lat = np.sin(lat)[:, None]
    cos_lon = np.cos(lon)[None, :]
    sin_lon = np.sin(lon)[None, :]

    dx = cos_lat * cos_lon
    dy = cos_lat * sin_lon
    dz = np.broadcast_to(sin_lat, (H, W))

    ax, ay, az = np.abs(dx), np.abs(dy), np.abs(dz)
    out = np.ones((H, W, 4), dtype=np.float32)

    def sample_face(mask, suf, sc_u, sc_v):
        if not np.any(mask):
            return
        fimg = faces[suf]
        fh, fw = fimg.shape[0], fimg.shape[1]
        px = np.clip(((sc_u[mask] * 0.5 + 0.5) * (fw - 1)).astype(np.int32), 0, fw - 1)
        py = np.clip(((0.5 - sc_v[mask] * 0.5) * (fh - 1)).astype(np.int32), 0, fh - 1)
        out[mask] = fimg[py, px]

    # Source cubemap orientation: +X=ft, -X=bk, +Y=lf, -Y=rt, +Z=up, -Z=dn
    m_ft = (ax >= ay) & (ax >= az) & (dx >= 0)
    m_bk = (ax >= ay) & (ax >= az) & (dx < 0)
    m_lf = (ay > ax) & (ay >= az) & (dy >= 0)
    m_rt = (ay > ax) & (ay >= az) & (dy < 0)
    m_up = (az > ax) & (az > ay) & (dz >= 0)
    m_dn = (az > ax) & (az > ay) & (dz < 0)

    eps = 1e-6
    sample_face(m_ft, "ft", -dy / (ax + eps), dz / (ax + eps))
    sample_face(m_bk, "bk", dy / (ax + eps), dz / (ax + eps))
    sample_face(m_lf, "lf", dx / (ay + eps), dz / (ay + eps))
    sample_face(m_rt, "rt", -dx / (ay + eps), dz / (ay + eps))
    sample_face(m_up, "up", -dy / (az + eps), -dx / (az + eps))
    sample_face(m_dn, "dn", -dy / (az + eps), dx / (az + eps))

    out[:, :, 3] = 1.0
    img = bpy.data.images.new(name=img_key, width=W, height=H, alpha=True)
    img.pixels.foreach_set(out.ravel())
    img.pack()
    return img


def sync_source_lights(scene, enable_shadows: bool = True):
    """Calibrate all Source light/light_spot/light_environment objects for Hammer-unit Eevee preview."""
    ambient_rgb = (0.55, 0.65, 0.80)
    ambient_strength = 0.55
    sun_rgb = (1.0, 0.96, 0.88)
    has_sun = False

    local_lights = []

    for obj in scene.objects:
        if obj.type != "LIGHT" or obj.data is None:
            continue
        cls = (obj.get("source_classname", "") or "").lower()
        if cls not in ("light", "light_spot", "light_environment"):
            continue
        try:
            kv = json.loads(obj.get("source_kv_json", "{}"))
        except Exception:
            kv = {}

        ldata = obj.data
        rgb, bright = _parse_rgb_brightness(kv.get("_light", "255 255 255 200"))
        ldata.color = rgb

        if cls == "light_environment":
            has_sun = True
            sun_rgb = rgb
            ldata.type = "SUN"
            ldata.energy = max(0.65, min(6.0, bright / 200.0))
            if hasattr(ldata, "angle"):
                ldata.angle = math.radians(1.5)
            ldata.use_shadow = bool(enable_shadows)
            obj.rotation_euler = source_angles_to_blender_light_euler(
                kv.get("angles", "0 0 0"), kv.get("pitch", "-45")
            )
            amb_str = kv.get("_ambient", "")
            if amb_str:
                a_rgb, a_br = _parse_rgb_brightness(amb_str, default_rgb=(0.55, 0.65, 0.80), default_bright=120.0)
                ambient_rgb = a_rgb
                ambient_strength = max(0.35, min(2.0, a_br / 140.0))
        elif cls == "light_spot":
            ldata.type = "SPOT"
            ldata.energy = max(250.0, min(2500000.0, bright * 650.0))
            outer = float(kv.get("_cone", "45") or "45")
            inner = float(kv.get("_inner_cone", "30") or "30")
            ldata.spot_size = math.radians(max(5.0, min(175.0, outer * 2.0)))
            ldata.spot_blend = max(0.05, min(1.0, 1.0 - (inner / max(outer, 1.0))))
            if hasattr(ldata, "shadow_soft_size"):
                ldata.shadow_soft_size = 8.0
            # Respect Source _zero_percent_distance / _fifty_percent_distance so lights don't bleed through walls
            try:
                zdist = float(kv.get("_zero_percent_distance", "0") or "0")
                fdist = float(kv.get("_fifty_percent_distance", "0") or "0")
            except Exception:
                zdist, fdist = 0.0, 0.0
            cutoff = zdist if zdist > 32.0 else (fdist * 3.0 if fdist > 16.0 else max(192.0, min(1600.0, math.sqrt(max(1.0, bright)) * 32.0)))
            if hasattr(ldata, "use_custom_distance"):
                ldata.use_custom_distance = True
                ldata.cutoff_distance = cutoff
            obj.rotation_euler = source_angles_to_blender_light_euler(
                kv.get("angles", "0 0 0"), kv.get("pitch", "")
            )
            local_lights.append((bright, ldata))
        else:  # light
            ldata.type = "POINT"
            ldata.energy = max(250.0, min(2500000.0, bright * 650.0))
            if hasattr(ldata, "shadow_soft_size"):
                ldata.shadow_soft_size = 12.0
            try:
                zdist = float(kv.get("_zero_percent_distance", "0") or "0")
                fdist = float(kv.get("_fifty_percent_distance", "0") or "0")
            except Exception:
                zdist, fdist = 0.0, 0.0
            cutoff = zdist if zdist > 32.0 else (fdist * 3.0 if fdist > 16.0 else max(192.0, min(1400.0, math.sqrt(max(1.0, bright)) * 28.0)))
            if hasattr(ldata, "use_custom_distance"):
                ldata.use_custom_distance = True
                ldata.cutoff_distance = cutoff
            local_lights.append((bright, ldata))

    # Keep EEVEE Next shadow maps lightweight on huge RP maps:
    # Sun casts crisp shadows; cap local shadow-casting lights to 4 brightest spots (point cubemaps are expensive).
    local_lights.sort(key=lambda item: item[0], reverse=True)
    spot_shadows = 0
    for _br, ldata in local_lights:
        if enable_shadows and ldata.type == "SPOT" and spot_shadows < 4:
            ldata.use_shadow = True
            spot_shadows += 1
        else:
            ldata.use_shadow = False

    if not has_sun and not local_lights:
        ambient_strength = 0.85

    return ambient_rgb, ambient_strength, sun_rgb


def sync_world_sky_and_fog(scene, ambient_rgb, ambient_strength, sun_rgb):
    """Build World shader with real 2D Skybox (or procedural sky) + optional env_fog_controller."""
    st = scene.hammerpp
    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("HammerPP_World")
        scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg_amb = nt.nodes.new("ShaderNodeBackground")
    bg_amb.inputs["Color"].default_value = (*ambient_rgb, 1.0)
    bg_amb.inputs["Strength"].default_value = max(0.30, ambient_strength)

    sky_img = _load_skybox_equirect(st.skyname) if st.show_2d_skybox else None
    if sky_img is not None:
        bg_cam = nt.nodes.new("ShaderNodeBackground")
        tex_env = nt.nodes.new("ShaderNodeTexEnvironment")
        tex_env.image = sky_img
        bg_cam.inputs["Strength"].default_value = 1.0
        nt.links.new(tex_env.outputs["Color"], bg_cam.inputs["Color"])

        lp = nt.nodes.new("ShaderNodeLightPath")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
        nt.links.new(bg_amb.outputs["Background"], mix.inputs[1])
        nt.links.new(bg_cam.outputs["Background"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    elif st.show_2d_skybox:
        # Procedural Source-style sky gradient tinted by light_environment
        bg_cam = nt.nodes.new("ShaderNodeBackground")
        tc = nt.nodes.new("ShaderNodeTexCoord")
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (
            ambient_rgb[0] * 0.75 + 0.15,
            ambient_rgb[1] * 0.78 + 0.16,
            ambient_rgb[2] * 0.82 + 0.18,
            1.0,
        )
        ramp.color_ramp.elements[1].position = 0.65
        ramp.color_ramp.elements[1].color = (
            max(0.15, ambient_rgb[0] * 0.55),
            max(0.28, ambient_rgb[1] * 0.70),
            max(0.45, ambient_rgb[2] * 0.95),
            1.0,
        )
        nt.links.new(tc.outputs["Generated"], sep.inputs["Vector"])
        nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bg_cam.inputs["Color"])
        bg_cam.inputs["Strength"].default_value = max(0.85, ambient_strength)

        lp = nt.nodes.new("ShaderNodeLightPath")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
        nt.links.new(bg_amb.outputs["Background"], mix.inputs[1])
        nt.links.new(bg_cam.outputs["Background"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    else:
        nt.links.new(bg_amb.outputs["Background"], out.inputs["Surface"])

    # Optional Fog from env_fog_controller
    if st.show_fog:
        fog_rgb = (0.72, 0.78, 0.85)
        fog_density = 0.00018
        for obj in scene.objects:
            if (obj.get("source_classname", "") or "").lower() == "env_fog_controller":
                try:
                    kv = json.loads(obj.get("source_kv_json", "{}"))
                except Exception:
                    kv = {}
                fog_rgb, _ = _parse_rgb_brightness(kv.get("fogcolor", "180 200 220"), default_rgb=fog_rgb)
                try:
                    fstart = float(kv.get("fogstart", "500") or "500")
                    fend = float(kv.get("fogend", "4500") or "4500")
                    fmax = float(kv.get("fogmaxdensity", "0.8") or "0.8")
                    span = max(512.0, fend - fstart)
                    fog_density = max(0.00002, min(0.002, (fmax * 0.6) / span))
                except Exception:
                    pass
                break
        vol = nt.nodes.new("ShaderNodeVolumeScatter")
        vol.inputs["Color"].default_value = (*fog_rgb, 1.0)
        vol.inputs["Density"].default_value = fog_density
        nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])


def sync_tool_and_nodraw_materials(
    hide_nodraw: bool,
    hide_tools: bool,
    hide_skybox: bool = False,
    hide_water: bool = False,
):
    """Independently toggle NODRAW, SKYBOX, WATER, and other TOOLS/* materials transparent vs visible."""
    for mat in bpy.data.materials:
        if not mat.use_nodes or mat.node_tree is None:
            continue
        is_water = bool(mat.get("source_is_water", False))
        is_tool = is_tool_material_name(mat.name)
        if not is_tool and not is_water:
            continue
        u = mat.name.upper()
        if is_water:
            should_hide = hide_water
        elif "NODRAW" in u:
            should_hide = hide_nodraw
        elif "SKYBOX" in u:
            should_hide = hide_skybox or hide_tools
        else:
            should_hide = hide_tools
        nt = mat.node_tree
        out_node = None
        main_node = None
        transp_node = None
        for n in nt.nodes:
            if n.type == "OUTPUT_MATERIAL":
                out_node = n
            elif n.name == "HAMMERPP_MAIN_SHADER":
                main_node = n
            elif n.name == "HAMMERPP_HIDE_TRANSP":
                transp_node = n
        if main_node is None:
            for n in nt.nodes:
                if n.type in ("MIX_SHADER", "BSDF_DIFFUSE", "BSDF_PRINCIPLED"):
                    main_node = n
                    break
        if out_node is None:
            continue

        if should_hide:
            if transp_node is None:
                transp_node = nt.nodes.new("ShaderNodeBsdfTransparent")
                transp_node.name = "HAMMERPP_HIDE_TRANSP"
            for lnk in list(out_node.inputs["Surface"].links):
                nt.links.remove(lnk)
            nt.links.new(transp_node.outputs["BSDF"], out_node.inputs["Surface"])
            if hasattr(mat, "surface_render_method"):
                mat.surface_render_method = "DITHERED"
            if hasattr(mat, "use_transparent_shadow"):
                mat.use_transparent_shadow = True
        else:
            if main_node is not None:
                for lnk in list(out_node.inputs["Surface"].links):
                    nt.links.remove(lnk)
                nt.links.new(main_node.outputs[0], out_node.inputs["Surface"])


def set_tool_materials_preview_mode(hide_tools: bool):
    """Make TOOLS/TOOLSSKYBOX, TOOLSNODRAW, TOOLSTRIGGER, TOOLSCLIP invisible & shadowless in Lighting Preview."""
    sync_tool_and_nodraw_materials(
        hide_nodraw=hide_tools,
        hide_tools=hide_tools,
        hide_skybox=hide_tools,
        hide_water=False,
    )


def apply_3d_viewport_mode(context, mode: str = None):
    """Apply Hammer++ 3D viewport mode (Wireframe / Flat / Textured / Shaded / 3D Lighting Preview)."""
    scene = context.scene
    st = scene.hammerpp
    if mode is None:
        mode = st.viewport_3d_mode

    # Ensure EEVEE engine is configured for Lighting Preview
    if mode == "LIGHTING_PREVIEW":
        for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            try:
                scene.render.engine = eng
                break
            except Exception:
                pass
        try:
            scene.view_settings.view_transform = "Standard"
            scene.view_settings.exposure = 0.0
        except Exception:
            pass
        if hasattr(scene, "eevee"):
            ee = scene.eevee
            if hasattr(ee, "use_shadows"):
                ee.use_shadows = bool(st.preview_shadows)
            if hasattr(ee, "use_raytracing"):
                ee.use_raytracing = False
            if hasattr(ee, "taa_samples"):
                ee.taa_samples = 4
            if hasattr(ee, "volumetric_tile_size"):
                try:
                    ee.volumetric_tile_size = "16"
                except Exception:
                    pass

        amb_rgb, amb_str, sun_rgb = sync_source_lights(scene, enable_shadows=st.preview_shadows)
        sync_world_sky_and_fog(scene, amb_rgb, amb_str, sun_rgb)
        set_tool_materials_preview_mode(st.preview_hide_toolbrushes)
        for o in scene.objects:
            if o.get("source_is_editor_helper", False):
                o.hide_viewport = bool(st.preview_hide_toolbrushes)
    else:
        set_tool_materials_preview_mode(False)
        for o in scene.objects:
            if o.get("source_is_editor_helper", False) and not o.get("source_quickhidden", False):
                o.hide_viewport = not st.show_helpers

    screen = getattr(context, "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type != "VIEW_3D":
            continue
        space = area.spaces.active
        r3d = space.region_3d
        if r3d is None or r3d.view_perspective != "PERSP":
            continue
        if mode == "WIREFRAME":
            space.shading.type = "WIREFRAME"
        elif mode == "FLAT":
            space.shading.type = "SOLID"
            space.shading.light = "FLAT"
            space.shading.color_type = "MATERIAL"
        elif mode == "TEXTURED":
            space.shading.type = "SOLID"
            space.shading.light = "FLAT"
            space.shading.color_type = "TEXTURE"
            space.shading.show_backface_culling = True
        elif mode == "SHADED":
            # Authentic Hammer++ 3D Shaded Textured Polygons (crisp matte shading, pure black sky, zero Blender sheen)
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
        elif mode == "SHADED_ALPHA":
            # Real GPU alpha mode (glass, fences, grates, water, foliage, toolbrushes)
            # Use a clean neutral scene World (never missing forest.exr -> zero magenta!) + disable heavy EEVEE passes
            if scene.world is None:
                scene.world = bpy.data.worlds.new("HammerPP_World")
            w = scene.world
            w.use_nodes = True
            nt = w.node_tree
            nt.nodes.clear()
            bg = nt.nodes.new("ShaderNodeBackground")
            bg.inputs["Color"].default_value = (0.78, 0.82, 0.88, 1.0)
            bg.inputs["Strength"].default_value = 1.15
            wout = nt.nodes.new("ShaderNodeOutputWorld")
            nt.links.new(bg.outputs["Background"], wout.inputs["Surface"])
            if hasattr(scene, "eevee"):
                ee = scene.eevee
                if hasattr(ee, "use_shadows"):
                    ee.use_shadows = False
                if hasattr(ee, "use_raytracing"):
                    ee.use_raytracing = False
                if hasattr(ee, "taa_samples"):
                    ee.taa_samples = 1
            space.shading.type = "MATERIAL"
            if hasattr(space.shading, "use_scene_lights"):
                space.shading.use_scene_lights = False
            if hasattr(space.shading, "use_scene_world"):
                space.shading.use_scene_world = True
            sync_tool_and_nodraw_materials(
                hide_nodraw=not st.show_nodraw_brushes,
                hide_tools=not st.show_toolbrushes,
                hide_skybox=not getattr(st, "show_skybox_brushes", True),
                hide_water=not getattr(st, "show_water", True),
            )
        elif mode == "LIGHTING_PREVIEW":
            space.shading.type = "RENDERED"
            if hasattr(space.shading, "use_scene_lights_render"):
                space.shading.use_scene_lights_render = True
            if hasattr(space.shading, "use_scene_world_render"):
                space.shading.use_scene_world_render = True
        area.tag_redraw()


class HAMMERPP_OT_rebuild_lighting_preview(bpy.types.Operator):
    bl_idname = "hammerpp.rebuild_lighting_preview"
    bl_label = "Rebuild 3D Lighting Preview"
    bl_description = "Re-sync Source lights, 2D skybox, fog, and toolbrush visibility for in-game preview"

    def execute(self, context):
        st = context.scene.hammerpp
        st.viewport_3d_mode = "LIGHTING_PREVIEW"
        apply_3d_viewport_mode(context, "LIGHTING_PREVIEW")
        self.report({"INFO"}, f"3D Lighting Preview rebuilt (sky: {st.skyname or 'procedural'})")
        return {"FINISHED"}


class HAMMERPP_OT_open_ingame_preview_window(bpy.types.Operator):
    """Open a dedicated standalone In-Game 3D Preview Window (full-screen EEVEE render, no editor UI, F6)."""
    bl_idname = "hammerpp.open_ingame_preview_window"
    bl_label = "Open In-Game Preview Window (F6)"
    bl_description = "Open a separate standalone window showing pure in-game 3D preview (real skybox, Source lighting, fog, zero editor clutter)"

    def execute(self, context):
        scene = context.scene
        st = scene.hammerpp

        # Capture current 3D camera position/orientation from main editor
        cam_loc = Vector((0.0, 0.0, 96.0))
        cam_rot = None
        cam_dist = 128.0
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                r3d = area.spaces.active.region_3d
                if r3d and r3d.view_perspective == "PERSP":
                    cam_loc = r3d.view_location.copy()
                    cam_rot = r3d.view_rotation.copy()
                    cam_dist = r3d.view_distance
                    break

        # Prepare EEVEE Next engine, Source lights, 2D skybox, fog, and hide toolbrushes/editor helpers
        for eng in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            try:
                scene.render.engine = eng
                break
            except Exception:
                pass
        try:
            scene.view_settings.view_transform = "Standard"
            scene.view_settings.exposure = 0.0
        except Exception:
            pass
        if hasattr(scene, "eevee"):
            ee = scene.eevee
            if hasattr(ee, "use_shadows"):
                ee.use_shadows = bool(st.preview_shadows)
            if hasattr(ee, "use_raytracing"):
                ee.use_raytracing = False
            if hasattr(ee, "taa_samples"):
                ee.taa_samples = 4

        amb_rgb, amb_str, sun_rgb = sync_source_lights(scene, enable_shadows=st.preview_shadows)
        sync_world_sky_and_fog(scene, amb_rgb, amb_str, sun_rgb)
        set_tool_materials_preview_mode(True)
        for o in scene.objects:
            if o.get("source_is_editor_helper", False):
                o.hide_viewport = True

        if bpy.app.background:
            self.report({"INFO"}, "In-Game Preview prepared (headless mode)")
            return {"FINISHED"}

        # Spawn dedicated standalone OS window
        wm = context.window_manager
        before = set(wm.windows)
        bpy.ops.wm.window_new()
        new_wins = [w for w in wm.windows if w not in before]
        if not new_wins:
            self.report({"WARNING"}, "Could not create standalone preview window")
            return {"CANCELLED"}
        pwin = new_wins[0]
        pscr = pwin.screen

        # Collapse new window to 1 single pure full-window 3D In-Game Preview
        for _ in range(16):
            if len(pscr.areas) <= 1:
                break
            target = min(pscr.areas, key=lambda a: a.width * a.height)
            try:
                with bpy.context.temp_override(window=pwin, area=target):
                    bpy.ops.screen.area_close()
            except Exception:
                break

        area = pscr.areas[0]
        area.type = "VIEW_3D"
        sp = area.spaces.active
        sp.show_region_header = False
        sp.show_region_tool_header = False
        sp.show_region_toolbar = False
        sp.show_region_ui = False
        sp.show_gizmo = False
        sp.overlay.show_overlays = False
        sp.clip_start = 4.0
        sp.clip_end = 65536.0
        sp.lens = 35.0  # ~90 deg Source Engine FOV
        sp.shading.type = "RENDERED"
        if hasattr(sp.shading, "use_scene_lights_render"):
            sp.shading.use_scene_lights_render = True
        if hasattr(sp.shading, "use_scene_world_render"):
            sp.shading.use_scene_world_render = True
        r3d = sp.region_3d
        if r3d:
            r3d.view_perspective = "PERSP"
            r3d.lock_rotation = False
            r3d.view_location = cam_loc
            if cam_rot is not None:
                r3d.view_rotation = cam_rot
            r3d.view_distance = cam_dist
        area.tag_redraw()
        self.report({"INFO"}, "Opened standalone In-Game Preview window (WASD + RMB look)")
        return {"FINISHED"}


CLASSES = (HAMMERPP_OT_rebuild_lighting_preview, HAMMERPP_OT_open_ingame_preview_window)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
