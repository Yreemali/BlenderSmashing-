import glob
import os
import bpy
import numpy as np

try:
    import _source_core as sc
except ImportError:
    sc = None

_ASSET_MGR = None


def _mount_dir_and_vpks(mgr, gdir: str):
    if not os.path.isdir(gdir):
        return
    mgr.add_search_dir(gdir)
    for vpk in sorted(glob.glob(os.path.join(gdir, "*_dir.vpk"))):
        try:
            mgr.add_vpk(vpk)
        except Exception:
            pass


def _parse_gmod_mount_cfg(mgr, cfg_path: str):
    if not os.path.isfile(cfg_path):
        return
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("//") or line in ("{", "}"):
                    continue
                parts = [p for p in line.split('"') if p.strip()]
                if len(parts) >= 2 and os.path.isdir(parts[1]):
                    _mount_dir_and_vpks(mgr, parts[1])
    except Exception:
        pass


def mount_extra_dir(dir_path: str):
    mgr = _get_asset_manager()
    if mgr is not None and dir_path and os.path.isdir(dir_path):
        _mount_dir_and_vpks(mgr, dir_path)


def mount_bsp_pakfile_for_vmf(vmf_path: str):
    """If a matching compiled .bsp exists (same folder or GMod maps/), mount its ZIP pakfile (lump 40) so packed map textures & models load!"""
    import struct
    import zipfile
    mgr = _get_asset_manager()
    if mgr is None or not vmf_path:
        return
    stem = os.path.splitext(os.path.basename(vmf_path))[0].lower()
    map_dir = os.path.dirname(os.path.abspath(vmf_path))
    search_dirs = [map_dir]
    home = os.path.expanduser("~")
    for rel in (
        ".local/share/Steam/steamapps/common/GarrysMod/garrysmod/maps",
        ".steam/steam/steamapps/common/GarrysMod/garrysmod/maps",
    ):
        d = os.path.join(home, rel)
        if os.path.isdir(d):
            search_dirs.append(d)

    # Find all exact or prefix-matching .bsp files that actually contain a non-empty pakfile (lump 40)
    candidates = []
    for sdir in search_dirs:
        if not os.path.isdir(sdir):
            continue
        for fn in os.listdir(sdir):
            if not fn.lower().endswith(".bsp"):
                continue
            bstem = fn[:-4].lower()
            if bstem == stem:
                score = 1000
            else:
                common = 0
                for a, b in zip(stem, bstem):
                    if a == b:
                        common += 1
                    else:
                        break
                score = common if common >= 10 else 0
            if score > 0:
                candidates.append((score, os.path.join(sdir, fn)))

    candidates.sort(key=lambda item: item[0], reverse=True)
    for _score, bsp_path in candidates:
        try:
            with open(bsp_path, "rb") as f:
                hdr = f.read(8 + 64 * 16)
                if len(hdr) < 8 + 41 * 16 or hdr[:4] != b"VBSP":
                    continue
                lump_ofs, lump_len = struct.unpack_from("<ii", hdr, 8 + 40 * 16)
                if lump_ofs <= 0 or lump_len <= 0:
                    continue
                cache_dir = os.path.join(home, ".cache", "blendersmashing", "bsp_pak", os.path.splitext(os.path.basename(bsp_path))[0].lower())
                marker = os.path.join(cache_dir, ".extracted")
                if not os.path.isfile(marker):
                    f.seek(lump_ofs)
                    pak_bytes = f.read(lump_len)
                    import io
                    os.makedirs(cache_dir, exist_ok=True)
                    with zipfile.ZipFile(io.BytesIO(pak_bytes)) as zf:
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            rel = info.filename.replace("\\", "/").lstrip("/").lower()
                            if not rel or ".." in rel.split("/"):
                                continue
                            out_p = os.path.join(cache_dir, rel)
                            os.makedirs(os.path.dirname(out_p), exist_ok=True)
                            try:
                                with open(out_p, "wb") as out_f:
                                    out_f.write(zf.read(info))
                            except Exception:
                                continue
                    with open(marker, "w") as mf:
                        mf.write(bsp_path)
                mgr.add_search_dir(cache_dir)
                break
        except Exception:
            continue


