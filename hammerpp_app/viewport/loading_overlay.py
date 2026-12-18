"""Authentic Hammer++ 'Reading Chunks...' Map Loading Progress Overlay.

Draws a dark-mode Hammer++ progress dialog ('Reading Chunks...', blue fill bar, centered 'XX%')
in the active 3D viewport and updates Blender's window progress indicator during .vmf loading.
"""

import time
import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader


_DRAW_HANDLER = None
_ACTIVE = False
_TITLE = "Reading Chunks..."
_PROGRESS = 0.0  # 0..100
_LAST_DRAW_TIME = 0.0


def is_loading() -> bool:
    return _ACTIVE


def begin_loading(title: str = "Reading Chunks..."):
    global _ACTIVE, _TITLE, _PROGRESS, _LAST_DRAW_TIME
    _ACTIVE = True
    _TITLE = title
    _PROGRESS = 0.0
    _LAST_DRAW_TIME = 0.0
    if not bpy.app.background:
        try:
            bpy.context.window_manager.progress_begin(0, 100)
        except Exception:
            pass
        update_loading(1.0, title, force=True)


def update_loading(percent: float, title: str = None, force: bool = False):
    global _TITLE, _PROGRESS, _LAST_DRAW_TIME
    if not _ACTIVE:
        return
    if title is not None:
        _TITLE = title
    _PROGRESS = max(0.0, min(100.0, float(percent)))
    if bpy.app.background:
        return
    now = time.monotonic()
    if not force and (now - _LAST_DRAW_TIME) < 0.075:
        return
    _LAST_DRAW_TIME = now
    try:
        bpy.context.window_manager.progress_update(int(_PROGRESS))
    except Exception:
        pass


def end_loading():
    global _ACTIVE, _PROGRESS
    _ACTIVE = False
    _PROGRESS = 100.0
    if not bpy.app.background:
        try:
            bpy.context.window_manager.progress_end()
        except Exception:
            pass


