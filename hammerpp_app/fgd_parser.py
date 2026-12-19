"""Clean-room Valve .fgd (Forge Game Data) Parser for BlenderSmashing++.

Auto-discovers .fgd files from mounted Steam / Source game bin/ directories (supporting @include
and @BaseClass inheritance) and merges them with built-in Source entity definitions.
Provides real Spawnflag names, class descriptions, keyvalue metadata, and Output names for
Object Properties (Alt+Enter).
"""

import os
import re


_FGD_CACHE = None

# Clean-room built-in Source entity definitions (fallback + merged with discovered .fgd files)
_BUILTIN_FGD = {
    "light": {
        "desc": "Invisible omnidirectional point light source.",
        "flags": {1: "Initially dark"},
        "outputs": [],
    },
    "light_spot": {
        "desc": "Directional spotlight with inner/outer cone falloff.",
        "flags": {1: "Initially dark"},
        "outputs": [],
    },
    "light_environment": {
        "desc": "Directional sunlight and ambient skylight cast from skybox.",
        "flags": {},
        "outputs": [],
    },
    "prop_static": {
        "desc": "Static model baked into BSP lightmaps and visibility.",
        "flags": {
            1: "Ignore surface normal for computing vertex lighting",
            2: "Disable Vertex lighting",
            4: "Disable Self-Shadowing",
        },
        "outputs": [],
    },
    "prop_dynamic": {
        "desc": "Animated or scriptable dynamic prop entity.",
        "flags": {
            64: "Use Hitboxes for Renderbox",
            256: "Start with collision disabled",
        },
        "outputs": ["OnAnimationBegun", "OnAnimationDone", "OnHealthChanged", "OnBreak"],
    },
    "prop_physics": {
        "desc": "Physically simulated rigid-body model.",
        "flags": {
            1: "Start Asleep",
            2: "Don't take physics damage",
            4: "Debris - Don't collide with player/other debris",
            8: "Motion Disabled",
            256: "Generate output on +USE",
            512: "Prevent pickup",
        },
        "outputs": ["OnMotionEnabled", "OnAwakened", "OnPhysGunPickup", "OnBreak", "OnPlayerUse"],
    },
    "func_door": {
        "desc": "Sliding brush door entity.",
        "flags": {
            1: "Starts Open",
            4: "Non-solid to Player",
            8: "Passable",
            32: "Toggle",
            256: "Use Opens",
            512: "NPCs Can't",
            1024: "Touch Opens",
            2048: "Starts locked",
            4096: "Door Silent",
        },
        "outputs": ["OnOpen", "OnClose", "OnFullyOpen", "OnFullyClosed", "OnBlockedOpening", "OnLockedUse"],
    },
    "func_door_rotating": {
        "desc": "Hinged rotating brush door entity.",
        "flags": {
            1: "Starts Open",
            2: "Reverse Dir",
            4: "Non-solid to Player",
            8: "Passable",
            16: "One-way",
            32: "Toggle",
            64: "X Axis",
            128: "Y Axis",
            256: "Use Opens",
            512: "NPCs Can't",
            1024: "Touch Opens",
            2048: "Starts locked",
        },
        "outputs": ["OnOpen", "OnClose", "OnFullyOpen", "OnFullyClosed", "OnLockedUse"],
    },
    "func_button": {
        "desc": "Interactive brush button.",
        "flags": {
            1: "Don't move",
            32: "Toggle",
            256: "Touch Activates",
            512: "Damage Activates",
            1024: "Use Activates",
            2048: "Starts locked",
        },
        "outputs": ["OnPressed", "OnIn", "OnOut", "OnDamaged", "OnUseLocked"],
    },
    "trigger_multiple": {
        "desc": "Volume trigger that fires repeatedly when entered.",
        "flags": {
            1: "Clients (Players)",
            2: "NPCs",
            4: "Pushables",
            8: "Physics Objects",
            16: "Only player ally NPCs",
            32: "Only clients in vehicles",
            64: "Everything (not including physics debris)",
        },
        "outputs": ["OnTrigger", "OnStartTouch", "OnEndTouch", "OnStartTouchAll", "OnEndTouchAll"],
    },
    "trigger_once": {
        "desc": "Volume trigger that fires once and removes itself.",
        "flags": {
            1: "Clients (Players)",
            2: "NPCs",
            4: "Pushables",
            8: "Physics Objects",
            64: "Everything",
        },
        "outputs": ["OnTrigger", "OnStartTouch"],
    },
    "trigger_hurt": {
        "desc": "Volume trigger that damages entities inside it.",
        "flags": {
            1: "Clients (Players)",
            2: "NPCs",
            8: "Physics Objects",
            64: "Everything",
        },
        "outputs": ["OnHurt", "OnHurtPlayer"],
    },
    "ambient_generic": {
        "desc": "Plays a sound (.wav/.mp3) at a point or everywhere.",
        "flags": {
            1: "Play everywhere",
            16: "Start Silent",
            32: "Is NOT Looped",
        },
        "outputs": [],
    },
    "env_fog_controller": {
        "desc": "Controls distance fog color, start/end range, and max density.",
        "flags": {1: "Master (Primary Fog Controller)"},
        "outputs": [],
    },
    "env_sprite": {
        "desc": "Camera-facing glowing sprite / corona.",
        "flags": {1: "Start on", 2: "Play Once"},
        "outputs": [],
    },
    "info_particle_system": {
        "desc": "Spawns a .pcf particle system effect.",
        "flags": {},
        "outputs": [],
    },
    "info_player_start": {
        "desc": "Singleplayer / default player spawn point.",
        "flags": {},
        "outputs": [],
    },
    "func_detail": {
        "desc": "Non-vis-blocking detail brush (does not seal map or split visleaves).",
        "flags": {},
        "outputs": [],
    },
    "func_brush": {
        "desc": "Scriptable brush entity that can be enabled/disabled or made non-solid.",
        "flags": {2: "Ignore player +USE"},
        "outputs": [],
    },
    "func_areaportal": {
        "desc": "Visibility portal separating interior/exterior areas.",
        "flags": {},
        "outputs": [],
    },
}


