"""Hammer++ Upgraded Browsers & Editors Suite (Пункт 2):
1. Particle Browser (scans .pcf DMX files, live search, place/assign info_particle_system)
2. Sound Browser (scans .wav/.mp3/.ogg + soundscapes, volume slider, Play/Stop via aud/ffplay, place ambient_generic)
3. Modern Color Picker (C hotkey — RGB/HSV + light intensity + per-map VMF color palette)
4. Keybinding Editor (live search, rebind key + Ctrl/Shift/Alt, persist to ~/.config/blendersmashing/keybindings.json)
"""

import json
import os
import re
import shutil
import subprocess
import bpy
from mathutils import Vector
from .. import textures

try:
    import aud
except ImportError:
    aud = None


_KEYBINDINGS_FILE = os.path.expanduser("~/.config/blendersmashing/keybindings.json")
_PARTICLE_CACHE = []   # list of (system_name, pcf_rel_path)
_SOUND_CACHE = []      # list of (sound_rel_path, full_path_or_empty, is_soundscape)
_ACTIVE_SOUND_HANDLE = None
_ACTIVE_SOUND_PROC = None


# ==================== 1. PARTICLE BROWSER (.PCF) ====================

_BUILTIN_PARTICLES = [
    ("fire_large_01", "fire_01.pcf"),
    ("fire_medium_01", "fire_01.pcf"),
    ("fire_small_01", "fire_01.pcf"),
    ("burning_character", "fire_01.pcf"),
    ("smoke_exhaust_01", "smoke_01.pcf"),
    ("steam_jet_50", "steam.pcf"),
    ("water_splash_01", "water_impact.pcf"),
    ("explosion_huge", "explosion.pcf"),
    ("sparks_electric", "sparks.pcf"),
    ("snow_fall_01", "weather.pcf"),
    ("rain_storm", "weather.pcf"),
    ("dust_motes_lit", "dust.pcf"),
]


def _extract_pcf_systems(filepath: str):
    """Fast binary DMX string-table parser to extract DmeParticleSystemDefinition names from .pcf."""
    names = []
    try:
        with open(filepath, "rb") as f:
            data = f.read(1024 * 512)  # first 512 KB covers header + string table
        # Binary DMX strings are NUL-terminated ASCII tokens
        tokens = re.findall(rb"[a-zA-Z0-9_]{3,48}", data)
        skip = {
            "dmx", "encoding", "binary", "format", "pcf", "DmeParticleSystemDefinition",
            "DmeParticleOperator", "element_array", "string", "float", "int", "bool",
            "color", "vector3", "time", "children", "operators", "renderers", "initializers",
            "emitters", "constraints", "forces", "fallback", "material", "preventNameBasedLookup",
        }
        seen = set()
        for tok in tokens:
            s = tok.decode("ascii", errors="ignore")
            if s in skip or s.startswith("Dme") or s.startswith("C_") or s.isupper():
                continue
            if "_" in s and s.islower() and s not in seen:
                seen.add(s)
                names.append(s)
                if len(names) >= 64:
                    break
    except Exception:
        pass
    return names


def scan_particles(force: bool = False):
    global _PARTICLE_CACHE
    if _PARTICLE_CACHE and not force:
        return _PARTICLE_CACHE
    found = []
    seen = set()
    roots = textures._get_game_search_roots() if hasattr(textures, "_get_game_search_roots") else []
    for root in roots:
        pdir = os.path.join(root, "particles")
        if not os.path.isdir(pdir):
            continue
        for fn in sorted(os.listdir(pdir)):
            if not fn.lower().endswith(".pcf"):
                continue
            full = os.path.join(pdir, fn)
            for sys_name in _extract_pcf_systems(full):
                if sys_name not in seen:
                    seen.add(sys_name)
                    found.append((sys_name, fn))
            if len(found) >= 600:
                break
    for sname, pcf in _BUILTIN_PARTICLES:
        if sname not in seen:
            seen.add(sname)
            found.append((sname, pcf))
    _PARTICLE_CACHE = found
    return _PARTICLE_CACHE


