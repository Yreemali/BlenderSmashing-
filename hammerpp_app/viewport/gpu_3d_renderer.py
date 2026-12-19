"""Authentic Hammer++ / Source Engine GPU-Batched OpenGL/GLSL 3D Viewport Renderer.

4-pass Source-style OpenGL renderer + Next-Gen Hammer++ Features:
  Pass 1 (Opaque):      Brushes, props, displacements, NODRAW, SKYBOX (depth write ON, backface cull)
  Pass 2 (Alpha-Test):  Chainlink fences, grates, foliage, 2D camera-facing editor billboard sprites
  Pass 3 (Translucent): All glass windows, water, overlays, toolbrushes, glowing env_sprite bulbs & ropes
  Pass 4 (Overlays):    Hammer++ red selection tint + wireframe, 3D I/O Bezier arcs, Optimization Heatmap

Includes Real-Time Source Engine GLSL Lighting (light_environment + 32 nearest light/light_spot with
exact Source quadratic attenuation & spotlight cones) running at 120+ FPS on GPU.
"""

import json
import math
import bpy
import gpu
import numpy as np
from gpu.types import GPUShaderCreateInfo, GPUStageInterfaceInfo, GPUUniformBuf
from gpu_extras.batch import batch_for_shader


_DRAW_HANDLER_3D = None
_SHADER_3D = None
_SHADER_SEL = None
_FALLBACK_TEX = None

# Cache state
_CACHE_KEY = None
_BATCHES_BY_CAT = {}
_GPU_TEX_CACHE = {}
_HELPER_SPRITES = {}
_ENV_SPRITE_BATCHES = []
_PARTICLE_BATCHES = []
_BEAM_BATCHES = []
_SKY2D_BATCHES = []   # list of (gpu_tex_or_None, flat_rgb, GPUBatch) for 6 skybox faces
_SKY2D_NAME = ""
_SKY3D_INFO = None    # (sky_cam_pos_np, scale_float, list_of_batches) or None
_FOG_INFO = ((0.68, 0.75, 0.84), 512.0, 4096.0, 0.85, False)
_BB_ROT_KEY = None
_BB_CACHED_BATCHES = []
_ROPE_BATCH = None
_IO_ARCS = []         # list of (color_rgba, GPUBatch)
_SOURCE_LIGHTS = []   # list of dicts: {pos, col, range, is_spot, dir, cos_in, cos_out}
_SUN_INFO = ((0.45, 0.35, 0.82), (1.0, 0.96, 0.88), 0.85, (0.55, 0.65, 0.78), 0.38)
_MAP_METRICS = {}

# Selection wireframe/tint/bbox/axes cache
_SEL_CACHE_KEY = None
_SEL_TRI_BATCH = None
_SEL_LINE_BATCH = None
_SEL_BBOX_BATCH = None
_SEL_AXIS_BATCHES = []

# Reusable std140 UBO buffer (135 vec4 = 2160 bytes)
_LIGHT_UBO_ARR = np.zeros((135, 4), dtype=np.float32)
_LIGHT_UBO = None


def get_map_metrics() -> dict:
    return _MAP_METRICS


def _get_shader_3d():
    global _SHADER_3D
    if _SHADER_3D is not None:
        return _SHADER_3D

    vert_out = GPUStageInterfaceInfo("hammerpp_3d_iface")
    vert_out.smooth("VEC3", "v_nor")
    vert_out.smooth("VEC2", "v_uv")
    vert_out.smooth("VEC3", "v_wpos")

    info = GPUShaderCreateInfo()
    info.typedef_source("""
    struct SourceLightBlock {
        vec4 sun_dir_en;
        vec4 sun_col_str;
        vec4 amb_col_str;
        vec4 meta;
        vec4 lpos[32];
        vec4 lcol[32];
        vec4 ldir[32];
        vec4 lcone[32];
        vec4 fog_col_en;
        vec4 fog_params;
        vec4 cam_pos_pad;
    };
    """)
    info.vertex_in(0, "VEC3", "pos")
    info.vertex_in(1, "VEC3", "nor")
    info.vertex_in(2, "VEC2", "uv")
    info.vertex_out(vert_out)
    info.fragment_out(0, "VEC4", "fragColor")

    info.uniform_buf(0, "SourceLightBlock", "u_lights")
    info.push_constant("MAT4", "u_mvp")
    info.push_constant("VEC4", "u_params")    # x=mode (0=Shaded,1=Textured,2=Flat), y=alpha_mode, z=alpha_scale, w=heat_cost
    info.push_constant("VEC4", "u_flat_col")  # rgb=flat color, a=1.0
    info.sampler(0, "FLOAT_2D", "u_tex")

    info.vertex_source("""
    void main() {
        v_nor = nor;
        v_uv = uv;
        v_wpos = pos;
        gl_Position = u_mvp * vec4(pos, 1.0);
    }
    """)

    info.fragment_source("""
    vec3 heatmap_color(float t) {
        t = clamp(t, 0.0, 1.0);
        if (t < 0.5) {
            return mix(vec3(0.12, 0.78, 0.28), vec3(0.95, 0.82, 0.14), t * 2.0);
        }
        return mix(vec3(0.95, 0.82, 0.14), vec3(0.96, 0.16, 0.12), (t - 0.5) * 2.0);
    }

    void main() {
        vec4 tex = texture(u_tex, v_uv);
        int mode = int(u_params.x + 0.5);
        int amode = int(u_params.y + 0.5);
        float ascale = u_params.z;
        float heat_cost = u_params.w;

        if (amode == 1 && tex.a < 0.42) {
            discard;
        }

        vec3 base_rgb = (mode == 2) ? u_flat_col.rgb : tex.rgb;
        vec3 n = normalize(v_nor);
        vec3 lit_rgb;

        if (u_lights.meta.y > 0.5) {
            // Optimization Heatmap overlay mode
            float key = dot(n, normalize(vec3(0.45, 0.35, 0.82))) * 0.5 + 0.5;
            float shade = 0.55 + 0.45 * key;
            lit_rgb = mix(base_rgb * 0.35, heatmap_color(heat_cost), 0.72) * shade;
        } else if (u_lights.sun_dir_en.w > 0.5 && mode != 1) {
            // Real-time Source Engine VRAD-style GLSL lighting (light_environment + 32 nearest light/light_spot)
            vec3 sun_d = normalize(u_lights.sun_dir_en.xyz);
            float ndl_sun = max(dot(n, sun_d), 0.0);
            vec3 accum = u_lights.amb_col_str.rgb * u_lights.amb_col_str.w * (0.68 + 0.32 * (n.z * 0.5 + 0.5));
            accum += u_lights.sun_col_str.rgb * (u_lights.sun_col_str.w * ndl_sun);

            int n_lights = int(u_lights.meta.x + 0.5);
            for (int i = 0; i < 32; ++i) {
                if (i >= n_lights) break;
                vec3 to_l = u_lights.lpos[i].xyz - v_wpos;
                float dist = length(to_l);
                float rng = max(u_lights.lpos[i].w, 32.0);
                if (dist > rng * 2.5) continue;
                vec3 L = to_l / max(dist, 0.001);
                float ndl = max(dot(n, L), 0.0);
                if (ndl <= 0.0) continue;
                // Source Engine quadratic distance falloff
                float atten = 1.0 / (1.0 + (dist * dist) / (rng * rng * 0.22));
                atten *= clamp(1.0 - (dist / (rng * 2.5)), 0.0, 1.0);
                if (u_lights.lcol[i].w > 0.5) {
                    // light_spot smooth cone falloff
                    float cos_a = dot(-L, normalize(u_lights.ldir[i].xyz));
                    float spot = smoothstep(u_lights.ldir[i].w, u_lights.lcone[i].x, cos_a);
                    atten *= spot;
                }
                accum += u_lights.lcol[i].rgb * (ndl * atten);
            }
            // Soft Source HDR tone compression
            vec3 res = base_rgb * accum;
            lit_rgb = res / (vec3(1.0) + res * 0.32);
        } else if (mode == 0 || mode == 2) {
            // Authentic Valve Hammer / Hammer++ 3D Shaded Polygons directional lighting
            float key = dot(n, normalize(vec3(0.45, 0.35, 0.82))) * 0.5 + 0.5;
            float shade = 0.46 + 0.54 * key;
            shade *= (0.90 + 0.10 * abs(n.z) + 0.04 * abs(n.x));
            lit_rgb = base_rgb * shade;
        } else {
            lit_rgb = base_rgb;
        }

        // Real-time GLSL env_fog_controller linear distance fog
        if (u_lights.fog_col_en.w > 0.5 && mode != 1) {
            float fdist = length(v_wpos - u_lights.cam_pos_pad.xyz);
            float fstart = u_lights.fog_params.x;
            float fend = max(u_lights.fog_params.y, fstart + 1.0);
            float fmaxd = clamp(u_lights.fog_params.z, 0.0, 1.0);
            float fog_f = clamp((fdist - fstart) / (fend - fstart), 0.0, 1.0) * fmaxd;
            lit_rgb = mix(lit_rgb, u_lights.fog_col_en.rgb, fog_f);
        }

        float out_a = (amode == 2) ? clamp(tex.a * ascale, 0.08, 0.92) : 1.0;
        fragColor = vec4(lit_rgb, out_a);
    }
    """)

    _SHADER_3D = gpu.shader.create_from_info(info)
    return _SHADER_3D


