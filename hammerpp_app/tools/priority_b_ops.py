import json
import math
import os
import bpy
from bpy_extras import view3d_utils
from mathutils import Vector
from . import vmf_bridge
from .. import textures

try:
    import _source_core as sc
except ImportError:
    sc = None


# ==================== 1. CONVEX PRIMITIVE GENERATORS (New Objects) ====================

def _make_side(side_id: int, p0, p1, p2, material: str):
    s = sc.BrushSide()
    s.id = side_id
    s.plane = sc.Plane.from_points(sc.Vec3(*p0), sc.Vec3(*p1), sc.Vec3(*p2))
    s.material = material
    s.uv.align_to_world(s.plane.normal)
    return s


def _create_cylinder_solid(center, radius, height, faces, material, solid_id):
    cx, cy, cz = center
    z0, z1 = cz, cz + height
    sides = [
        _make_side(1, (cx - radius, cy + radius, z1), (cx + radius, cy + radius, z1), (cx + radius, cy - radius, z1), material),
        _make_side(2, (cx - radius, cy - radius, z0), (cx + radius, cy - radius, z0), (cx + radius, cy + radius, z0), material),
    ]
    n = max(3, min(32, int(faces)))
    for i in range(n):
        a0 = 2.0 * math.pi * i / n
        a1 = 2.0 * math.pi * ((i + 1) % n) / n
        p0 = (cx + radius * math.cos(a0), cy + radius * math.sin(a0), z1)
        p1 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1), z1)
        p2 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1), z0)
        sides.append(_make_side(i + 3, p0, p1, p2, material))
    sol = sc.BrushSolid()
    sol.id = solid_id
    sol.sides = sides
    sol.build_windings()
    return sol


def _create_spike_solid(center, radius, height, faces, material, solid_id):
    cx, cy, cz = center
    z0, z1 = cz, cz + height
    apex = (cx, cy, z1)
    sides = [
        _make_side(1, (cx - radius, cy - radius, z0), (cx + radius, cy - radius, z0), (cx + radius, cy + radius, z0), material),
    ]
    n = max(3, min(32, int(faces)))
    for i in range(n):
        a0 = 2.0 * math.pi * i / n
        a1 = 2.0 * math.pi * ((i + 1) % n) / n
        p0 = (cx + radius * math.cos(a0), cy + radius * math.sin(a0), z0)
        p1 = (cx + radius * math.cos(a1), cy + radius * math.sin(a1), z0)
        sides.append(_make_side(i + 2, apex, p1, p0, material))
    sol = sc.BrushSolid()
    sol.id = solid_id
    sol.sides = sides
    sol.build_windings()
    return sol


