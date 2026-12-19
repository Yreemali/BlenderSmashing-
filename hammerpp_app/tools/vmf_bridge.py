import json
import math
import os
import bpy
import bmesh
from mathutils import Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


from .. import textures


def _ensure_material(mat_name: str):
    return textures.get_or_create_source_material(mat_name)


def _build_brush_object(solid, name: str, collection, parent_classname="worldspawn", entity_id=0):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("Valve220")

    mat_index_map = {}
    sides_meta = []

    is_glass_surf = (parent_classname or "").lower() == "func_breakable_surf"
    for side in solid.sides:
        pts = side.winding.pts
        if len(pts) < 3:
            continue
        sides_meta.append({
            "id": side.id,
            "pts": [[p.x, p.y, p.z] for p in side.plane.pts],
            "material": side.material,
            "uaxis": side.uv.uaxis.format(),
            "vaxis": side.uv.vaxis.format(),
            "rotation": side.uv.rotation,
            "lightmapscale": side.uv.lightmap_scale,
            "smoothing_groups": side.uv.smoothing_groups,
        })
        # On func_breakable_surf, skip visual NODRAW back/edge faces (VMF round-trip preserved in sides_meta)
        if is_glass_surf and "NODRAW" in (side.material or "").upper():
            continue
        mat = _ensure_material(side.material)
        if mat.name not in mat_index_map:
            mat_index_map[mat.name] = len(mesh.materials)
            mesh.materials.append(mat)
        m_idx = mat_index_map[mat.name]

        bm_verts = [bm.verts.new((p.x, p.y, p.z)) for p in reversed(pts)]
        tex_w, tex_h = textures.get_material_tex_size(mat)
        try:
            face = bm.faces.new(bm_verts)
            face.material_index = m_idx
            for loop, p in zip(face.loops, reversed(pts)):
                uv = side.uv.compute_uv(p, tex_w, tex_h)
                loop[uv_layer].uv = (uv.x, 1.0 - uv.y)
        except ValueError:
            pass

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.01)
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj["source_type"] = "brush"
    obj["source_id"] = solid.id
    obj["source_classname"] = parent_classname
    obj["source_entity_id"] = entity_id
    obj["source_sides_json"] = json.dumps(sides_meta)

    # Hammer++ 2D wireframe color-coding by brush class
    cls_l = (parent_classname or "worldspawn").lower()
    if cls_l == "worldspawn":
        obj.color = (0.0, 0.85, 0.85, 1.0)      # Cyan world brushes
    elif cls_l == "func_detail":
        obj.color = (0.15, 0.90, 0.25, 1.0)     # Green func_detail
    elif cls_l.startswith("trigger_"):
        obj.color = (0.95, 0.82, 0.12, 1.0)     # Yellow triggers
    else:
        obj.color = (0.25, 0.85, 0.55, 1.0)     # Brush entities
    return obj