class HAMMERPP_OT_apply_particle_item(bpy.types.Operator):
    bl_idname = "hammerpp.apply_particle_item"
    bl_label = "Use Particle System"
    bl_options = {"UNDO"}

    effect_name: bpy.props.StringProperty()

    def execute(self, context):
        obj = context.active_object
        if obj is not None and obj.select_get() and obj.get("source_classname") == "info_particle_system":
            kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
            kv["effect_name"] = self.effect_name
            obj["source_kv_json"] = json.dumps(kv)
            self.report({"INFO"}, f"Set {obj.name} effect_name = '{self.effect_name}'")
        else:
            # Place a new info_particle_system in front of the 3D camera
            loc = Vector((0.0, 0.0, 64.0))
            if not bpy.app.background and context.screen:
                for a in context.screen.areas:
                    if a.type == "VIEW_3D" and a.spaces.active.region_3d.view_perspective == "PERSP":
                        r3d = a.spaces.active.region_3d
                        loc = r3d.view_location.copy()
                        break
            mesh = textures.get_or_create_editor_helper_mesh("info_particle_system")
            pobj = bpy.data.objects.new(f"info_particle_{self.effect_name}", mesh)
            pobj.location = loc
            pobj["source_type"] = "entity"
            pobj["source_classname"] = "info_particle_system"
            pobj["source_kv_json"] = json.dumps({
                "classname": "info_particle_system",
                "effect_name": self.effect_name,
                "start_active": "1",
                "angles": "0 0 0",
            })
            pobj["source_connections_json"] = "[]"
            context.scene.collection.objects.link(pobj)
            for o in context.view_layer.objects:
                if o is not None:
                    o.select_set(False)
            pobj.select_set(True)
            context.view_layer.objects.active = pobj
            self.report({"INFO"}, f"Placed info_particle_system '{self.effect_name}'")

        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.invalidate_3d_cache()
        return {"FINISHED"}


class HAMMERPP_OT_particle_browser(bpy.types.Operator):
    """Hammer++ Particle Browser: search .pcf particle systems and place/assign info_particle_system."""
    bl_idname = "hammerpp.particle_browser"
    bl_label = "Particle Browser (.pcf)"
    bl_description = "Browse Source Engine .pcf particle systems and place or assign info_particle_system"

    query: bpy.props.StringProperty(name="Filter", default="")

    def invoke(self, context, event):
        scan_particles()
        return context.window_manager.invoke_props_dialog(self, width=480)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        layout.prop(self, "query", text="", icon="VIEWZOOM")
        q = self.query.strip().lower()
        items = scan_particles()
        matches = [(n, p) for (n, p) in items if not q or q in n.lower() or q in p.lower()]
        layout.label(text=f"Particle Systems: {len(matches)} / {len(items)}")

        box = layout.box()
        col = box.column(align=True)
        for sname, pcf in matches[:18]:
            op = col.operator("hammerpp.apply_particle_item", text=f"{sname}   [{pcf}]", icon="PARTICLES")
            op.effect_name = sname

    def execute(self, context):
        return {"FINISHED"}


# ==================== 2. SOUND BROWSER (.WAV/.MP3/.OGG) ====================

_BUILTIN_SOUNDS = [
    ("ambient/wind/wind_hit1.wav", "", False),
    ("ambient/water/water_flow_loop1.wav", "", False),
    ("ambient/fire/fire_med_loop1.wav", "", False),
    ("buttons/button9.wav", "", False),
    ("doors/door1_move.wav", "", False),
    ("doors/door1_stop.wav", "", False),
    ("physics/metal/metal_box_impact_hard1.wav", "", False),
    ("d1_town.Wind", "", True),
    ("d1_canals.Water", "", True),
]


def stop_sound_preview():
    global _ACTIVE_SOUND_HANDLE, _ACTIVE_SOUND_PROC
    if _ACTIVE_SOUND_HANDLE is not None:
        try:
            _ACTIVE_SOUND_HANDLE.stop()
        except Exception:
            pass
        _ACTIVE_SOUND_HANDLE = None
    if _ACTIVE_SOUND_PROC is not None:
        try:
            _ACTIVE_SOUND_PROC.terminate()
        except Exception:
            pass
        _ACTIVE_SOUND_PROC = None