def _draw_rect(shader, x0, y0, x1, y1, color):
    verts = [(x0, y0), (x1, y0), (x1, y1), (x0, y0), (x1, y1), (x0, y1)]
    batch = batch_for_shader(shader, "TRIS", {"pos": verts})
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_outline(shader, x0, y0, x1, y1, color):
    verts = [(x0, y0), (x1, y0), (x1, y0), (x1, y1), (x1, y1), (x0, y1), (x0, y1), (x0, y0)]
    batch = batch_for_shader(shader, "LINES", {"pos": verts})
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_loading_overlay():
    ctx = bpy.context
    if ctx is None or ctx.region is None or ctx.region_data is None:
        return
    if ctx.region_data.view_perspective != "PERSP":
        return

    rw, rh = ctx.region.width, ctx.region.height

    # 0. Authentic Hammer++ Mini RGB Axis Compass (X/Y/Z) in bottom-left corner of 3D viewport
    if not _ACTIVE:
        rot_inv = ctx.region_data.view_rotation.inverted().to_matrix()
        ox, oy = 32.0, 32.0
        alen = 20.0
        sh_c = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0)
        sh_c.bind()
        for col_idx, col_rgba, lbl in (
            (0, (0.95, 0.22, 0.20, 0.95), "X"),
            (1, (0.20, 0.90, 0.26, 0.95), "Y"),
            (2, (0.24, 0.48, 1.00, 0.95), "Z"),
        ):
            v = rot_inv.col[col_idx]
            ex, ey = ox + v.x * alen, oy + v.y * alen
            sh_c.uniform_float("color", col_rgba)
            batch_for_shader(sh_c, "LINES", {"pos": [(ox, oy), (ex, ey)]}).draw(sh_c)
            blf.size(0, 10)
            blf.color(0, col_rgba[0], col_rgba[1], col_rgba[2], 0.95)
            blf.position(0, ex + 2.0, ey - 3.0, 0.0)
            blf.draw(0, lbl)
        gpu.state.blend_set("NONE")
        gpu.state.line_width_set(1.0)

    # 1. Authentic Hammer++ Center Crosshair (+) when 3D FPS Fly Camera (MMB / Z) is active
    scn = getattr(ctx, "scene", None)
    if scn is not None and hasattr(scn, "hammerpp") and scn.hammerpp.fly_camera_active:
        cx, cy = rw * 0.5, rh * 0.5
        arm = 9.0
        gap = 2.0
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        shader.bind()
        # Subtle dark outline for contrast on snow/bright skies
        gpu.state.line_width_set(3.0)
        segs = [
            (cx - arm, cy), (cx - gap, cy),
            (cx + gap, cy), (cx + arm, cy),
            (cx, cy - arm), (cx, cy - gap),
            (cx, cy + gap), (cx, cy + arm),
        ]
        b = batch_for_shader(shader, "LINES", {"pos": segs})
        shader.uniform_float("color", (0.0, 0.0, 0.0, 0.75))
        b.draw(shader)
        # Crisp bright crosshair
        gpu.state.line_width_set(1.5)
        shader.uniform_float("color", (0.95, 1.0, 0.95, 0.95))
        b.draw(shader)
        gpu.state.blend_set("NONE")
        gpu.state.line_width_set(1.0)

    # 2. Live Map Metrics / Optimization Heatmap HUD badge (top-right of 3D viewport when Heatmap is active)
    if scn is not None and hasattr(scn, "hammerpp") and getattr(scn.hammerpp, "show_heatmap", False):
        from . import gpu_3d_renderer
        m = gpu_3d_renderer.get_map_metrics()
        if m:
            lines = [
                "OPTIMIZATION HEATMAP",
                f"Brushes: {m.get('brushes', 0)}  |  Props: {m.get('props', 0)}",
                f"Entities: {m.get('entities', 0)}  |  Disps: {m.get('disps', 0)}",
                f"Lights: {m.get('lights', 0)}  |  I/O Links: {m.get('io_links', 0)}",
                f"Materials: {m.get('materials', 0)}  |  Tris: {m.get('triangles', 0):,}",
            ]
            bw, bh = 250.0, 96.0
            bx0, by0 = rw - bw - 12.0, rh - bh - 12.0
            sh = gpu.shader.from_builtin("UNIFORM_COLOR")
            gpu.state.blend_set("ALPHA")
            sh.bind()
            _draw_rect(sh, bx0, by0, bx0 + bw, by0 + bh, (0.08, 0.08, 0.09, 0.86))
            _draw_outline(sh, bx0, by0, bx0 + bw, by0 + bh, (0.95, 0.65, 0.15, 0.9))
            gpu.state.blend_set("NONE")
            blf.size(0, 11)
            for idx, txt in enumerate(lines):
                if idx == 0:
                    blf.color(0, 1.0, 0.78, 0.22, 1.0)
                else:
                    blf.color(0, 0.90, 0.92, 0.94, 1.0)
                blf.position(0, bx0 + 10.0, by0 + bh - 18.0 - idx * 16.0, 0.0)
                blf.draw(0, txt)

    if not _ACTIVE:
        return

    box_w, box_h = 340.0, 96.0
    x0 = (rw - box_w) * 0.5
    y0 = (rh - box_h) * 0.5
    x1 = x0 + box_w
    y1 = y0 + box_h
    hdr_h = 30.0

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    shader.bind()

    # Drop shadow
    _draw_rect(shader, x0 + 4, y0 - 4, x1 + 4, y1 - 4, (0.0, 0.0, 0.0, 0.55))
    # Main dark body (#262626)
    _draw_rect(shader, x0, y0, x1, y1 - hdr_h, (0.15, 0.15, 0.15, 0.98))
    # Header bar (#1E1E1E)
    _draw_rect(shader, x0, y1 - hdr_h, x1, y1, (0.11, 0.11, 0.11, 0.98))
    # Outer border
    gpu.state.line_width_set(1.5)
    _draw_outline(shader, x0, y0, x1, y1, (0.42, 0.42, 0.42, 1.0))

    # Progress bar track
    bx0 = x0 + 18.0
    bx1 = x1 - 18.0
    by0 = y0 + 20.0
    by1 = y0 + 46.0
    _draw_rect(shader, bx0, by0, bx1, by1, (0.10, 0.10, 0.10, 1.0))
    fill_w = (bx1 - bx0) * (_PROGRESS / 100.0)
    if fill_w > 1.0:
        _draw_rect(shader, bx0, by0, bx0 + fill_w, by1, (0.27, 0.48, 0.72, 1.0))
    _draw_outline(shader, bx0, by0, bx1, by1, (0.34, 0.34, 0.34, 1.0))

    gpu.state.blend_set("NONE")
    gpu.state.line_width_set(1.0)

    # Title text
    font_id = 0
    blf.size(font_id, 13)
    blf.color(font_id, 0.92, 0.92, 0.92, 1.0)
    blf.position(font_id, x0 + 14.0, y1 - 20.0, 0.0)
    blf.draw(font_id, _TITLE)

    # Centered percentage text
    pct_str = f"{int(round(_PROGRESS))}%"
    blf.size(font_id, 12)
    tw, th = blf.dimensions(font_id, pct_str)
    blf.color(font_id, 0.96, 0.96, 0.96, 1.0)
    blf.position(font_id, (bx0 + bx1 - tw) * 0.5, by0 + (by1 - by0 - th) * 0.5 + 1.0, 0.0)
    blf.draw(font_id, pct_str)


def register():
    global _DRAW_HANDLER
    if _DRAW_HANDLER is None:
        _DRAW_HANDLER = bpy.types.SpaceView3D.draw_handler_add(
            _draw_loading_overlay, (), "WINDOW", "POST_PIXEL"
        )


def unregister():
    global _DRAW_HANDLER
    if _DRAW_HANDLER is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_DRAW_HANDLER, "WINDOW")
        _DRAW_HANDLER = None