def _build_merged_brushes_object(solids, name: str, collection, parent_classname="worldspawn", entity_id=0):
    """Fast bulk mesh builder: packs many Source solids into 1 GPU-friendly Blender Mesh (zero bmesh overhead)."""
    mesh = bpy.data.meshes.new(name)
    mat_index_map = {}
    verts = []
    faces = []
    face_mats = []
    uvs_flat = []
    chunk_solids_meta = []

    is_glass_surf = (parent_classname or "").lower() == "func_breakable_surf"
    for solid in solids:
        sides_meta = []
        for side in solid.sides:
            pts = side.winding.pts
            if len(pts) < 3:
                continue
            sides_meta.append({
                "id": side.id,
                "pts": [[p.x, p.y, p.z] for p in side.plane.pts],
                "material": side.material,
                "uaxis": side.uv.uaxis.format(),
                "vaxis": side.uv.vaxis.format(),
                "rotation": side.uv.rotation,
                "lightmapscale": side.uv.lightmap_scale,
                "smoothing_groups": side.uv.smoothing_groups,
            })
            # On func_breakable_surf, skip visual NODRAW back/edge faces (VMF round-trip preserved in sides_meta)
            if is_glass_surf and "NODRAW" in (side.material or "").upper():
                continue
            mat = _ensure_material(side.material)
            m_idx = mat_index_map.get(mat.name)
            if m_idx is None:
                m_idx = len(mesh.materials)
                mat_index_map[mat.name] = m_idx
                mesh.materials.append(mat)

            tex_w, tex_h = textures.get_material_tex_size(mat)
            base_v = len(verts)
            rev_pts = list(reversed(pts))
            for p in rev_pts:
                verts.append((p.x, p.y, p.z))
                uv = side.uv.compute_uv(p, tex_w, tex_h)
                uvs_flat.append(uv.x)
                uvs_flat.append(1.0 - uv.y)
            faces.append(tuple(range(base_v, base_v + len(rev_pts))))
            face_mats.append(m_idx)
        if sides_meta:
            chunk_solids_meta.append({"id": solid.id, "sides": sides_meta})

    mesh.from_pydata(verts, [], faces)
    if face_mats and len(mesh.polygons) == len(face_mats):
        mesh.polygons.foreach_set("material_index", face_mats)
    uv_layer = mesh.uv_layers.new(name="Valve220")
    if len(uvs_flat) == len(uv_layer.data) * 2:
        uv_layer.data.foreach_set("uv", uvs_flat)
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj["source_type"] = "brush"
    obj["source_id"] = solids[0].id if solids else 0
    obj["source_classname"] = parent_classname
    obj["source_entity_id"] = entity_id
    obj["source_chunk_solids_json"] = json.dumps(chunk_solids_meta)

    cls_l = (parent_classname or "worldspawn").lower()
    if cls_l == "worldspawn":
        obj.color = (0.0, 0.85, 0.85, 1.0)
    elif cls_l == "func_detail":
        obj.color = (0.15, 0.90, 0.25, 1.0)
    elif cls_l.startswith("trigger_"):
        obj.color = (0.95, 0.82, 0.12, 1.0)
    else:
        obj.color = (0.25, 0.85, 0.55, 1.0)
    return obj


def _build_disp_object(disp, quad_pts, face_normal, name: str, material: str, collection, side_uv=None):
    verts = disp.build_vertices(quad_pts, face_normal)
    sv = disp.side_verts()
    faces = []
    for r in range(sv - 1):
        for c in range(sv - 1):
            v0 = r * sv + c
            v1 = v0 + 1
            v2 = (r + 1) * sv + c + 1
            v3 = (r + 1) * sv + c
            faces.append((v0, v3, v2, v1))

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(v.x, v.y, v.z) for v in verts], [], faces)
    mat = _ensure_material(material)
    mesh.materials.append(mat)
    if side_uv is not None:
        tex_w, tex_h = textures.get_material_tex_size(mat)
        uv_layer = mesh.uv_layers.new(name="Valve220")
        # Source computes displacement UVs from the FLAT base quad (not the displaced elevation!)
        q0, q1, q2, q3 = quad_pts[0], quad_pts[1], quad_pts[2], quad_pts[3]
        base_uvs = []
        denom = float(max(1, sv - 1))
        for r in range(sv):
            fv = r / denom
            for c in range(sv):
                fu = c / denom
                # Bilinear interpolation on base quad
                bx = (1 - fu) * (1 - fv) * q0.x + fu * (1 - fv) * q1.x + fu * fv * q2.x + (1 - fu) * fv * q3.x
                by = (1 - fu) * (1 - fv) * q0.y + fu * (1 - fv) * q1.y + fu * fv * q2.y + (1 - fu) * fv * q3.y
                bz = (1 - fu) * (1 - fv) * q0.z + fu * (1 - fv) * q1.z + fu * fv * q2.z + (1 - fu) * fv * q3.z
                uv = side_uv.compute_uv(sc.Vec3(bx, by, bz), tex_w, tex_h)
                base_uvs.append((uv.x, 1.0 - uv.y))
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                vi = mesh.loops[li].vertex_index
                uv_layer.data[li].uv = base_uvs[vi]
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    obj["source_type"] = "displacement"
    obj["source_disp_power"] = disp.power
    obj.color = (0.10, 0.85, 0.55, 1.0)
    return obj