def play_sound_preview(full_path: str, volume: float = 0.7):
    global _ACTIVE_SOUND_HANDLE, _ACTIVE_SOUND_PROC
    stop_sound_preview()
    if not full_path or not os.path.isfile(full_path):
        return False
    # 1. Try Blender's built-in aud library (works on Linux & Windows for wav/mp3/ogg!)
    if aud is not None:
        try:
            dev = aud.Device()
            snd = aud.Sound(full_path)
            handle = dev.play(snd)
            handle.volume = max(0.0, min(1.0, float(volume)))
            _ACTIVE_SOUND_HANDLE = handle
            return True
        except Exception:
            pass
    # 2. Fallback to ffplay / paplay / aplay
    for cmd in (
        ["ffplay", "-nodisp", "-autoexit", "-volume", str(int(volume * 100)), full_path],
        ["paplay", full_path],
        ["aplay", full_path],
    ):
        if shutil.which(cmd[0]):
            try:
                _ACTIVE_SOUND_PROC = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return True
            except Exception:
                pass
    return False


def scan_sounds(force: bool = False):
    global _SOUND_CACHE
    if _SOUND_CACHE and not force:
        return _SOUND_CACHE
    found = []
    seen = set()
    roots = textures._get_game_search_roots() if hasattr(textures, "_get_game_search_roots") else []
    exts = (".wav", ".mp3", ".ogg")
    for root in roots:
        sdir = os.path.join(root, "sound")
        if os.path.isdir(sdir):
            for dirpath, _dirs, files in os.walk(sdir):
                for fn in files:
                    if not fn.lower().endswith(exts):
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, sdir).replace("\\", "/")
                    if rel not in seen:
                        seen.add(rel)
                        found.append((rel, full, False))
                    if len(found) >= 800:
                        break
                if len(found) >= 800:
                    break
        # Soundscapes
        sc_dir = os.path.join(root, "scripts")
        if os.path.isdir(sc_dir):
            for fn in os.listdir(sc_dir):
                if fn.lower().startswith("soundscapes") and fn.lower().endswith(".txt"):
                    try:
                        txt = open(os.path.join(sc_dir, fn), "r", encoding="utf-8", errors="ignore").read()
                        for m in re.finditer(r'^\s*"([^"]+)"\s*\{', txt, re.MULTILINE):
                            name = m.group(1)
                            if name not in seen and not name.startswith("play"):
                                seen.add(name)
                                found.append((name, "", True))
                    except Exception:
                        pass
    for rel, fp, is_sc in _BUILTIN_SOUNDS:
        if rel not in seen:
            seen.add(rel)
            found.append((rel, fp, is_sc))
    _SOUND_CACHE = found
    return _SOUND_CACHE


class HAMMERPP_OT_sound_preview_op(bpy.types.Operator):
    bl_idname = "hammerpp.sound_preview_op"
    bl_label = "Play / Stop / Apply Sound"
    bl_options = {"UNDO"}

    action: bpy.props.StringProperty(default="PLAY")
    sound_rel: bpy.props.StringProperty(default="")
    full_path: bpy.props.StringProperty(default="")
    is_soundscape: bpy.props.BoolProperty(default=False)
    volume: bpy.props.FloatProperty(default=0.7)

    def execute(self, context):
        if self.action == "STOP":
            stop_sound_preview()
            return {"FINISHED"}
        if self.action == "PLAY":
            ok = play_sound_preview(self.full_path, self.volume)
            if not ok:
                self.report({"INFO"}, f"Sound preview: '{self.sound_rel}' (file inside VPK or no audio file on disk)")
            return {"FINISHED"}
        if self.action == "APPLY":
            obj = context.active_object
            cls_target = "env_soundscape" if self.is_soundscape else "ambient_generic"
            key = "soundscape" if self.is_soundscape else "message"
            if obj is not None and obj.select_get() and obj.get("source_classname") in ("ambient_generic", "env_soundscape"):
                kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
                kv[key] = self.sound_rel
                obj["source_kv_json"] = json.dumps(kv)
                self.report({"INFO"}, f"Set {obj.name} {key} = '{self.sound_rel}'")
            else:
                loc = Vector((0.0, 0.0, 64.0))
                if not bpy.app.background and context.screen:
                    for a in context.screen.areas:
                        if a.type == "VIEW_3D" and a.spaces.active.region_3d.view_perspective == "PERSP":
                            loc = a.spaces.active.region_3d.view_location.copy()
                            break
                mesh = textures.get_or_create_editor_helper_mesh(cls_target)
                sobj = bpy.data.objects.new(f"{cls_target}_{os.path.basename(self.sound_rel)}", mesh)
                sobj.location = loc
                sobj["source_type"] = "entity"
                sobj["source_classname"] = cls_target
                sobj["source_kv_json"] = json.dumps({
                    "classname": cls_target,
                    key: self.sound_rel,
                    "health": "10",
                    "radius": "1250",
                })
                sobj["source_connections_json"] = "[]"
                context.scene.collection.objects.link(sobj)
                for o in context.view_layer.objects:
                    if o is not None:
                        o.select_set(False)
                sobj.select_set(True)
                context.view_layer.objects.active = sobj
                self.report({"INFO"}, f"Placed {cls_target} '{self.sound_rel}'")
            from ..viewport import gpu_2d_renderer, gpu_3d_renderer
            gpu_2d_renderer.invalidate_2d_wire_cache()
            gpu_3d_renderer.invalidate_3d_cache()
        return {"FINISHED"}


