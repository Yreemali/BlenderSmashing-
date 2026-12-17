cmake_minimum_required(VERSION 3.20)
project(source_core LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

set(PYBIND11_FINDPYTHON ON)
find_package(pybind11 CONFIG REQUIRED)
find_package(ZLIB REQUIRED)

add_library(source_core STATIC
  src/vmf.cpp
  src/uv220.cpp
  src/brush.cpp
  src/disp.cpp
  src/check.cpp
  src/fgd.cpp
  src/assets.cpp
  src/bsp.cpp
)
target_include_directories(source_core PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
if(MSVC)
  target_compile_options(source_core PRIVATE /W3 /permissive-)
  target_compile_definitions(source_core PUBLIC NOMINMAX _CRT_SECURE_NO_WARNINGS)
else()
  target_compile_options(source_core PRIVATE -Wall -Wextra -Wno-unused-parameter)
endif()
target_link_libraries(source_core PUBLIC ZLIB::ZLIB)

# Native Linux Source Engine map compilers
add_executable(vbsp compilers/vbsp_main.cpp)
target_link_libraries(vbsp PRIVATE source_core)

add_executable(vvis compilers/vvis_main.cpp)
target_link_libraries(vvis PRIVATE source_core)

add_executable(vrad compilers/vrad_main.cpp)
target_link_libraries(vrad PRIVATE source_core)

# pybind11 module for Blender / Hammer++ Python UI & operators
pybind11_add_module(_source_core bindings/py_source_core.cpp)
target_link_libraries(_source_core PRIVATE source_core)

# Stage 2 verification test suite
add_executable(source_core_tests "${CMAKE_CURRENT_SOURCE_DIR}/../tests/test_source_core.cpp")
target_link_libraries(source_core_tests PRIVATE source_core)
target_compile_definitions(source_core_tests PRIVATE
  HAMMERPP_TEST_FIXTURE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../tests/fixtures"
  HAMMERPP_COMPILER_BIN_DIR="${CMAKE_CURRENT_BINARY_DIR}"
)
