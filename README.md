# BlenderSmashing++

Native Linux **Hammer++ / Source Engine Level Editor** built as a stripped-down custom fork of **Blender 4.5 LTS** (OpenGL 4.6 / EEVEE Next) + a clean-room C++20 Source Engine core (`source_core`).

<img width="1907" height="1029" alt="image" src="https://github.com/user-attachments/assets/29ca90ee-c37b-4910-a2f8-0e824a19ae5f" />

## What's Inside This Fork
- **`third_party/blender/`** — Stripped-down Blender 4.5 LTS fork (GPLv3+): `locale`, `tests`, `tools`, `doc`, `freestyle`, `audaspace`, `quadriflow`, `ceres`, `draco`, `gtest/gmock`, `colormanagement`, Windows/macOS release files, and unused `extern/`/`intern/` modules have been removed.
- **`source_core/`** — 100% clean-room C++20 Source Engine core (`.vmf`, `.fgd`, `.vpk`, `.gma`, `.vmt`, `.vtf`, `.mdl`/`.vvd`/`.dx90.vtx`, `.pcf`, convex solid math, Valve 220 UV, Power 2/3/4 displacements, `Alt+P` checker, `.lin` pointfile, and native Linux `vbsp`/`vvis`/`vrad`).
- **`hammerpp_app/`** — Full Hammer++ Dark Mode UI, GPU-batched 2D viewports, SDK 2013 2D edge/handle selection, Hammer++ keymap, `3D Lighting Preview (F5)`, standalone `In-Game Preview Window (F6)`, and non-blocking `Run Map (F9)`.

## Building from Source (Linux)

### 1. Build `source_core` (C++20 + pybind11 + `vbsp`/`vvis`/`vrad`)
```bash
cmake -S source_core -B build/source_core -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build/source_core
./build/source_core/source_core_tests
```

### 2. Build the Stripped BlenderSmashing++ Fork
```bash
cmake -S third_party/blender -B build/blender -G Ninja -C cmake/hammerpp_blender.cmake
ninja -C build/blender install
```

### 3. Run
```bash
./blendersmashing++
```
*(Automatically prefers discrete GPU via NVIDIA PRIME offload or `DRI_PRIME=1`.)*

## License
GNU General Public License v3.0 — see [LICENSE](LICENSE). No proprietary Valve SDK code or game assets are included in this repository.