def _mount_gmas_in_dir(mgr, root_dir: str):
    if not os.path.isdir(root_dir):
        return
    for pattern in (os.path.join(root_dir, "*.gma"), os.path.join(root_dir, "*", "*.gma")):
        for gma_path in sorted(glob.glob(pattern)):
            try:
                mgr.add_gma(gma_path)
            except Exception:
                pass


def _get_asset_manager():
    """Auto-mount Steam Linux Source Engine game directories, addons, Workshop GMAs, mount.cfg & VPKs."""
    global _ASSET_MGR
    if _ASSET_MGR is not None or sc is None:
        return _ASSET_MGR
    mgr = sc.AssetManager()
    home = os.path.expanduser("~")
    if os.name == "nt":
        steam_roots = [
            r"C:\Program Files (x86)\Steam\steamapps\common",
            r"C:\Program Files\Steam\steamapps\common",
        ]
        vdf_candidates = (
            r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf",
            r"C:\Program Files\Steam\steamapps\libraryfolders.vdf",
        )
    else:
        steam_roots = [
            os.path.join(home, ".local/share/Steam/steamapps/common"),
            os.path.join(home, ".steam/steam/steamapps/common"),
        ]
        vdf_candidates = (
            os.path.join(home, ".local/share/Steam/steamapps/libraryfolders.vdf"),
            os.path.join(home, ".steam/steam/steamapps/libraryfolders.vdf"),
        )
    # Auto-discover additional Steam library folders from libraryfolders.vdf (Linux & Windows)
    for vdf_path in vdf_candidates:
        if os.path.isfile(vdf_path):
            try:
                with open(vdf_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if '"path"' in line:
                            parts = [p for p in line.split('"') if p.strip()]
                            if len(parts) >= 2:
                                cand = os.path.join(parts[1], "steamapps", "common")
                                if os.path.isdir(cand):
                                    steam_roots.append(cand)
            except Exception:
                pass
    game_subdirs = [
        "GarrysMod/garrysmod",
        "GarrysMod/garrysmod/download",
        "GarrysMod/sourceengine",
        "GarrysMod/platform",
        "Half-Life 2/hl2",
        "Counter-Strike Source/cstrike",
        "Team Fortress 2/tf",
    ]
    seen = set()
    for root in steam_roots:
        if not os.path.isdir(root):
            continue
        real_root = os.path.realpath(root)
        if real_root in seen:
            continue
        seen.add(real_root)
        for sub in game_subdirs:
            gdir = os.path.join(real_root, sub)
            _mount_dir_and_vpks(mgr, gdir)
        # Mount all Garry's Mod loose addons, .gma addons, and cfg/mount.cfg
        addons_dir = os.path.join(real_root, "GarrysMod/garrysmod/addons")
        if os.path.isdir(addons_dir):
            _mount_gmas_in_dir(mgr, addons_dir)
            for ad in sorted(os.listdir(addons_dir)):
                _mount_dir_and_vpks(mgr, os.path.join(addons_dir, ad))
        _mount_gmas_in_dir(mgr, os.path.join(real_root, "GarrysMod/garrysmod/cache/workshop"))
        # Mount Steam Workshop content/4000 (Garry's Mod workshop .gma archives)
        steamapps = os.path.dirname(real_root)
        _mount_gmas_in_dir(mgr, os.path.join(steamapps, "workshop/content/4000"))
        _parse_gmod_mount_cfg(mgr, os.path.join(real_root, "GarrysMod/garrysmod/cfg/mount.cfg"))
    _ASSET_MGR = mgr
    return _ASSET_MGR


_EDITOR_CLASS_MODELS = {
    "info_player_start": "models/editor/playerstart.mdl",
    "info_player_deathmatch": "models/editor/playerstart.mdl",
    "info_player_terrorist": "models/editor/playerstart.mdl",
    "info_player_counterterrorist": "models/editor/playerstart.mdl",
    "info_player_teamspawn": "models/editor/playerstart.mdl",
    "info_player_coop": "models/editor/playerstart.mdl",
    "info_overlay": "models/editor/overlay_helper.mdl",
    "sky_camera": "models/editor/camera.mdl",
    "point_viewcontrol": "models/editor/camera.mdl",
    "point_camera": "models/editor/camera.mdl",
}

_EDITOR_SPRITE_ALIASES = {
    "env_soundscape_proxy": "editor/env_soundscape",
    "env_soundscape_triggerable": "editor/env_soundscape",
    "light_environment": "editor/light_env",
    "light_spot": "editor/light",
    "info_node_hint": "editor/info_node",
    "info_node_air": "editor/info_node",
    "info_node_climb": "editor/info_node",
}


def get_or_create_editor_helper_mesh(classname: str):
    """Return real Valve models/editor/*.mdl or a clickable 16x16x16 Valve editor iconsprite cube."""
    cls = (classname or "info_null").lower().strip()
    cache_key = f"EDITOR_HELPER_{cls}"
    existing = bpy.data.meshes.get(cache_key)
    if existing is not None:
        return existing

    # 1. Real Valve editor .mdl (playerstart, camera, overlay_helper, etc.)
    mdl_path = _EDITOR_CLASS_MODELS.get(cls)
    if mdl_path is None and cls.startswith("info_player_"):
        mdl_path = "models/editor/playerstart.mdl"
    if mdl_path:
        mdl_mesh = get_or_create_mdl_mesh(mdl_path)
        if mdl_mesh is not None:
            return mdl_mesh

    # 2. Real Valve materials/editor/<classname>.vtf icon on a clean 16x16x16 clickable Hammer cube
    sprite_candidates = []
    if cls in _EDITOR_SPRITE_ALIASES:
        sprite_candidates.append(_EDITOR_SPRITE_ALIASES[cls])
    sprite_candidates.append(f"editor/{cls}")
    if cls.startswith("logic_"):
        sprite_candidates.append("editor/logic_relay")
    elif cls.startswith("env_soundscape"):
        sprite_candidates.append("editor/env_soundscape")
    elif cls.startswith("ambient_"):
        sprite_candidates.append("editor/ambient_generic")
    elif cls.startswith("info_"):
        sprite_candidates.append("editor/info_target")
    sprite_candidates.append("editor/obsolete")

    mat = None
    mgr = _get_asset_manager()
    if mgr is not None:
        for sp in sprite_candidates:
            mat_key = f"EDSPR_{sp.upper()}"
            m = bpy.data.materials.get(mat_key)
            if m is not None:
                mat = m
                break
            img, is_alpha, _ = _try_load_real_vtf_image(sp)
            if img is not None:
                m = bpy.data.materials.new(mat_key)
                m.use_nodes = True
                nt = m.node_tree
                nt.nodes.clear()
                out_n = nt.nodes.new("ShaderNodeOutputMaterial")
                bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
                tex_n = nt.nodes.new("ShaderNodeTexImage")
                tex_n.image = img
                tex_n.interpolation = "Linear"
                bsdf.inputs["Roughness"].default_value = 0.75
                nt.links.new(tex_n.outputs["Color"], bsdf.inputs["Base Color"])
                nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])
                m.diffuse_color = (0.75, 0.75, 0.75, 1.0)
                mat = m
                break

    if mat is None:
        mat_key = "HAMMERPP_ENTITY_CUBE_MAT"
        mat = bpy.data.materials.get(mat_key)
        if mat is None:
            mat = bpy.data.materials.new(mat_key)
            mat.use_nodes = True
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf:
                bsdf.inputs["Base Color"].default_value = (0.72, 0.24, 0.78, 1.0)
                bsdf.inputs["Roughness"].default_value = 0.65
            mat.diffuse_color = (0.72, 0.24, 0.78, 1.0)

    # Build a crisp 16x16x16 Hammer point-entity cube with UVs 0..1 on every face
    h = 6.0 if cls.startswith("info_node") else 8.0
    verts = [
        (-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
        (-h, -h,  h), (h, -h,  h), (h, h,  h), (-h, h,  h),
    ]
    faces = [
        (0, 3, 2, 1), (4, 5, 6, 7),
        (0, 1, 5, 4), (2, 3, 7, 6),
        (1, 2, 6, 5), (3, 0, 4, 7),
    ]
    mesh = bpy.data.meshes.new(cache_key)
    mesh.from_pydata(verts, [], faces)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    quad_uvs = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for poly in mesh.polygons:
        for i, li in enumerate(poly.loop_indices):
            uv_layer.data[li].uv = quad_uvs[i % 4]
    mesh.materials.append(mat)
    mesh.update()
    return mesh


def get_or_create_error_mdl_mesh():
    """Return real Source models/error.mdl if available, else a bright red 3D 'ERROR' block-letter mesh."""
    key = "MDL_HAMMERPP_ERROR"
    existing = bpy.data.meshes.get(key)
    if existing is not None:
        return existing

    # Bright red Source ERROR material
    err_mat = bpy.data.materials.get("HAMMERPP_ERROR_RED")
    if err_mat is None:
        err_mat = bpy.data.materials.new("HAMMERPP_ERROR_RED")
        err_mat.use_nodes = True
        bsdf = err_mat.node_tree.nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.95, 0.06, 0.06, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.4
        err_mat.diffuse_color = (0.95, 0.06, 0.06, 1.0)

    # First try loading Valve's real models/error.mdl from mounted VPKs
    real_err = get_or_create_mdl_mesh("models/error.mdl")
    if real_err is not None:
        real_err.materials.clear()
        real_err.materials.append(err_mat)
        return real_err

    # Fallback: build crisp 3D extruded "ERROR" block letters centered at origin (~64x12x20 units)
    # 5x5 bitmap font for E, R, O
    glyphs = {
        "E": ["1111", "1000", "1110", "1000", "1111"],
        "R": ["1110", "1001", "1110", "1010", "1001"],
        "O": ["0110", "1001", "1001", "1001", "0110"],
    }
    verts = []
    faces = []

    def add_box(x0, y0, z0, x1, y1, z1):
        b = len(verts)
        verts.extend([
            (x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
            (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
        ])
        faces.extend([
            (b + 0, b + 3, b + 2, b + 1),
            (b + 4, b + 5, b + 6, b + 7),
            (b + 0, b + 1, b + 5, b + 4),
            (b + 2, b + 3, b + 7, b + 6),
            (b + 0, b + 4, b + 7, b + 3),
            (b + 1, b + 2, b + 6, b + 5),
        ])

    cell = 3.2
    depth = 6.0
    word = "ERROR"
    total_w = len(word) * 5 * cell
    start_x = -total_w * 0.5
    for li, ch in enumerate(word):
        grid = glyphs[ch]
        gx0 = start_x + li * 5 * cell
        for r, row in enumerate(grid):
            z0 = (4 - r) * cell
            for c, bit in enumerate(row):
                if bit == "1":
                    x0 = gx0 + c * cell
                    add_box(x0, -depth * 0.5, z0, x0 + cell, depth * 0.5, z0 + cell)

    mesh = bpy.data.meshes.new(key)
    mesh.from_pydata(verts, [], faces)
    mesh.materials.append(err_mat)
    mesh.update()
    return mesh


def get_or_create_mdl_mesh(model_path: str):
    """Load and cache a Source .mdl+.vvd+.dx90.vtx mesh datablock with UVs and materials."""
    if not model_path or sc is None:
        return None
    key = f"MDL_{model_path.replace(chr(92), '/').lower()}"
    existing = bpy.data.meshes.get(key)
    if existing is not None:
        return existing
    mgr = _get_asset_manager()
    if mgr is None:
        return None
    try:
        mdl = mgr.load_mdl(model_path)
        if mdl is None or len(mdl.vertices) == 0 or len(mdl.indices) < 3:
            return None
        verts = [(v.pos.x, v.pos.y, v.pos.z) for v in mdl.vertices]
        norms = [(v.normal.x, v.normal.y, v.normal.z) for v in mdl.vertices]
        # Single V-flip: Source V=0 is top, Blender V=1 is top (VTF rows are flipped on upload)
        uvs = [(v.uv.x, 1.0 - v.uv.y) for v in mdl.vertices]
        idx = mdl.indices
        faces = [(idx[i], idx[i + 1], idx[i + 2]) for i in range(0, len(idx) - 2, 3)]
        mesh = bpy.data.meshes.new(key)
        mesh.from_pydata(verts, [], faces)

        # Assign real Source StudioModel UVs from .vvd
        uv_layer = mesh.uv_layers.new(name="UVMap")
        n_uvs = len(uvs)
        uv_data = uv_layer.data
        loops = mesh.loops
        for li in range(len(loops)):
            vi = loops[li].vertex_index
            if vi < n_uvs:
                uv_data[li].uv = uvs[vi]

        # Assign ALL model materials and per-face material_index from mstudiomesh_t.material
        if mdl.materials:
            for m_name in mdl.materials:
                mesh.materials.append(get_or_create_source_material(m_name))
            n_mats = len(mesh.materials)
            f_mats = getattr(mdl, "face_materials", None)
            if f_mats and len(f_mats) == len(mesh.polygons) and n_mats > 1:
                clamped = [m if 0 <= m < n_mats else 0 for m in f_mats]
                mesh.polygons.foreach_set("material_index", clamped)

        # Apply smooth shading + authentic Source .vvd vertex normals
        n_polys = len(mesh.polygons)
        if n_polys > 0:
            mesh.polygons.foreach_set("use_smooth", [True] * n_polys)
        mesh.update()
        try:
            if len(norms) == len(mesh.vertices):
                mesh.normals_split_custom_set_from_vertices(norms)
        except Exception:
            pass
        return mesh
    except Exception:
        return None


def get_material_tex_size(mat):
    """Return actual (width, height) of the texture assigned to `mat` (default 512x512)."""
    if mat is not None:
        ow = int(mat.get("source_tex_w", 0))
        oh = int(mat.get("source_tex_h", 0))
        if ow > 0 and oh > 0:
            return ow, oh
        if mat.use_nodes and mat.node_tree:
            for node in mat.node_tree.nodes:
                if node.type == "TEX_IMAGE" and node.image is not None:
                    w, h = int(node.image.size[0]), int(node.image.size[1])
                    if w > 0 and h > 0:
                        return w, h
    return 512, 512


def _make_solid_tool_image(name: str, rgba):
    """Zero-moiré solid flat-colored 4x4 GPU texture for Source toolbrushes (never tiles into noise at distance)."""
    img = bpy.data.images.get(name)
    if img is not None:
        return img
    img = bpy.data.images.new(name=name, width=4, height=4, alpha=True)
    r, g, b, a = rgba
    img.pixels.foreach_set([r, g, b, a] * 16)
    img.pack()
    return img


def _classify_simple_tool_material(key: str):
    """Return (image_name, (r, g, b, a), is_translucent) for Source toolbrushes, or None for normal textures."""
    if not ("TOOLS/" in key or key.startswith("TOOLS\\")):
        return None
    if "NODRAW" in key:
        return ("TEX_TOOL_NODRAW", (0.78, 0.66, 0.14, 1.0), False)
    if "SKYBOX" in key:
        return ("TEX_TOOL_SKYBOX", (0.36, 0.64, 0.90, 1.0), False)
    if "TRIGGER" in key:
        return ("TEX_TOOL_TRIGGER", (0.88, 0.44, 0.08, 0.45), True)
    if "PLAYERCLIP" in key:
        return ("TEX_TOOL_PLAYERCLIP", (0.88, 0.24, 0.56, 0.42), True)
    if "NPCCLIP" in key or "NPC_CLIP" in key:
        return ("TEX_TOOL_NPCCLIP", (0.58, 0.22, 0.78, 0.42), True)
    if "CLIP" in key:
        return ("TEX_TOOL_CLIP", (0.82, 0.18, 0.40, 0.42), True)
    if "HINT" in key or "SKIP" in key:
        return ("TEX_TOOL_HINT", (0.16, 0.72, 0.42, 0.38), True)
    if "INVISIBLE" in key or "AREAPORTAL" in key or "OCCLUDER" in key:
        return ("TEX_TOOL_INVIS", (0.20, 0.62, 0.80, 0.35), True)
    if "BLOCKLIGHT" in key or "BLOCKLOS" in key or "BLOCKBULLETS" in key:
        return ("TEX_TOOL_BLOCK", (0.55, 0.34, 0.16, 0.55), True)
    if "BLACK" in key:
        return ("TEX_TOOL_BLACK", (0.03, 0.03, 0.03, 1.0), False)
    if "WHITE" in key:
        return ("TEX_TOOL_WHITE", (0.92, 0.92, 0.92, 1.0), False)
    if "FOG" in key:
        return ("TEX_TOOL_FOG", (0.58, 0.66, 0.74, 0.40), True)
    return ("TEX_TOOL_GENERIC", (0.28, 0.54, 0.58, 0.75), True)


def _make_dev_grid_image(name: str, bg_rgb, line_rgb, major_rgb, size=128):
    """Generate an authentic Valve Dev Measure / Tool texture image (RGBA) in memory."""
    img = bpy.data.images.get(name)
    if img is not None:
        return img

    img = bpy.data.images.new(name=name, width=size, height=size, alpha=True)
    pixels = [0.0] * (size * size * 4)

    for y in range(size):
        is_border = (y < 2 or y >= size - 2)
        is_mid = (abs(y - size // 2) < 1)
        is_sub = (y % 32 == 0)
        for x in range(size):
            xb = (x < 2 or x >= size - 2)
            xm = (abs(x - size // 2) < 1)
            xs = (x % 32 == 0)

            if is_border or xb:
                r, g, b = major_rgb
            elif is_mid or xm:
                r, g, b = line_rgb
            elif is_sub or xs:
                r = bg_rgb[0] * 0.86 + line_rgb[0] * 0.14
                g = bg_rgb[1] * 0.86 + line_rgb[1] * 0.14
                b = bg_rgb[2] * 0.86 + line_rgb[2] * 0.14
            else:
                # Subtle Source checker modulation
                chk = ((x // 16) + (y // 16)) & 1
                mul = 1.0 if chk == 0 else 0.94
                r, g, b = bg_rgb[0] * mul, bg_rgb[1] * mul, bg_rgb[2] * mul

            idx = (y * size + x) * 4
            pixels[idx + 0] = r
            pixels[idx + 1] = g
            pixels[idx + 2] = b
            pixels[idx + 3] = 1.0

    img.pixels.foreach_set(pixels)
    img.pack()
    return img


def _make_missing_checker_image():
    """Clean, low-frequency missing-texture indicator (large 2x2 muted magenta/charcoal blocks — zero moiré)."""
    name = "TEX_SOURCE_MISSING"
    img = bpy.data.images.get(name)
    if img is not None:
        return img
    size = 128
    img = bpy.data.images.new(name=name, width=size, height=size, alpha=True)
    pixels = [0.0] * (size * size * 4)
    half = size // 2
    for y in range(size):
        for x in range(size):
            chk = ((x // half) + (y // half)) & 1
            idx = (y * size + x) * 4
            if chk == 0:
                pixels[idx : idx + 4] = [0.62, 0.16, 0.58, 1.0]
            else:
                pixels[idx : idx + 4] = [0.14, 0.10, 0.16, 1.0]
    img.pixels.foreach_set(pixels)
    img.pack()
    return img


def _try_load_real_vtf_image(mat_name: str):
    """Attempt to load real .vmt -> .vtf texture from mounted Source game dirs / VPKs / GMAs."""
    mgr = _get_asset_manager()
    if mgr is None:
        return None, False, False
    img_key = f"VTF_{mat_name.upper()}"
    existing = bpy.data.images.get(img_key)
    try:
        vmt = mgr.load_vmt(mat_name)
        is_alpha = bool(vmt and (vmt.translucent or vmt.alphatest))
        is_nocull = bool(vmt and vmt.nocull)
        if existing is not None:
            return existing, is_alpha, is_nocull

        candidates = []
        if vmt:
            if vmt.basetexture:
                candidates.append(vmt.basetexture)
            if vmt.tooltexture:
                candidates.append(vmt.tooltexture)
            if vmt.basetexture2:
                candidates.append(vmt.basetexture2)
        candidates.append(mat_name)

        vtf = None
        for tex_path in candidates:
            vtf = mgr.load_vtf(tex_path)
            if vtf is not None and vtf.width > 0 and vtf.height > 0:
                break
        if vtf is None:
            return None, is_alpha, is_nocull

        w, h = int(vtf.width), int(vtf.height)
        raw = vtf.rgba_bytes()
        img = bpy.data.images.new(name=img_key, width=w, height=h, alpha=True)
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4))[::-1].astype(np.float32) * (1.0 / 255.0)
        img.pixels.foreach_set(arr.ravel())
        return img, is_alpha, is_nocull
    except Exception:
        return None, False, False


def get_or_create_source_material(mat_name: str):
    """Return a Blender material with real Source VTF texture (if mounted) or authentic Source fallback."""
    key = (mat_name or "DEV/DEV_MEASUREGENERIC01B").upper()
    mat = bpy.data.materials.get(key)
    if mat is not None:
        return mat

    mat = bpy.data.materials.new(name=key)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    tex_node = nt.nodes.new("ShaderNodeTexImage")

    # 1. Source tool/script brushes -> clean zero-moiré solid color (never tiles into billions of copies!)
    tool_spec = _classify_simple_tool_material(key)
    if tool_spec is not None:
        t_name, t_rgba, is_alpha = tool_spec
        is_nocull = is_alpha
        img = _make_solid_tool_image(t_name, t_rgba)
        mat["source_tex_w"] = 512
        mat["source_tex_h"] = 512
        mat.diffuse_color = t_rgba
    else:
        img, is_alpha, is_nocull = _try_load_real_vtf_image(mat_name)
        if img is None:
            mat["source_tex_w"] = 512
            mat["source_tex_h"] = 512
            if "WALL" in key and "DEV" in key:
                img = _make_dev_grid_image("TEX_DEV_WALL", (0.36, 0.37, 0.39), (0.52, 0.53, 0.55), (0.82, 0.82, 0.84))
            elif "GENERIC01B" in key or "MEASURE" in key:
                img = _make_dev_grid_image("TEX_DEV_ORANGE", (0.72, 0.44, 0.16), (0.88, 0.60, 0.26), (0.96, 0.88, 0.76))
            else:
                img = _make_missing_checker_image()
            mat.diffuse_color = (0.72, 0.44, 0.16, 1.0) if "GENERIC01B" in key else (0.55, 0.22, 0.52, 1.0)
        else:
            mat["source_tex_w"] = int(img.size[0]) if img.size[0] > 0 else 512
            mat["source_tex_h"] = int(img.size[1]) if img.size[1] > 0 else 512
            mat.diffuse_color = (0.55, 0.57, 0.60, 1.0)

    tex_node.image = img
    tex_node.interpolation = "Linear"
    bsdf.inputs["Roughness"].default_value = 0.88
    bsdf.inputs["Specular IOR Level"].default_value = 0.15

    nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    if is_alpha:
        nt.links.new(tex_node.outputs["Alpha"], bsdf.inputs["Alpha"])
    nt.links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    mat.use_backface_culling = not (is_nocull or is_alpha)
    return mat
