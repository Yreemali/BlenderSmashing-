"""Hammer++ Section 4 — Instances, Multi-Cordon, Quick Editor-Only Toggle & Jumpman Mode:
1. Create Instance from Selection + Instance Preview (func_instance workflow)
2. Multi-Cordon Manager (multiple named Cordon boxes stored in scene.hammerpp.cordons_json)
3. Quick Toggle Editor-Only Objects (Alt+O / Ctrl+Shift+F2 — hides/restores helpers, toolbrushes, nodraw, I/O)
4. Jumpman Mode (Source Engine FP player walk/jump/crouch/gravity playtest right inside the 3D viewport!)
"""

import json
import math
import os
import time
import bpy
import bmesh
from mathutils import Matrix, Vector

try:
    import _source_core as sc
except ImportError:
    sc = None


_SAVED_EDITOR_ONLY_STATE = None
_CORDON_GPU_BATCH = None
_CORDON_CACHE_KEY = None


def _tag_all_3d(context):
    if not bpy.app.background and context.screen:
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()


# ==================== 1. CREATE INSTANCE FROM SELECTION + PREVIEW ====================

class HAMMERPP_OT_create_instance_from_selection(bpy.types.Operator):
    """Create a func_instance .vmf from the current selection and replace in-place."""
    bl_idname = "hammerpp.create_instance_from_selection"
    bl_label = "Create Instance from Selection..."
    bl_description = "Export selected brushes/entities into an instance .vmf and replace them with a func_instance"
    bl_options = {"UNDO"}

    instance_name: bpy.props.StringProperty(
        name="Instance Name",
        default="my_instance",
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if not sel:
            self.report({"WARNING"}, "Select one or more objects first")
            return {"CANCELLED"}

        st = context.scene.hammerpp
        base_dir = os.path.dirname(st.current_vmf_path) if st.current_vmf_path else os.path.expanduser("~/blendersmashing_instances")
        inst_dir = os.path.join(base_dir, "instances")
        os.makedirs(inst_dir, exist_ok=True)
        clean = "".join(c for c in self.instance_name if c.isalnum() or c in ("_", "-")) or "my_instance"
        inst_path = os.path.join(inst_dir, f"{clean}.vmf")

        # Compute pivot (snapped to grid)
        pts = []
        for o in sel:
            if o.type == "MESH" and o.data is not None:
                pts.extend(o.matrix_world @ Vector(c) for c in o.bound_box)
            else:
                pts.append(o.matrix_world.translation.copy())
        g = max(1.0, float(st.grid_size))
        pivot = Vector((
            round(((min(p.x for p in pts) + max(p.x for p in pts)) * 0.5) / g) * g,
            round(((min(p.y for p in pts) + max(p.y for p in pts)) * 0.5) / g) * g,
            round(min(p.z for p in pts) / g) * g,
        ))

        # Write standalone instance VMF (re-centered around pivot) via C++20 VmfDocument
        if sc is not None:
            doc = sc.VmfDocument()
            vi = sc.VmfBlock()
            vi.name = "versioninfo"
            vi.add_property("editorversion", "400")
            vi.add_property("formatversion", "100")
            vi.add_property("prefab", "0")
            world = sc.VmfBlock()
            world.name = "world"
            world.add_property("id", "1")
            world.add_property("classname", "worldspawn")
            w_children = []
            ent_blocks = []
            nid = 2
            for o in sel:
                stype = o.get("source_type", "")
                if stype == "brush" and o.type == "MESH":
                    mw = o.matrix_world
                    corners = [(mw @ Vector(c)) - pivot for c in o.bound_box]
                    mn = sc.Vec3(min(c.x for c in corners), min(c.y for c in corners), min(c.z for c in corners))
                    mx = sc.Vec3(max(c.x for c in corners), max(c.y for c in corners), max(c.z for c in corners))
                    mat_n = o.data.materials[0].name if o.data.materials and o.data.materials[0] else st.current_material
                    sol = sc.BrushSolid.create_box(mn, mx, mat_n, nid, nid * 10)
                    nid += 1
                    w_children.append(sol.to_vmf())
                elif stype == "entity":
                    eb = sc.VmfBlock()
                    eb.name = "entity"
                    eb.add_property("id", str(nid))
                    nid += 1
                    kv = json.loads(o.get("source_kv_json", "{}") or "{}")
                    rel = o.matrix_world.translation - pivot
                    kv["origin"] = f"{rel.x:g} {rel.y:g} {rel.z:g}"
                    kv.setdefault("classname", o.get("source_classname", "info_target"))
                    for k, v in kv.items():
                        eb.add_property(str(k), str(v))
                    ent_blocks.append(eb)
            world.children = w_children
            doc.blocks = [vi, world, *ent_blocks]
            doc.save_file(inst_path)

        # Build merged visual preview mesh for the func_instance so it remains visible in-place!
        bm = bmesh.new()
        try:
            for o in sel:
                if o.type == "MESH" and o.data is not None:
                    tmp = o.data.copy()
                    tmp.transform(o.matrix_world)
                    bm.from_mesh(tmp)
                    bpy.data.meshes.remove(tmp)
            for v in bm.verts:
                v.co -= pivot
            if len(bm.verts) == 0:
                bmesh.ops.create_cube(bm, size=32.0)
            pmesh = bpy.data.meshes.new(f"inst_{clean}")
            bm.to_mesh(pmesh)
        finally:
            bm.free()

        for o in sel:
            if o.type == "MESH" and o.data and o.data.materials:
                pmesh.materials.append(o.data.materials[0])
                break
        pmesh.update()

        inst_obj = bpy.data.objects.new(f"func_instance_{clean}", pmesh)
        inst_obj.location = pivot
        inst_obj["source_type"] = "entity"
        inst_obj["source_classname"] = "func_instance"
        inst_obj["source_has_mdl_mesh"] = True
        inst_obj["source_kv_json"] = json.dumps({
            "classname": "func_instance",
            "file": f"instances/{clean}.vmf",
            "angles": "0 0 0",
        })
        inst_obj["source_connections_json"] = "[]"
        context.scene.collection.objects.link(inst_obj)

        for o in sel:
            bpy.data.objects.remove(o, do_unlink=True)
        context.view_layer.update()
        for o in context.view_layer.objects:
            if o is not None:
                o.select_set(False)
        inst_obj.select_set(True)
        context.view_layer.objects.active = inst_obj

        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        _tag_all_3d(context)
        self.report({"INFO"}, f"Created func_instance '{clean}.vmf' ({inst_path})")
        return {"FINISHED"}


# ==================== 2. MULTI-CORDON MANAGER ====================

def get_cordons(scene):
    st = getattr(scene, "hammerpp", None)
    if st is None:
        return []
    try:
        arr = json.loads(st.cordons_json)
        if isinstance(arr, list):
            return arr
    except Exception:
        pass
    return []


def save_cordons(scene, arr):
    global _CORDON_CACHE_KEY, _CORDON_GPU_BATCH
    scene.hammerpp.cordons_json = json.dumps(arr)
    _CORDON_CACHE_KEY = None
    _CORDON_GPU_BATCH = None


def draw_multi_cordon_overlay(scene, shader):
    """Draw all enabled Multi-Cordon boxes as crisp red/yellow wireframe bounds (cached VRAM batch)."""
    global _CORDON_CACHE_KEY, _CORDON_GPU_BATCH
    st = getattr(scene, "hammerpp", None)
    if st is None or not st.cordon_enabled:
        return
    cordons = [c for c in get_cordons(scene) if c.get("enabled", True)]
    if not cordons:
        return
    key = st.cordons_json
    if key != _CORDON_CACHE_KEY or _CORDON_GPU_BATCH is None:
        from gpu_extras.batch import batch_for_shader
        verts = []
        for c in cordons:
            x0, y0, z0 = c["mins"]
            x1, y1, z1 = c["maxs"]
            verts.extend([
                (x0, y0, z0), (x1, y0, z0), (x1, y0, z0), (x1, y1, z0),
                (x1, y1, z0), (x0, y1, z0), (x0, y1, z0), (x0, y0, z0),
                (x0, y0, z1), (x1, y0, z1), (x1, y0, z1), (x1, y1, z1),
                (x1, y1, z1), (x0, y1, z1), (x0, y1, z1), (x0, y0, z1),
                (x0, y0, z0), (x0, y0, z1), (x1, y0, z0), (x1, y0, z1),
                (x1, y1, z0), (x1, y1, z1), (x0, y1, z0), (x0, y1, z1),
            ])
        _CORDON_GPU_BATCH = batch_for_shader(shader, "LINES", {"pos": verts}) if verts else None
        _CORDON_CACHE_KEY = key

    if _CORDON_GPU_BATCH is not None:
        import gpu
        gpu.state.line_width_set(2.4)
        shader.bind()
        shader.uniform_float("color", (1.0, 0.25, 0.15, 0.95))
        _CORDON_GPU_BATCH.draw(shader)
        gpu.state.line_width_set(1.0)


class HAMMERPP_OT_cordon_add(bpy.types.Operator):
    """Add a new named Cordon zone (fitted around current selection or 3D camera)."""
    bl_idname = "hammerpp.cordon_add"
    bl_label = "Add Cordon Zone"
    bl_options = {"UNDO"}

    name: bpy.props.StringProperty(name="Cordon Name", default="Cordon")

    def execute(self, context):
        arr = get_cordons(context.scene)
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if sel:
            pts = []
            for o in sel:
                if o.type == "MESH" and o.data is not None:
                    pts.extend(o.matrix_world @ Vector(c) for c in o.bound_box)
                else:
                    pts.append(o.matrix_world.translation.copy())
            pad = 64.0
            mins = [round(min(p.x for p in pts) - pad), round(min(p.y for p in pts) - pad), round(min(p.z for p in pts) - pad)]
            maxs = [round(max(p.x for p in pts) + pad), round(max(p.y for p in pts) + pad), round(max(p.z for p in pts) + pad)]
        else:
            mins = [-512, -512, -128]
            maxs = [512, 512, 512]
        cname = f"{self.name} {len(arr) + 1}" if self.name == "Cordon" else self.name
        arr.append({"name": cname, "enabled": True, "mins": mins, "maxs": maxs})
        context.scene.hammerpp.cordon_enabled = True
        save_cordons(context.scene, arr)
        _tag_all_3d(context)
        self.report({"INFO"}, f"Added Cordon '{cname}' ({mins} -> {maxs})")
        return {"FINISHED"}


class HAMMERPP_OT_cordon_toggle_item(bpy.types.Operator):
    bl_idname = "hammerpp.cordon_toggle_item"
    bl_label = "Toggle Cordon Zone"

    index: bpy.props.IntProperty(default=0)

    def execute(self, context):
        arr = get_cordons(context.scene)
        if 0 <= self.index < len(arr):
            arr[self.index]["enabled"] = not arr[self.index].get("enabled", True)
            save_cordons(context.scene, arr)
            _tag_all_3d(context)
        return {"FINISHED"}


class HAMMERPP_OT_cordon_remove_item(bpy.types.Operator):
    bl_idname = "hammerpp.cordon_remove_item"
    bl_label = "Remove Cordon Zone"
    bl_options = {"UNDO"}

    index: bpy.props.IntProperty(default=0)

    def execute(self, context):
        arr = get_cordons(context.scene)
        if 0 <= self.index < len(arr):
            removed = arr.pop(self.index)
            save_cordons(context.scene, arr)
            _tag_all_3d(context)
            self.report({"INFO"}, f"Removed Cordon '{removed['name']}'")
        return {"FINISHED"}


# ==================== 3. QUICK HIDE EDITOR-ONLY (Alt+O / Ctrl+Shift+F2) ====================

class HAMMERPP_OT_toggle_editor_only(bpy.types.Operator):
    """Quick-toggle all editor-only objects (helpers, toolbrushes, nodraw, I/O lines, 3D grid) via Alt+O / Ctrl+Shift+F2."""
    bl_idname = "hammerpp.toggle_editor_only"
    bl_label = "Toggle Editor-Only Objects (Alt+O)"
    bl_description = "Instantly hide or restore all helpers, toolbrushes, NODRAW brushes, I/O lines, and 3D grid"

    def execute(self, context):
        global _SAVED_EDITOR_ONLY_STATE
        st = context.scene.hammerpp
        props = ("show_helpers", "show_toolbrushes", "show_nodraw_brushes", "show_io_lines", "show_3d_grid")
        if _SAVED_EDITOR_ONLY_STATE is None:
            _SAVED_EDITOR_ONLY_STATE = {p: bool(getattr(st, p, True)) for p in props}
            for p in props:
                setattr(st, p, False)
            msg = "Editor-only objects HIDDEN (clean game view)"
        else:
            for p, val in _SAVED_EDITOR_ONLY_STATE.items():
                setattr(st, p, val)
            _SAVED_EDITOR_ONLY_STATE = None
            msg = "Editor-only objects RESTORED"
        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()
        _tag_all_3d(context)
        self.report({"INFO"}, msg)
        return {"FINISHED"}


# ==================== 4. JUMPMAN MODE (FIRST-PERSON PLAYTEST IN 3D) ====================

class HAMMERPP_OT_jumpman_mode(bpy.types.Operator):
    """Hammer++ Jumpman Mode: walk, jump, crouch, and playtest your map with Source gravity right in the 3D viewport!"""
    bl_idname = "hammerpp.jumpman_mode"
    bl_label = "Jumpman Mode (Playtest in 3D)"
    bl_description = "Walk, jump (Space), crouch (Ctrl), and sprint (Shift) around your map with Source gravity in the 3D viewport"

    def _apply_cam(self, context):
        cp = math.cos(self.pitch)
        fwd = Vector((-math.sin(self.yaw) * cp, math.cos(self.yaw) * cp, math.sin(self.pitch))).normalized()
        right = fwd.cross(Vector((0.0, 0.0, 1.0))).normalized()
        up = right.cross(fwd).normalized()
        rot = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z))).to_quaternion()
        r3d = self.r3d
        r3d.view_rotation = rot
        r3d.view_distance = 1.0
        eye_h = 36.0 if self.crouching else 64.0
        eye = self.feet + Vector((0.0, 0.0, eye_h))
        r3d.view_location = eye + fwd * 1.0
        self.area.tag_redraw()

    def invoke(self, context, event):
        if bpy.app.background:
            return {"FINISHED"}
        target_area = None
        for a in context.screen.areas:
            if a.type == "VIEW_3D" and a.spaces.active.region_3d.view_perspective == "PERSP":
                target_area = a
                break
        if target_area is None:
            self.report({"WARNING"}, "No 3D Perspective viewport found")
            return {"CANCELLED"}

        self.area = target_area
        self.r3d = target_area.spaces.active.region_3d
        # Save original editor camera to restore on exit
        self._saved_loc = self.r3d.view_location.copy()
        self._saved_rot = self.r3d.view_rotation.copy()
        self._saved_dist = self.r3d.view_distance

        # Spawn at info_player_start if available, else current 3D camera eye
        spawn_pos = None
        for obj in context.scene.objects:
            if (obj.get("source_classname", "") or "").lower().startswith("info_player_"):
                spawn_pos = obj.matrix_world.translation.copy()
                break
        if spawn_pos is None:
            fwd0 = self.r3d.view_rotation @ Vector((0.0, 0.0, -1.0))
            eye0 = self.r3d.view_location - fwd0 * self.r3d.view_distance
            spawn_pos = eye0 - Vector((0.0, 0.0, 64.0))

        self.feet = spawn_pos
        self.vel = Vector((0.0, 0.0, 0.0))
        self.on_ground = False
        self.crouching = False
        fwd_init = (self.r3d.view_rotation @ Vector((0.0, 0.0, -1.0))).normalized()
        self.yaw = math.atan2(-fwd_init.x, fwd_init.y)
        self.pitch = max(-1.45, min(1.45, math.asin(max(-1.0, min(1.0, fwd_init.z)))))
        self.keys = set()
        self._last_time = time.monotonic()

        # Center cursor in 3D viewport for FPS look
        self._cx = target_area.x + target_area.width // 2
        self._cy = target_area.y + target_area.height // 2
        context.window.cursor_warp(self._cx, self._cy)
        context.window.cursor_set("NONE")
        self._timer = context.window_manager.event_timer_add(0.016, window=context.window)
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set(
            "JUMPMAN MODE  |  [WASD] Walk   [Space] Jump   [Ctrl] Crouch   [Shift] Sprint   [ESC] Exit to Editor"
        )
        self._apply_cam(context)
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        if getattr(self, "_timer", None) is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None
        context.window.cursor_set("DEFAULT")
        context.workspace.status_text_set(None)
        self.r3d.view_location = self._saved_loc
        self.r3d.view_rotation = self._saved_rot
        self.r3d.view_distance = self._saved_dist
        self.area.tag_redraw()
        return {"FINISHED"}

    def modal(self, context, event):
        if event.type in {"ESC", "WINDOW_DEACTIVATE"} and event.value == "PRESS":
            return self._finish(context)

        if event.type in {"W", "A", "S", "D", "SPACE", "LEFT_SHIFT", "RIGHT_SHIFT", "LEFT_CTRL", "RIGHT_CTRL"}:
            if event.value == "PRESS":
                self.keys.add(event.type)
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            dx = event.mouse_x - self._cx
            dy = event.mouse_y - self._cy
            if dx != 0 or dy != 0:
                sens = 0.0024
                self.yaw -= dx * sens
                self.pitch = max(-1.48, min(1.48, self.pitch + dy * sens))
                context.window.cursor_warp(self._cx, self._cy)
            return {"RUNNING_MODAL"}

        if event.type == "TIMER":
            now = time.monotonic()
            dt = max(0.004, min(0.05, now - self._last_time))
            self._last_time = now

            self.crouching = ("LEFT_CTRL" in self.keys or "RIGHT_CTRL" in self.keys)
            speed = 160.0 if self.crouching else (460.0 if ("LEFT_SHIFT" in self.keys or "RIGHT_SHIFT" in self.keys) else 320.0)
            fwd = Vector((-math.sin(self.yaw), math.cos(self.yaw), 0.0)).normalized()
            right = Vector((math.cos(self.yaw), math.sin(self.yaw), 0.0)).normalized()

            wish = Vector((0.0, 0.0, 0.0))
            if "W" in self.keys: wish += fwd
            if "S" in self.keys: wish -= fwd
            if "D" in self.keys: wish += right
            if "A" in self.keys: wish -= right
            if wish.length > 1e-4:
                wish.normalize()

            # Horizontal wall collision check via ray_cast at waist height (feet + 28 HU)
            deps = context.view_layer.depsgraph
            step_xy = wish * (speed * dt)
            if step_xy.length > 0.01:
                waist = self.feet + Vector((0.0, 0.0, 28.0))
                hit_w, _hl, _hn, _hi, _ho, _hm = context.scene.ray_cast(deps, waist, step_xy.normalized(), distance=step_xy.length + 18.0)
                if not hit_w:
                    self.feet.x += step_xy.x
                    self.feet.y += step_xy.y

            # Source Engine gravity (800 HU/s^2) & Jump (290 HU/s)
            if self.on_ground and "SPACE" in self.keys:
                self.vel.z = 290.0
                self.on_ground = False

            self.vel.z -= 800.0 * dt
            self.feet.z += self.vel.z * dt

            # Downward ground raycast from waist to feet
            probe_orig = self.feet + Vector((0.0, 0.0, 32.0))
            hit_g, gloc, _gn, _gi, _go, _gm = context.scene.ray_cast(deps, probe_orig, Vector((0.0, 0.0, -1.0)), distance=40.0)
            if hit_g and self.vel.z <= 0.0 and gloc.z >= self.feet.z - 6.0:
                self.feet.z = gloc.z
                self.vel.z = 0.0
                self.on_ground = True
            else:
                self.on_ground = False

            # Safety floor if player falls out of void
            if self.feet.z < -8192.0:
                self.feet.z = 64.0
                self.vel.z = 0.0

            self._apply_cam(context)
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


CLASSES = (
    HAMMERPP_OT_create_instance_from_selection,
    HAMMERPP_OT_cordon_add,
    HAMMERPP_OT_cordon_toggle_item,
    HAMMERPP_OT_cordon_remove_item,
    HAMMERPP_OT_toggle_editor_only,
    HAMMERPP_OT_jumpman_mode,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