class HAMMERPP_OT_sound_browser(bpy.types.Operator):
    """Hammer++ Sound Browser: search .wav/.mp3/.ogg & soundscapes with live preview & volume."""
    bl_idname = "hammerpp.sound_browser"
    bl_label = "Sound Browser"
    bl_description = "Browse and preview Source Engine sounds (.wav/.mp3/.ogg) and soundscapes"

    query: bpy.props.StringProperty(name="Filter", default="")
    volume: bpy.props.FloatProperty(name="Volume", default=0.7, min=0.0, max=1.0, subtype="FACTOR")

    def invoke(self, context, event):
        scan_sounds()
        return context.window_manager.invoke_props_dialog(self, width=540)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        top = layout.row(align=True)
        top.prop(self, "query", text="", icon="VIEWZOOM")
        top.prop(self, "volume", text="Vol")
        op_s = top.operator("hammerpp.sound_preview_op", text="Stop", icon="PAUSE")
        op_s.action = "STOP"

        q = self.query.strip().lower()
        items = scan_sounds()
        matches = [it for it in items if not q or q in it[0].lower()]
        layout.label(text=f"Sounds: {len(matches)} / {len(items)}")

        box = layout.box()
        col = box.column(align=True)
        for rel, full, is_sc in matches[:16]:
            r = col.row(align=True)
            if full:
                op_p = r.operator("hammerpp.sound_preview_op", text="", icon="PLAY")
                op_p.action = "PLAY"
                op_p.sound_rel = rel
                op_p.full_path = full
                op_p.volume = self.volume
            op_a = r.operator(
                "hammerpp.sound_preview_op",
                text=f"{'[SC] ' if is_sc else ''}{rel}",
                icon="SPEAKER",
            )
            op_a.action = "APPLY"
            op_a.sound_rel = rel
            op_a.is_soundscape = is_sc

    def execute(self, context):
        stop_sound_preview()
        return {"FINISHED"}


# ==================== 3. MODERN COLOR PICKER (C) + MAP PALETTE ====================

def _get_map_palette(scene):
    st = scene.hammerpp
    try:
        arr = json.loads(st.color_palette_json)
        if isinstance(arr, list):
            return arr
    except Exception:
        pass
    return [
        [255, 240, 210, 200],
        [180, 215, 255, 180],
        [255, 160, 80, 250],
        [255, 60, 60, 150],
        [80, 255, 120, 150],
    ]


def _save_map_palette(scene, arr):
    scene.hammerpp.color_palette_json = json.dumps(arr[:16])


class HAMMERPP_OT_color_palette_action(bpy.types.Operator):
    bl_idname = "hammerpp.color_palette_action"
    bl_label = "Apply Palette Swatch"
    bl_options = {"UNDO"}

    rgb_i: bpy.props.StringProperty()

    def execute(self, context):
        parts = [int(x) for x in self.rgb_i.split()]
        r, g, b = parts[0], parts[1], parts[2]
        inten = parts[3] if len(parts) > 3 else 200
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        for obj in sel:
            kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
            cls = (obj.get("source_classname", "") or "").lower()
            if cls.startswith("light"):
                kv["_light"] = f"{r} {g} {b} {inten}"
            else:
                kv["rendercolor"] = f"{r} {g} {b}"
            obj["source_kv_json"] = json.dumps(kv)
        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()
        self.report({"INFO"}, f"Applied swatch ({r}, {g}, {b}, {inten}) to {len(sel)} object(s)")
        return {"FINISHED"}