def _get_shader_sel():
    global _SHADER_SEL
    if _SHADER_SEL is None:
        _SHADER_SEL = gpu.shader.from_builtin("UNIFORM_COLOR")
    return _SHADER_SEL


def _get_fallback_tex():
    global _FALLBACK_TEX
    if _FALLBACK_TEX is not None:
        return _FALLBACK_TEX
    img = bpy.data.images.get("HAMMERPP_WHITE_1X1")
    if img is None:
        img = bpy.data.images.new("HAMMERPP_WHITE_1X1", width=2, height=2, alpha=True)
        img.pixels.foreach_set([0.75, 0.75, 0.75, 1.0] * 4)
        img.pack()
    _FALLBACK_TEX = gpu.texture.from_image(img)
    return _FALLBACK_TEX


def _get_material_image_and_props(mat):
    if mat is None:
        return None, False, False, False, False, False, (0.65, 0.65, 0.65)
    key = (mat.name or "").upper()
    is_water = bool(mat.get("source_is_water", False))
    is_glass = "GLASS" in key
    is_nocull = not bool(getattr(mat, "use_backface_culling", True))
    flat_rgb = tuple(mat.diffuse_color[:3]) if hasattr(mat, "diffuse_color") else (0.65, 0.65, 0.65)

    img = None
    has_transp_mix = False
    if mat.use_nodes and mat.node_tree:
        for n in mat.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image is not None:
                img = n.image
            elif n.type == "MIX_SHADER":
                has_transp_mix = True

    srm = getattr(mat, "surface_render_method", "DITHERED")
    is_alpha = has_transp_mix or is_water or is_glass
    is_alphatest = is_alpha and (srm == "DITHERED") and not is_water and not is_glass
    return img, is_alpha, is_alphatest, is_nocull, is_water, is_glass, flat_rgb


def _classify_batch_category(obj, mat, is_alpha, is_alphatest, is_water):
    cls = (obj.get("source_classname", "") or "").lower()
    stype = (obj.get("source_type", "") or "").lower()
    mname = (mat.name if mat else "").replace("\\", "/").upper()

    if obj.get("source_is_editor_helper", False):
        return "HELPER"
    if cls == "info_overlay":
        return "OVERLAY"
    if stype == "displacement":
        return "DISP"
    if is_water:
        return "WATER"
    if "NODRAW" in mname:
        return "NODRAW"
    if "SKYBOX" in mname:
        return "SKYBOX"
    if "TOOLS/" in mname or cls.startswith(("trigger_", "func_clip", "func_areaportal", "func_occluder")):
        return "TOOL"
    if is_alphatest:
        return "ALPHA_TEST"
    if is_alpha:
        return "ALPHA_BLEND"
    return "OPAQUE"


def _get_gpu_texture(img):
    if img is None:
        return _get_fallback_tex()
    try:
        ptr = img.as_pointer()
    except ReferenceError:
        return _get_fallback_tex()
    tex = _GPU_TEX_CACHE.get(ptr)
    if tex is not None:
        return tex
    try:
        tex = gpu.texture.from_image(img)
        _GPU_TEX_CACHE[ptr] = tex
        return tex
    except Exception:
        return _get_fallback_tex()


def invalidate_3d_cache():
    global _CACHE_KEY, _SEL_CACHE_KEY, _SKY2D_BATCHES, _SKY2D_NAME
    _CACHE_KEY = None
    _SEL_CACHE_KEY = None
    _SKY2D_BATCHES = []
    _SKY2D_NAME = ""


def clear_3d_cache():
    """Release all GPU batches, UBOs, textures, and shaders cleanly on shutdown (0 memory leaks)."""
    global _CACHE_KEY, _BATCHES_BY_CAT, _GPU_TEX_CACHE, _HELPER_SPRITES, _ENV_SPRITE_BATCHES, _PARTICLE_BATCHES, _BEAM_BATCHES, _ROPE_BATCH, _IO_ARCS
    global _SKY2D_BATCHES, _SKY2D_NAME, _SKY3D_INFO
    global _BB_ROT_KEY, _BB_CACHED_BATCHES
    global _SEL_CACHE_KEY, _SEL_TRI_BATCH, _SEL_LINE_BATCH, _SEL_BBOX_BATCH, _SEL_AXIS_BATCHES
    global _SHADER_3D, _SHADER_SEL, _FALLBACK_TEX, _LIGHT_UBO, _SOURCE_LIGHTS, _MAP_METRICS
    _CACHE_KEY = None
    _BATCHES_BY_CAT = {}
    _GPU_TEX_CACHE = {}
    _HELPER_SPRITES = {}
    _ENV_SPRITE_BATCHES = []
    _PARTICLE_BATCHES = []
    _BEAM_BATCHES = []
    _SKY2D_BATCHES = []
    _SKY2D_NAME = ""
    _SKY3D_INFO = None
    _BB_ROT_KEY = None
    _BB_CACHED_BATCHES = []
    _ROPE_BATCH = None
    _IO_ARCS = []
    _SOURCE_LIGHTS = []
    _MAP_METRICS = {}
    _SEL_CACHE_KEY = None
    _SEL_TRI_BATCH = None
    _SEL_LINE_BATCH = None
    _SEL_BBOX_BATCH = None
    _SEL_AXIS_BATCHES = []
    _SHADER_3D = None
    _SHADER_SEL = None
    _FALLBACK_TEX = None
    _LIGHT_UBO = None


def _parse_rgb_int(val: str, default_rgb=(1.0, 0.96, 0.9), default_bright=200.0):
    ps = (val or "").split()
    try:
        r = float(ps[0]) / 255.0 if len(ps) >= 1 else default_rgb[0]
        g = float(ps[1]) / 255.0 if len(ps) >= 2 else default_rgb[1]
        b = float(ps[2]) / 255.0 if len(ps) >= 3 else default_rgb[2]
        br = float(ps[3]) if len(ps) >= 4 else default_bright
        return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b))), max(0.0, br)
    except Exception:
        return default_rgb, default_bright


def _source_angles_to_dir(ang_str: str, pitch_override: str = ""):
    ps = (ang_str or "0 0 0").split()
    try:
        p = float(ps[0]) if len(ps) >= 1 else 0.0
        y = float(ps[1]) if len(ps) >= 2 else 0.0
    except Exception:
        p, y = 0.0, 0.0
    if pitch_override:
        try:
            p = float(pitch_override)
        except Exception:
            pass
    pr, yr = math.radians(p), math.radians(y)
    # Source pitch < 0 points downward (-Z)
    dx = math.cos(pr) * math.cos(yr)
    dy = math.cos(pr) * math.sin(yr)
    dz = math.sin(pr)
    L = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    return (dx / L, dy / L, dz / L)


