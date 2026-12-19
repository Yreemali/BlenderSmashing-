import math
import time
import bpy
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from ..viewport import grid2d


_HANDOFF_MOVE_KEYS = set()


def _snap(val: float, grid: float, enabled: bool) -> float:
    if not enabled or grid <= 0.0:
        return round(val, 2)
    return round(val / grid) * grid


class HAMMERPP_OT_fly_step_3d(bpy.types.Operator):
    """Smooth time-based hold-to-fly WASD movement in 3D camera viewport (Hammer++ speed, works without Z)."""
    bl_idname = "hammerpp.fly_step_3d"
    bl_label = "3D Camera WASD Hold-Fly"
    bl_description = "Fly smoothly in the 3D viewport with WASD + E/Q (Shift = fast, Ctrl = slow)"

    direction: bpy.props.EnumProperty(
        items=[
            ("FORWARD", "Forward", ""),
            ("BACK", "Back", ""),
            ("LEFT", "Left", ""),
            ("RIGHT", "Right", ""),
            ("UP", "Up", ""),
            ("DOWN", "Down", ""),
        ],
        default="FORWARD",
    )
    fast: bpy.props.BoolProperty(default=False)
    from_handoff: bpy.props.BoolProperty(default=False)

    _DIR_TO_KEY = {
        "FORWARD": "W",
        "BACK": "S",
        "LEFT": "A",
        "RIGHT": "D",
        "UP": "E",
        "DOWN": "Q",
    }

    def _apply_step(self, context, dt: float):
        rot_mat = self.r3d.view_rotation.to_matrix()
        fwd = (rot_mat @ Vector((0.0, 0.0, -1.0))).normalized()
        right = (rot_mat @ Vector((1.0, 0.0, 0.0))).normalized()
        # Hammer units per second (independent of viewport FPS)
        if self.shift_held:
            rate = 2800.0
        elif self.ctrl_held:
            rate = 220.0
        else:
            rate = 900.0
        dist = rate * max(0.004, min(0.15, dt))
        delta = Vector((0.0, 0.0, 0.0))
        if "W" in self.keys:
            delta += fwd * dist
        if "S" in self.keys:
            delta -= fwd * dist
        if "D" in self.keys:
            delta += right * dist
        if "A" in self.keys:
            delta -= right * dist
        if "E" in self.keys:
            delta.z += dist
        if "Q" in self.keys:
            delta.z -= dist
        if delta.length_squared > 0.0:
            new_loc = self.r3d.view_location + delta
            # Guard against NaN/Inf and Source max world bounds so camera never flies into void
            if all(math.isfinite(c) for c in new_loc):
                self.r3d.view_location = Vector((
                    max(-32768.0, min(32768.0, new_loc.x)),
                    max(-32768.0, min(32768.0, new_loc.y)),
                    max(-32768.0, min(32768.0, new_loc.z)),
                ))
            if self.area:
                self.area.tag_redraw()

    def invoke(self, context, event):
        r3d = context.region_data
        if r3d is None or r3d.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        self.r3d = r3d
        self.area = context.area
        if self.from_handoff and _HANDOFF_MOVE_KEYS:
            move_k = _HANDOFF_MOVE_KEYS & {"W", "A", "S", "D", "E", "Q"}
            self.keys = set(move_k) if move_k else {self._DIR_TO_KEY.get(self.direction, "W")}
            self.shift_held = event.shift or ("LEFT_SHIFT" in _HANDOFF_MOVE_KEYS or "RIGHT_SHIFT" in _HANDOFF_MOVE_KEYS)
            self.ctrl_held = event.ctrl or ("LEFT_CTRL" in _HANDOFF_MOVE_KEYS or "RIGHT_CTRL" in _HANDOFF_MOVE_KEYS)
            _HANDOFF_MOVE_KEYS.clear()
            self._last_time = time.monotonic()
        else:
            init_key = self._DIR_TO_KEY.get(self.direction, "W")
            self.keys = {init_key}
            self.shift_held = event.shift or self.fast
            self.ctrl_held = event.ctrl
            self._last_time = time.monotonic()
            # Crisp immediate tap step (~45 HU normal, ~140 HU Shift)
            self._apply_step(context, 0.05)
        self._timer = context.window_manager.event_timer_add(0.016, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type in {"LEFT_SHIFT", "RIGHT_SHIFT"}:
            self.shift_held = (event.value == "PRESS")
            return {"RUNNING_MODAL"}
        if event.type in {"LEFT_CTRL", "RIGHT_CTRL"}:
            self.ctrl_held = (event.value == "PRESS")
            return {"RUNNING_MODAL"}

        if event.type in {"W", "A", "S", "D", "E", "Q"}:
            if event.value == "PRESS":
                self.keys.add(event.type)
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
            if not self.keys:
                self.cancel(context)
                return {"FINISHED"}
            return {"RUNNING_MODAL"}

        if event.type == "TIMER":
            now = time.monotonic()
            dt = now - self._last_time
            self._last_time = now
            # If the UI froze for >0.35s, a key-release event may have been dropped — stop cleanly!
            if dt > 0.35:
                self.cancel(context)
                return {"FINISHED"}
            self._apply_step(context, dt)
            return {"RUNNING_MODAL"}

        if event.type in {"MIDDLEMOUSE", "RIGHTMOUSE", "Z"} and event.value == "PRESS":
            # Hand off currently held movement keys to mouselook_3d / fly_camera and terminate cleanly
            # so WASD keys can NEVER get stuck if released while holding MMB/RMB!
            _HANDOFF_MOVE_KEYS.clear()
            _HANDOFF_MOVE_KEYS.update(self.keys)
            if self.shift_held:
                _HANDOFF_MOVE_KEYS.add("LEFT_SHIFT")
            if self.ctrl_held:
                _HANDOFF_MOVE_KEYS.add("LEFT_CTRL")
            self.cancel(context)
            return {"FINISHED", "PASS_THROUGH"}

        if event.type in {"ESC", "WINDOW_DEACTIVATE"}:
            self.cancel(context)
            return {"FINISHED"}

        return {"PASS_THROUGH"}

    def cancel(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None


class HAMMERPP_OT_wheel_3d_dolly(bpy.types.Operator):
    """Hammer++ 3D Viewport Mouse Wheel: moves camera straight forward/backward without hitting a zoom pivot."""
    bl_idname = "hammerpp.wheel_3d_dolly"
    bl_label = "3D Camera Wheel Dolly"
    bl_description = "Move 3D camera forward/backward on mouse wheel without hitting an invisible pivot wall"

    direction: bpy.props.IntProperty(default=1)

    def invoke(self, context, event):
        r3d = context.region_data
        if r3d is None or r3d.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        rot_mat = r3d.view_rotation.to_matrix()
        fwd = (rot_mat @ Vector((0.0, 0.0, -1.0))).normalized()
        if event.shift:
            step = 480.0
        elif event.ctrl:
            step = 40.0
        else:
            step = 160.0
        r3d.view_location += fwd * (step * (1.0 if self.direction >= 0 else -1.0))
        if r3d.view_distance < 64.0:
            r3d.view_distance = 64.0
        if context.area:
            context.area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_mmb_pan_2d(bpy.types.Operator):
    """Middle Mouse Button: Pan in 2D orthographic viewports, First-Person Look in 3D viewport (never 3rd-person orbit)."""
    bl_idname = "hammerpp.mmb_pan_2d"
    bl_label = "MMB 2D Pan / 3D First-Person Look"
    bl_description = "Pan 2D viewports or look around in first-person in 3D viewport with Middle Mouse Button"

    def invoke(self, context, event):
        r3d = context.region_data
        if r3d is None:
            return {"PASS_THROUGH"}
        if r3d.view_perspective == "PERSP":
            moving = bool(_HANDOFF_MOVE_KEYS & {"W", "A", "S", "D", "E", "Q"})
            # Only pan/zoom on Shift+MMB or Ctrl+MMB when NO movement keys are held!
            if not moving:
                if event.shift and not event.ctrl:
                    return bpy.ops.view3d.move("INVOKE_DEFAULT")
                if event.ctrl and not event.shift:
                    return bpy.ops.view3d.zoom("INVOKE_DEFAULT")
            # Authentic Hammer++: hold MMB in 3D for center-locked FPS crosshair look (works seamlessly with WASD+Shift/Ctrl!)
            return bpy.ops.hammerpp.fly_camera("INVOKE_DEFAULT", hold_mmb=True)
        return bpy.ops.view3d.move("INVOKE_DEFAULT")


class HAMMERPP_OT_fly_camera(bpy.types.Operator):
    """Authentic Hammer++ 3D Fly Camera (Z toggle / MMB hold): center-locked crosshair look + WASD."""
    bl_idname = "hammerpp.fly_camera"
    bl_label = "Hammer++ 3D Fly Camera (Z)"

    hold_mmb: bpy.props.BoolProperty(default=False)

    def invoke(self, context, event):
        r3d = context.region_data
        region = context.region
        if r3d is None or region is None or r3d.view_perspective != "PERSP":
            return {"CANCELLED"}

        self.r3d = r3d
        self.region = region
        self.keys = set(_HANDOFF_MOVE_KEYS)
        _HANDOFF_MOVE_KEYS.clear()
        if event.shift:
            self.keys.add("LEFT_SHIFT")
        if event.ctrl:
            self.keys.add("LEFT_CTRL")
        self.speed = 900.0  # Hammer units per second
        self._last_time = time.monotonic()

        # Lock cursor to center of the 3D viewport for infinite 360-degree mouse-look
        self.center_x = region.x + region.width // 2
        self.center_y = region.y + region.height // 2
        self.ignore_warp = True

        rot_mat = r3d.view_rotation.to_matrix()
        fwd = (rot_mat @ Vector((0.0, 0.0, -1.0))).normalized()
        self.eye = r3d.view_location - fwd * r3d.view_distance
        self.yaw = math.atan2(-fwd.x, fwd.y)
        self.pitch = math.asin(max(-0.99, min(0.99, fwd.z)))

        context.scene.hammerpp.fly_camera_active = True
        context.window.cursor_modal_set("NONE")
        context.window.cursor_warp(self.center_x, self.center_y)
        if context.area:
            context.area.tag_redraw()
        self._timer = context.window_manager.event_timer_add(0.016, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _apply_camera(self, context):
        cp = math.cos(self.pitch)
        fwd = Vector((-math.sin(self.yaw) * cp, math.cos(self.yaw) * cp, math.sin(self.pitch))).normalized()
        right = fwd.cross(Vector((0.0, 0.0, 1.0)))
        if right.length < 1e-4:
            right = Vector((1.0, 0.0, 0.0))
        right.normalize()
        up = right.cross(fwd).normalized()

        m = Matrix((
            (right.x, up.x, -fwd.x),
            (right.y, up.y, -fwd.y),
            (right.z, up.z, -fwd.z),
        ))
        self.r3d.view_rotation = m.to_quaternion()
        self.r3d.view_distance = 64.0
        self.r3d.view_location = self.eye + fwd * self.r3d.view_distance
        if context.area:
            context.area.tag_redraw()

    def _finish(self, context, handoff_back: bool = False):
        still_moving = self.keys & {"W", "A", "S", "D", "E", "Q"} if handoff_back else set()
        if still_moving:
            _HANDOFF_MOVE_KEYS.clear()
            _HANDOFF_MOVE_KEYS.update(still_moving)
            if "LEFT_SHIFT" in self.keys or "RIGHT_SHIFT" in self.keys:
                _HANDOFF_MOVE_KEYS.add("LEFT_SHIFT")
            if "LEFT_CTRL" in self.keys or "RIGHT_CTRL" in self.keys:
                _HANDOFF_MOVE_KEYS.add("LEFT_CTRL")
        self.cancel(context)
        if still_moving:
            try:
                bpy.ops.hammerpp.fly_step_3d("INVOKE_DEFAULT", from_handoff=True)
            except Exception:
                _HANDOFF_MOVE_KEYS.clear()
        return {"FINISHED"}

    def cancel(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        try:
            context.window.cursor_modal_restore()
        except Exception:
            pass
        if getattr(context, "scene", None) is not None:
            context.scene.hammerpp.fly_camera_active = False
        if getattr(context, "area", None) is not None:
            context.area.tag_redraw()

    def modal(self, context, event):
        if self.hold_mmb and event.type == "MIDDLEMOUSE" and event.value == "RELEASE":
            return self._finish(context, handoff_back=True)
        if event.type == "WINDOW_DEACTIVATE" or (event.type in {"Z", "ESC", "RIGHTMOUSE"} and event.value == "PRESS"):
            return self._finish(context, handoff_back=False)

        if event.type == "WHEELUPMOUSE":
            self.speed = min(6000.0, self.speed * 1.25)
            return {"RUNNING_MODAL"}
        if event.type == "WHEELDOWNMOUSE":
            self.speed = max(120.0, self.speed / 1.25)
            return {"RUNNING_MODAL"}

        if event.type in {"W", "A", "S", "D", "E", "Q", "SPACE", "LEFT_CTRL", "RIGHT_CTRL", "LEFT_SHIFT", "RIGHT_SHIFT"}:
            if event.value == "PRESS":
                self.keys.add(event.type)
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            dx = event.mouse_x - self.center_x
            dy = event.mouse_y - self.center_y
            if self.ignore_warp:
                self.ignore_warp = False
                return {"RUNNING_MODAL"}
            if dx != 0 or dy != 0:
                sens = 0.0038
                self.yaw -= dx * sens
                self.pitch = max(-1.52, min(1.52, self.pitch + dy * sens))
                self._apply_camera(context)
                self.ignore_warp = True
                context.window.cursor_warp(self.center_x, self.center_y)
            return {"RUNNING_MODAL"}

        if event.type == "TIMER":
            now = time.monotonic()
            raw_dt = now - self._last_time
            self._last_time = now
            if raw_dt > 0.45:
                self.keys.clear()
                return {"RUNNING_MODAL"}
            dt = max(0.004, min(0.10, raw_dt))
            if self.keys:
                cp = math.cos(self.pitch)
                fwd = Vector((-math.sin(self.yaw) * cp, math.cos(self.yaw) * cp, math.sin(self.pitch))).normalized()
                right = fwd.cross(Vector((0.0, 0.0, 1.0))).normalized()
                if "LEFT_SHIFT" in self.keys or "RIGHT_SHIFT" in self.keys:
                    mult = 3.0
                elif "LEFT_CTRL" in self.keys or "RIGHT_CTRL" in self.keys:
                    mult = 0.25
                else:
                    mult = 1.0
                spd = self.speed * mult * dt
                delta = Vector((0.0, 0.0, 0.0))
                if "W" in self.keys:
                    delta += fwd * spd
                if "S" in self.keys:
                    delta -= fwd * spd
                if "D" in self.keys:
                    delta += right * spd
                if "A" in self.keys:
                    delta -= right * spd
                if "SPACE" in self.keys or "E" in self.keys:
                    delta.z += spd
                if "Q" in self.keys:
                    delta.z -= spd
                nxt = self.eye + delta
                if all(math.isfinite(c) for c in nxt):
                    self.eye = Vector((
                        max(-32768.0, min(32768.0, nxt.x)),
                        max(-32768.0, min(32768.0, nxt.y)),
                        max(-32768.0, min(32768.0, nxt.z)),
                    ))
                self._apply_camera(context)
            return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


class HAMMERPP_OT_drag_move_2d(bpy.types.Operator):
    """SDK 2013 2D Drag: move/clone if inside selection box, else draw Yellow 2D Marquee Selection Box."""
    bl_idname = "hammerpp.drag_move_2d"
    bl_label = "Hammer++ 2D Drag Move / Marquee Select"
    bl_options = {"REGISTER", "UNDO"}

    clone: bpy.props.BoolProperty(default=False)

    def _axes_for_role(self, role):
        if role == "top (x/y)":
            return 0, 1
        if role == "front (x/z)":
            return 0, 2
        return 1, 2

    def _inside_selection_2d(self, context, world_pt, role) -> bool:
        sel = [o for o in context.view_layer.objects if o.select_get()]
        if not sel:
            return False
        ax0, ax1 = self._axes_for_role(role)
        pts = []
        for obj in sel:
            if obj.type == "MESH":
                pts.extend(obj.matrix_world @ Vector(c) for c in obj.bound_box)
            else:
                p = obj.location
                pts.extend((p + Vector((-16, -16, -16)), p + Vector((16, 16, 16))))
        if not pts:
            return False
        u0, u1 = min(p[ax0] for p in pts), max(p[ax0] for p in pts)
        v0, v1 = min(p[ax1] for p in pts), max(p[ax1] for p in pts)
        return (u0 - 8.0) <= world_pt[ax0] <= (u1 + 8.0) and (v0 - 8.0) <= world_pt[ax1] <= (v1 + 8.0)

    def invoke(self, context, event):
        if context.scene.hammerpp.active_tool != "SELECT":
            return {"PASS_THROUGH"}
        role = grid2d.classify_viewport(context.region_data)
        if role == "camera":
            return {"PASS_THROUGH"}

        self.role = role
        self.region = context.region
        self.r3d = context.region_data
        self.prev_px = (event.mouse_region_x, event.mouse_region_y)
        self.prev_world = view3d_utils.region_2d_to_location_3d(
            self.region, self.r3d, self.prev_px, Vector((0.0, 0.0, 0.0))
        )
        self.start_world = self.prev_world.copy()
        self.accum_delta = Vector((0.0, 0.0, 0.0))

        # SDK 2013 rule: drag inside selection bounds -> move/clone; drag outside -> 2D Marquee Box Select!
        self.marquee_mode = not self._inside_selection_2d(context, self.start_world, role)
        if self.marquee_mode:
            from ..viewport import gpu_2d_renderer
            ax0, ax1 = self._axes_for_role(role)
            gpu_2d_renderer.set_marquee_2d(
                role, (self.start_world[ax0], self.start_world[ax1]), (self.start_world[ax0], self.start_world[ax1])
            )
            self.initial_locs = {}
        else:
            if self.clone or event.shift:
                sel_now = [o for o in context.view_layer.objects if o.select_get()]
                new_objs = []
                for o in sel_now:
                    dup = o.copy()
                    if o.data is not None:
                        dup.data = o.data.copy()
                    context.scene.collection.objects.link(dup)
                    o.select_set(False)
                    dup.select_set(True)
                    new_objs.append(dup)
                if new_objs:
                    context.view_layer.objects.active = new_objs[-1]
            self.initial_locs = {
                obj.name: obj.location.copy()
                for obj in context.view_layer.objects
                if obj.select_get()
            }

        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        st = context.scene.hammerpp
        g = float(st.grid_size)
        if event.type == "MOUSEMOVE":
            cur_px = (event.mouse_region_x, event.mouse_region_y)
            cur_world = view3d_utils.region_2d_to_location_3d(
                self.region, self.r3d, cur_px, Vector((0.0, 0.0, 0.0))
            )
            if self.marquee_mode:
                from ..viewport import gpu_2d_renderer
                ax0, ax1 = self._axes_for_role(self.role)
                gpu_2d_renderer.set_marquee_2d(
                    self.role,
                    (self.start_world[ax0], self.start_world[ax1]),
                    (cur_world[ax0], cur_world[ax1]),
                )
                self.prev_world = cur_world
                for a in context.screen.areas:
                    a.tag_redraw()
                return {"RUNNING_MODAL"}

            dpx = abs(cur_px[0] - self.prev_px[0])
            dpy = abs(cur_px[1] - self.prev_px[1])
            if dpx < self.region.width * 0.35 and dpy < self.region.height * 0.35:
                step_delta = cur_world - self.prev_world
                self.accum_delta += step_delta

                if self.role == "top (x/y)":
                    snapped = Vector((
                        _snap(self.accum_delta.x, g, st.snap_to_grid),
                        _snap(self.accum_delta.y, g, st.snap_to_grid),
                        0.0,
                    ))
                elif self.role == "front (x/z)":
                    snapped = Vector((
                        _snap(self.accum_delta.x, g, st.snap_to_grid),
                        0.0,
                        _snap(self.accum_delta.z, g, st.snap_to_grid),
                    ))
                else:
                    snapped = Vector((
                        0.0,
                        _snap(self.accum_delta.y, g, st.snap_to_grid),
                        _snap(self.accum_delta.z, g, st.snap_to_grid),
                    ))

                for name, loc0 in self.initial_locs.items():
                    obj = bpy.data.objects.get(name)
                    if obj is not None:
                        obj.location = loc0 + snapped

            self.prev_px = cur_px
            self.prev_world = cur_world
            st.cursor_2d_x, st.cursor_2d_y, st.cursor_2d_z = cur_world.x, cur_world.y, cur_world.z
            for a in context.screen.areas:
                a.tag_redraw()
            return {"RUNNING_MODAL"}
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE":
            from ..viewport import gpu_2d_renderer
            if self.marquee_mode:
                ax0, ax1 = self._axes_for_role(self.role)
                u0 = min(self.start_world[ax0], self.prev_world[ax0])
                u1 = max(self.start_world[ax0], self.prev_world[ax0])
                v0 = min(self.start_world[ax1], self.prev_world[ax1])
                v1 = max(self.start_world[ax1], self.prev_world[ax1])
                if not event.ctrl:
                    for o in context.view_layer.objects:
                        if o.select_get():
                            o.select_set(False)
                if (u1 - u0) > 2.0 and (v1 - v0) > 2.0:
                    for obj in context.scene.objects:
                        if obj.hide_viewport:
                            continue
                        if obj.type == "MESH":
                            cs = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
                            ou0, ou1 = min(c[ax0] for c in cs), max(c[ax0] for c in cs)
                            ov0, ov1 = min(c[ax1] for c in cs), max(c[ax1] for c in cs)
                            # SDK 2013 rule: select objects fully inside the marquee box (never grabs giant skyboxes!)
                            if ou0 >= u0 and ou1 <= u1 and ov0 >= v0 and ov1 <= v1:
                                obj.select_set(True)
                                context.view_layer.objects.active = obj
                        elif obj.get("source_type") == "entity" and st.show_helpers:
                            p = obj.location
                            if u0 <= p[ax0] <= u1 and v0 <= p[ax1] <= v1:
                                obj.select_set(True)
                                context.view_layer.objects.active = obj
                gpu_2d_renderer.clear_marquee_2d()
            else:
                gpu_2d_renderer.invalidate_2d_wire_cache()
            for a in context.screen.areas:
                a.tag_redraw()
            return {"FINISHED"}
        elif event.type in {"ESC", "RIGHTMOUSE"}:
            from ..viewport import gpu_2d_renderer
            if self.marquee_mode:
                gpu_2d_renderer.clear_marquee_2d()
            else:
                for name, loc0 in self.initial_locs.items():
                    obj = bpy.data.objects.get(name)
                    if obj is not None:
                        obj.location = loc0
                gpu_2d_renderer.invalidate_2d_wire_cache()
            for a in context.screen.areas:
                a.tag_redraw()
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}


class HAMMERPP_OT_nudge_selection(bpy.types.Operator):
    """Arrow-key nudge of selected objects by 1 grid_size step in the active 2D viewport."""
    bl_idname = "hammerpp.nudge_selection"
    bl_label = "Nudge Selection"
    bl_options = {"REGISTER", "UNDO"}
    direction: bpy.props.EnumProperty(
        items=[("LEFT", "Left", ""), ("RIGHT", "Right", ""), ("UP", "Up", ""), ("DOWN", "Down", "")],
        default="RIGHT",
    )

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o.select_get()]
        if not sel:
            return {"PASS_THROUGH"}
        g = float(context.scene.hammerpp.grid_size)
        role = grid2d.classify_viewport(context.region_data)
        dx = -g if self.direction == "LEFT" else (g if self.direction == "RIGHT" else 0.0)
        dy = g if self.direction == "UP" else (-g if self.direction == "DOWN" else 0.0)
        if role == "top (x/y)" or role == "camera":
            delta = Vector((dx, dy, 0.0))
        elif role == "front (x/z)":
            delta = Vector((dx, 0.0, dy))
        else:
            delta = Vector((0.0, dx, dy))
        for obj in sel:
            obj.location += delta
        from ..viewport import gpu_2d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_center_on_map(bpy.types.Operator):
    """Recenter all 4 viewports on the map (or selection) and reset clip planes (Home)."""
    bl_idname = "hammerpp.center_on_map"
    bl_label = "Center Viewports on Map (Home)"
    bl_description = "Recenter all 4 viewports on the map or selection and restore clip bounds"

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o.select_get()]
        objs = sel or [o for o in context.scene.objects if not o.hide_viewport]
        if objs:
            center = sum((o.location for o in objs), Vector((0.0, 0.0, 0.0))) / len(objs)
        else:
            center = Vector((0.0, 0.0, 64.0))
        for area in context.screen.areas:
            if area.type != "VIEW_3D":
                continue
            sp = area.spaces.active
            sp.clip_start = 4.0
            sp.clip_end = 65536.0
            r3d = sp.region_3d
            if r3d:
                r3d.view_location = center.copy()
                if r3d.view_perspective == "PERSP":
                    r3d.view_distance = 512.0
                else:
                    r3d.view_distance = 1024.0
            area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_mouselook_3d(bpy.types.Operator):
    """Hammer++ 3D Viewport Hold-to-Look (RMB or Space+LMB): first-person look in-place + WASD while held."""
    bl_idname = "hammerpp.mouselook_3d"
    bl_label = "Hammer++ 3D Mouse Look"
    bl_description = "Hold RMB or Space+LMB in 3D viewport to look around in first-person (Hammer++ style)"

    def invoke(self, context, event):
        r3d = context.region_data
        region = context.region
        if r3d is None or region is None or r3d.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        self.r3d = r3d
        self.region = region
        self.trigger_btn = event.type
        self.start_x = event.mouse_x
        self.start_y = event.mouse_y
        self.prev_x = event.mouse_x
        self.prev_y = event.mouse_y
        self.moved = False
        self.keys = set(_HANDOFF_MOVE_KEYS)
        _HANDOFF_MOVE_KEYS.clear()
        self._last_time = time.monotonic()

        rot_mat = r3d.view_rotation.to_matrix()
        fwd = (rot_mat @ Vector((0.0, 0.0, -1.0))).normalized()
        self.eye = r3d.view_location - fwd * r3d.view_distance
        self.yaw = math.atan2(-fwd.x, fwd.y)
        self.pitch = math.asin(max(-0.99, min(0.99, fwd.z)))

        self._timer = context.window_manager.event_timer_add(0.016, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _apply(self, context):
        cp = math.cos(self.pitch)
        fwd = Vector((-math.sin(self.yaw) * cp, math.cos(self.yaw) * cp, math.sin(self.pitch))).normalized()
        right = fwd.cross(Vector((0.0, 0.0, 1.0)))
        if right.length < 1e-4:
            right = Vector((1.0, 0.0, 0.0))
        right.normalize()
        up = right.cross(fwd).normalized()
        m = Matrix(((right.x, up.x, -fwd.x), (right.y, up.y, -fwd.y), (right.z, up.z, -fwd.z)))
        self.r3d.view_rotation = m.to_quaternion()
        self.r3d.view_distance = 64.0
        self.r3d.view_location = self.eye + fwd * 64.0
        if context.area:
            context.area.tag_redraw()

    def modal(self, context, event):
        if event.type in {"WINDOW_DEACTIVATE", "ESC"} or (event.type == self.trigger_btn and event.value == "RELEASE"):
            self.cancel(context)
            # Quick RMB click without dragging in 3D -> open authentic Hammer++ Context Menu!
            if event.type == "RIGHTMOUSE" and event.value == "RELEASE" and not self.moved and not self.keys:
                bpy.ops.wm.call_menu(name="HAMMERPP_MT_context_menu")
            return {"FINISHED"}
        if event.type in {"W", "A", "S", "D", "E", "Q", "SPACE", "LEFT_CTRL", "RIGHT_CTRL", "LEFT_SHIFT", "RIGHT_SHIFT"}:
            if event.value == "PRESS":
                self.keys.add(event.type)
            elif event.value == "RELEASE":
                self.keys.discard(event.type)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            dx = event.mouse_x - self.prev_x
            dy = event.mouse_y - self.prev_y
            self.prev_x = event.mouse_x
            self.prev_y = event.mouse_y
            if abs(dx) < 300 and abs(dy) < 300:
                if abs(event.mouse_x - self.start_x) + abs(event.mouse_y - self.start_y) > 6:
                    self.moved = True
                sens = 0.0042
                self.yaw -= dx * sens
                self.pitch = max(-1.52, min(1.52, self.pitch + dy * sens))
                self._apply(context)
            return {"RUNNING_MODAL"}
        if event.type == "TIMER":
            now = time.monotonic()
            dt = max(0.004, min(0.10, now - self._last_time))
            self._last_time = now
            if self.keys:
                cp = math.cos(self.pitch)
                fwd = Vector((-math.sin(self.yaw) * cp, math.cos(self.yaw) * cp, math.sin(self.pitch))).normalized()
                right = fwd.cross(Vector((0.0, 0.0, 1.0))).normalized()
                if "LEFT_SHIFT" in self.keys or "RIGHT_SHIFT" in self.keys:
                    rate = 2800.0
                elif "LEFT_CTRL" in self.keys or "RIGHT_CTRL" in self.keys:
                    rate = 220.0
                else:
                    rate = 900.0
                spd = rate * dt
                delta = Vector((0.0, 0.0, 0.0))
                if "W" in self.keys:
                    delta += fwd * spd
                if "S" in self.keys:
                    delta -= fwd * spd
                if "D" in self.keys:
                    delta += right * spd
                if "A" in self.keys:
                    delta -= right * spd
                if "E" in self.keys or "SPACE" in self.keys:
                    delta.z += spd
                if "Q" in self.keys:
                    delta.z -= spd
                self.eye += delta
                self._apply(context)
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        if getattr(self, "_timer", None) is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None


class HAMMERPP_OT_deselect_all(bpy.types.Operator):
    """Hammer++ Escape: clear selection and return to Selection Tool."""
    bl_idname = "hammerpp.deselect_all"
    bl_label = "Deselect All (Esc)"
    bl_description = "Clear current selection and switch to Selection Tool (Hammer++ Esc)"

    def execute(self, context):
        for o in context.view_layer.objects:
            if o.select_get():
                o.select_set(False)
        context.scene.hammerpp.active_tool = "SELECT"
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_delete_selected(bpy.types.Operator):
    """Hammer++ Delete: immediately delete selected brushes/entities and refresh 2D GPU viewports."""
    bl_idname = "hammerpp.delete_selected"
    bl_label = "Delete Selection (Del)"
    bl_description = "Delete selected brushes and entities immediately without confirmation popup"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o.select_get()]
        if not sel:
            return {"CANCELLED"}
        for obj in sel:
            bpy.data.objects.remove(obj, do_unlink=True)
        from ..viewport import gpu_2d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_center_views_on_selection(bpy.types.Operator):
    """Hammer++ Ctrl+E (center 2D views) / Ctrl+Shift+E (center 3D view) on selection."""
    bl_idname = "hammerpp.center_views_on_selection"
    bl_label = "Center Views on Selection (Ctrl+E)"
    bl_description = "Center 2D viewports (Ctrl+E) or 3D viewport (Ctrl+Shift+E) on current selection"

    mode_3d: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        sel = [o for o in context.view_layer.objects if o.select_get()]
        if not sel:
            return {"CANCELLED"}
        center = sum((o.location for o in sel), Vector((0.0, 0.0, 0.0))) / len(sel)
        for area in context.screen.areas:
            if area.type != "VIEW_3D":
                continue
            r3d = area.spaces.active.region_3d
            if r3d is None:
                continue
            if self.mode_3d and r3d.view_perspective == "PERSP":
                r3d.view_location = center.copy()
                r3d.view_distance = 256.0
                area.tag_redraw()
            elif not self.mode_3d and r3d.view_perspective != "PERSP":
                r3d.view_location = center.copy()
                area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_toggle_hammer_option(bpy.types.Operator):
    """Toggle Hammer++ keyboard options (Shift+W Snap, Shift+R Grid, Shift+L Texture Lock)."""
    bl_idname = "hammerpp.toggle_hammer_option"
    bl_label = "Toggle Hammer++ Option"
    bl_description = "Toggle Snap to Grid (Shift+W), Show Grid (Shift+R), or Texture Lock (Shift+L)"

    prop_name: bpy.props.StringProperty(default="snap_to_grid")

    def execute(self, context):
        st = context.scene.hammerpp
        if hasattr(st, self.prop_name):
            val = not bool(getattr(st, self.prop_name))
            setattr(st, self.prop_name, val)
            for a in context.screen.areas:
                a.tag_redraw()
        return {"FINISHED"}


_HAMMER_CLIPBOARD_NAMES = []


class HAMMERPP_OT_toggle_maximize_viewport(bpy.types.Operator):
    """Hammer / Hammer++ Shift+Z: maximize or restore the currently hovered 2D/3D viewport."""
    bl_idname = "hammerpp.toggle_maximize_viewport"
    bl_label = "Maximize / Restore Viewport (Shift+Z)"
    bl_description = "Maximize the active 2D or 3D viewport to fill the editor, or restore 4-viewport quad layout (Shift+Z)"

    def execute(self, context):
        try:
            bpy.ops.screen.screen_full_area()
        except Exception:
            pass
        return {"FINISHED"}


class HAMMERPP_OT_copy_selected(bpy.types.Operator):
    """Hammer Ctrl+C: copy selected brushes and entities to the Hammer++ clipboard."""
    bl_idname = "hammerpp.copy_selected"
    bl_label = "Copy (Ctrl+C)"
    bl_description = "Copy selected brushes and entities to the Hammer++ clipboard"

    def execute(self, context):
        global _HAMMER_CLIPBOARD_NAMES
        sel = [o for o in context.view_layer.objects if o.select_get()]
        _HAMMER_CLIPBOARD_NAMES = [o.name for o in sel]
        self.report({"INFO"}, f"Copied {len(_HAMMER_CLIPBOARD_NAMES)} object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_cut_selected(bpy.types.Operator):
    """Hammer Ctrl+X: cut selected brushes and entities."""
    bl_idname = "hammerpp.cut_selected"
    bl_label = "Cut (Ctrl+X)"
    bl_description = "Cut selected brushes and entities"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        bpy.ops.hammerpp.copy_selected()
        return bpy.ops.hammerpp.delete_selected()


class HAMMERPP_OT_paste_selected(bpy.types.Operator):
    """Hammer Ctrl+V: paste copied brushes/entities offset by 1 grid step."""
    bl_idname = "hammerpp.paste_selected"
    bl_label = "Paste (Ctrl+V)"
    bl_description = "Paste copied brushes and entities offset by 1 grid unit"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if not _HAMMER_CLIPBOARD_NAMES:
            return {"CANCELLED"}
        g = float(context.scene.hammerpp.grid_size)
        for o in context.view_layer.objects:
            if o.select_get():
                o.select_set(False)
        created = []
        for name in _HAMMER_CLIPBOARD_NAMES:
            src = bpy.data.objects.get(name)
            if src is None:
                continue
            dup = src.copy()
            if src.data is not None:
                dup.data = src.data.copy()
            dup.location = src.location + Vector((g, g, 0.0))
            context.scene.collection.objects.link(dup)
            dup.select_set(True)
            created.append(dup)
        if created:
            context.view_layer.objects.active = created[-1]
            from ..viewport import gpu_2d_renderer
            gpu_2d_renderer.invalidate_2d_wire_cache()
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_select_all(bpy.types.Operator):
    """Hammer Ctrl+A: select all visible brushes and entities."""
    bl_idname = "hammerpp.select_all"
    bl_label = "Select All (Ctrl+A)"
    bl_description = "Select all visible objects in the map"

    def execute(self, context):
        last = None
        for o in context.view_layer.objects:
            if not o.hide_viewport:
                o.select_set(True)
                last = o
        if last is not None:
            context.view_layer.objects.active = last
        from ..viewport import gpu_2d_renderer
        gpu_2d_renderer.invalidate_selection_cache()
        for a in context.screen.areas:
            if a.type == "VIEW_3D":
                a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_zoom_2d(bpy.types.Operator):
    """Classic Hammer 2D Viewport Zoom (1..9 presets or +/- steps)."""
    bl_idname = "hammerpp.zoom_2d"
    bl_label = "2D Viewport Zoom"
    bl_description = "Zoom 2D orthographic viewport in/out (+ / -) or jump to Hammer zoom preset (1..9)"

    factor: bpy.props.FloatProperty(default=1.0)
    preset_level: bpy.props.IntProperty(default=0)

    def invoke(self, context, event):
        r3d = context.region_data
        if r3d is None or r3d.view_perspective == "PERSP":
            return {"PASS_THROUGH"}
        if self.preset_level > 0:
            # Hammer 1 (widest) .. 9 (closest)
            r3d.view_distance = max(64.0, 16384.0 / (2.0 ** (self.preset_level - 1)))
        else:
            r3d.view_distance = max(32.0, min(32768.0, r3d.view_distance * self.factor))
        if context.area:
            context.area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_select_3d(bpy.types.Operator):
    """Authentic Hammer++ 3D Viewport Raycast Selection (works with native GPU 3D renderer)."""
    bl_idname = "hammerpp.select_3d"
    bl_label = "3D Viewport Select"
    bl_description = "Click an object in the 3D viewport to select it (Ctrl+Click to toggle multi-select)"

    def invoke(self, context, event):
        r3d = context.region_data
        region = context.region
        if r3d is None or region is None or r3d.view_perspective != "PERSP":
            return {"PASS_THROUGH"}
        st = context.scene.hammerpp
        if st.active_tool != "SELECT":
            return {"PASS_THROUGH"}

        # If 3D Transform Gizmo is enabled and user clicked an X/Y/Z gizmo axis, start interactive gizmo drag!
        if getattr(st, "show_3d_gizmo", False):
            from . import geometry_plus as _gp
            giz_ax = _gp.hit_test_gizmo_axis(context, event.mouse_region_x, event.mouse_region_y)
            if giz_ax >= 0:
                bpy.ops.hammerpp.gizmo_drag_3d("INVOKE_DEFAULT", axis=giz_ax)
                return {"FINISHED"}

        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, r3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, r3d, coord).normalized()

        depsgraph = context.view_layer.depsgraph
        hit, _loc, _nor, _idx, hit_obj, _mat = context.scene.ray_cast(depsgraph, origin, direction)

        if not event.ctrl:
            for o in context.view_layer.objects:
                if o.select_get():
                    o.select_set(False)

        if hit and hit_obj is not None:
            if event.ctrl and hit_obj.select_get():
                hit_obj.select_set(False)
            else:
                hit_obj.select_set(True)
                context.view_layer.objects.active = hit_obj

        if context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_create_prefab(bpy.types.Operator):
    """Save current selection as a reusable Source Engine .vmf Prefab (Hammer++ New Objects -> Create Prefab)."""
    bl_idname = "hammerpp.create_prefab"
    bl_label = "Create Prefab..."
    bl_description = "Save selected brushes/entities as a reusable .vmf prefab"

    prefab_name: bpy.props.StringProperty(name="Prefab Name", default="my_prefab")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=300)

    def execute(self, context):
        import os
        from . import vmf_bridge
        sel = [o for o in context.view_layer.objects if o.select_get()]
        if not sel:
            self.report({"WARNING"}, "Select objects first to create a prefab")
            return {"CANCELLED"}
        pdir = os.path.expanduser("~/.local/share/blendersmashing/prefabs")
        os.makedirs(pdir, exist_ok=True)
        safe = "".join(c for c in self.prefab_name if c.isalnum() or c in ("_", "-")) or "prefab"
        out_path = os.path.join(pdir, f"{safe}.vmf")
        try:
            vmf_bridge.export_scene_to_vmf(context, out_path)
            self.report({"INFO"}, f"Saved prefab: {out_path}")
        except Exception as exc:
            self.report({"ERROR"}, f"Create Prefab failed: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


class HAMMERPP_OT_safe_undo(bpy.types.Operator):
    """Safe Hammer++ Undo (Ctrl+Z): never rolls back past the loaded VMF, never spawns Blender's Cube or breaks 4 viewports."""
    bl_idname = "hammerpp.safe_undo"
    bl_label = "Undo (Ctrl+Z)"
    bl_description = "Safely undo the last map edit without ever wiping the loaded VMF or breaking the 4-viewport layout"

    def execute(self, context):
        st = context.scene.hammerpp
        had_vmf = bool(st.current_vmf_path)
        prev_vmf = st.current_vmf_path
        prev_n = len(context.scene.objects)
        prev_v3d = sum(1 for a in context.screen.areas if a.type == "VIEW_3D") if context.screen else 4

        try:
            res = bpy.ops.ed.undo()
        except Exception:
            self.report({"INFO"}, "Nothing to undo")
            return {"CANCELLED"}

        new_st = bpy.context.scene.hammerpp
        new_n = len(bpy.context.scene.objects)
        has_blender_cube = (
            "Cube" in bpy.data.objects
            and not bpy.data.objects["Cube"].get("source_type")
            and new_n <= 4
        )
        new_v3d = sum(1 for a in bpy.context.screen.areas if a.type == "VIEW_3D") if bpy.context.screen else prev_v3d

        # Guard: if Undo rolled back before Open VMF (wiped map, spawned Blender Cube, or broke 4 viewports) -> Redo!
        if (had_vmf and (new_st.current_vmf_path != prev_vmf or (prev_n > 5 and new_n == 0))) or has_blender_cube or (prev_v3d == 4 and new_v3d != 4):
            try:
                bpy.ops.ed.redo()
            except Exception:
                pass
            self.report({"INFO"}, "Reached start of map edit history")
            return {"CANCELLED"}

        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        if bpy.context.screen:
            for a in bpy.context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_safe_redo(bpy.types.Operator):
    """Safe Hammer++ Redo (Ctrl+Y / Ctrl+Shift+Z) with instant 2D/3D GPU cache sync."""
    bl_idname = "hammerpp.safe_redo"
    bl_label = "Redo (Ctrl+Y)"

    def execute(self, context):
        try:
            bpy.ops.ed.redo()
        except Exception:
            return {"CANCELLED"}
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        if bpy.context.screen:
            for a in bpy.context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_visgroup_edit_dialog(bpy.types.Operator):
    """Full Hammer++ User VisGroups Manager (New Group, Nested Parent, Assign Selection, Remove Group)."""
    bl_idname = "hammerpp.visgroup_edit_dialog"
    bl_label = "Edit User VisGroups"
    bl_description = "Create, nest, remove User VisGroups and assign/unassign selected objects"
    bl_options = {"UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=[
            ("CREATE", "Create New Group (and assign selected)", ""),
            ("ASSIGN", "Assign Selected to Existing Group", ""),
            ("REMOVE_SEL", "Remove Selected from User VisGroups", ""),
            ("DELETE", "Delete User VisGroup", ""),
        ],
        default="CREATE",
    )
    group_name: bpy.props.StringProperty(name="Group Name", default="New VisGroup")
    parent_name: bpy.props.StringProperty(name="Parent Group (optional)", default="")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=400)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "action", text="Action")
        if self.action in ("CREATE", "ASSIGN", "DELETE"):
            layout.prop(self, "group_name", text="Group Name")
        if self.action == "CREATE":
            layout.prop(self, "parent_name", text="Parent Group")
        user_vgs = [v for v in context.scene.hammerpp.visgroups if not v.is_auto]
        if user_vgs:
            box = layout.box()
            col = box.column(align=True)
            col.label(text="Existing User VisGroups:")
            for v in user_vgs[:12]:
                pstr = f"  (in {v.parent_group})" if v.parent_group else ""
                col.label(text=f"• {v.name} [ID {v.visgroup_id}]{pstr}")

    def execute(self, context):
        st = context.scene.hammerpp
        sel = [o for o in context.view_layer.objects if o.select_get()]
        name = self.group_name.strip()

        if self.action == "CREATE":
            if not name:
                self.report({"WARNING"}, "Group name cannot be empty")
                return {"CANCELLED"}
            max_id = max([v.visgroup_id for v in st.visgroups if not v.is_auto] or [0])
            item = st.visgroups.add()
            item.name = name
            item.visgroup_id = max_id + 1
            item.visible = True
            item.is_auto = False
            item.parent_group = self.parent_name.strip()
            item.expanded = True
            for o in sel:
                o["source_visgroup_id"] = item.visgroup_id
            st.visgroup_tab = "USER"
            self.report({"INFO"}, f"Created User VisGroup '{name}' (ID {item.visgroup_id}, {len(sel)} obj assigned)")
        elif self.action == "ASSIGN":
            target = next((v for v in st.visgroups if not v.is_auto and v.name.lower() == name.lower()), None)
            if target is None:
                self.report({"WARNING"}, f"User VisGroup '{name}' not found")
                return {"CANCELLED"}
            for o in sel:
                o["source_visgroup_id"] = target.visgroup_id
            self.report({"INFO"}, f"Assigned {len(sel)} object(s) to '{target.name}'")
        elif self.action == "REMOVE_SEL":
            for o in sel:
                if "source_visgroup_id" in o:
                    del o["source_visgroup_id"]
            self.report({"INFO"}, f"Removed {len(sel)} object(s) from User VisGroups")
        elif self.action == "DELETE":
            removed = 0
            for idx in range(len(st.visgroups) - 1, -1, -1):
                v = st.visgroups[idx]
                if not v.is_auto and v.name.lower() == name.lower():
                    st.visgroups.remove(idx)
                    removed += 1
            self.report({"INFO"}, f"Deleted {removed} User VisGroup(s) named '{name}'")
        return {"FINISHED"}