def _create_point_entity_object(ent_blk, collection):
    cls = ent_blk.get_property("classname") or "info_null"
    ent_id = int(ent_blk.get_property("id") or "0")
    orig_str = ent_blk.get_property("origin") or "0 0 0"
    parts = [float(x) for x in orig_str.split()[:3]]
    while len(parts) < 3:
        parts.append(0.0)

    kv = {p.key: p.value for p in ent_blk.properties}
    conns = []
    for ch in ent_blk.children:
        if ch.name == "connections":
            for cp in ch.properties:
                conns.append([cp.key, cp.value])

    model_path = kv.get("model", "")
    if cls in ("light", "light_spot", "light_environment"):
        ltype = "POINT" if cls == "light" else ("SPOT" if cls == "light_spot" else "SUN")
        ldata = bpy.data.lights.new(name=f"{cls}_{ent_id}", type=ltype)
        light_str = kv.get("_light", "255 255 255 200").split()
        if len(light_str) >= 3:
            ldata.color = (
                float(light_str[0]) / 255.0,
                float(light_str[1]) / 255.0,
                float(light_str[2]) / 255.0,
            )
        intensity = float(light_str[3]) if len(light_str) >= 4 else 200.0
        ldata.energy = intensity * 12.0 if ltype != "SUN" else intensity / 50.0
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", ldata)
    elif model_path.lower().endswith(".mdl"):
        mdl_mesh = textures.get_or_create_mdl_mesh(model_path)
        is_err = False
        if mdl_mesh is None:
            mdl_mesh = textures.get_or_create_error_mdl_mesh()
            is_err = True
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", mdl_mesh)
        obj.color = (1.0, 0.08, 0.08, 1.0) if is_err else (0.15, 0.92, 0.85, 1.0)
        obj["source_has_mdl_mesh"] = True
        obj["source_is_error_model"] = is_err
        ang_str = kv.get("angles", "0 0 0").split()
        if len(ang_str) >= 3:
            try:
                pitch, yaw, roll = (math.radians(float(a)) for a in ang_str[:3])
                obj.rotation_euler = (roll, pitch, yaw)
            except Exception:
                pass
    elif cls in ("env_sprite", "env_sprite_oriented", "env_lightglow"):
        # Render real colored glowing Source sprite (garland bulbs, light halos, etc.) instead of OBSOLETE!
        spr_path = (model_path or "sprites/glow01.vmt").replace("\\", "/")
        if spr_path.lower().startswith("materials/"):
            spr_path = spr_path[len("materials/"):]
        if spr_path.lower().endswith((".vmt", ".spr")):
            spr_path = spr_path[:-4]
        rc_parts = (kv.get("rendercolor", "255 255 255") or "255 255 255").split()
        try:
            rc = (
                max(0.0, min(1.0, float(rc_parts[0]) / 255.0)),
                max(0.0, min(1.0, float(rc_parts[1]) / 255.0)),
                max(0.0, min(1.0, float(rc_parts[2]) / 255.0)),
            ) if len(rc_parts) >= 3 else (1.0, 1.0, 1.0)
        except Exception:
            rc = (1.0, 1.0, 1.0)
        try:
            sc_val = float(kv.get("scale", "0.25") or "0.25")
        except Exception:
            sc_val = 0.25
        # Lightweight raycastable mesh with sprite material
        h = max(3.0, min(12.0, sc_val * 12.0))
        smesh = bpy.data.meshes.new(f"spr_{ent_id}")
        smesh.from_pydata(
            [(-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
             (-h, -h,  h), (h, -h,  h), (h, h,  h), (-h, h,  h)],
            [],
            [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)],
        )
        smesh.materials.append(_ensure_material(spr_path))
        smesh.update()
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", smesh)
        obj.color = (*rc, 1.0)
        obj["source_is_env_sprite"] = True
        obj["source_sprite_color"] = list(rc)
        obj["source_sprite_radius"] = max(4.0, min(48.0, sc_val * 24.0))
    elif cls == "info_overlay":
        # Authentic Hammer info_overlay: render as a flat textured decal quad on the surface (NEVER a blue cube!)
        def _pvec(k, default=(0.0, 0.0, 0.0)):
            ps = (kv.get(k, "") or "").split()
            if len(ps) >= 3:
                try:
                    return Vector((float(ps[0]), float(ps[1]), float(ps[2])))
                except Exception:
                    pass
            return Vector(default)

        b_orig = _pvec("BasisOrigin", parts)
        b_u = _pvec("BasisU", (1.0, 0.0, 0.0))
        b_v = _pvec("BasisV", (0.0, 1.0, 0.0))
        b_n = _pvec("BasisNormal", (0.0, 0.0, 1.0))
        if b_n.length > 1e-4:
            b_n.normalize()
        uv_pts = [_pvec(f"uv{i}", (0.0, 0.0, 0.0)) for i in range(4)]
        has_quad = any(p.length > 0.1 for p in uv_pts)
        if has_quad:
            origin_v = Vector(parts)
            q_verts = []
            for p in uv_pts:
                world_p = b_orig + b_u * p.x + b_v * p.y + b_n * (p.z + 0.45)
                q_verts.append(tuple(world_p - origin_v))
            omesh = bpy.data.meshes.new(f"overlay_{ent_id}")
            omesh.from_pydata(q_verts, [], [(0, 1, 2, 3)])
            su = float(kv.get("StartU", "0") or "0")
            eu = float(kv.get("EndU", "1") or "1")
            sv = float(kv.get("StartV", "0") or "0")
            ev = float(kv.get("EndV", "1") or "1")
            uv_layer = omesh.uv_layers.new(name="UVMap")
            q_uvs = ((su, 1.0 - sv), (su, 1.0 - ev), (eu, 1.0 - ev), (eu, 1.0 - sv))
            for i, li in enumerate(omesh.polygons[0].loop_indices):
                uv_layer.data[li].uv = q_uvs[i % 4]
            omat_name = kv.get("material", "")
            if omat_name:
                omesh.materials.append(_ensure_material(omat_name))
            omesh.update()
            obj = bpy.data.objects.new(f"{cls}_{ent_id}", omesh)
            obj.color = (0.35, 0.85, 0.45, 1.0)
        else:
            obj = bpy.data.objects.new(f"{cls}_{ent_id}", None)
            obj.empty_display_type = "PLAIN_AXES"
            obj.empty_display_size = 4.0
    elif cls.startswith("info_node"):
        # Keep AI navigation nodes lightweight (hundreds per RP map) — drawn in 1 GPU POINTS batch
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", None)
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.01
    else:
        helper_mesh = textures.get_or_create_editor_helper_mesh(cls)
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", helper_mesh)
        obj.color = (0.82, 0.35, 0.88, 1.0)
        obj["source_is_editor_helper"] = True
        ang_str = kv.get("angles", "0 0 0").split()
        if len(ang_str) >= 3:
            try:
                pitch, yaw, roll = (math.radians(float(a)) for a in ang_str[:3])
                obj.rotation_euler = (roll, pitch, yaw)
            except Exception:
                pass

    obj.location = Vector(parts)
    collection.objects.link(obj)
    obj["source_type"] = "entity"
    obj["source_id"] = ent_id
    obj["source_classname"] = cls
    obj["source_kv_json"] = json.dumps(kv)
    obj["source_connections_json"] = json.dumps(conns)
    for ch in ent_blk.children:
        if ch.name == "editor":
            vgid = ch.get_property("visgroupid")
            if vgid:
                try:
                    obj["source_visgroup_id"] = int(vgid)
                except Exception:
                    pass
    return obj


