#pragma once

#include "source_core/math.hpp"
#include "source_core/vmf.hpp"

#include <string>
#include <vector>

namespace source_core {

struct TextureAxis {
  Vec3 axis{1.0, 0.0, 0.0};
  double offset = 0.0;
  double scale = 0.25;

  static bool parse(const std::string &str, TextureAxis &out);
  std::string format() const;
};

enum class TextureJustify {
  Fit,
  Left,
  Right,
  Top,
  Bottom,
  Center
};

struct Valve220UV {
  TextureAxis uaxis{{1.0, 0.0, 0.0}, 0.0, 0.25};
  TextureAxis vaxis{{0.0, -1.0, 0.0}, 0.0, 0.25};
  double rotation = 0.0;
  int lightmap_scale = 16;
  int smoothing_groups = 0;

  Vec2 compute_uv(const Vec3 &world_pos, int tex_width, int tex_height) const;
  void align_to_world(const Vec3 &face_normal);
  void align_to_face(const Vec3 &face_normal);
  void apply_rotation(const Vec3 &face_normal, double angle_degrees);
  void shift_for_translation(const Vec3 &delta, bool texture_lock);
  void scale_for_resize(const Vec3 &scale_factor, bool texture_scale_lock);
  void justify(const std::vector<Vec3> &winding, int tex_width, int tex_height, TextureJustify mode);
  bool is_valid(const Vec3 &face_normal) const;
};

}  // namespace source_core