class HAMMERPP_OT_visgroup_reorder(bpy.types.Operator):
    """Move a User VisGroup up or down in the list (↑ / ↓ arrows like Hammer++)."""
    bl_idname = "hammerpp.visgroup_reorder"
    bl_label = "Reorder User VisGroup"

    direction: bpy.props.IntProperty(default=-1)

    def execute(self, context):
        st = context.scene.hammerpp
        user_indices = [i for i, v in enumerate(st.visgroups) if not v.is_auto]
        if len(user_indices) < 2:
            return {"FINISHED"}
        idx = user_indices[0] if self.direction > 0 else user_indices[-1]
        tgt = idx + self.direction
        if 0 <= tgt < len(st.visgroups) and not st.visgroups[tgt].is_auto:
            st.visgroups.move(idx, tgt)
        return {"FINISHED"}


class HAMMERPP_OT_noop(bpy.types.Operator):
    """Absorb Blender-only shortcuts (Tab, G, R, N, T) so they never leak into Hammer++."""
    bl_idname = "hammerpp.noop"
    bl_label = "Hammer++ Key Guard"
    bl_description = "Prevents accidental Blender Edit Mode / Grab / Rotate shortcuts"

    def execute(self, context):
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_fly_step_3d,
    HAMMERPP_OT_wheel_3d_dolly,
    HAMMERPP_OT_mmb_pan_2d,
    HAMMERPP_OT_mouselook_3d,
    HAMMERPP_OT_fly_camera,
    HAMMERPP_OT_drag_move_2d,
    HAMMERPP_OT_nudge_selection,
    HAMMERPP_OT_center_on_map,
    HAMMERPP_OT_center_views_on_selection,
    HAMMERPP_OT_deselect_all,
    HAMMERPP_OT_delete_selected,
    HAMMERPP_OT_toggle_hammer_option,
    HAMMERPP_OT_toggle_maximize_viewport,
    HAMMERPP_OT_copy_selected,
    HAMMERPP_OT_cut_selected,
    HAMMERPP_OT_paste_selected,
    HAMMERPP_OT_select_all,
    HAMMERPP_OT_zoom_2d,
    HAMMERPP_OT_select_3d,
    HAMMERPP_OT_create_prefab,
    HAMMERPP_OT_safe_undo,
    HAMMERPP_OT_safe_redo,
    HAMMERPP_OT_visgroup_edit_dialog,
    HAMMERPP_OT_visgroup_reorder,
    HAMMERPP_OT_noop,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