def _find_fgd_files():
    """Locate .fgd files in mounted game content / Steam bin directories."""
    fgds = []
    candidates = [
        os.path.expanduser("~/.steam/steam/steamapps/common/GarrysMod/bin"),
        os.path.expanduser("~/.local/share/Steam/steamapps/common/GarrysMod/bin"),
        os.path.expanduser("~/.steam/steam/steamapps/common/Half-Life 2/bin"),
        os.path.expanduser("~/.local/share/Steam/steamapps/common/Half-Life 2/bin"),
        os.path.expanduser("~/.steam/steam/steamapps/common/Counter-Strike Source/bin"),
        os.path.expanduser("~/.steam/steam/steamapps/common/Team Fortress 2/bin"),
    ]
    preferred = ("base.fgd", "halflife2.fgd", "garrysmod.fgd", "cstrike.fgd", "tf.fgd")
    seen = set()
    for d in candidates:
        if not os.path.isdir(d):
            continue
        for fn in preferred:
            p = os.path.join(d, fn)
            if os.path.isfile(p) and p not in seen:
                seen.add(p)
                fgds.append(p)
    return fgds


def _parse_fgd_file(path: str, classes: dict, visited: set):
    norm = os.path.abspath(path)
    if norm in visited or not os.path.isfile(norm):
        return
    visited.add(norm)
    try:
        text = open(norm, "r", encoding="utf-8", errors="ignore").read()
    except Exception:
        return

    # Strip // comments
    text = re.sub(r"//[^\n]*", "", text)

    # Resolve @include "other.fgd"
    base_dir = os.path.dirname(norm)
    for inc in re.findall(r'@include\s+"([^"]+)"', text):
        _parse_fgd_file(os.path.join(base_dir, inc), classes, visited)

    # Parse @PointClass / @SolidClass / @BaseClass blocks
    header_re = re.compile(
        r"@(BaseClass|PointClass|SolidClass|NPCClass|FilterClass|MoveClass|KeyFrameClass)"
        r"([^=]*)=\s*([A-Za-z0-9_]+)\s*(?::\s*\"([^\"]*)\")?\s*\[",
        re.DOTALL,
    )
    for m in header_re.finditer(text):
        meta_str = m.group(2)
        cls_name = m.group(3).lower()
        desc = (m.group(4) or "").strip()

        # Find matching closing ']'
        start = m.end()
        depth = 1
        pos = start
        n = len(text)
        while pos < n and depth > 0:
            ch = text[pos]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
            pos += 1
        body = text[start:pos - 1]

        bases = []
        bm = re.search(r"base\s*\(([^)]+)\)", meta_str)
        if bm:
            bases = [b.strip().lower() for b in bm.group(1).split(",") if b.strip()]

        flags = {}
        fm = re.search(r"spawnflags\s*\(\s*flags\s*\)\s*=\s*\[(.*?)\]", body, re.DOTALL | re.IGNORECASE)
        if fm:
            for bit_s, label in re.findall(r'(\d+)\s*:\s*"([^"]+)"', fm.group(1)):
                try:
                    flags[int(bit_s)] = label.strip()
                except Exception:
                    pass

        outputs = re.findall(r"output\s+([A-Za-z0-9_]+)\s*\(", body)

        entry = classes.setdefault(cls_name, {"desc": "", "bases": [], "flags": {}, "outputs": []})
        if desc and not entry["desc"]:
            entry["desc"] = desc
        for b in bases:
            if b not in entry["bases"]:
                entry["bases"].append(b)
        entry["flags"].update(flags)
        for out_n in outputs:
            if out_n not in entry["outputs"]:
                entry["outputs"].append(out_n)


