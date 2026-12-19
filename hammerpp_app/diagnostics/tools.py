import os
import subprocess
import tempfile
import bpy
from ..tools import vmf_bridge
from ..viewport import grid2d

try:
    import _source_core as sc
except ImportError:
    sc = None

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_COMPILER_DIR = os.path.join(_ROOT, "build", "source_core")


class HAMMERPP_OT_check_problems(bpy.types.Operator):
    bl_idname = "hammerpp.check_problems"
    bl_label = "Check for Problems (Alt+P)"

    def execute(self, context):
        if sc is None:
            self.report({"ERROR"}, "_source_core not available")
            return {"CANCELLED"}
        tmp = os.path.join(tempfile.gettempdir(), "hammerpp_check.vmf")
        doc = vmf_bridge.export_scene_to_vmf(context, tmp)
        problems = sc.check_vmf_for_problems(doc)
        if not problems:
            self.report({"INFO"}, "Check for Problems: No errors were found.")
        else:
            summary = "; ".join(p.description for p in problems[:5])
            self.report({"WARNING"}, f"Found {len(problems)} problem(s): {summary}")
        return {"FINISHED"}


class HAMMERPP_OT_load_pointfile(bpy.types.Operator):
    bl_idname = "hammerpp.load_pointfile"
    bl_label = "Load Pointfile (.lin)"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="")

    def execute(self, context):
        if sc is None:
            return {"CANCELLED"}
        path = self.filepath
        if not path and context.scene.hammerpp.current_vmf_path:
            path = os.path.splitext(context.scene.hammerpp.current_vmf_path)[0] + ".lin"
        if not path or not os.path.exists(path):
            self.report({"WARNING"}, f"Pointfile not found: {path}")
            return {"CANCELLED"}
        pts = sc.load_pointfile(path)
        grid2d.set_pointfile_points([(p.x, p.y, p.z) for p in pts])
        for area in context.screen.areas:
            area.tag_redraw()
        self.report({"INFO"}, f"Loaded pointfile ({len(pts)} points)")
        return {"FINISHED"}


class HAMMERPP_OT_unload_pointfile(bpy.types.Operator):
    bl_idname = "hammerpp.unload_pointfile"
    bl_label = "Unload Pointfile"

    def execute(self, context):
        grid2d.clear_pointfile_points()
        for area in context.screen.areas:
            area.tag_redraw()
        return {"FINISHED"}


class HAMMERPP_OT_show_compile_log(bpy.types.Operator):
    bl_idname = "hammerpp.show_compile_log"
    bl_label = "Compile Process Window"
    bl_description = "Display vbsp / vvis / vrad compile output log"

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=640)

    def draw(self, context):
        layout = self.layout
        st = context.scene.hammerpp
        layout.label(text=st.compile_status or "Compile Output", icon="CONSOLE")
        box = layout.box()
        col = box.column(align=True)
        lines = (st.last_compile_log or "(No compile log yet)").splitlines()
        for ln in lines[-28:]:
            col.label(text=ln)

    def execute(self, context):
        return {"FINISHED"}


def _find_gmod_maps_dir() -> str:
    """Locate Garry's Mod `garrysmod/maps` directory across Linux & Windows Steam libraries."""
    candidates = [
        os.path.expanduser("~/.local/share/Steam/steamapps/common/GarrysMod/garrysmod/maps"),
        os.path.expanduser("~/.steam/steam/steamapps/common/GarrysMod/garrysmod/maps"),
        os.path.expanduser("~/.steam/root/steamapps/common/GarrysMod/garrysmod/maps"),
        "C:/Program Files (x86)/Steam/steamapps/common/GarrysMod/garrysmod/maps",
        "C:/Program Files/Steam/steamapps/common/GarrysMod/garrysmod/maps",
    ]
    # Also parse Steam libraryfolders.vdf for custom Steam library drives
    vdf_paths = [
        os.path.expanduser("~/.local/share/Steam/steamapps/libraryfolders.vdf"),
        os.path.expanduser("~/.steam/steam/steamapps/libraryfolders.vdf"),
        "C:/Program Files (x86)/Steam/steamapps/libraryfolders.vdf",
    ]
    for vp in vdf_paths:
        if os.path.isfile(vp):
            try:
                import re
                with open(vp, "r", encoding="utf-8", errors="ignore") as f:
                    for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                        lib = m.group(1).replace("\\\\", "/")
                        candidates.append(os.path.join(lib, "steamapps", "common", "GarrysMod", "garrysmod", "maps"))
            except Exception:
                pass
    for c in candidates:
        if os.path.isdir(c):
            return c
    return ""


