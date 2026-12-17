#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIST_DIR="${ROOT}/dist"
STAGE="${DIST_DIR}/BlenderSmashing++-linux-x86_64"
ARCHIVE="${DIST_DIR}/BlenderSmashing++-linux-x86_64.tar.gz"

echo "[1/4] Building source_core (Release/RelWithDebInfo)..."
cmake -S "${ROOT}/source_core" -B "${ROOT}/build/source_core" -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build "${ROOT}/build/source_core"
"${ROOT}/build/source_core/source_core_tests"

echo "[2/4] Installing BlenderSmashing++ fork..."
ninja -C "${ROOT}/build/blender" install

echo "[3/4] Staging portable Linux bundle in ${STAGE}..."
rm -rf "${STAGE}" "${ARCHIVE}"
mkdir -p "${STAGE}/bin" "${STAGE}/build/source_core"

# Copy BlenderSmashing++ binary and 4.5 runtime (datafiles, icons, fonts, scripts)
cp -a "${ROOT}/build/blender/bin/hammerpp" "${STAGE}/bin/blendersmashing++"
cp -a "${ROOT}/build/blender/bin/4.5" "${STAGE}/bin/4.5"

# Copy clean-room source_core pybind11 extension + native Linux vbsp/vvis/vrad
cp -a "${ROOT}"/build/source_core/_source_core*.so "${STAGE}/build/source_core/"
cp -a "${ROOT}/build/source_core/vbsp" "${STAGE}/build/source_core/"
cp -a "${ROOT}/build/source_core/vvis" "${STAGE}/build/source_core/"
cp -a "${ROOT}/build/source_core/vrad" "${STAGE}/build/source_core/"

# Strip debug symbols for a compact release bundle (~35 MB instead of 430 MB)
strip --strip-unneeded \
  "${STAGE}/bin/blendersmashing++" \
  "${STAGE}"/build/source_core/_source_core*.so \
  "${STAGE}/build/source_core/vbsp" \
  "${STAGE}/build/source_core/vvis" \
  "${STAGE}/build/source_core/vrad" 2>/dev/null || true

# Copy hammerpp_app Python package (excluding __pycache__)
rsync -a --exclude='__pycache__' --exclude='*.pyc' "${ROOT}/hammerpp_app" "${STAGE}/"

# Copy license & docs
cp -a "${ROOT}/LICENSE" "${ROOT}/README.md" "${STAGE}/"

# Write self-contained portable launcher
cat > "${STAGE}/blendersmashing++" << 'EOF'
#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="${ROOT}:${ROOT}/build/source_core:${PYTHONPATH:-}"
export PATH="${ROOT}/build/source_core:${PATH}"
export GTK_THEME="${GTK_THEME:-Adwaita:dark}"

# Prefer discrete GPU automatically (NVIDIA PRIME offload or AMD/Mesa DRI_PRIME)
if [[ "${HAMMERPP_FORCE_IGPU:-0}" != "1" ]]; then
    if [[ -e /dev/nvidia0 ]] || command -v nvidia-smi >/dev/null 2>&1; then
        export __NV_PRIME_RENDER_OFFLOAD="${__NV_PRIME_RENDER_OFFLOAD:-1}"
        export __NV_PRIME_RENDER_OFFLOAD_PROVIDER="${__NV_PRIME_RENDER_OFFLOAD_PROVIDER:-NVIDIA-G0}"
        export __GLX_VENDOR_LIBRARY_NAME="${__GLX_VENDOR_LIBRARY_NAME:-nvidia}"
        export __VK_LAYER_NV_optimus="${__VK_LAYER_NV_optimus:-NVIDIA_only}"
        export __GL_THREADED_OPTIMIZATIONS="${__GL_THREADED_OPTIMIZATIONS:-1}"
    elif [[ $(ls /dev/dri/renderD* 2>/dev/null | wc -l) -gt 1 ]]; then
        export DRI_PRIME="${DRI_PRIME:-1}"
    fi
fi

exec "${ROOT}/bin/blendersmashing++" --factory-startup "$@"
EOF
chmod +x "${STAGE}/blendersmashing++"

echo "[4/4] Compressing ${ARCHIVE}..."
tar -C "${DIST_DIR}" -czf "${ARCHIVE}" "BlenderSmashing++-linux-x86_64"
ls -lh "${ARCHIVE}"
echo "DONE: ${ARCHIVE}"