class HAMMERPP_OT_color_picker(bpy.types.Operator):
    """Hammer++ Modern Color Picker (C): RGB/HSV + light intensity + per-map saved color palette."""
    bl_idname = "hammerpp.color_picker"
    bl_label = "Color Picker (C)"
    bl_description = "Pick RGB/HSV color and intensity for selected lights, sprites, or props with per-map palette"
    bl_options = {"UNDO"}

    color: bpy.props.FloatVectorProperty(
        name="Color (RGB/HSV)",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(1.0, 0.94, 0.82),
    )
    intensity: bpy.props.IntProperty(name="Light Brightness", default=200, min=1, max=5000)
    save_to_palette: bpy.props.BoolProperty(name="Save Color to Map Palette", default=False)

    def invoke(self, context, event):
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        if not sel:
            self.report({"WARNING"}, "Select a light, sprite, or prop first")
            return {"CANCELLED"}
        obj = sel[0]
        kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
        raw = kv.get("_light") or kv.get("rendercolor") or "255 240 210 200"
        ps = raw.split()
        if len(ps) >= 3:
            try:
                self.color = (
                    max(0.0, min(1.0, float(ps[0]) / 255.0)),
                    max(0.0, min(1.0, float(ps[1]) / 255.0)),
                    max(0.0, min(1.0, float(ps[2]) / 255.0)),
                )
                if len(ps) >= 4:
                    self.intensity = max(1, int(float(ps[3])))
            except Exception:
                pass
        self.save_to_palette = False
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        from .. import i18n_ru
        layout = i18n_ru.wrap(self.layout)
        layout.template_color_picker(self, "color", value_slider=True)
        row = layout.row(align=True)
        row.prop(self, "color", text="")
        row.prop(self, "intensity", text="Brightness")
        r, g, b = int(round(self.color[0] * 255)), int(round(self.color[1] * 255)), int(round(self.color[2] * 255))
        layout.label(text=f"Source Value:  {r} {g} {b} {self.intensity}")
        layout.prop(self, "save_to_palette")

        pal = _get_map_palette(context.scene)
        if pal:
            box = layout.box()
            box.label(text="Map Color Palette (VMF):")
            grid = box.row(align=True)
            for sw in pal[:8]:
                op = grid.operator("hammerpp.color_palette_action", text=f"{sw[0]},{sw[1]},{sw[2]}")
                op.rgb_i = f"{sw[0]} {sw[1]} {sw[2]} {sw[3] if len(sw) > 3 else 200}"

    def execute(self, context):
        r = int(round(self.color[0] * 255))
        g = int(round(self.color[1] * 255))
        b = int(round(self.color[2] * 255))
        sel = [o for o in context.view_layer.objects if o is not None and o.select_get()]
        for obj in sel:
            kv = json.loads(obj.get("source_kv_json", "{}") or "{}")
            cls = (obj.get("source_classname", "") or "").lower()
            if cls.startswith("light"):
                kv["_light"] = f"{r} {g} {b} {self.intensity}"
            else:
                kv["rendercolor"] = f"{r} {g} {b}"
            obj["source_kv_json"] = json.dumps(kv)

        if self.save_to_palette:
            pal = _get_map_palette(context.scene)
            entry = [r, g, b, self.intensity]
            if entry not in pal:
                pal.insert(0, entry)
                _save_map_palette(context.scene, pal)

        from ..viewport import gpu_3d_renderer
        gpu_3d_renderer.invalidate_3d_cache()
        self.report({"INFO"}, f"Color applied ({r} {g} {b} {self.intensity}) to {len(sel)} object(s)")
        return {"FINISHED"}


# ==================== 4. KEYBINDING EDITOR ====================

def _load_custom_keybindings():
    try:
        if os.path.isfile(_KEYBINDINGS_FILE):
            return json.loads(open(_KEYBINDINGS_FILE, "r", encoding="utf-8").read())
    except Exception:
        pass
    return {}


