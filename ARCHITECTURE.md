# Hammer++ Native Linux (`hammerpp`) — Architecture Blueprint

## 1. Executive Summary & Design Goals

`hammerpp` is a native Linux Source Engine level editor built as a custom fork of **Blender 4.5 LTS** (`blender-v4.5-release`) combined with a native C++20 Source Engine core library (`libsource_core`) derived from and algorithmically faithful to **`sdk-2013-hammer`** (`https://github.com/tyabus/sdk-2013-hammer`) and Hammer++.

Core invariants:
1. **Zero Blender Leakage:** Binary name (`hammerpp`), window branding, icon, splash screen, 4-viewport layout, Dark Mode UI, menus, toolbars, right-hand docks, status bar, and keymap match Hammer++ 1-to-1.
2. **Zero Mapper Friction:** Source half-space brush math, strict convexity, power-of-2 grid snapping (`1..512`), reliable Undo/Redo synchronized with Source metadata, Autosave, `Alt+P` problem checker, and `.lin` pointfile leak visualization.
3. **100% VMF/BSP Equivalence:** Round-trip lossless `.vmf` parsing/serialization, exact Valve 220 UV projection, displacement tables, entity I/O connections, VisGroups, Cordons, Instances, and valid `vbsp`/`vvis`/`vrad` compilation.

---

## 2. Verified Linux Build Environment

Verified on target host:
- **OS / Kernel:** CachyOS Linux (Arch-based rolling), `x86_64`
- **Hardware:** 12 CPU threads, 15 GiB RAM (+ 31 GiB swap), ~89 GiB free disk
- **Filesystem Note:** Workspace resides on `ntfs3` (`/run/media/maru/1E335B8139574374/files/blender_++`). Build outputs use `ccache` + `lld` + Ninja job pools (`max regular compile jobs: 3`, `max heavy: 1`) to avoid I/O thrashing and OOM.
- **Toolchain:** GCC `16.2.1`, Clang `22.1.8`, LLD `22.1.8`, CMake `4.4.3`, Ninja, `ccache 4.14`, `pybind11`
- **System Libraries:** Python `3.14.7`, `libepoxy`, `onetbb 2023.1.0`, `openimageio 3.1.12`, `freetype2`, `zlib`, `zstd`, `libpng`, `libjpeg`, `libtiff`, `jemalloc`, `X11`
- **Verified Smoke-Test Build Findings:**
  - `cmake/hammerpp_blender.cmake` configures Blender 4.5 LTS in ~6.4 s on system libraries (zero prebuilt-lib downloads required).
  - `bf_imbuf` (OpenImageIO 3.1.12), `makesdna`, `makesrna`, `bf_rna`, and `bf_blenlib` compile cleanly under GCC 16.2.1.
  - `bf_python` (`source/blender/python/intern/bpy_driver.cc:382`) requires a 1-line Python 3.14 compatibility guard around `OK_OP(RETURN_CONST)` (`#ifdef RETURN_CONST`) since CPython 3.14 removed the `RETURN_CONST` bytecode opcode.
  - `source_core/CMakeLists.txt` configures cleanly with C++20, `pybind11`, and `ZLIB`.

---

## 3. Repository Layout

```text
blender_++/
├── ARCHITECTURE.md                  # This architectural blueprint
├── cmake/
│   └── hammerpp_blender.cmake       # Minimal Blender 4.5 LTS CMake cache preset
├── source_core/                     # libsource_core (C++20 + pybind11 bindings)
│   ├── CMakeLists.txt
│   ├── include/source_core/         # Public headers (vmf, fgd, brush, uv220, disp, assets, check, compilers)
│   ├── src/                         # Clean Linux C++20 implementations & SDK ports
│   ├── bindings/                    # pybind11 module (_source_core)
│   └── compilers/                   # Native Linux vbsp / vvis / vrad build targets
├── hammerpp_app/                    # Custom Blender UI, Application Template & Operators
│   ├── app_template/hammerpp/       # Startup .blend (4-viewport), splash, theme, keymap
│   ├── ui/                          # Menus, top toolbar, MapTools, Filter/Texture/NewObjects docks, status bar
│   ├── tools/                       # Block, Clip, Vertex, Face Edit Sheet, Entity, Disp, Decal, Overlay, Camera
│   ├── viewport/                    # 2D grid shader/overlay, 3D helpers, I/O lines, Pointfile, Lighting Preview
│   └── diagnostics/                 # Check for Problems (Alt+P), Run Map (F9), Autosave
├── tests/                           # C++ & Python test suites (VMF round-trip, UV220, solid math, FGD, BSP)
├── build/                           # Out-of-tree build directories (blender/, source_core/)
└── third_party/
    ├── blender/                     # Forked Blender 4.5 LTS source (blender-v4.5-release)
    └── sdk-2013-hammer/             # Reference Source SDK 2013 Hammer source
```