def _launch_bsp_in_gmod(bsp_path: str, map_name: str, windowed: bool = True,
                        vis_debug: bool = False, extra_args: str = "-dev -console -novid"):
    """Copy compiled .bsp (and .prt if present) to Garry's Mod maps/ and launch directly into the map."""
    import shutil
    gmod_maps = _find_gmod_maps_dir()
    if not gmod_maps:
        return False, "Garry's Mod `garrysmod/maps` folder not found in Steam libraries."
    dst_bsp = os.path.join(gmod_maps, f"{map_name}.bsp")
    shutil.copy2(bsp_path, dst_bsp)
    prt_src = os.path.splitext(bsp_path)[0] + ".prt"
    if os.path.isfile(prt_src):
        try:
            shutil.copy2(prt_src, os.path.join(gmod_maps, f"{map_name}.prt"))
        except Exception:
            pass

    args = [a for a in (extra_args or "").split() if a]
    if windowed:
        if "-windowed" not in args and "-sw" not in args:
            args.extend(["-windowed", "-noborder"])
    if vis_debug:
        args.extend(["+sv_cheats", "1", "+mat_leafvis", "1"])
    args.extend(["+map", map_name])

    if os.name == "nt":
        steam_exe = shutil.which("steam") or "C:/Program Files (x86)/Steam/steam.exe"
        cmd = [steam_exe, "-applaunch", "4000", *args]
    else:
        steam_exe = shutil.which("steam") or "/usr/bin/steam"
        cmd = [steam_exe, "-applaunch", "4000", *args]

    subprocess.Popen(cmd, start_new_session=True)
    return True, f"Copied {dst_bsp} & launched Garry's Mod: {' '.join(cmd)}"


