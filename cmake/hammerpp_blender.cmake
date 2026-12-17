# Hammer++ Custom Blender 4.5 LTS Minimal Build Configuration (Linux)
# Based on blender_lite.cmake with Hammer++-specific modules enabled.

include("${CMAKE_CURRENT_LIST_DIR}/../third_party/blender/build_files/cmake/config/blender_lite.cmake")

# Enable core features needed by Hammer++
set(WITH_TBB                 ON  CACHE BOOL "" FORCE)
set(WITH_BULLET              ON  CACHE BOOL "" FORCE)
set(WITH_GHOST_X11           ON  CACHE BOOL "" FORCE)
set(WITH_GHOST_WAYLAND       ON  CACHE BOOL "" FORCE)
set(WITH_GHOST_XDND          ON  CACHE BOOL "" FORCE)
set(WITH_OPENGL_BACKEND      ON  CACHE BOOL "" FORCE)
set(WITH_VULKAN_BACKEND      OFF CACHE BOOL "" FORCE)

# Fast developer iteration on Linux
set(WITH_COMPILER_CCACHE     ON  CACHE BOOL "" FORCE)
set(WITH_LINKER_LLD          ON  CACHE BOOL "" FORCE)
set(WITH_PYTHON_INSTALL      OFF CACHE BOOL "" FORCE)
set(WITH_INSTALL_PORTABLE    ON  CACHE BOOL "" FORCE)
set(WITH_DOC_MANPAGE         OFF CACHE BOOL "" FORCE)
set(WITH_CYCLES              OFF CACHE BOOL "" FORCE)
set(WITH_COMPOSITOR_CPU      OFF CACHE BOOL "" FORCE)
set(WITH_MOD_BOOLEAN         OFF CACHE BOOL "" FORCE)