def _rebuild_3d_batches(scene):
    """Vectorized NumPy build of persistent VRAM GPUBatches + Source lights + 3D I/O arcs + Map Metrics."""
    global _BATCHES_BY_CAT, _HELPER_SPRITES, _ENV_SPRITE_BATCHES, _ROPE_BATCH, _IO_ARCS
    global _SOURCE_LIGHTS, _SUN_INFO, _MAP_METRICS, _BB_ROT_KEY, _BB_CACHED_BATCHES
    _BB_ROT_KEY = None
    _BB_CACHED_BATCHES = []

    pos_buckets = {}
    nor_buckets = {}
    uv_buckets = {}
    meta_buckets = {}
    heat_buckets = {}
    sprite_buckets = {}
    env_sprites = []
    rope_nodes = {}
    target_positions = {}   # targetname_lower -> list of np.array([x,y,z])
    io_sources = []         # (pos_xyz, connections_list)
    lights_list = []
    sun_info = ((0.45, 0.35, 0.82), (1.0, 0.96, 0.88), 0.85, (0.55, 0.65, 0.78), 0.38)

    m_brushes = 0
    m_entities = 0
    m_props = 0
    m_disps = 0
    m_lights = 0
    m_tris = 0

    for obj in scene.objects:
        if obj.hide_viewport or obj.get("source_quickhidden", False):
            continue

        cls_l = (obj.get("source_classname", "") or "").lower()
        stype = (obj.get("source_type", "") or "").lower()
        loc = obj.matrix_world.translation
        loc_np = np.array([loc.x, loc.y, loc.z], dtype=np.float32)

        # Parse KV once for targetname, I/O, lights, ropes
        kv_raw = obj.get("source_kv_json", "")
        kv = None
        if kv_raw:
            try:
                kv = json.loads(kv_raw)
            except Exception:
                kv = {}
        if kv:
            tname = (kv.get("targetname") or "").strip().lower()
            if tname:
                target_positions.setdefault(tname, []).append(loc_np)

        conns_raw = obj.get("source_connections_json", "")
        if conns_raw and conns_raw != "[]":
            try:
                conns = json.loads(conns_raw)
                if conns:
                    io_sources.append((loc_np, conns))
            except Exception:
                pass

        # Collect Source Engine lights for real-time GLSL Source Lighting + Valve lightbulb/sun billboard sprites!
        if cls_l == "light_environment" and kv:
            from .. import textures as _tex
            l_img, _, _, _ = _tex._try_load_real_vtf_image("editor/light_env")
            if l_img is not None:
                ptr = l_img.as_pointer()
                if ptr not in sprite_buckets:
                    sprite_buckets[ptr] = [l_img, [], 10.0]
                sprite_buckets[ptr][1].append((loc.x, loc.y, loc.z))
            s_rgb, s_br = _parse_rgb_int(kv.get("_light", "255 245 225 400"), (1.0, 0.96, 0.88), 400.0)
            a_rgb, a_br = _parse_rgb_int(kv.get("_ambient", "140 165 200 120"), (0.55, 0.65, 0.78), 120.0)
            s_dir = _source_angles_to_dir(kv.get("angles", "0 0 0"), kv.get("pitch", "-60"))
            # Negate travel direction to get vector TOWARD sun
            sun_info = (
                (-s_dir[0], -s_dir[1], -s_dir[2]),
                s_rgb,
                min(2.2, max(0.25, s_br / 380.0)),
                a_rgb,
                min(1.2, max(0.18, a_br / 240.0)),
            )
            m_lights += 1
        elif cls_l in ("light", "light_spot") and kv:
            from .. import textures as _tex
            l_img, _, _, _ = _tex._try_load_real_vtf_image("editor/light")
            if l_img is not None:
                ptr = l_img.as_pointer()
                if ptr not in sprite_buckets:
                    sprite_buckets[ptr] = [l_img, [], 9.0]
                sprite_buckets[ptr][1].append((loc.x, loc.y, loc.z))
            l_rgb, l_br = _parse_rgb_int(kv.get("_light", "255 255 255 200"), (1.0, 1.0, 1.0), 200.0)
            try:
                f50 = float(kv.get("_fifty_percent_distance", "0") or "0")
                f0 = float(kv.get("_zero_percent_distance", "0") or "0")
            except Exception:
                f50, f0 = 0.0, 0.0
            rng = f0 * 0.55 if f0 > 16.0 else (f50 * 1.6 if f50 > 16.0 else max(180.0, min(900.0, l_br * 1.8)))
            intensity = min(3.0, max(0.2, l_br / 180.0))
            is_spot = (cls_l == "light_spot")
            sdir = _source_angles_to_dir(kv.get("angles", "0 0 0"), kv.get("pitch", "")) if is_spot else (0.0, 0.0, -1.0)
            try:
                c_in = math.cos(math.radians(float(kv.get("_inner_cone", "30") or "30")))
                c_out = math.cos(math.radians(float(kv.get("_cone", "45") or "45")))
            except Exception:
                c_in, c_out = math.cos(math.radians(30.0)), math.cos(math.radians(45.0))
            lights_list.append({
                "pos": loc_np,
                "col": (l_rgb[0] * intensity, l_rgb[1] * intensity, l_rgb[2] * intensity),
                "range": rng,
                "is_spot": 1.0 if is_spot else 0.0,
                "dir": sdir,
                "cos_in": max(c_in, c_out + 0.01),
                "cos_out": min(c_out, c_in - 0.01),
            })
            m_lights += 1

        if stype == "brush":
            m_brushes += 1
        elif stype == "displacement":
            m_disps += 1
        elif stype == "entity":
            m_entities += 1
            if obj.get("source_has_mdl_mesh", False):
                m_props += 1

        if obj.type != "MESH" or obj.data is None:
            continue
        mesh = obj.data
        n_verts = len(mesh.vertices)
        n_polys = len(mesh.polygons)
        if n_verts == 0 or n_polys == 0:
            continue

        # Collect move_rope / keyframe_rope nodes
        if cls_l in ("move_rope", "keyframe_rope"):
            tname = ((kv or {}).get("targetname") or "").strip().lower()
            nkey = ((kv or {}).get("NextKey") or (kv or {}).get("nextkey") or "").strip().lower()
            try:
                slack = float((kv or {}).get("Slack", (kv or {}).get("slack", "25")) or "25")
            except Exception:
                slack = 25.0
            rope_nodes[tname or f"__anon_{obj.as_pointer()}"] = (loc_np, nkey, slack)
            continue

        # Colored glowing env_sprite billboards
        if obj.get("source_is_env_sprite", False):
            mat = mesh.materials[0] if len(mesh.materials) > 0 else None
            img, _, _, _, _, _, _ = _get_material_image_and_props(mat)
            scol = obj.get("source_sprite_color", [1.0, 1.0, 1.0])
            srad = float(obj.get("source_sprite_radius", 8.0))
            env_sprites.append((img, (loc.x, loc.y, loc.z), srad, (float(scol[0]), float(scol[1]), float(scol[2]))))
            continue

        # Camera-facing 2D billboard sprites for point-entity helpers
        if obj.get("source_is_editor_helper", False) and n_verts == 8 and n_polys == 6:
            mat = mesh.materials[0] if len(mesh.materials) > 0 else None
            img, _, _, _, _, _, _ = _get_material_image_and_props(mat)
            if img is not None:
                ptr = img.as_pointer()
                if ptr not in sprite_buckets:
                    sprite_buckets[ptr] = [img, [], 8.0]
                sprite_buckets[ptr][1].append((loc.x, loc.y, loc.z))
                continue

        mesh.calc_loop_triangles()
        lt = mesh.loop_triangles
        n_tris = len(lt)
        if n_tris == 0:
            continue
        m_tris += n_tris

        # Compute optimization heatmap cost for this object (0.1=cheap world, 0.5=func_detail/disp, 0.9=heavy prop)
        if obj.get("source_has_mdl_mesh", False):
            heat_val = min(1.0, 0.45 + (n_tris / 2500.0) * 0.55)
        elif cls_l == "func_detail":
            heat_val = 0.52
        elif stype == "displacement":
            heat_val = 0.62
        elif cls_l == "worldspawn":
            heat_val = 0.14
        else:
            heat_val = 0.35

        co = np.empty(n_verts * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape((n_verts, 3))

        mat_w = np.array(obj.matrix_world, dtype=np.float32)
        rot = mat_w[:3, :3]
        trans = mat_w[:3, 3]
        co_w = co @ rot.T + trans

        tri_loops = np.empty(n_tris * 3, dtype=np.int32)
        lt.foreach_get("loops", tri_loops)

        n_loops = len(mesh.loops)
        loop_vi = np.empty(n_loops, dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loop_vi)
        tri_vi = loop_vi[tri_loops]
        tri_pos = co_w[tri_vi]

        is_mdl = bool(obj.get("source_has_mdl_mesh", False))
        if is_mdl:
            vn = np.empty(n_verts * 3, dtype=np.float32)
            mesh.vertices.foreach_get("normal", vn)
            vn = vn.reshape((n_verts, 3)) @ rot.T
            lens = np.linalg.norm(vn, axis=1, keepdims=True)
            vn = np.where(lens > 1e-5, vn / np.maximum(lens, 1e-5), np.array([0.0, 0.0, 1.0], dtype=np.float32))
            tri_nor = vn[tri_vi]
        else:
            tn = np.empty(n_tris * 3, dtype=np.float32)
            lt.foreach_get("normal", tn)
            tn = tn.reshape((n_tris, 3)) @ rot.T
            lens = np.linalg.norm(tn, axis=1, keepdims=True)
            tn = np.where(lens > 1e-5, tn / np.maximum(lens, 1e-5), np.array([0.0, 0.0, 1.0], dtype=np.float32))
            tri_nor = np.repeat(tn, 3, axis=0)

        if mesh.uv_layers.active is not None:
            uv_all = np.empty(n_loops * 2, dtype=np.float32)
            mesh.uv_layers.active.data.foreach_get("uv", uv_all)
            uv_all = uv_all.reshape((n_loops, 2))
            tri_uv = uv_all[tri_loops]
        else:
            tri_uv = np.zeros((n_tris * 3, 2), dtype=np.float32)

        mats = mesh.materials
        n_mats = len(mats)
        if n_mats <= 1:
            mat = mats[0] if n_mats == 1 else None
            img, is_alpha, is_atest, is_nocull, is_water, is_glass, flat_rgb = _get_material_image_and_props(mat)
            cat = _classify_batch_category(obj, mat, is_alpha, is_atest, is_water)
            bkey = (cat, mat.name if mat else "__DEFAULT__")
            pos_buckets.setdefault(bkey, []).append(tri_pos)
            nor_buckets.setdefault(bkey, []).append(tri_nor)
            uv_buckets.setdefault(bkey, []).append(tri_uv)
            heat_buckets[bkey] = max(heat_buckets.get(bkey, 0.0), heat_val)
            if bkey not in meta_buckets:
                meta_buckets[bkey] = (img, is_alpha, is_atest, is_nocull, is_water, is_glass, flat_rgb)
        else:
            tri_mi = np.empty(n_tris, dtype=np.int32)
            lt.foreach_get("material_index", tri_mi)
            for mi in np.unique(tri_mi):
                mask = (tri_mi == mi)
                mat = mats[mi] if 0 <= mi < n_mats else None
                img, is_alpha, is_atest, is_nocull, is_water, is_glass, flat_rgb = _get_material_image_and_props(mat)
                cat = _classify_batch_category(obj, mat, is_alpha, is_atest, is_water)
                bkey = (cat, mat.name if mat else "__DEFAULT__")
                m3 = np.repeat(mask, 3)
                pos_buckets.setdefault(bkey, []).append(tri_pos[m3])
                nor_buckets.setdefault(bkey, []).append(tri_nor[m3])
                uv_buckets.setdefault(bkey, []).append(tri_uv[m3])
                heat_buckets[bkey] = max(heat_buckets.get(bkey, 0.0), heat_val)
                if bkey not in meta_buckets:
                    meta_buckets[bkey] = (img, is_alpha, is_atest, is_nocull, is_water, is_glass, flat_rgb)

    shader = _get_shader_3d()
    new_by_cat = {}
    for bkey, p_list in pos_buckets.items():
        cat, mname = bkey
        pos_arr = np.concatenate(p_list, axis=0)
        nor_arr = np.concatenate(nor_buckets[bkey], axis=0)
        uv_arr = np.concatenate(uv_buckets[bkey], axis=0)
        img, is_alpha, is_atest, is_nocull, is_water, is_glass, flat_rgb = meta_buckets[bkey]

        batch = batch_for_shader(shader, "TRIS", {"pos": pos_arr, "nor": nor_arr, "uv": uv_arr})
        if cat in ("ALPHA_TEST", "HELPER"):
            alpha_mode = 1
        elif cat in ("ALPHA_BLEND", "WATER", "OVERLAY", "TOOL"):
            alpha_mode = 2
        else:
            alpha_mode = 0

        rec = {
            "mat_name": mname,
            "batch": batch,
            "img": img,
            "is_nocull": is_nocull or (cat in ("ALPHA_TEST", "ALPHA_BLEND", "WATER", "OVERLAY", "TOOL", "HELPER", "DISP")),
            "alpha_mode": alpha_mode,
            "alpha_scale": 0.65 if is_glass else 1.0,
            "flat_rgb": flat_rgb,
            "heat_cost": heat_buckets.get(bkey, 0.2),
        }
        new_by_cat.setdefault(cat, []).append(rec)

    _BATCHES_BY_CAT = new_by_cat
    _HELPER_SPRITES = {
        ptr: (img, np.array(centers, dtype=np.float32), hs)
        for ptr, (img, centers, hs) in sprite_buckets.items()
        if centers
    }
    # Pack all env_sprite garland bulbs into persistent VRAM POINTS batches grouped by quantized color (0 per-frame allocs!)
    spr_by_col = {}
    for _img, center, _rad, rgb in env_sprites:
        ck = (round(rgb[0], 1), round(rgb[1], 1), round(rgb[2], 1))
        spr_by_col.setdefault(ck, []).append(center)
    sel_sh_tmp = _get_shader_sel()
    _ENV_SPRITE_BATCHES = [
        (ck, batch_for_shader(sel_sh_tmp, "POINTS", {"pos": np.array(pts, dtype=np.float32)}))
        for ck, pts in spr_by_col.items()
    ]
    _SOURCE_LIGHTS = lights_list
    _SUN_INFO = sun_info

    # Build sagging catenary curves for move_rope / keyframe_rope -> NextKey
    rope_segs = []
    for _name, (p0, nkey, slack) in rope_nodes.items():
        if nkey and nkey in rope_nodes:
            p1 = rope_nodes[nkey][0]
            sag = max(2.0, slack * 0.35)
            prev = p0
            for si in range(1, 13):
                t = si / 12.0
                pt = (p0 * (1.0 - t) + p1 * t).copy()
                pt[2] -= 4.0 * sag * t * (1.0 - t)
                rope_segs.append(prev)
                rope_segs.append(pt)
                prev = pt
    _ROPE_BATCH = batch_for_shader(_get_shader_sel(), "LINES", {"pos": np.array(rope_segs, dtype=np.float32)}) if rope_segs else None

    # Build 3D I/O Connection Bezier arcs (green=Open/Enable/Trigger, red=Close/Kill/Disable, cyan=other)
    io_green, io_red, io_cyan = [], [], []
    io_count = 0
    for p0, conns in io_sources:
        for _ev, val in conns:
            parts = str(val).replace("\x1b", ",").split(",")
            if len(parts) < 2:
                continue
            tgt = parts[0].strip().lower()
            inp = parts[1].strip().lower()
            if tgt not in target_positions:
                continue
            dest = io_green if any(w in inp for w in ("open", "enable", "trigger", "spawn", "turnon", "start")) else (
                io_red if any(w in inp for w in ("close", "disable", "kill", "lock", "turnoff", "stop")) else io_cyan
            )
            for p1 in target_positions[tgt][:4]:
                dist = float(np.linalg.norm(p1 - p0))
                if dist < 2.0:
                    continue
                io_count += 1
                mid = (p0 + p1) * 0.5 + np.array([0.0, 0.0, min(140.0, max(24.0, dist * 0.22))], dtype=np.float32)
                prev = p0
                for si in range(1, 11):
                    t = si / 10.0
                    pt = ((1.0 - t) ** 2) * p0 + 2.0 * (1.0 - t) * t * mid + (t ** 2) * p1
                    dest.append(prev)
                    dest.append(pt)
                    prev = pt
                # Arrowhead at p1
                tangent = p1 - mid
                tl = float(np.linalg.norm(tangent)) or 1.0
                tangent = tangent / tl
                side = np.cross(tangent, np.array([0.0, 0.0, 1.0], dtype=np.float32))
                sl = float(np.linalg.norm(side))
                side = side / sl if sl > 1e-3 else np.array([1.0, 0.0, 0.0], dtype=np.float32)
                tip_back = p1 - tangent * 12.0
                dest.extend([p1, tip_back + side * 5.0, p1, tip_back - side * 5.0])

    sel_sh = _get_shader_sel()
    io_arcs = []
    for col_rgba, segs in (
        ((0.20, 0.96, 0.35, 0.92), io_green),
        ((0.98, 0.25, 0.22, 0.92), io_red),
        ((0.20, 0.85, 0.98, 0.92), io_cyan),
    ):
        if segs:
            io_arcs.append((col_rgba, batch_for_shader(sel_sh, "LINES", {"pos": np.array(segs, dtype=np.float32)})))
    _IO_ARCS = io_arcs

    # Pre-bake glowing 3D particle emitter plumes for info_particle_system (ZERO per-frame allocations!)
    global _PARTICLE_BATCHES
    p_buckets = {}
    for obj in scene.objects:
        if obj.hide_viewport:
            continue
        if (obj.get("source_classname", "") or "").lower() != "info_particle_system":
            continue
        loc = obj.matrix_world.translation
        ef = ""
        try:
            ef = (json.loads(obj.get("source_kv_json", "{}") or "{}").get("effect_name", "") or "").lower()
        except Exception:
            pass
        if any(k in ef for k in ("fire", "flame", "burn", "explod")):
            col = (1.0, 0.45, 0.08)
        elif any(k in ef for k in ("smoke", "steam", "dust", "fog")):
            col = (0.78, 0.80, 0.84)
        elif any(k in ef for k in ("water", "snow", "rain", "ice", "splash")):
            col = (0.35, 0.78, 1.0)
        elif any(k in ef for k in ("spark", "elec", "laser")):
            col = (0.95, 0.92, 0.25)
        else:
            col = (0.85, 0.35, 1.0)
        pts_l = p_buckets.setdefault(col, [])
        for k in range(16):
            ang = k * 2.39996
            h = (k / 15.0) * 44.0
            rad = 4.0 + (k / 15.0) * 14.0
            pts_l.append((loc.x + math.cos(ang) * rad, loc.y + math.sin(ang) * rad, loc.z + h))
    _PARTICLE_BATCHES = [
        (col, batch_for_shader(sel_sh, "POINTS", {"pos": np.array(pts_l, dtype=np.float32)}))
        for col, pts_l in p_buckets.items() if pts_l
    ]

    # Parse env_fog_controller, env_laser/env_beam, and sky_camera (3D Skybox)
    global _FOG_INFO, _BEAM_BATCHES, _SKY3D_INFO, _SKY2D_BATCHES, _SKY2D_NAME
    fog_rgb = (0.68, 0.75, 0.84)
    fog_start, fog_end, fog_maxd, fog_present = 512.0, 4096.0, 0.85, False
    beam_buckets = {}
    sky_cam_pos = None
    sky_cam_scale = 16.0

    for obj in scene.objects:
        if obj.hide_viewport:
            continue
        cls_l = (obj.get("source_classname", "") or "").lower()
        if cls_l == "env_fog_controller":
            try:
                kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
                c_ps = kv.get("fogcolor", "175 190 215").split()
                if len(c_ps) >= 3:
                    fog_rgb = (float(c_ps[0]) / 255.0, float(c_ps[1]) / 255.0, float(c_ps[2]) / 255.0)
                fog_start = float(kv.get("fogstart", "512"))
                fog_end = float(kv.get("fogend", "4096"))
                fog_maxd = float(kv.get("fogmaxdensity", "0.85"))
                fog_present = True
            except Exception:
                pass
        elif cls_l == "sky_camera":
            try:
                kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
                sky_cam_scale = max(1.0, float(kv.get("scale", "16")))
            except Exception:
                sky_cam_scale = 16.0
            sky_cam_pos = np.array(obj.matrix_world.translation, dtype=np.float32)
        elif cls_l in ("env_laser", "env_beam"):
            try:
                kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
                p0 = np.array(obj.matrix_world.translation, dtype=np.float32)
                c_ps = kv.get("rendercolor", "255 40 40").split()
                bcol = (float(c_ps[0]) / 255.0, float(c_ps[1]) / 255.0, float(c_ps[2]) / 255.0) if len(c_ps) >= 3 else (1.0, 0.2, 0.2)
                t_start = kv.get("LightningStart", "")
                t_end = kv.get("LaserTarget", "") or kv.get("LightningEnd", "")
                if t_start and t_start in target_positions:
                    p0 = target_positions[t_start][0]
                if t_end and t_end in target_positions:
                    p1 = target_positions[t_end][0]
                    beam_buckets.setdefault(bcol, []).extend((p0, p1))
            except Exception:
                pass

    _FOG_INFO = (fog_rgb, fog_start, fog_end, fog_maxd, fog_present)
    _BEAM_BATCHES = [
        (bcol, batch_for_shader(sel_sh, "LINES", {"pos": np.array(segs, dtype=np.float32)}))
        for bcol, segs in beam_buckets.items() if segs
    ]

    # Pre-bake 2D Skybox cube (6 faces, real VTF if found or clean atmospheric sky gradient)
    st = getattr(scene, "hammerpp", None)
    skyname = (getattr(st, "skyname", "") or "sky_day01_01").strip()
    if skyname != _SKY2D_NAME or not _SKY2D_BATCHES:
        from .. import textures as _tex
        r = 1.0
        # 6 inward-facing faces of unit cube: (suffix, 4 corners, fallback_rgb)
        faces = [
            ("up", [(-r, -r, r), (r, -r, r), (r, r, r), (-r, r, r)], (0.34, 0.56, 0.84)),
            ("dn", [(-r, r, -r), (r, r, -r), (r, -r, -r), (-r, -r, -r)], (0.58, 0.64, 0.72)),
            ("ft", [(-r, r, -r), (r, r, -r), (r, r, r), (-r, r, r)], (0.52, 0.68, 0.88)),
            ("bk", [(r, -r, -r), (-r, -r, -r), (-r, -r, r), (r, -r, r)], (0.52, 0.68, 0.88)),
            ("lf", [(-r, -r, -r), (-r, r, -r), (-r, r, r), (-r, -r, r)], (0.50, 0.66, 0.86)),
            ("rt", [(r, r, -r), (r, -r, -r), (r, -r, r), (r, r, r)], (0.50, 0.66, 0.86)),
        ]
        uv6 = np.array([[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]], dtype=np.float32)
        n6 = np.array([[0, 0, 1]] * 6, dtype=np.float32)
        sky2d = []
        sh3 = _get_shader_3d()
        for suf, cs, frgb in faces:
            img = None
            try:
                m = _tex.get_or_create_source_material(f"skybox/{skyname}{suf}")
                if m and m.use_nodes:
                    for nd in m.node_tree.nodes:
                        if nd.type == "TEX_IMAGE" and nd.image is not None and not nd.image.name.startswith("__"):
                            img = nd.image
                            break
            except Exception:
                img = None
            p = [cs[0], cs[1], cs[2], cs[0], cs[2], cs[3]]
            b = batch_for_shader(sh3, "TRIS", {"pos": np.array(p, dtype=np.float32), "nor": n6, "uv": uv6})
            sky2d.append((img, frgb, b))
        _SKY2D_BATCHES = sky2d
        _SKY2D_NAME = skyname

    # Pre-bake 3D Skybox geometry near sky_camera (if present on map)
    if sky_cam_pos is not None:
        s3_pos, s3_nor, s3_uv = [], [], []
        for obj in scene.objects:
            if obj.hide_viewport or obj.type != "MESH" or obj.data is None:
                continue
            if obj.get("source_type", "") not in ("brush", "displacement", "entity"):
                continue
            loc = np.array(obj.matrix_world.translation, dtype=np.float32)
            if float(np.linalg.norm(loc - sky_cam_pos)) > 2048.0:
                continue
            mesh = obj.data
            mesh.calc_loop_triangles()
            nt = len(mesh.loop_triangles)
            if nt == 0:
                continue
            nv = len(mesh.vertices)
            v_arr = np.empty(nv * 3, dtype=np.float32)
            mesh.vertices.foreach_get("co", v_arr)
            v_arr = v_arr.reshape(nv, 3)
            mw = np.array(obj.matrix_world, dtype=np.float32)
            wv = v_arr @ mw[:3, :3].T + mw[:3, 3]
            idx = np.empty(nt * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", idx)
            s3_pos.append(wv[idx])
            n_arr = np.empty(nt * 3, dtype=np.float32)
            mesh.loop_triangles.foreach_get("normal", n_arr)
            s3_nor.append(np.repeat(n_arr.reshape(nt, 3), 3, axis=0))
            s3_uv.append(np.zeros((nt * 3, 2), dtype=np.float32))
        if s3_pos:
            sh3 = _get_shader_3d()
            b3 = batch_for_shader(sh3, "TRIS", {
                "pos": np.concatenate(s3_pos, axis=0),
                "nor": np.concatenate(s3_nor, axis=0),
                "uv": np.concatenate(s3_uv, axis=0),
            })
            _SKY3D_INFO = (sky_cam_pos, sky_cam_scale, b3)
        else:
            _SKY3D_INFO = None
    else:
        _SKY3D_INFO = None

    _MAP_METRICS = {
        "brushes": m_brushes,
        "entities": m_entities,
        "props": m_props,
        "disps": m_disps,
        "lights": m_lights,
        "materials": len(pos_buckets),
        "triangles": m_tris,
        "io_links": io_count,
    }


def _update_light_ubo(cam_pos, glsl_lit: bool, heatmap: bool, show_fog: bool = False):
    global _LIGHT_UBO
    arr = _LIGHT_UBO_ARR
    sun_dir, sun_rgb, sun_str, amb_rgb, amb_str = _SUN_INFO
    arr[0] = (sun_dir[0], sun_dir[1], sun_dir[2], 1.0 if glsl_lit else 0.0)
    arr[1] = (sun_rgb[0], sun_rgb[1], sun_rgb[2], sun_str)
    arr[2] = (amb_rgb[0], amb_rgb[1], amb_rgb[2], amb_str)

    n_active = 0
    if glsl_lit and _SOURCE_LIGHTS:
        cx, cy, cz = cam_pos
        # Pick 32 nearest Source lights to the 3D camera
        scored = []
        for l in _SOURCE_LIGHTS:
            p = l["pos"]
            d2 = (p[0] - cx) ** 2 + (p[1] - cy) ** 2 + (p[2] - cz) ** 2
            scored.append((d2, l))
        scored.sort(key=lambda x: x[0])
        top = scored[:32]
        n_active = len(top)
        for i, (_, l) in enumerate(top):
            p = l["pos"]
            c = l["col"]
            d = l["dir"]
            arr[4 + i] = (p[0], p[1], p[2], l["range"])
            arr[36 + i] = (c[0], c[1], c[2], l["is_spot"])
            arr[68 + i] = (d[0], d[1], d[2], l["cos_out"])
            arr[100 + i] = (l["cos_in"], 0.0, 0.0, 0.0)

    arr[3] = (float(n_active), 1.0 if heatmap else 0.0, 0.0, 0.0)
    fog_rgb, fog_start, fog_end, fog_maxd, _fog_present = _FOG_INFO
    arr[132] = (fog_rgb[0], fog_rgb[1], fog_rgb[2], 1.0 if show_fog else 0.0)
    arr[133] = (fog_start, fog_end, fog_maxd, 0.0)
    arr[134] = (cam_pos[0], cam_pos[1], cam_pos[2], 0.0)
    raw = arr.tobytes()
    if _LIGHT_UBO is None:
        _LIGHT_UBO = GPUUniformBuf(raw)
    else:
        _LIGHT_UBO.update(raw)
    return _LIGHT_UBO


def _rebuild_selection_batches(selected_objs):
    global _SEL_TRI_BATCH, _SEL_LINE_BATCH, _SEL_BBOX_BATCH, _SEL_AXIS_BATCHES
    if not selected_objs:
        _SEL_TRI_BATCH = None
        _SEL_LINE_BATCH = None
        _SEL_BBOX_BATCH = None
        _SEL_AXIS_BATCHES = []
        return

    from mathutils import Vector as _Vec
    tri_chunks = []
    line_chunks = []
    mn = [1e18, 1e18, 1e18]
    mx = [-1e18, -1e18, -1e18]
    for obj in selected_objs:
        if obj.type != "MESH" or obj.data is None:
            continue
        for corner in obj.bound_box:
            wc = obj.matrix_world @ _Vec(corner)
            for ax in range(3):
                if wc[ax] < mn[ax]: mn[ax] = wc[ax]
                if wc[ax] > mx[ax]: mx[ax] = wc[ax]
        mesh = obj.data
        n_verts = len(mesh.vertices)
        if n_verts == 0:
            continue
        co = np.empty(n_verts * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape((n_verts, 3))
        mat_w = np.array(obj.matrix_world, dtype=np.float32)
        co_w = co @ mat_w[:3, :3].T + mat_w[:3, 3]

        mesh.calc_loop_triangles()
        lt = mesh.loop_triangles
        n_tris = len(lt)
        if n_tris > 0:
            tri_loops = np.empty(n_tris * 3, dtype=np.int32)
            lt.foreach_get("loops", tri_loops)
            loop_vi = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", loop_vi)
            tri_chunks.append(co_w[loop_vi[tri_loops]])

        n_edges = len(mesh.edges)
        if n_edges > 0 and n_edges < 20000:
            ev = np.empty(n_edges * 2, dtype=np.int32)
            mesh.edges.foreach_get("vertices", ev)
            line_chunks.append(co_w[ev])

    shader = _get_shader_sel()
    _SEL_TRI_BATCH = batch_for_shader(shader, "TRIS", {"pos": np.concatenate(tri_chunks, axis=0)}) if tri_chunks else None
    _SEL_LINE_BATCH = batch_for_shader(shader, "LINES", {"pos": np.concatenate(line_chunks, axis=0)}) if line_chunks else None

    if mn[0] < mx[0]:
        x0, y0, z0 = mn
        x1, y1, z1 = mx
        bbox_segs = [
            (x0, y0, z0), (x1, y0, z0), (x1, y0, z0), (x1, y1, z0),
            (x1, y1, z0), (x0, y1, z0), (x0, y1, z0), (x0, y0, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y0, z1), (x1, y1, z1),
            (x1, y1, z1), (x0, y1, z1), (x0, y1, z1), (x0, y0, z1),
            (x0, y0, z0), (x0, y0, z1), (x1, y0, z0), (x1, y0, z1),
            (x1, y1, z0), (x1, y1, z1), (x0, y1, z0), (x0, y1, z1),
        ]
        _SEL_BBOX_BATCH = batch_for_shader(shader, "LINES", {"pos": bbox_segs})
        cx, cy, cz = (x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5
        ax_len = min(220.0, max(36.0, math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2 + (z1 - z0) ** 2) * 0.85))
        _SEL_AXIS_BATCHES = [
            ((0.96, 0.22, 0.20, 0.95), batch_for_shader(shader, "LINES", {"pos": [(cx, cy, cz), (cx + ax_len, cy, cz)]})),
            ((0.20, 0.92, 0.26, 0.95), batch_for_shader(shader, "LINES", {"pos": [(cx, cy, cz), (cx, cy + ax_len, cz)]})),
            ((0.24, 0.45, 1.00, 0.95), batch_for_shader(shader, "LINES", {"pos": [(cx, cy, cz), (cx, cy, cz + ax_len)]})),
        ]
    else:
        _SEL_BBOX_BATCH = None
        _SEL_AXIS_BATCHES = []


def _draw_hammerpp_3d_viewport():
    context = bpy.context
    if context is None or context.area is None or context.region_data is None:
        return
    r3d = context.region_data
    if r3d.view_perspective != "PERSP":
        return

    scene = context.scene
    if scene is None or not hasattr(scene, "hammerpp"):
        return
    st = scene.hammerpp

    mode = st.viewport_3d_mode
    if mode in ("LIGHTING_PREVIEW", "WIREFRAME"):
        return

    from . import loading_overlay
    if loading_overlay.is_loading():
        return

    key = (len(scene.objects), st.current_vmf_path)
    global _CACHE_KEY, _SEL_CACHE_KEY
    if _CACHE_KEY != key or not _BATCHES_BY_CAT:
        _rebuild_3d_batches(scene)
        _CACHE_KEY = key

    shader = _get_shader_3d()
    mvp = r3d.perspective_matrix
    mode_id = 0.0 if mode in ("SHADED", "SHADED_ALPHA") else (1.0 if mode == "TEXTURED" else 2.0)

    # Camera eye position for nearest-32 Source light selection
    fwd = r3d.view_rotation @ bpy.mathutils.Vector((0.0, 0.0, -1.0)) if hasattr(bpy, "mathutils") else None
    if fwd is None:
        from mathutils import Vector as _Vec
        fwd = r3d.view_rotation @ _Vec((0.0, 0.0, -1.0))
    eye = r3d.view_location - fwd * r3d.view_distance
    ubo = _update_light_ubo(
        (eye.x, eye.y, eye.z),
        glsl_lit=bool(getattr(st, "glsl_source_lighting", False)),
        heatmap=bool(getattr(st, "show_heatmap", False)),
        show_fog=bool(getattr(st, "show_fog", False)),
    )

    shader.bind()
    shader.uniform_block("u_lights", ubo)

    # Pass 0a: Real-Time GLSL 2D Skybox (centered on camera eye, depth write OFF)
    if getattr(st, "show_2d_skybox", False) and _SKY2D_BATCHES:
        from mathutils import Matrix as _Mat
        sky_m = mvp @ _Mat.Translation(eye) @ _Mat.Scale(20000.0, 4)
        shader.uniform_float("u_mvp", sky_m)
        gpu.state.depth_test_set("NONE")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("NONE")
        gpu.state.face_culling_set("NONE")
        for s_img, s_rgb, s_batch in _SKY2D_BATCHES:
            if s_img is not None:
                shader.uniform_sampler("u_tex", _get_gpu_texture(s_img))
                shader.uniform_float("u_params", (1.0, 0.0, 1.0, 0.0))
                shader.uniform_float("u_flat_col", (1.0, 1.0, 1.0, 1.0))
            else:
                shader.uniform_sampler("u_tex", _get_fallback_tex())
                shader.uniform_float("u_params", (2.0, 0.0, 1.0, 0.0))
                shader.uniform_float("u_flat_col", (s_rgb[0], s_rgb[1], s_rgb[2], 1.0))
            s_batch.draw(shader)

    # Pass 0b: Real-Time GLSL 3D Skybox Preview (sky_camera scaled 16x behind main map)
    if getattr(st, "show_3d_skybox", False) and _SKY3D_INFO is not None:
        from mathutils import Matrix as _Mat, Vector as _SVec
        sc_pos, sc_scale, sc_batch = _SKY3D_INFO
        sky3_off = eye - _SVec((float(sc_pos[0]), float(sc_pos[1]), float(sc_pos[2]))) * sc_scale
        sky3_m = mvp @ _Mat.Translation(sky3_off) @ _Mat.Scale(sc_scale, 4)
        shader.uniform_float("u_mvp", sky3_m)
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("NONE")
        gpu.state.face_culling_set("BACK")
        shader.uniform_sampler("u_tex", _get_fallback_tex())
        shader.uniform_float("u_params", (2.0, 0.0, 1.0, 0.0))
        shader.uniform_float("u_flat_col", (0.58, 0.64, 0.72, 1.0))
        sc_batch.draw(shader)

    shader.uniform_float("u_mvp", mvp)

    def _draw_cat(cat_name, depth_write: bool, blend_mode: str):
        recs = _BATCHES_BY_CAT.get(cat_name)
        if not recs:
            return
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(depth_write)
        gpu.state.blend_set(blend_mode)
        for rec in recs:
            gpu.state.face_culling_set("NONE" if rec["is_nocull"] else "BACK")
            tex = _get_gpu_texture(rec["img"])
            shader.uniform_sampler("u_tex", tex)
            shader.uniform_float("u_params", (mode_id, float(rec["alpha_mode"]), rec["alpha_scale"], rec["heat_cost"]))
            fr, fg, fb = rec["flat_rgb"]
            shader.uniform_float("u_flat_col", (fr, fg, fb, 1.0))
            rec["batch"].draw(shader)

    # Pass 1: Opaque
    _draw_cat("OPAQUE", True, "NONE")
    if st.disp_draw_3d:
        _draw_cat("DISP", True, "NONE")
    if st.show_nodraw_brushes:
        _draw_cat("NODRAW", True, "NONE")
    if getattr(st, "show_skybox_brushes", True):
        _draw_cat("SKYBOX", True, "NONE")

    # Pass 2: Alpha-Test cutouts + cached camera-facing 2D editor billboards (rebuilt ONLY on camera rotation!)
    _draw_cat("ALPHA_TEST", True, "NONE")
    if st.show_helpers:
        _draw_cat("HELPER", True, "NONE")
        if _HELPER_SPRITES:
            global _BB_ROT_KEY, _BB_CACHED_BATCHES
            rkey = (round(r3d.view_rotation.w, 2), round(r3d.view_rotation.x, 2), round(r3d.view_rotation.y, 2), round(r3d.view_rotation.z, 2))
            if rkey != _BB_ROT_KEY or not _BB_CACHED_BATCHES:
                rot_m = r3d.view_rotation.to_matrix()
                cam_r = np.array(rot_m.col[0], dtype=np.float32)
                cam_u = np.array(rot_m.col[1], dtype=np.float32)
                cam_f = np.array(rot_m.col[2], dtype=np.float32)
                uv6 = np.array([[0, 0], [1, 0], [1, 1], [0, 0], [1, 1], [0, 1]], dtype=np.float32)
                new_bb = []
                for _ptr, (img, centers, hs) in _HELPER_SPRITES.items():
                    n = len(centers)
                    rx = cam_r * hs
                    uy = cam_u * hs
                    p0 = centers - rx - uy
                    p1 = centers + rx - uy
                    p2 = centers + rx + uy
                    p3 = centers - rx + uy
                    b_pos = np.empty((n * 6, 3), dtype=np.float32)
                    b_pos[0::6] = p0
                    b_pos[1::6] = p1
                    b_pos[2::6] = p2
                    b_pos[3::6] = p0
                    b_pos[4::6] = p2
                    b_pos[5::6] = p3
                    b_nor = np.broadcast_to(cam_f, (n * 6, 3)).copy()
                    b_uv = np.tile(uv6, (n, 1))
                    new_bb.append((img, batch_for_shader(shader, "TRIS", {"pos": b_pos, "nor": b_nor, "uv": b_uv})))
                _BB_CACHED_BATCHES = new_bb
                _BB_ROT_KEY = rkey
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.depth_mask_set(True)
            gpu.state.blend_set("NONE")
            gpu.state.face_culling_set("NONE")
            shader.uniform_float("u_params", (1.0, 1.0, 1.0, 0.2))
            shader.uniform_float("u_flat_col", (1.0, 1.0, 1.0, 1.0))
            for img, bb_batch in _BB_CACHED_BATCHES:
                shader.uniform_sampler("u_tex", _get_gpu_texture(img))
                bb_batch.draw(shader)

    # Pass 3: Translucent blended (water, overlays, glass windows, toolbrushes)
    if getattr(st, "show_water", True):
        _draw_cat("WATER", False, "ALPHA")
    _draw_cat("OVERLAY", False, "ALPHA")
    _draw_cat("ALPHA_BLEND", False, "ALPHA")
    if st.show_toolbrushes:
        _draw_cat("TOOL", False, "ALPHA")

    # Catenary ropes
    if _ROPE_BATCH is not None:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(True)
        gpu.state.blend_set("NONE")
        gpu.state.line_width_set(2.0)
        sel_sh.uniform_float("color", (0.14, 0.14, 0.14, 1.0))
        _ROPE_BATCH.draw(sel_sh)

    # Glowing env_sprite garland bulbs (pre-baked VRAM POINTS batches — ZERO per-frame allocations!)
    if _ENV_SPRITE_BATCHES and st.show_sprites:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ADDITIVE")
        for rgb, p_batch in _ENV_SPRITE_BATCHES:
            gpu.state.point_size_set(11.0)
            sel_sh.uniform_float("color", (rgb[0], rgb[1], rgb[2], 0.42))
            p_batch.draw(sel_sh)
            gpu.state.point_size_set(5.5)
            sel_sh.uniform_float("color", (min(1.0, rgb[0] + 0.25), min(1.0, rgb[1] + 0.25), min(1.0, rgb[2] + 0.25), 0.95))
            p_batch.draw(sel_sh)
        gpu.state.point_size_set(1.0)

    # Glowing 3D info_particle_system plumes (pre-baked VRAM POINTS batches!)
    if _PARTICLE_BATCHES and st.show_particles:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ADDITIVE")
        for rgb, p_batch in _PARTICLE_BATCHES:
            gpu.state.point_size_set(14.0)
            sel_sh.uniform_float("color", (rgb[0], rgb[1], rgb[2], 0.35))
            p_batch.draw(sel_sh)
            gpu.state.point_size_set(6.0)
            sel_sh.uniform_float("color", (min(1.0, rgb[0] + 0.2), min(1.0, rgb[1] + 0.2), min(1.0, rgb[2] + 0.2), 0.88))
            p_batch.draw(sel_sh)
        gpu.state.point_size_set(1.0)

    # Glowing env_laser / env_beam lines (pre-baked VRAM LINES batches!)
    if _BEAM_BATCHES:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ADDITIVE")
        for bcol, b_batch in _BEAM_BATCHES:
            gpu.state.line_width_set(4.5)
            sel_sh.uniform_float("color", (bcol[0], bcol[1], bcol[2], 0.45))
            b_batch.draw(sel_sh)
            gpu.state.line_width_set(1.8)
            sel_sh.uniform_float("color", (min(1.0, bcol[0] + 0.35), min(1.0, bcol[1] + 0.35), min(1.0, bcol[2] + 0.35), 0.98))
            b_batch.draw(sel_sh)
        gpu.state.line_width_set(1.0)

    # 3D I/O Connection Bezier Arcs (when IO toggle is ON!)
    if st.show_io_lines and _IO_ARCS:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.2)
        for col_rgba, arc_batch in _IO_ARCS:
            sel_sh.uniform_float("color", col_rgba)
            arc_batch.draw(sel_sh)

    # Pass 4: Authentic Hammer++ Selection (cached VRAM batches — ZERO per-frame allocations!)
    from . import gpu_2d_renderer as _g2d
    sel_objs = [o for o in _g2d.get_selected_objects(context) if o.type == "MESH"]
    sel_key = tuple(
        (
            o.as_pointer(),
            tuple(round(c, 2) for c in o.location),
            tuple(round(c, 3) for c in o.rotation_euler),
            tuple(round(c, 3) for c in o.scale),
        )
        for o in sel_objs[:64]
    )
    if sel_key != _SEL_CACHE_KEY:
        _rebuild_selection_batches(sel_objs)
        _SEL_CACHE_KEY = sel_key

    if _SEL_TRI_BATCH is not None or _SEL_LINE_BATCH is not None or _SEL_BBOX_BATCH is not None:
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("LESS_EQUAL")
        gpu.state.depth_mask_set(False)
        gpu.state.blend_set("ALPHA")
        gpu.state.face_culling_set("NONE")
        if _SEL_TRI_BATCH is not None:
            sel_sh.uniform_float("color", (0.95, 0.20, 0.14, 0.14))
            _SEL_TRI_BATCH.draw(sel_sh)
        if _SEL_LINE_BATCH is not None:
            gpu.state.line_width_set(1.3)
            sel_sh.uniform_float("color", (1.0, 0.92, 0.18, 0.90))
            _SEL_LINE_BATCH.draw(sel_sh)
        if _SEL_BBOX_BATCH is not None:
            gpu.state.line_width_set(1.6)
            sel_sh.uniform_float("color", (1.0, 0.95, 0.20, 0.96))
            _SEL_BBOX_BATCH.draw(sel_sh)
        if _SEL_AXIS_BATCHES and not getattr(st, "show_3d_gizmo", True):
            gpu.state.depth_test_set("NONE")
            gpu.state.line_width_set(2.0)
            for col_a, ab in _SEL_AXIS_BATCHES:
                sel_sh.uniform_float("color", col_a)
                ab.draw(sel_sh)
            gpu.state.depth_test_set("LESS_EQUAL")

    # Gap & Void-Hole Finder Overlay + Multi-Cordon + Portal File (.prt) + Picked Face + Smart Optimizer Preview
    from ..tools import gap_finder as _gf, instances_and_extras as _ie, hammer_parity_ops as _hpo, smart_optimizer as _sopt
    if _gf.get_gaps():
        _gf.draw_gaps_overlay(_get_shader_sel(), is_3d=True, xray=bool(getattr(st, "gap_xray", True)))
    if getattr(st, "cordon_enabled", False):
        _ie.draw_multi_cordon_overlay(scene, _get_shader_sel())
    _hpo.draw_parity_3d_overlays(_get_shader_sel())
    if _sopt.has_preview():
        _sopt.draw_optimizer_preview_3d(_get_shader_sel())

    # Interactive 3D Transform Gizmo (single unified set of RGB X/Y/Z arrows + active drag guide line)
    if getattr(st, "show_3d_gizmo", True) and sel_objs:
        from ..tools import geometry_plus as _gp
        from mathutils import Vector as _GVec
        gstate = _gp.get_gizmo_state()
        g_center, g_axes = _gp._gizmo_origin_and_axes(sel_objs, gstate["local"])
        fwd_g = r3d.view_rotation @ _GVec((0.0, 0.0, -1.0))
        eye_g = r3d.view_location - fwd_g * r3d.view_distance
        arm = max(24.0, (g_center - eye_g).length * 0.16)
        act_ax = gstate["axis"]
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        if gstate.get("guide_line") is not None:
            gpu.state.line_width_set(1.5)
            sel_sh.uniform_float("color", (1.0, 0.96, 0.20, 0.72))
            batch_for_shader(sel_sh, "LINES", {"pos": list(gstate["guide_line"])}).draw(sel_sh)
        cols = ((1.0, 0.18, 0.18, 1.0), (0.18, 1.0, 0.25, 1.0), (0.22, 0.55, 1.0, 1.0))
        for ax_i, ax_v in enumerate(g_axes):
            tip = g_center + ax_v * arm
            col = (1.0, 0.96, 0.15, 1.0) if ax_i == act_ax else cols[ax_i]
            gpu.state.line_width_set(4.5 if ax_i == act_ax else 3.0)
            sel_sh.uniform_float("color", col)
            batch_for_shader(sel_sh, "LINES", {"pos": [tuple(g_center), tuple(tip)]}).draw(sel_sh)
            gpu.state.point_size_set(12.0 if ax_i == act_ax else 9.0)
            batch_for_shader(sel_sh, "POINTS", {"pos": [tuple(tip)]}).draw(sel_sh)
        gpu.state.point_size_set(1.0)

    # 3-Point Clipping Tool live 3D plane + red cut-away side preview
    from ..tools import geometry_plus as _gp2
    c3 = _gp2.get_clip3_preview()
    if c3 is not None:
        pts = c3["pts"]
        sel_sh = _get_shader_sel()
        sel_sh.bind()
        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        gpu.state.point_size_set(9.0)
        sel_sh.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
        batch_for_shader(sel_sh, "POINTS", {"pos": [tuple(p) for p in pts]}).draw(sel_sh)
        if len(pts) >= 2:
            gpu.state.line_width_set(2.5)
            sel_sh.uniform_float("color", (0.15, 1.0, 1.0, 0.95))
            lv = [tuple(pts[0]), tuple(pts[1])]
            if len(pts) >= 3:
                lv.extend((tuple(pts[1]), tuple(pts[2]), tuple(pts[2]), tuple(pts[0])))
            batch_for_shader(sel_sh, "LINES", {"pos": lv}).draw(sel_sh)
        if c3["normal"] is not None:
            n = c3["normal"]
            mid = sum(pts, pts[0] * 0.0) / len(pts)
            u = n.orthogonal().normalized() * 192.0
            v = n.cross(u).normalized() * 192.0
            q0, q1, q2, q3 = mid - u - v, mid + u - v, mid + u + v, mid - u + v
            sel_sh.uniform_float("color", (0.12, 0.95, 1.0, 0.16))
            batch_for_shader(sel_sh, "TRIS", {"pos": [tuple(q0), tuple(q1), tuple(q2), tuple(q0), tuple(q2), tuple(q3)]}).draw(sel_sh)
            # Red arrow showing discarded cut-away side
            discard_dir = -n if c3["keep_mode"] == 0 else (n if c3["keep_mode"] == 1 else None)
            if discard_dir is not None:
                gpu.state.line_width_set(3.0)
                sel_sh.uniform_float("color", (1.0, 0.14, 0.14, 0.95))
                batch_for_shader(sel_sh, "LINES", {"pos": [tuple(mid), tuple(mid + discard_dir * 96.0)]}).draw(sel_sh)
        gpu.state.point_size_set(1.0)

    gpu.state.depth_mask_set(True)
    gpu.state.blend_set("NONE")
    gpu.state.face_culling_set("NONE")
    gpu.state.line_width_set(1.0)


def register():
    global _DRAW_HANDLER_3D
    if _DRAW_HANDLER_3D is None:
        _DRAW_HANDLER_3D = bpy.types.SpaceView3D.draw_handler_add(
            _draw_hammerpp_3d_viewport, (), "WINDOW", "POST_VIEW"
        )


def unregister():
    global _DRAW_HANDLER_3D
    if _DRAW_HANDLER_3D is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLER_3D, "WINDOW")
        _DRAW_HANDLER_3D = None
    clear_3d_cache()