---

## 4. Custom Blender 4.5 LTS Fork (`third_party/blender`)

### 4.1 Minimal Build Configuration (`cmake/hammerpp_blender.cmake`)
Inherits `third_party/blender/build_files/cmake/config/blender_lite.cmake` and configures:

| Category | Disabled Modules (Cut for Fast Rebuilds) | Kept / Enabled Modules |
| :--- | :--- | :--- |
| **Rendering** | `WITH_CYCLES`, `WITH_FREESTYLE`, `WITH_HYDRA`, `WITH_OPENIMAGEDENOISE`, `WITH_MATERIALX`, `WITH_COMPOSITOR_CPU` | Eevee Next + Workbench (`WITH_OPENGL_BACKEND=ON`), GPU overlay engine |
| **Sculpt / Sim / Mesh** | `WITH_MOD_FLUID`, `WITH_MOD_OCEANSIM`, `WITH_MOD_REMESH`, `WITH_MOD_BOOLEAN`, `WITH_QUADRIFLOW`, `WITH_OPENSUBDIV`, `WITH_OPENVDB`, `WITH_NANOVDB`, `WITH_MANIFOLD`, `WITH_GMP`, `WITH_UV_SLIM` | `WITH_BULLET=ON` (Hammer++ physics prop simulation), `WITH_TBB=ON` (parallel evaluation) |
| **VFX / Video / Audio** | `WITH_LIBMV` (Motion Tracking), `WITH_CODEC_FFMPEG`, `WITH_CODEC_SNDFILE`, `WITH_AUDASPACE`, `WITH_JACK`, `WITH_OPENAL`, `WITH_PULSEAUDIO`, `WITH_PIPEWIRE`, `WITH_SDL` | None (level editor has no NLE/audio DAW requirement) |
| **IO / Formats** | `WITH_ALEMBIC`, `WITH_USD`, `WITH_OPENCOLLADA`, `WITH_IO_GREASE_PENCIL`, `WITH_IO_FBX`, `WITH_IO_PLY`, `WITH_IO_STL`, `WITH_IO_WAVEFRONT_OBJ`, `WITH_DRACO`, `WITH_POTRACE`, `WITH_IMAGE_OPENEXR`, `WITH_IMAGE_CINEON`, `WITH_IMAGE_OPENJPEG`, `WITH_IMAGE_WEBP` | Standard PNG/JPEG/TGA + custom `libsource_core` VTF/VMF/MDL loaders |
| **Misc / Platform** | `WITH_XR_OPENXR`, `WITH_INTERNATIONAL`, `WITH_INPUT_NDOF`, `WITH_INPUT_IME`, `WITH_OPENCOLORIO`, `WITH_BOOST`, `WITH_LLVM`, `WITH_DOC_MANPAGE`, `WITH_BUILDINFO` | `WITH_GHOST_X11=ON`, `WITH_GHOST_XDND=ON`, `WITH_LINKER_LLD=ON`, `WITH_COMPILER_CCACHE=ON`, `WITH_INSTALL_PORTABLE=ON` |

### 4.2 Map of Direct Changes in Blender Source
All edits to `third_party/blender` will be kept minimal, isolated, and guarded behind a `WITH_HAMMERPP` CMake flag where appropriate:

1. **Binary & Window Branding:**
   - `source/creator/CMakeLists.txt`: Set executable target `OUTPUT_NAME hammerpp` (and portable install layout for `hammerpp`).
   - `source/creator/creator.cc` & `creator_args.cc`: Auto-load the `hammerpp` Application Template on launch without requiring `--app-template`, support passing a `.vmf` file directly as a CLI argument (`hammerpp map.vmf`).
   - `source/blender/windowmanager/intern/wm_window.cc`: Replace window title format `"Blender"` → `"Hammer++ - [<mapname>.vmf]"`, set custom Hammer++ X11 window icon.
   - `release/datafiles/splash.png` & `source/blender/editors/datafiles/`: Replace splash screen artwork with Hammer++ splash.
2. **2D Orthographic Viewport Grid & Overlays:**
   - `source/blender/draw/engines/overlay/overlay_grid.hh`, `shaders/overlay_grid_vert.glsl`, `shaders/overlay_grid_frag.glsl`: Add Hammer++ 2D grid mode (pure black `#000000` background, exact power-of-2 Source unit grid steps `1, 2, 4, 8, 16, 32, 64, 128, 256, 512`, major 64-unit / 1024-unit accent lines, highlighted world origin X/Y/Z axes, disable Blender's default dynamic metric/imperial fade).
   - `source/blender/editors/space_view3d/view3d_draw.cc`: Render Hammer++-style viewport corner labels (`camera`, `top (x/y)`, `front (y/z)`, `side (x/z)`) and suppress Blender's default gizmos/axis triad/stats overlay.
3. **UI Replacement (`scripts/startup/bl_ui/` + Application Template):**
   - Replace `TOPBAR_MT_editor_menus` in `scripts/startup/bl_ui/space_topbar.py` with exact Hammer++ menus: `File`, `Edit`, `Map`, `View`, `Tools`, `Instancing`, `Lighting`, `Window`, `Help`.
   - Replace `STATUSBAR_HT_header` in `scripts/startup/bl_ui/space_statusbar.py` with Hammer++ status bar: active selection summary, 2D cursor world coordinates, selection bounds (`w x l x h`), `Snap: On/Off Grid: <N>`, Zoom, and 3D FPS.
   - Replace `VIEW3D_HT_header` / `VIEW3D_PT_tools_*` / sidebar panels in `scripts/startup/bl_ui/space_view3d.py` with:
     - **Top Toolbar:** Grid toggle, Grid smaller/larger (`[`/`]`), Snap toggle, 2D/3D selection modes (`Groups` / `Objects` / `Solids`), `Ignore Groups`, `Texture Lock (tl)`, `Texture Scale Lock`, `Cordon` toggle & edit, `Radius Culling`, `Run Map (F9)`.
     - **Left Toolbar (`MapTools`):** Selection (`Shift+S`), Magnify (`Shift+G`), Camera (`Shift+C`), Entity (`Shift+E`), Block (`Shift+B`), Face Edit Sheet (`Shift+A`), Apply Current Texture, Decal (`Shift+D`), Overlay (`Shift+O`), Clipping (`Shift+X`), Vertex (`Shift+V`), Physics/Gizmo tool.
     - **Right Dock:** `Filter Control` (User & Auto VisGroups tree with checkboxes, Mark/Purge), `Texture Group` (material thumbnail preview, name, dimensions, `Browse...`, `Replace...`), `New Objects` (Categories, Objects/Primitives, Faces count, `Insert Original Prefab`).
   - Strip all unused Blender editor headers, mode switchers, timeline, outliner/properties clutter via Application Template startup layout + custom `bl_ui` registration filter.
4. **Keymap Replacement:**
   - Replace default Blender keymap in the `hammerpp` Application Template with a pure Hammer++ keymap:
     - `Z` toggles 3D fly-camera (`WASD` + mouse look + `Shift` speed boost)
     - `Space + LMB` pan in 2D viewports, scroll wheel zoom centered on cursor
     - `[` / `]` halve/double grid size (`1..512`)
     - `Shift + Drag` clone selection in 2D
     - `Shift+S/G/C/E/B/A/D/O/X/V` tool hotkeys
     - `Alt+Enter` Object Properties, `Ctrl+T` Tie to Entity, `Ctrl+Shift+W` Move to World, `Alt+P` Check for Problems, `F9` Run Map, `Ctrl+Z` / `Ctrl+Y` Undo/Redo.
5. **Undo/Redo & Autosave Integration:**
   - Register custom `bpy.app.handlers.undo_pre` / `undo_post` / `redo_post` hooks + custom `IDProperty` / `libsource_core` transaction IDs so every Blender undo step restores both mesh/object state AND exact Source brush planes, Valve 220 UV axes, displacement arrays, entity KeyValues, I/O connections, and VisGroup memberships without desync.
   - Implement background timer-based Autosave (`<autosave_dir>/<map>_001.vmf_autosave`) matching Hammer++ settings.

---

## 5. Analysis of `sdk-2013-hammer` & `libsource_core` Integration Plan

### 5.1 Repository Audit (`third_party/sdk-2013-hammer`)
Direct inspection of the cloned repository reveals:
- **Present and reusable as algorithmic reference / portable C++:**
  - `public/chunkfile.{h,cpp}` — Valve VMF chunk tokenizer and serializer.
  - `fgdlib/` (`gamedata.cpp`, `gdclass.cpp`, `gdvar.cpp`, `inputoutput.cpp`, `wckeyvalues.cpp`) + `public/fgdlib/` — Complete Source FGD parser.
  - `hammer/MapSolid.cpp`, `mapsolid.h` — Brush half-space geometry, convexity checks, `CreateFromPlanes`, `LoadVMF`/`SaveVMF`.
  - `hammer/mapface.cpp`, `mapface.h` — Valve 220 `uaxis`/`vaxis` UV math, `CalcTextureCoords`, `AlignTextureToWorld`/`Face`, `JustifyTexture`, Texture Lock, `CheckFace`/`Fix`, `LoadVMF`/`SaveVMF`.
  - `hammer/mapdisp.cpp`, `mapdisp.h` — Power 2/3/4 displacement grids, normals, distances, offsets, alphas, sewing, `LoadVMF`/`SaveVMF`.
  - `hammer/MapEntity.cpp`, `entityconnection.cpp`, `visgroup.cpp`, `ToolCordon.cpp`, `MapInstance.cpp`, `Mapdoc.cpp` — Entities, I/O connections, VisGroups, Cordons, Instances, Pointfile.
  - `hammer/mapcheckdlg.cpp` — All `Alt+P` map validation checks and auto-fixers.
  - `hammer/lpreview_thread.cpp` — Lighting preview architecture.
  - `utils/common/polylib.{h,cpp}`, `bsplib.{h,cpp}`, `map_shared.{h,cpp}` — Winding clipping (`BaseWindingForPlane`, `ChopWindingInPlace`, `ClipWindingEpsilon`) and BSP lump structures.
  - `utils/vrad2/` — Source Engine radiosity compiler (`vrad`).
  - `public/vtf/vtf.h`, `public/studio.h`, `public/studio.cpp` — VTF and MDL format definitions.
- **Important Findings / Constraints:**
  1. `hammer/` is tightly coupled to **Win32/MFC/ATL** (`CDialog`, `CWnd`, `CString`, `afx_msg`) and 32-bit Windows `tier0`/`tier1` conventions. Therefore, `libsource_core` will be implemented as a **clean, warning-free Linux C++20 library** that ports the exact algorithms and data structures without any Win32/MFC dependencies.
  2. **`vbsp` and `vvis` source code are NOT included in `sdk-2013-hammer`** (only `utils/vrad2` and `utils/common` are present). For Stage 2, we will:
     - Build/port native Linux `vrad` (or clean C++20 Linux `vbsp`, `vvis`, `vrad` implementations targeting Source BSP v20/v21 format compatible with Source SDK 2013).
     - Support configurable external compiler paths in `Run Map (F9)` as well, so mappers can use either our bundled native Linux `vbsp`/`vvis`/`vrad` binaries OR game-specific Linux/Proton compilers seamlessly.

### 5.2 `libsource_core` Architecture & Blender Bridge
`libsource_core` is built as a C++20 library with a `pybind11` CPython extension (`_source_core.so`) placed directly in `hammerpp`'s bundled Python path (with optional direct C-API entrypoints for hot viewport paths):

1. **`source_core::vmf` (Lossless Round-Trip VMF DOM):**
   - Preserves exact block hierarchy, ordering, duplicate keys (e.g. multiple `OnTrigger` connections), whitespace/quoting conventions, and unknown/Hammer++-specific blocks (`versioninfo`, `visgroups`, `viewsettings`, `world`, `solid`, `side`, `dispinfo`, `entity`, `connections`, `cameras`, `cordons`, `hidden`, `editor`, `group`).
   - Guarantees byte-semantic equivalence on load → save round-trip.
2. **`source_core::fgd` (FGD Parser):**
   - Full recursive `@include`, `@mapsize`, `@AutoVisGroup`, `@BaseClass`, `@PointClass`, `@SolidClass`, `@NPCClass`, `@KeyFrameClass`, `@MoveClass`, `@FilterClass`, inheritance (`base(...)`), KeyValues (all types: `string`, `integer`, `float`, `choices`, `flags`, `color255`, `studio`, `sprite`, `sound`, `target_destination`, `target_source`, `angle`, `vecline`, `axis`, `origin`), Inputs/Outputs, and visual helpers (`studio`, `iconsprite`, `lightprop`, `sphere`, `cylinder`, `wirebox`, `line`, `frustum`, `size`, `color`).
3. **`source_core::assets` (Native Linux Asset Loader):**
   - **VPK:** v1 & v2 archive reader (`_dir.vpk` + numbered data archives), case-insensitive virtual filesystem overlay with loose-file override priority matching Source Engine `gameinfo.txt`.
   - **VMT:** KeyValues shader parser extracting `$basetexture`, `$basetexture2`, `$bumpmap`, `$translucent`, `$alphatest`, `$nocull`, `$selfillum`, `$color`, `%keywords`, `%tooltexture`, `%compile*` flags, `include`/`insert`/`replace` patches.
   - **VTF:** Native decoder for VTF v7.0–v7.5 (DXT1, DXT3, DXT5, RGBA8888, ABGR8888, RGB888, BGR888, BGRA8888, I8, IA88, UV88) outputting linear/sRGB RGBA buffers directly for Blender GPU textures.
   - **MDL:** StudioModel v44–v49 (`.mdl` + `.vvd` + `.dx90.vtx`) parser extracting meshes, UVs, skin families, materials, hitboxes, and bounding boxes for 3D viewport rendering and physics hulls.
   - **PCF:** DMX binary parser for particle system names and preview metadata.
4. **`source_core::compilers`:**
   - Native Linux `vbsp`, `vvis`, `vrad` CLI tools producing valid Source Engine BSP v20/v21 files (and `.lin` pointfiles on leak detection).

---

## 6. Specific Hammer++ / Source Algorithms to Port Directly

To prevent mappers from ever hitting Blender-isms or invalid Source maps, the following algorithms are ported directly into `libsource_core` (never approximated with generic Blender mesh operations):

1. **Half-Space Solid Geometry (`mapsolid.cpp` + `polylib.cpp`):**
   - Canonical representation of every brush is its **set of oriented planes** `(p0, p1, p2)` + computed convex windings.
   - Vertices are reconstructed via `BaseWindingForPlane` (`MAX_COORD_EXTENT = 16384` / `65536`) and `ChopWindingInPlace` against every other plane with Source epsilon (`ON_EPSILON = 0.01`).
   - **Convexity & Drift Protection:** Vertex edits and clipping operations validate convexity and planarity immediately; plane points are snapped to grid / integer coordinates where possible (Hammerpatch precision model) to eliminate floating-point drift on repeated saves.
   - Non-convex or degenerate solids are rejected or auto-split/repaired before committing to the document.
2. **Valve 220 UV Projection (`mapface.cpp`):**
   - Exact formula:
     $$u = \frac{\mathbf{P} \cdot \mathbf{U}_{\text{axis}}}{S_u \cdot W_{\text{tex}}} + \frac{O_u}{W_{\text{tex}}}, \qquad v = \frac{\mathbf{P} \cdot \mathbf{V}_{\text{axis}}}{S_v \cdot H_{\text{tex}}} + \frac{O_v}{H_{\text{tex}}}$$
   - Exact implementations of: `InitializeTextureAxes` (World / Face), `RotateTextureAxes`, `ShiftTexture` (Texture Lock `Shift+L` across translation, rotation, and scaling), `Texture Scale Lock`, `JustifyTexture` (Fit, Left, Right, Top, Bottom, Center), `Treat as One`, `lightmapscale`, and `smoothing_groups`.
3. **Displacement Math (`mapdisp.cpp`):**
   - Power 2 (`5×5`), Power 3 (`9×9`), Power 4 (`17×17`) bilinear base quad parameterized from `startposition` (matching one of the 4 face vertices within epsilon).
   - Vertex position: $\mathbf{V}_{ij} = \mathbf{B}_{ij} + \mathbf{N}_{\text{face}} \cdot \text{elevation} + \mathbf{n}_{ij} \cdot d_{ij} + \mathbf{o}_{ij}$.
   - Sewing (`Sew`) across adjacent displacement edges and T-junctions, alpha blending (`alphas`), `triangle_tags`, and `allowed_verts` bitmasks.
4. **Check for Problems (`Alt+P`, `mapcheckdlg.cpp`):**
   - Direct port of all Source checks: `ErrorNoPlayerStart`, `ErrorSolidStructure` (invalid/non-convex/coplanar), `ErrorDuplicatePlanes`, `ErrorDuplicateFaceIDs`, `ErrorDuplicateNodeIDs`, `ErrorInvalidTexture`, `ErrorInvalidTextureAxes`, `ErrorUnusedKeyvalues`, `ErrorBadConnections`, `ErrorMissingTarget`, `ErrorEmptyEntity`, `ErrorKillInputRaceCondition`, `ErrorOverlayFaceList`, `ErrorMixedFace`, and VisGroup visibility invariants — each with `Go to Error`, `Fix`, and `Fix All`.
5. **Pointfile (`.lin`) Leak Visualization:**
   - Parses `<mapname>.lin` 3D polyline coordinates generated by `vbsp` and draws a high-visibility red 3D/2D overlay line across all viewports.
6. **VisGroups, Cordons, and Instances:**
   - Dual VisGroup system: **User VisGroups** (stored in `visgroups` block) and **Auto VisGroups** (World Geometry, Brushes, Displacements, Func Detail, Sky, Tool Brushes, Entities, Point/Brush/Triggers/Lights/Props).
   - **Cordon:** Axis-aligned bounding box (`cordons` block) that hides outside geometry in-editor and wraps the map in a sealed `TOOLS/TOOLSSKYBOX` hull during compilation.
   - **Instances (`func_instance`):** Recursive VMF loading with `$fixup` parameter substitution and local-to-world transform preview.
7. **3D Lighting Preview:**
   - Translates Source lighting entities (`light`, `light_spot`, `light_environment`, `env_fog_controller`, `sky_camera` 3D Skybox) into Blender Eevee Next lights, world shader, and volumetric/distance fog with Source quadratic/linear/constant falloff (`_quadratic_attn`, `_linear_attn`, `_constant_attn`, `_fifty_percent_distance`, `_zero_percent_distance`) and RGBI (`R G B Intensity`) conversion.

---

## 7. Phased Implementation Plan

- **Stage 1 (Current):** Clone `sdk-2013-hammer` & Blender 4.5 LTS, verify Linux minimal CMake build configuration, produce `ARCHITECTURE.md`.
- **Stage 2 (`libsource_core` & Round-Trip Tests):** Implement C++20 `vmf`, `fgd`, `brush` (half-space math), `uv220`, `disp`, `assets` (`.vpk`/`.vmt`/`.vtf`/`.mdl`), `pybind11` module, and native Linux `vbsp`/`vvis`/`vrad`. Verify with automated VMF round-trip + BSP compilation tests.
- **Stage 3 (Blender Fork UI, Viewports & Keymap):** Build native `hammerpp` binary, replace UI/theme/menus/docks/status bar, implement 4-viewport layout with custom 2D Source grid (`1..512`), and replace keymap with Hammer++ bindings.
- **Stage 4 (Editing Tools, Hammer++ Features & End-to-End Test):** Complete Block, Clipping, Vertex, Face Edit Sheet (`Shift+A`), Entity + Object Properties (KeyValues/Flags/I/O), Displacement, Texture/Model Browser, 3D Lighting Preview, `Alt+P` Check for Problems, Load Pointfile, VisGroups/Cordon/Instances, and `F9` Run Map with live compile log; run full end-to-end map creation → `.vmf` → `.bsp` verification.