def _save_custom_keybindings(data: dict):
    try:
        os.makedirs(os.path.dirname(_KEYBINDINGS_FILE), exist_ok=True)
        with open(_KEYBINDINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def apply_saved_keybindings():
    """Apply user-customized keybindings from ~/.config/blendersmashing/keybindings.json to active keymap."""
    from .. import keymap as _km
    overrides = _load_custom_keybindings()
    if not overrides:
        return 0
    applied = 0
    for _km_obj, kmi in getattr(_km, "_ADDON_KEYMAPS", []):
        if kmi.idname in overrides:
            cfg = overrides[kmi.idname]
            try:
                kmi.type = cfg.get("type", kmi.type)
                kmi.ctrl = bool(cfg.get("ctrl", False))
                kmi.shift = bool(cfg.get("shift", False))
                kmi.alt = bool(cfg.get("alt", False))
                applied += 1
            except Exception:
                pass
    return applied


class HAMMERPP_OT_rebind_single_key(bpy.types.Operator):
    """Live Press-Any-Key shortcut rebind (just click and press the new key + optional Ctrl/Shift/Alt)."""
    bl_idname = "hammerpp.rebind_single_key"
    bl_label = "Rebind Shortcut"

    op_idname: bpy.props.StringProperty()
    key_type: bpy.props.StringProperty(name="Key", default="")
    ctrl: bpy.props.BoolProperty(name="Ctrl", default=False)
    shift: bpy.props.BoolProperty(name="Shift", default=False)
    alt: bpy.props.BoolProperty(name="Alt", default=False)

    _MOD_KEYS = {
        "LEFT_CTRL", "RIGHT_CTRL", "LEFT_SHIFT", "RIGHT_SHIFT",
        "LEFT_ALT", "RIGHT_ALT", "OSKEY", "MOUSEMOVE", "INBETWEEN_MOUSEMOVE",
        "TIMER", "TIMER0", "TIMER1", "TIMER2", "NONE",
    }

    def invoke(self, context, event):
        if bpy.app.background:
            return self.execute(context)
        context.window_manager.modal_handler_add(self)
        short = self.op_idname.replace("hammerpp.", "")
        context.workspace.status_text_set(
            f"REBIND '{short}': Press ANY key (+ optional Ctrl/Shift/Alt)...  [ESC] Cancel"
        )
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type == "ESC" and event.value == "PRESS":
            context.workspace.status_text_set(None)
            self.report({"INFO"}, "Rebind cancelled")
            return {"CANCELLED"}
        if event.value == "PRESS" and event.type not in self._MOD_KEYS:
            self.key_type = event.type
            self.ctrl = event.ctrl
            self.shift = event.shift
            self.alt = event.alt
            context.workspace.status_text_set(None)
            return self.execute(context)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from .. import keymap as _km
        key_up = self.key_type.strip().upper()
        if not key_up:
            return {"CANCELLED"}
        changed = False
        for _km_obj, kmi in getattr(_km, "_ADDON_KEYMAPS", []):
            if kmi.idname == self.op_idname:
                try:
                    kmi.type = key_up
                    kmi.ctrl = self.ctrl
                    kmi.shift = self.shift
                    kmi.alt = self.alt
                    changed = True
                except Exception as exc:
                    self.report({"ERROR"}, f"Invalid key '{key_up}': {exc}")
                    return {"CANCELLED"}
        if changed:
            data = _load_custom_keybindings()
            data[self.op_idname] = {"type": key_up, "ctrl": self.ctrl, "shift": self.shift, "alt": self.alt}
            _save_custom_keybindings(data)
            mods = "".join(m for m, on in (("Ctrl+", self.ctrl), ("Shift+", self.shift), ("Alt+", self.alt)) if on)
            self.report({"INFO"}, f"Rebound {self.op_idname.replace('hammerpp.', '')} -> {mods}{key_up}")
        return {"FINISHED"}


class HAMMERPP_OT_reset_keybindings(bpy.types.Operator):
    bl_idname = "hammerpp.reset_keybindings"
    bl_label = "Reset All Keybindings"

    def execute(self, context):
        if os.path.isfile(_KEYBINDINGS_FILE):
            try:
                os.remove(_KEYBINDINGS_FILE)
            except Exception:
                pass
        from .. import keymap as _km
        _km.unregister()
        _km.register()
        self.report({"INFO"}, "Restored default Hammer++ keybindings")
        return {"FINISHED"}


class HAMMERPP_OT_keybinding_editor(bpy.types.Operator):
    """Hammer++ Keybinding Editor: search, view, click to press-any-key rebind, and reset shortcuts."""
    bl_idname = "hammerpp.keybinding_editor"
    bl_label = "Keybinding Editor"
    bl_description = "View and customize BlenderSmashing++ keyboard shortcuts (click any key to rebind)"

    query: bpy.props.StringProperty(name="Filter", default="")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=540)

    def draw(self, context):
        from .. import keymap as _km, i18n_ru
        layout = i18n_ru.wrap(self.layout)
        layout.operator_context = "INVOKE_DEFAULT"
        top = layout.row(align=True)
        top.prop(self, "query", text="", icon="VIEWZOOM")
        top.operator("hammerpp.reset_keybindings", text="Reset Defaults", icon="LOOP_BACK")
        layout.label(text="Click any shortcut button, then press the new key on your keyboard:", icon="INFO")

        q = self.query.strip().lower()
        seen = set()
        rows = []
        for _km_obj, kmi in getattr(_km, "_ADDON_KEYMAPS", []):
            if kmi.idname in seen or kmi.idname == "hammerpp.noop":
                continue
            seen.add(kmi.idname)
            mods = []
            if kmi.ctrl: mods.append("Ctrl")
            if kmi.shift: mods.append("Shift")
            if kmi.alt: mods.append("Alt")
            mods.append(kmi.type)
            combo = "+".join(mods)
            if not q or q in kmi.idname.lower() or q in combo.lower():
                rows.append((kmi.idname, combo))

        box = layout.box()
        col = box.column(align=True)
        for op_id, combo in rows[:18]:
            r = col.row(align=True)
            r.label(text=op_id.replace("hammerpp.", ""))
            op = r.operator("hammerpp.rebind_single_key", text=combo)
            op.op_idname = op_id

    def execute(self, context):
        return {"FINISHED"}