def import_vmf_into_scene(context, vmf_path: str):
    if sc is None:
        raise RuntimeError("_source_core C++20 module not loaded")
    from ..viewport import loading_overlay
    loading_overlay.begin_loading("Reading Chunks...")
    try:
        return _import_vmf_into_scene_impl(context, vmf_path, loading_overlay)
    finally:
        loading_overlay.end_loading()


def _import_vmf_into_scene_impl(context, vmf_path: str, loading_overlay):
    # Also mount map directory, its parent, and any matching .bsp pakfile (lump 40) for packed map textures & models
    map_dir = os.path.dirname(os.path.abspath(vmf_path))
    textures.mount_extra_dir(map_dir)
    textures.mount_extra_dir(os.path.dirname(map_dir))
    loading_overlay.update_loading(4.0, "Mounting BSP / VPK Assets...", force=True)
    textures.mount_bsp_pakfile_for_vmf(vmf_path)

    loading_overlay.update_loading(10.0, "Reading Chunks...", force=True)
    doc = sc.VmfDocument.load_file(vmf_path)
    scene = context.scene
    col = scene.collection

    # Clear existing scene objects & purge orphaned datablocks to keep RAM flat
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    try:
        bpy.data.orphans_purge(do_recursive=True)
    except Exception:
        pass

    # Store original VMF path & update Hammer++ window title
    scene.hammerpp.current_vmf_path = vmf_path
    try:
        from .. import state as _state
        _state.ensure_default_visgroups(scene)
        _state.update_hammerpp_window_title(scene)
    except Exception:
        pass

    # Detect large map (>400 solids) -> enable spatial 2048x2048 GPU world chunking & per-entity brush merging!
    total_solids = 0
    for blk in doc.blocks:
        if blk.name in ("world", "entity"):
            total_solids += sum(1 for c in blk.children if c.name == "solid")
    use_chunking = total_solids > 400
    world_chunks = {}  # (cx, cy) -> list of BrushSolid

    # Populate world solids & displacements
    total_blocks = max(1, len(doc.blocks))
    for blk_idx, blk in enumerate(doc.blocks):
        if blk.name == "world":
            sky = blk.get_property("skyname")
            if sky:
                scene.hammerpp.skyname = sky
            world_ch = [c for c in blk.children if c.name == "solid"]
            n_w = max(1, len(world_ch))
            for wi, ch in enumerate(world_ch):
                if (wi & 63) == 0:
                    loading_overlay.update_loading(12.0 + 38.0 * (wi / n_w), "Reading Chunks...")
                if ch.name == "solid":
                    solid = sc.BrushSolid.from_vmf(ch)
                    side_blks = [c for c in ch.children if c.name == "side"]
                    has_disp = any(
                        any(sub.name == "dispinfo" for sub in sb.children)
                        for sb in side_blks
                    )
                    if has_disp:
                        bobj = _build_brush_object(solid, f"world_solid_{solid.id}", col)
                        bobj.hide_viewport = True
                        bobj["source_has_disp"] = True
                        for idx, side_blk in enumerate(side_blks):
                            for sub in side_blk.children:
                                if sub.name == "dispinfo" and idx < len(solid.sides):
                                    s = solid.sides[idx]
                                    if len(s.winding.pts) == 4:
                                        disp = sc.Displacement.from_vmf(sub)
                                        _build_disp_object(
                                            disp,
                                            list(s.winding.pts),
                                            s.plane.normal,
                                            f"disp_{solid.id}_{s.id}",
                                            s.material,
                                            col,
                                            side_uv=s.uv,
                                        )
                    elif use_chunking:
                        # Group static world brushes into 2048x2048 spatial chunks for 60+ FPS on huge maps
                        all_pts = [p for s in solid.sides for p in s.winding.pts]
                        if all_pts:
                            cx = int(sum(p.x for p in all_pts) / len(all_pts) // 2048)
                            cy = int(sum(p.y for p in all_pts) / len(all_pts) // 2048)
                        else:
                            cx, cy = 0, 0
                        world_chunks.setdefault((cx, cy), []).append(solid)
                    else:
                        _build_brush_object(solid, f"world_solid_{solid.id}", col)
        elif blk.name == "entity":
            if (blk_idx & 31) == 0:
                loading_overlay.update_loading(50.0 + 35.0 * (blk_idx / total_blocks), "Loading Entities & Models...")
            solid_children = [c for c in blk.children if c.name == "solid"]
            if solid_children:
                cls = blk.get_property("classname") or "func_detail"
                ent_id = int(blk.get_property("id") or "0")
                if use_chunking and len(solid_children) > 1:
                    sols = [sc.BrushSolid.from_vmf(sc_blk) for sc_blk in solid_children]
                    _build_merged_brushes_object(sols, f"{cls}_{ent_id}", col, cls, ent_id)
                else:
                    for sc_blk in solid_children:
                        solid = sc.BrushSolid.from_vmf(sc_blk)
                        _build_brush_object(solid, f"{cls}_{ent_id}_solid_{solid.id}", col, cls, ent_id)
            else:
                _create_point_entity_object(blk, col)
        elif blk.name == "visgroups":
            # Clear previous map's User VisGroups and recursively parse nested Hammer++ visgroup trees
            vgs = scene.hammerpp.visgroups
            for idx in range(len(vgs) - 1, -1, -1):
                if not vgs[idx].is_auto:
                    vgs.remove(idx)

            def _add_vg_tree(parent_blk, parent_name: str):
                for vg in parent_blk.children:
                    if vg.name == "visgroup":
                        item = vgs.add()
                        item.name = vg.get_property("name") or "VisGroup"
                        item.visgroup_id = int(vg.get_property("visgroupid") or "0")
                        item.visible = True
                        item.is_auto = False
                        item.parent_group = parent_name
                        item.expanded = True
                        _add_vg_tree(vg, item.name)

            _add_vg_tree(blk, "")

        elif blk.name == "cameras":
            cam_pos, cam_look = None, None
            for ch in blk.children:
                if ch.name == "camera":
                    ps = ch.get_property("position")
                    ls = ch.get_property("look")
                    if ps and ls:
                        pvals = [float(x) for x in ps.strip("[] ").split()[:3]]
                        lvals = [float(x) for x in ls.strip("[] ").split()[:3]]
                        if len(pvals) == 3 and len(lvals) == 3:
                            cam_pos = Vector(pvals)
                            cam_look = Vector(lvals)
                            break
            if cam_pos is not None and cam_look is not None and not bpy.app.background:
                try:
                    from mathutils import Matrix
                    fwd = (cam_look - cam_pos).normalized()
                    right = fwd.cross(Vector((0.0, 0.0, 1.0)))
                    if right.length < 1e-4:
                        right = Vector((1.0, 0.0, 0.0))
                    right.normalize()
                    up = right.cross(fwd).normalized()
                    m = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z)))
                    for win in bpy.context.window_manager.windows:
                        for area in win.screen.areas:
                            if area.type == "VIEW_3D" and area.spaces.active.region_3d.view_perspective == "PERSP":
                                r3d = area.spaces.active.region_3d
                                r3d.view_rotation = m.to_quaternion()
                                r3d.view_distance = 128.0
                                r3d.view_location = cam_pos + fwd * 128.0
                except Exception:
                    pass

    # Emit spatial world chunks (if large map)
    n_chunks = max(1, len(world_chunks))
    for ci, ((cx, cy), sols) in enumerate(world_chunks.items()):
        loading_overlay.update_loading(85.0 + 10.0 * (ci / n_chunks), "Building World Chunks...")
        _build_merged_brushes_object(sols, f"world_chunk_{cx}_{cy}", col, "worldspawn", 0)

    loading_overlay.update_loading(96.0, "Building GPU Batches...", force=True)

    try:
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
    except Exception:
        pass
    try:
        from . import lighting_preview
        amb_rgb, amb_str, sun_rgb = lighting_preview.sync_source_lights(scene, enable_shadows=scene.hammerpp.preview_shadows)
        lighting_preview.sync_world_sky_and_fog(scene, amb_rgb, amb_str, sun_rgb)
        if scene.hammerpp.viewport_3d_mode == "LIGHTING_PREVIEW":
            lighting_preview.apply_3d_viewport_mode(context, "LIGHTING_PREVIEW")
    except Exception:
        pass

    return doc