class HAMMERPP_OT_create_primitive(bpy.types.Operator):
    """Create the selected Hammer++ New Objects primitive (block, wedge, cylinder, spike, sphere, arch, torus)."""
    bl_idname = "hammerpp.create_primitive"
    bl_label = "Create Object"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        st = context.scene.hammerpp
        if st.active_tool == "ENTITY":
            cls = st.current_entity_class or "info_player_start"
            obj = bpy.data.objects.new(f"{cls}_{len(context.scene.objects)+1}", None)
            obj.empty_display_type = "PLAIN_AXES"
            obj.empty_display_size = 0.01
            obj.location = Vector((0.0, 0.0, 16.0))
            context.scene.collection.objects.link(obj)
            obj["source_type"] = "entity"
            obj["source_id"] = len(context.scene.objects) + 10
            obj["source_classname"] = cls
            obj["source_kv_json"] = json.dumps({"classname": cls, "angles": "0 0 0"})
            obj["source_connections_json"] = "[]"
            return {"FINISHED"}

        kind = st.new_object_type
        mat = st.current_material
        faces = st.new_object_faces
        base_id = len(context.scene.objects) + 2
        created = []

        if kind == "BLOCK":
            sol = sc.BrushSolid.create_box(sc.Vec3(-64, -64, 0), sc.Vec3(64, 64, 64), mat, base_id, 1)
            created.append(vmf_bridge._build_brush_object(sol, f"block_{sol.id}", context.scene.collection))
        elif kind == "WEDGE":
            sol = sc.BrushSolid.create_box(sc.Vec3(-64, -64, 0), sc.Vec3(64, 64, 64), mat, base_id, 1)
            diag = sc.Plane.from_points(sc.Vec3(-64, -64, 64), sc.Vec3(64, -64, 0), sc.Vec3(64, 64, 0))
            sol.clip_by_plane(diag, mat)
            created.append(vmf_bridge._build_brush_object(sol, f"wedge_{sol.id}", context.scene.collection))
        elif kind == "CYLINDER":
            sol = _create_cylinder_solid((0, 0, 0), 64.0, 64.0, faces, mat, base_id)
            if sol.is_valid_convex():
                created.append(vmf_bridge._build_brush_object(sol, f"cylinder_{sol.id}", context.scene.collection))
        elif kind == "SPIKE":
            sol = _create_spike_solid((0, 0, 0), 64.0, 96.0, faces, mat, base_id)
            if sol.is_valid_convex():
                created.append(vmf_bridge._build_brush_object(sol, f"spike_{sol.id}", context.scene.collection))
        elif kind == "SPHERE":
            # Convex faceted polyhedron sphere approximation from tangent half-spaces
            r = 64.0
            sides = []
            sid = 1
            rings = max(3, min(6, faces // 2))
            segs = max(6, min(12, faces))
            for ri in range(rings + 1):
                phi = -math.pi * 0.5 + math.pi * (ri / rings)
                for si in range(segs):
                    if ri in (0, rings) and si > 0:
                        continue
                    theta = 2.0 * math.pi * si / segs
                    n = Vector((math.cos(phi) * math.cos(theta), math.cos(phi) * math.sin(theta), math.sin(phi))).normalized()
                    p0 = Vector((0, 0, 64)) + n * r
                    t1 = n.cross(Vector((0, 0, 1)) if abs(n.z) < 0.9 else Vector((1, 0, 0))).normalized()
                    t2 = n.cross(t1).normalized()
                    sides.append(_make_side(sid, p0, p0 + t2 * 16, p0 + t1 * 16, mat))
                    sid += 1
            sol = sc.BrushSolid()
            sol.id = base_id
            sol.sides = sides
            if sol.build_windings():
                created.append(vmf_bridge._build_brush_object(sol, f"sphere_{sol.id}", context.scene.collection))
        elif kind in ("ARCH", "TORUS"):
            # Multi-brush convex segments forming a valid Source Engine arch/torus
            segs = max(4, min(16, faces))
            arc = math.pi if kind == "ARCH" else 2.0 * math.pi
            r_in, r_out, depth = 64.0, 96.0, 32.0
            for i in range(segs):
                a0 = arc * i / segs
                a1 = arc * (i + 1) / segs
                c0, s0 = math.cos(a0), math.sin(a0)
                c1, s1 = math.cos(a1), math.sin(a1)
                if kind == "ARCH":
                    # Arch in XZ plane
                    p_in0, p_out0 = (r_in * c0, -depth, r_in * s0), (r_out * c0, -depth, r_out * s0)
                    p_in1, p_out1 = (r_in * c1, -depth, r_in * s1), (r_out * c1, -depth, r_out * s1)
                    bmin = sc.Vec3(min(p_in0[0], p_out0[0], p_in1[0], p_out1[0]), -depth, min(p_in0[2], p_out0[2], p_in1[2], p_out1[2]))
                    bmax = sc.Vec3(max(p_in0[0], p_out0[0], p_in1[0], p_out1[0]), depth, max(p_in0[2], p_out0[2], p_in1[2], p_out1[2]))
                else:
                    # Torus in XY plane
                    bmin = sc.Vec3(min(r_in * c0, r_out * c0, r_in * c1, r_out * c1), min(r_in * s0, r_out * s0, r_in * s1, r_out * s1), 0.0)
                    bmax = sc.Vec3(max(r_in * c0, r_out * c0, r_in * c1, r_out * c1), max(r_in * s0, r_out * s0, r_in * s1, r_out * s1), depth)
                if bmax.x - bmin.x < 2.0:
                    bmax.x = bmin.x + 8.0
                if bmax.y - bmin.y < 2.0:
                    bmax.y = bmin.y + 8.0
                if bmax.z - bmin.z < 2.0:
                    bmax.z = bmin.z + 8.0
                sol = sc.BrushSolid.create_box(bmin, bmax, mat, base_id + i, 1)
                created.append(vmf_bridge._build_brush_object(sol, f"{kind.lower()}_{sol.id}", context.scene.collection))

        bpy.ops.object.select_all(action="DESELECT")
        for o in created:
            o.select_set(True)
        if created:
            context.view_layer.objects.active = created[0]
        self.report({"INFO"}, f"Created {kind.lower()} ({len(created)} convex brush(es))")
        return {"FINISHED"}


# ==================== 2. SEARCH & REPLACE (Ctrl+Shift+F) ====================

class HAMMERPP_OT_search_replace(bpy.types.Operator):
    bl_idname = "hammerpp.search_replace"
    bl_label = "Search & Replace (Ctrl+Shift+F)"
    bl_options = {"REGISTER", "UNDO"}

    find_text: bpy.props.StringProperty(name="Find", default="")
    replace_text: bpy.props.StringProperty(name="Replace With", default="")
    selection_only: bpy.props.BoolProperty(name="Selection Only", default=False)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        if not self.find_text:
            return {"CANCELLED"}
        targets = context.selected_objects if self.selection_only else context.scene.objects
        hits = 0
        for obj in targets:
            for key in ("source_kv_json", "source_connections_json"):
                raw = obj.get(key, "")
                if raw and self.find_text in raw:
                    obj[key] = raw.replace(self.find_text, self.replace_text)
                    hits += 1
        self.report({"INFO"}, f"Replaced occurrences in {hits} entity block(s)")
        return {"FINISHED"}


# ==================== 3. MODEL BROWSER (IDD_MODEL_BROWSER) ====================

class HAMMERPP_OT_model_browser(bpy.types.Operator):
    bl_idname = "hammerpp.model_browser"
    bl_label = "Model Browser"
    bl_options = {"REGISTER", "UNDO"}

    model_path: bpy.props.StringProperty(
        name="Model (.mdl)",
        default="models/props_c17/oildrum001.mdl",
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420)

    def execute(self, context):
        mp = self.model_path.strip()
        if not mp:
            return {"CANCELLED"}
        mesh = textures.get_or_create_mdl_mesh(mp)
        is_err = False
        if mesh is None:
            mesh = textures.get_or_create_error_mdl_mesh()
            is_err = True
        ent_id = len(context.scene.objects) + 10
        obj = bpy.data.objects.new(f"prop_static_{ent_id}", mesh)
        obj.location = Vector((0.0, 0.0, 0.0))
        obj.color = (1.0, 0.08, 0.08, 1.0) if is_err else (0.15, 0.92, 0.85, 1.0)
        context.scene.collection.objects.link(obj)
        obj["source_type"] = "entity"
        obj["source_id"] = ent_id
        obj["source_classname"] = "prop_static"
        obj["source_has_mdl_mesh"] = True
        obj["source_is_error_model"] = is_err
        obj["source_kv_json"] = json.dumps({"classname": "prop_static", "model": mp, "angles": "0 0 0"})
        obj["source_connections_json"] = "[]"
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self.report({"INFO"}, f"Placed prop_static: {mp}" + (" (ERROR fallback)" if is_err else ""))
        return {"FINISHED"}


# ==================== 4. FUNC_INSTANCE COLLAPSE ====================

class HAMMERPP_OT_collapse_instances(bpy.types.Operator):
    bl_idname = "hammerpp.collapse_instances"
    bl_label = "Collapse Instances"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        base_dir = os.path.dirname(context.scene.hammerpp.current_vmf_path or "")
        collapsed = 0
        for obj in list(context.selected_objects):
            if obj.get("source_classname") != "func_instance":
                continue
            kv = json.loads(obj.get("source_kv_json", "{}"))
            inst_file = kv.get("file", "")
            if not inst_file:
                continue
            full_path = inst_file if os.path.isabs(inst_file) else os.path.join(base_dir, inst_file)
            if not os.path.isfile(full_path):
                self.report({"WARNING"}, f"Instance VMF not found: {full_path}")
                continue
            doc = sc.VmfDocument.load_file(full_path)
            offset = obj.location.copy()
            for blk in doc.blocks:
                if blk.name == "world":
                    for ch in blk.children:
                        if ch.name == "solid":
                            sol = sc.BrushSolid.from_vmf(ch)
                            bobj = vmf_bridge._build_brush_object(sol, f"inst_solid_{sol.id}", context.scene.collection)
                            bobj.location += offset
            bpy.data.objects.remove(obj, do_unlink=True)
            collapsed += 1
        self.report({"INFO"}, f"Collapsed {collapsed} func_instance(s)")
        return {"FINISHED"}


# ==================== 5. INTERACTIVE DECAL (Shift+D) & OVERLAY (Shift+O) ====================

class HAMMERPP_OT_place_decal_or_overlay(bpy.types.Operator):
    bl_idname = "hammerpp.place_decal_or_overlay"
    bl_label = "Place Decal / Overlay"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        tool = context.scene.hammerpp.active_tool
        if tool not in ("DECAL", "OVERLAY"):
            return {"PASS_THROUGH"}
        region = context.region
        r3d = context.region_data
        coord = (event.mouse_region_x, event.mouse_region_y)
        ray_orig = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        ray_dir = view3d_utils.region_2d_to_vector_3d(region, r3d, coord)
        hit, loc, norm, _, hit_obj, _ = context.scene.ray_cast(context.view_layer.depsgraph, ray_orig, ray_dir)
        if not hit:
            return {"PASS_THROUGH"}

        cls = "infodecal" if tool == "DECAL" else "info_overlay"
        mat = context.scene.hammerpp.current_material
        ent_id = len(context.scene.objects) + 10
        obj = bpy.data.objects.new(f"{cls}_{ent_id}", None)
        obj.empty_display_type = "PLAIN_AXES"
        obj.empty_display_size = 0.01
        obj.location = loc + norm * 0.5
        context.scene.collection.objects.link(obj)
        obj["source_type"] = "entity"
        obj["source_id"] = ent_id
        obj["source_classname"] = cls
        kv = {"classname": cls, "texture" if cls == "infodecal" else "material": mat}
        obj["source_kv_json"] = json.dumps(kv)
        obj["source_connections_json"] = "[]"
        self.report({"INFO"}, f"Placed {cls} ({mat}) at ({int(loc.x)}, {int(loc.y)}, {int(loc.z)})")
        return {"FINISHED"}


# ==================== 6. OPTIONS / GAME CONFIG DIALOG ====================

class HAMMERPP_OT_options_dialog(bpy.types.Operator):
    bl_idname = "hammerpp.options_dialog"
    bl_label = "Hammer++ Options & Game Content"

    extra_content_dir: bpy.props.StringProperty(
        name="Add Game / Content Directory",
        subtype="DIR_PATH",
        default="",
    )
    autosave_enabled: bpy.props.BoolProperty(name="Enable Autosave", default=True)
    autosave_minutes: bpy.props.IntProperty(name="Autosave Interval (min)", default=5, min=1, max=60)

    def invoke(self, context, event):
        st = context.scene.hammerpp
        self.autosave_enabled = st.autosave_enabled
        self.autosave_minutes = st.autosave_interval_min
        return context.window_manager.invoke_props_dialog(self, width=440)

    def execute(self, context):
        st = context.scene.hammerpp
        st.autosave_enabled = self.autosave_enabled
        st.autosave_interval_min = self.autosave_minutes
        if self.extra_content_dir and os.path.isdir(self.extra_content_dir):
            textures.mount_extra_dir(self.extra_content_dir)
            self.report({"INFO"}, f"Mounted content directory: {self.extra_content_dir}")
        else:
            self.report({"INFO"}, "Saved Hammer++ options")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_create_primitive,
    HAMMERPP_OT_search_replace,
    HAMMERPP_OT_model_browser,
    HAMMERPP_OT_collapse_instances,
    HAMMERPP_OT_place_decal_or_overlay,
    HAMMERPP_OT_options_dialog,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