class HAMMERPP_OT_run_map(bpy.types.Operator):
    bl_idname = "hammerpp.run_map"
    bl_label = "Run Map (F9)"
    bl_description = "Compile map with vbsp, vvis, vrad and optionally launch directly in Garry's Mod (F9)"

    preset: bpy.props.EnumProperty(
        name="Compile Preset",
        items=[
            ("DEFAULT", "Default (Normal)", "Standard VBSP + VVIS + VRAD"),
            ("FAST", "Fast (Quick Test)", "Fast VVIS (-fast) + Fast VRAD (-fast)"),
            ("FINAL_HDR", "Final HDR (Expert)", "Full compile with -both -final -staticproplighting -textureshadows"),
            ("ONLY_ENTS", "Entities Only", "Re-embed updated entities without rebuilding BSP/VIS/RAD"),
        ],
        default="DEFAULT",
    )
    run_vbsp: bpy.props.BoolProperty(name="Run VBSP", default=True)
    smart_hint: bpy.props.BoolProperty(
        name="Smart Auto-Hint Visleaf Optimizer (-smarthint)",
        description="Analyze walls/rooflines in C++20 vbsp to inject optimal visleaf split planes & .prt portals",
        default=True,
    )
    smart_optimize_compile: bpy.props.BoolProperty(
        name="Smart Map Optimize at Compile Time (Non-Destructive)",
        description="Apply Auto-func_detail, Global NODRAW, Adaptive Lightmaps, Prop Fade & Cleaner ONLY to the compiled copy (editor map stays untouched)",
        default=False,
    )
    run_vvis: bpy.props.BoolProperty(name="Run VVIS", default=True)
    run_vrad: bpy.props.BoolProperty(name="Run VRAD", default=True)
    extra_args: bpy.props.StringProperty(
        name="Extra Expert Args",
        default="",
        description="Optional extra flags passed to compilers (e.g. -final -staticproplighting)",
    )
    auto_pack: bpy.props.BoolProperty(name="Auto-Pack Custom Assets into BSP (LUMP 40)", default=True)
    run_game: bpy.props.BoolProperty(name="Launch Map in Garry's Mod after compile", default=True)
    gmod_windowed: bpy.props.BoolProperty(name="Windowed Borderless (-windowed -noborder)", default=True)
    gmod_vis_debug: bpy.props.BoolProperty(
        name="Visleaf Debug Overlay in GMod (+mat_leafvis 1)",
        description="Automatically enables sv_cheats 1 and mat_leafvis 1 in Garry's Mod to inspect hint/visleaf cuts live",
        default=False,
    )
    gmod_args: bpy.props.StringProperty(name="GMod Launch Args", default="-dev -console -novid")
    show_log_when_done: bpy.props.BoolProperty(name="Show Compile Log Window", default=True)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=460)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "preset")
        col = layout.column(align=True)
        col.prop(self, "run_vbsp")
        col.prop(self, "smart_hint")
        col.prop(self, "smart_optimize_compile")
        col.prop(self, "run_vvis")
        col.prop(self, "run_vrad")
        layout.prop(self, "extra_args")
        layout.prop(self, "auto_pack")
        layout.separator()
        box = layout.box()
        box.prop(self, "run_game")
        if self.run_game:
            box.prop(self, "gmod_windowed")
            box.prop(self, "gmod_vis_debug")
            box.prop(self, "gmod_args")
        layout.prop(self, "show_log_when_done")

    def execute(self, context):
        st = context.scene.hammerpp
        vmf_path = st.current_vmf_path
        if not vmf_path:
            vmf_path = os.path.join(tempfile.gettempdir(), "hammerpp_untitled.vmf")
        if self.smart_optimize_compile:
            from ..tools import smart_optimizer
            opt_vmf = os.path.splitext(vmf_path)[0] + "_optimized.vmf"
            smart_optimizer.export_optimized_vmf_non_destructive(context, opt_vmf)
            vmf_path = opt_vmf
        else:
            # Always export current scene edits (including newly placed hints/brushes) before compiling!
            vmf_bridge.export_scene_to_vmf(context, vmf_path)

        exe_ext = ".exe" if os.name == "nt" else ""
        extra = [a for a in self.extra_args.split() if a]
        steps = []
        if self.preset == "ONLY_ENTS":
            steps.append(("vbsp", [os.path.join(_COMPILER_DIR, f"vbsp{exe_ext}"), "-onlyents", *extra, vmf_path]))
        else:
            if self.run_vbsp:
                bsp_flags = ["-smarthint"] if self.smart_hint else []
                steps.append(("vbsp", [os.path.join(_COMPILER_DIR, f"vbsp{exe_ext}"), *bsp_flags, *extra, vmf_path]))
            if self.run_vvis:
                vis_flags = ["-fast"] if self.preset == "FAST" else []
                steps.append(("vvis", [os.path.join(_COMPILER_DIR, f"vvis{exe_ext}"), *vis_flags, *extra, vmf_path]))
            if self.run_vrad:
                rad_flags = (
                    ["-fast"] if self.preset == "FAST"
                    else (["-both", "-final", "-staticproplighting", "-textureshadows"] if self.preset == "FINAL_HDR" else [])
                )
                steps.append(("vrad", [os.path.join(_COMPILER_DIR, f"vrad{exe_ext}"), *rad_flags, *extra, vmf_path]))

        if bpy.app.background:
            logs = []
            leaked = False
            for name, cmd in steps:
                proc = subprocess.run(cmd, capture_output=True, text=True)
                logs.append(f"=== {name.upper()} (rc={proc.returncode}) ===\n{proc.stdout}{proc.stderr}")
                if "**** leaked ****" in proc.stdout:
                    leaked = True
                if proc.returncode != 0:
                    st.last_compile_log = "\n".join(logs)
                    st.compile_status = f"Compile FAILED in {name}"
                    self.report({"ERROR"}, f"{name} failed (rc={proc.returncode})")
                    return {"CANCELLED"}
            st.last_compile_log = "\n".join(logs)
            if leaked:
                st.compile_status = "Compile finished with LEAK!"
                lin_path = os.path.splitext(vmf_path)[0] + ".lin"
                if os.path.exists(lin_path) and sc is not None:
                    pts = sc.load_pointfile(lin_path)
                    grid2d.set_pointfile_points([(p.x, p.y, p.z) for p in pts])
                self.report({"WARNING"}, "Map compiled with LEAK! Pointfile auto-loaded.")
            else:
                st.compile_status = f"Compile OK: {os.path.basename(vmf_path).replace('.vmf', '.bsp')}"
                self.report({"INFO"}, f"Compile succeeded: {os.path.splitext(vmf_path)[0]}.bsp")
            return {"FINISHED"}

        # Non-blocking async compile in GUI mode with live status bar + popup log window
        st.compile_status = "Compiling: starting..."
        st.last_compile_log = f"Compiling {vmf_path}...\n"
        show_popup = self.show_log_when_done
        launch_game = self.run_game
        gmod_windowed = self.gmod_windowed
        gmod_vis_debug = self.gmod_vis_debug
        gmod_args = self.gmod_args
        do_autopack = self.auto_pack
        state_box = {"idx": 0, "proc": None, "logs": [], "leaked": False}

        def _redraw_all():
            for win in bpy.context.window_manager.windows:
                for area in win.screen.areas:
                    area.tag_redraw()

        def _compile_poll():
            scene_st = bpy.context.scene.hammerpp
            if state_box["proc"] is None:
                if state_box["idx"] >= len(steps):
                    scene_st.last_compile_log = "\n".join(state_box["logs"])
                    if state_box["leaked"]:
                        scene_st.compile_status = "Compile LEAK! (Pointfile loaded)"
                        lin_path = os.path.splitext(vmf_path)[0] + ".lin"
                        if os.path.exists(lin_path) and sc is not None:
                            pts = sc.load_pointfile(lin_path)
                            grid2d.set_pointfile_points([(p.x, p.y, p.z) for p in pts])
                    else:
                        bsp_path = os.path.splitext(vmf_path)[0] + ".bsp"
                        map_name = os.path.splitext(os.path.basename(vmf_path))[0]
                        if do_autopack and os.path.isfile(bsp_path):
                            try:
                                from ..tools import bsp_autopacker
                                pack_msg = bsp_autopacker.auto_pack_bsp(vmf_path, bsp_path)
                                state_box["logs"].append(f"=== AUTO-PACKER ===\n{pack_msg}")
                                scene_st.last_compile_log = "\n".join(state_box["logs"])
                            except Exception as exc:
                                state_box["logs"].append(f"Auto-Pack failed: {exc}")
                                scene_st.last_compile_log = "\n".join(state_box["logs"])
                        scene_st.compile_status = f"Compile OK: {map_name}.bsp"
                        if launch_game and os.path.isfile(bsp_path):
                            try:
                                ok, msg = _launch_bsp_in_gmod(
                                    bsp_path, map_name,
                                    windowed=gmod_windowed,
                                    vis_debug=gmod_vis_debug,
                                    extra_args=gmod_args,
                                )
                                state_box["logs"].append(f"=== GARRY'S MOD IN-GAME PREVIEW ===\n{msg}")
                                scene_st.last_compile_log = "\n".join(state_box["logs"])
                                if ok:
                                    scene_st.compile_status = f"Launched in Garry's Mod: {map_name}"
                                else:
                                    scene_st.compile_status = f"Compile OK (GMod not found): {map_name}.bsp"
                            except Exception as exc:
                                state_box["logs"].append(f"Launch game failed: {exc}")
                                scene_st.last_compile_log = "\n".join(state_box["logs"])
                    _redraw_all()
                    if show_popup:
                        try:
                            win = bpy.context.window_manager.windows[0]
                            with bpy.context.temp_override(window=win):
                                bpy.ops.hammerpp.show_compile_log("INVOKE_DEFAULT")
                        except Exception:
                            pass
                    return None
                name, cmd = steps[state_box["idx"]]
                scene_st.compile_status = f"Compiling: {name.upper()}..."
                _redraw_all()
                state_box["proc"] = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                return 0.1

            proc = state_box["proc"]
            rc = proc.poll()
            if rc is None:
                return 0.1

            out, err = proc.communicate()
            name = steps[state_box["idx"]][0]
            log_chunk = f"=== {name.upper()} (rc={rc}) ===\n{out}{err}"
            print(log_chunk)
            state_box["logs"].append(log_chunk)
            scene_st.last_compile_log = "\n".join(state_box["logs"])
            if "**** leaked ****" in out:
                state_box["leaked"] = True
            state_box["proc"] = None
            if rc != 0:
                scene_st.compile_status = f"Compile FAILED in {name.upper()} (rc={rc})"
                _redraw_all()
                if show_popup:
                    try:
                        win = bpy.context.window_manager.windows[0]
                        with bpy.context.temp_override(window=win):
                            bpy.ops.hammerpp.show_compile_log("INVOKE_DEFAULT")
                    except Exception:
                        pass
                return None
            state_box["idx"] += 1
            return 0.05

        bpy.app.timers.register(_compile_poll, first_interval=0.05)
        self.report({"INFO"}, "Compiling map in background (see status bar / Compile Process Window)...")
        return {"FINISHED"}


class HAMMERPP_OT_compile_and_play_gmod(bpy.types.Operator):
    """1-Click Fast Compile + Auto-Copy BSP + Launch directly into Garry's Mod (Ctrl+F9)."""
    bl_idname = "hammerpp.compile_and_play_gmod"
    bl_label = "Compile & Play in Garry's Mod (Ctrl+F9)"
    bl_description = "Quickly compile the current map (vbsp -smarthint + vvis -fast + vrad -fast), copy .bsp to Garry's Mod maps/, and launch directly into the map"

    def execute(self, context):
        return bpy.ops.hammerpp.run_map(
            "EXEC_DEFAULT",
            preset="FAST",
            run_vbsp=True,
            smart_hint=True,
            run_vvis=True,
            run_vrad=True,
            auto_pack=True,
            run_game=True,
            gmod_windowed=True,
            gmod_vis_debug=False,
            show_log_when_done=False,
        )


CLASSES = (
    HAMMERPP_OT_check_problems,
    HAMMERPP_OT_load_pointfile,
    HAMMERPP_OT_unload_pointfile,
    HAMMERPP_OT_show_compile_log,
    HAMMERPP_OT_run_map,
    HAMMERPP_OT_compile_and_play_gmod,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
