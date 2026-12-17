#pragma once

#include "source_core/math.hpp"
#include "source_core/vmf.hpp"

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace source_core {

struct Displacement {
  int power = 3;  // 2 -> 5x5, 3 -> 9x9, 4 -> 17x17
  Vec3 start_position{};
  double elevation = 0.0;
  int subdiv = 0;
  int flags = 0;

  // Row-major arrays of size (side_verts * side_verts)
  std::vector<Vec3> normals;
  std::vector<double> distances;
  std::vector<Vec3> offsets;
  std::vector<Vec3> offset_normals;
  std::vector<double> alphas;
  // Triangle tags: 2 * (side_verts - 1) * (side_verts - 1)
  std::vector<int> triangle_tags;
  // Allowed verts: 10 signed 32-bit bitmasks (Valve VMF format)
  std::array<int32_t, 10> allowed_verts{-1, -1, -1, -1, -1, -1, -1, -1, -1, -1};

  int side_verts() const { return (1 << power) + 1; }
  int num_verts() const { return side_verts() * side_verts(); }

  void init_flat(int power_val, const Vec3 &start_pos);

  // Reconstruct 3D displaced vertices from the 4-corner parent face winding
  std::vector<Vec3> build_vertices(const std::array<Vec3, 4> &face_quad,
                                   const Vec3 &face_normal) const;

  static bool from_vmf(const VmfBlock &disp_block, Displacement &out, std::string *err = nullptr);
  VmfBlock to_vmf() const;
};

}  // namespace source_core