class HAMMERPP_OT_hot_reload_assets(bpy.types.Operator):
    """Hammer++ Hot-Reload: reload modified .vtf/.vmt materials and .mdl models from disk without restarting."""
    bl_idname = "hammerpp.hot_reload_assets"
    bl_label = "Hot-Reload Models & Textures"
    bl_description = "Reload all Source Engine materials (.vmt/.vtf) and models (.mdl) from disk live"

    def execute(self, context):
        reloaded_imgs = 0
        for img in list(bpy.data.images):
            if img.filepath and os.path.isfile(img.filepath):
                try:
                    img.reload()
                    reloaded_imgs += 1
                except Exception:
                    pass
        # Clear texture/material/MDL lookup caches so newly saved VTF/VMT/MDL files are picked up
        for attr in ("_MATERIAL_CACHE", "_VTF_CACHE", "_MDL_MESH_CACHE", "_CONTENT_INDEX"):
            c = getattr(textures, attr, None)
            if isinstance(c, dict):
                c.clear()
        reloaded_mdls = 0
        for obj in context.scene.objects:
            if obj.get("source_has_mdl_mesh") and obj.get("source_kv_json"):
                try:
                    mp = json.loads(obj["source_kv_json"]).get("model", "")
                    if mp:
                        nm = textures.get_or_create_mdl_mesh(mp)
                        if nm is not None and nm != obj.data:
                            obj.data = nm
                            reloaded_mdls += 1
                except Exception:
                    pass
        from ..viewport import gpu_2d_renderer, gpu_3d_renderer
        gpu_2d_renderer.invalidate_2d_wire_cache()
        gpu_3d_renderer.clear_3d_cache()
        if not bpy.app.background and context.screen:
            for a in context.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
        self.report({"INFO"}, f"Hot-Reloaded {reloaded_imgs} texture(s) and {reloaded_mdls} model(s) from disk!")
        return {"FINISHED"}


CLASSES = (
    HAMMERPP_OT_apply_particle_item,
    HAMMERPP_OT_particle_browser,
    HAMMERPP_OT_sound_preview_op,
    HAMMERPP_OT_sound_browser,
    HAMMERPP_OT_color_palette_action,
    HAMMERPP_OT_color_picker,
    HAMMERPP_OT_rebind_single_key,
    HAMMERPP_OT_reset_keybindings,
    HAMMERPP_OT_keybinding_editor,
    HAMMERPP_OT_hot_reload_assets,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    stop_sound_preview()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