def load_fgd_database(force: bool = False) -> dict:
    """Load and merge all discovered .fgd files with built-in Source entity definitions."""
    global _FGD_CACHE
    if _FGD_CACHE is not None and not force:
        return _FGD_CACHE

    raw = {}
    visited = set()
    for p in _find_fgd_files():
        _parse_fgd_file(p, raw, visited)

    # Resolve @BaseClass inheritance
    resolved = {}

    def _resolve(name, stack=None):
        if name in resolved:
            return resolved[name]
        if stack is None:
            stack = set()
        if name in stack or name not in raw:
            return {"desc": "", "flags": {}, "outputs": []}
        stack.add(name)
        entry = raw[name]
        flags = {}
        outputs = []
        for b in entry.get("bases", []):
            br = _resolve(b, stack)
            flags.update(br["flags"])
            for o in br["outputs"]:
                if o not in outputs:
                    outputs.append(o)
        flags.update(entry.get("flags", {}))
        for o in entry.get("outputs", []):
            if o not in outputs:
                outputs.append(o)
        res = {"desc": entry.get("desc", ""), "flags": flags, "outputs": outputs}
        resolved[name] = res
        return res

    for k in list(raw.keys()):
        _resolve(k)

    # Merge built-in definitions as guaranteed fallback
    for cls_name, bdata in _BUILTIN_FGD.items():
        if cls_name not in resolved:
            resolved[cls_name] = {
                "desc": bdata["desc"],
                "flags": dict(bdata["flags"]),
                "outputs": list(bdata["outputs"]),
            }
        else:
            if not resolved[cls_name]["desc"]:
                resolved[cls_name]["desc"] = bdata["desc"]
            for bit, lbl in bdata["flags"].items():
                resolved[cls_name]["flags"].setdefault(bit, lbl)
            for out_n in bdata["outputs"]:
                if out_n not in resolved[cls_name]["outputs"]:
                    resolved[cls_name]["outputs"].append(out_n)

    _FGD_CACHE = resolved
    return _FGD_CACHE


def get_class_info(classname: str) -> dict:
    db = load_fgd_database()
    return db.get((classname or "").lower(), {"desc": "", "flags": {}, "outputs": []})