def export_scene_to_vmf(context, vmf_path: str):
    if sc is None:
        raise RuntimeError("_source_core C++20 module not loaded")
    scene = context.scene
    st = scene.hammerpp

    doc = sc.VmfDocument()
    top_blocks = []

    # versioninfo
    vi = sc.VmfBlock()
    vi.name = "versioninfo"
    vi.add_property("editorversion", "400")
    vi.add_property("editorbuild", "8864")
    vi.add_property("mapversion", "1")
    vi.add_property("formatversion", "100")
    vi.add_property("prefab", "0")
    top_blocks.append(vi)

    # visgroups
    vgs = sc.VmfBlock()
    vgs.name = "visgroups"
    vg_children = []
    for item in st.visgroups:
        if not item.is_auto:
            vg = sc.VmfBlock()
            vg.name = "visgroup"
            vg.add_property("name", item.name)
            vg.add_property("visgroupid", str(item.visgroup_id))
            vg_children.append(vg)
    vgs.children = vg_children
    top_blocks.append(vgs)

    # viewsettings
    vs = sc.VmfBlock()
    vs.name = "viewsettings"
    vs.add_property("bSnapToGrid", "1" if st.snap_to_grid else "0")
    vs.add_property("bShowGrid", "1" if st.show_grid else "0")
    vs.add_property("nGridSpacing", str(st.grid_size))
    top_blocks.append(vs)

    # world
    world = sc.VmfBlock()
    world.name = "world"
    world.add_property("id", "1")
    world.add_property("mapversion", "1")
    world.add_property("classname", "worldspawn")
    world.add_property("skyname", st.skyname or "sky_day01_01")

    next_id = 2
    next_side_id = 1
    world_children = []
    brush_entities = {}
    brush_entity_children = {}

    def _solid_to_vmf_precise(solid_obj):
        """Export solid to VMF with Hammer++ vertices_plus exact vertex arrays (prevents vertex drift)."""
        solid_obj.build_windings()
        sblk = solid_obj.to_vmf()
        try:
            sides = solid_obj.sides
            new_children = []
            s_idx = 0
            for ch in sblk.children:
                if ch.name == "side" and s_idx < len(sides):
                    pts = sides[s_idx].winding.pts
                    s_idx += 1
                    if len(pts) >= 3:
                        vp = sc.VmfBlock()
                        vp.name = "vertices_plus"
                        for v in pts:
                            vp.add_property("v", f"{v.x:g} {v.y:g} {v.z:g}")
                        sub = list(ch.children)
                        sub.append(vp)
                        ch.children = sub
                new_children.append(ch)
            sblk.children = new_children
        except Exception:
            pass
        return sblk

    def _emit_solid_to_target(solid_obj, cls_name, ent_id_val):
        nonlocal next_id
        sblk = _solid_to_vmf_precise(solid_obj)
        if cls_name == "worldspawn":
            world_children.append(sblk)
        else:
            eid = int(ent_id_val)
            if eid == 0:
                eid = next_id
                next_id += 1
            if eid not in brush_entities:
                eb = sc.VmfBlock()
                eb.name = "entity"
                eb.add_property("id", str(eid))
                eb.add_property("classname", cls_name)
                brush_entities[eid] = eb
                brush_entity_children[eid] = []
            brush_entity_children[eid].append(sblk)

    for obj in scene.objects:
        if obj.get("source_opt_removed", False):
            continue
        stype = obj.get("source_type", "")
        if stype == "brush":
            cls = obj.get("source_classname", "worldspawn")
            mat_world = obj.matrix_world
            chunk_json = obj.get("source_chunk_solids_json", "")
            if chunk_json:
                try:
                    for sol_entry in json.loads(chunk_json):
                        solid = sc.BrushSolid()
                        solid.id = int(sol_entry.get("id", next_id))
                        next_id = max(next_id, solid.id + 1)
                        sides_list = []
                        for sm in sol_entry.get("sides", []):
                            side = sc.BrushSide()
                            side.id = next_side_id
                            next_side_id += 1
                            p_world = [mat_world @ Vector(p) for p in sm["pts"]]
                            side.plane = sc.Plane.from_points(
                                sc.Vec3(p_world[0].x, p_world[0].y, p_world[0].z),
                                sc.Vec3(p_world[1].x, p_world[1].y, p_world[1].z),
                                sc.Vec3(p_world[2].x, p_world[2].y, p_world[2].z),
                            )
                            side.material = sm.get("material", st.current_material)
                            side.uv.align_to_world(side.plane.normal)
                            side.uv.lightmap_scale = int(sm.get("lightmapscale", 16))
                            side.uv.smoothing_groups = int(sm.get("smoothing_groups", 0))
                            sides_list.append(side)
                        solid.sides = sides_list
                        solid.build_windings()
                        if solid.is_valid_convex():
                            _emit_solid_to_target(solid, cls, obj.get("source_entity_id", 0))
                    continue
                except Exception:
                    pass
            sides_json = obj.get("source_sides_json", "")
            solid = None
            if sides_json:
                try:
                    smeta = json.loads(sides_json)
                    solid = sc.BrushSolid()
                    solid.id = int(obj.get("source_id", next_id))
                    next_id = max(next_id, solid.id + 1)
                    sides_list = []
                    for sm in smeta:
                        side = sc.BrushSide()
                        side.id = next_side_id
                        next_side_id += 1
                        p_world = [mat_world @ Vector(p) for p in sm["pts"]]
                        side.plane = sc.Plane.from_points(
                            sc.Vec3(p_world[0].x, p_world[0].y, p_world[0].z),
                            sc.Vec3(p_world[1].x, p_world[1].y, p_world[1].z),
                            sc.Vec3(p_world[2].x, p_world[2].y, p_world[2].z),
                        )
                        side.material = sm.get("material", st.current_material)
                        side.uv.align_to_world(side.plane.normal)
                        side.uv.lightmap_scale = int(sm.get("lightmapscale", 16))
                        side.uv.smoothing_groups = int(sm.get("smoothing_groups", 0))
                        sides_list.append(side)
                    solid.sides = sides_list
                    solid.snap_planes_to_grid(1.0)
                except Exception:
                    solid = None

            if solid is None or not solid.is_valid_convex():
                corners = [mat_world @ Vector(c) for c in obj.bound_box]
                mins = sc.Vec3(min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners))
                maxs = sc.Vec3(max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners))
                solid = sc.BrushSolid.create_box(mins, maxs, st.current_material, next_id, next_side_id)
                next_id += 1
                next_side_id += 6

            sblk = _solid_to_vmf_precise(solid)
            if cls == "worldspawn":
                world_children.append(sblk)
            else:
                ent_id = int(obj.get("source_entity_id", next_id))
                if ent_id == 0:
                    ent_id = next_id
                    next_id += 1
                if ent_id not in brush_entities:
                    eb = sc.VmfBlock()
                    eb.name = "entity"
                    eb.add_property("id", str(ent_id))
                    eb.add_property("classname", cls)
                    brush_entities[ent_id] = eb
                    brush_entity_children[ent_id] = []
                brush_entity_children[ent_id].append(sblk)

    world.children = world_children
    top_blocks.append(world)

    for ent_id, eb in brush_entities.items():
        eb.children = brush_entity_children[ent_id]
        top_blocks.append(eb)

    # Point entities
    for obj in scene.objects:
        if obj.get("source_type", "") == "entity":
            eb = sc.VmfBlock()
            eb.name = "entity"
            kv = json.loads(obj.get("source_kv_json", "{}"))
            kv["id"] = str(obj.get("source_id", next_id))
            next_id += 1
            kv["classname"] = obj.get("source_classname", "info_null")
            loc = obj.location
            kv["origin"] = f"{round(loc.x, 3):g} {round(loc.y, 3):g} {round(loc.z, 3):g}"
            for k, v in kv.items():
                eb.add_property(str(k), str(v))
            conns = json.loads(obj.get("source_connections_json", "[]"))
            if conns:
                cb = sc.VmfBlock()
                cb.name = "connections"
                for ck, cv in conns:
                    cb.add_property(str(ck), str(cv))
                eb.children = [cb]
            top_blocks.append(eb)

    doc.blocks = top_blocks
    doc.save_file(vmf_path)
    st.current_vmf_path = vmf_path
    try:
        from .. import state as _state
        _state.update_hammerpp_window_title(scene)
    except Exception:
        pass
    return doc
