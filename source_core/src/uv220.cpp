#include "source_core/uv220.hpp"

#include <cmath>
#include <cstdio>
#include <iomanip>
#include <limits>
#include <sstream>

namespace source_core {

namespace {

constexpr double kPi = 3.14159265358979323846;

std::string format_clean_double(double v) {
  if (std::abs(v) < 1e-7) {
    v = 0.0;
  }
  double rounded = std::round(v);
  if (std::abs(v - rounded) < 1e-6) {
    std::ostringstream oss;
    oss << static_cast<long long>(rounded);
    return oss.str();
  }
  std::ostringstream oss;
  oss << std::setprecision(7) << v;
  return oss.str();
}

}  // namespace

bool TextureAxis::parse(const std::string &str, TextureAxis &out) {
  double ax = 0.0, ay = 0.0, az = 0.0, off = 0.0, sc = 0.25;
  if (std::sscanf(str.c_str(), " [ %lf %lf %lf %lf ] %lf", &ax, &ay, &az, &off, &sc) != 5) {
    return false;
  }
  out.axis = {ax, ay, az};
  out.offset = off;
  out.scale = (std::abs(sc) < 1e-9) ? 0.25 : sc;
  return true;
}

std::string TextureAxis::format() const {
  std::ostringstream oss;
  oss << "[" << format_clean_double(axis.x) << " " << format_clean_double(axis.y) << " "
      << format_clean_double(axis.z) << " " << format_clean_double(offset) << "] "
      << format_clean_double(scale);
  return oss.str();
}

Vec2 Valve220UV::compute_uv(const Vec3 &world_pos, int tex_width, int tex_height) const {
  double su = (std::abs(uaxis.scale) < 1e-9) ? 0.25 : uaxis.scale;
  double sv = (std::abs(vaxis.scale) < 1e-9) ? 0.25 : vaxis.scale;
  double s = uaxis.axis.dot(world_pos) / su + uaxis.offset;
  double t = vaxis.axis.dot(world_pos) / sv + vaxis.offset;
  double w = tex_width > 0 ? static_cast<double>(tex_width) : 512.0;
  double h = tex_height > 0 ? static_cast<double>(tex_height) : 512.0;
  return {s / w, t / h};
}

void Valve220UV::align_to_world(const Vec3 &face_normal) {
  // Valve Hammer / MapFace world alignment lookup table (dominant axis)
  double ax = std::abs(face_normal.x);
  double ay = std::abs(face_normal.y);
  double az = std::abs(face_normal.z);

  if (az >= ax && az >= ay) {
    // Floor / Ceiling
    uaxis.axis = {1.0, 0.0, 0.0};
    vaxis.axis = {0.0, -1.0, 0.0};
  } else if (ax >= ay && ax >= az) {
    // East / West wall
    uaxis.axis = {0.0, 1.0, 0.0};
    vaxis.axis = {0.0, 0.0, -1.0};
  } else {
    // North / South wall
    uaxis.axis = {1.0, 0.0, 0.0};
    vaxis.axis = {0.0, 0.0, -1.0};
  }
  rotation = 0.0;
}

void Valve220UV::align_to_face(const Vec3 &face_normal) {
  Vec3 n = face_normal.normalized();
  if (n.length_sq() < 0.5) {
    align_to_world({0.0, 0.0, 1.0});
    return;
  }
  Vec3 up = (std::abs(n.z) < 0.999) ? Vec3{0.0, 0.0, 1.0} : Vec3{0.0, 1.0, 0.0};
  Vec3 u = up.cross(n).normalized();
  Vec3 v = n.cross(u).normalized();
  uaxis.axis = u;
  vaxis.axis = -v;
  rotation = 0.0;
}

void Valve220UV::apply_rotation(const Vec3 &face_normal, double angle_degrees) {
  double delta = angle_degrees - rotation;
  double rad = delta * kPi / 180.0;
  double c = std::cos(rad);
  double s = std::sin(rad);
  Vec3 k = face_normal.normalized();

  auto rotate_vec = [&](const Vec3 &v) -> Vec3 {
    return v * c + k.cross(v) * s + k * (k.dot(v) * (1.0 - c));
  };

  uaxis.axis = rotate_vec(uaxis.axis).normalized();
  vaxis.axis = rotate_vec(vaxis.axis).normalized();
  rotation = angle_degrees;
}

void Valve220UV::shift_for_translation(const Vec3 &delta, bool texture_lock) {
  if (!texture_lock) {
    return;
  }
  double su = (std::abs(uaxis.scale) < 1e-9) ? 0.25 : uaxis.scale;
  double sv = (std::abs(vaxis.scale) < 1e-9) ? 0.25 : vaxis.scale;
  uaxis.offset -= uaxis.axis.dot(delta) / su;
  vaxis.offset -= vaxis.axis.dot(delta) / sv;
}

void Valve220UV::scale_for_resize(const Vec3 &scale_factor, bool texture_scale_lock) {
  if (!texture_scale_lock) {
    return;
  }
  Vec3 su_vec{uaxis.axis.x * scale_factor.x, uaxis.axis.y * scale_factor.y,
              uaxis.axis.z * scale_factor.z};
  Vec3 sv_vec{vaxis.axis.x * scale_factor.x, vaxis.axis.y * scale_factor.y,
              vaxis.axis.z * scale_factor.z};
  double lu = su_vec.length();
  double lv = sv_vec.length();
  if (lu > 1e-6) uaxis.scale *= lu;
  if (lv > 1e-6) vaxis.scale *= lv;
}

void Valve220UV::justify(const std::vector<Vec3> &winding, int tex_width, int tex_height,
                         TextureJustify mode) {
  if (winding.empty() || tex_width <= 0 || tex_height <= 0) {
    return;
  }
  double min_u = std::numeric_limits<double>::max();
  double max_u = std::numeric_limits<double>::lowest();
  double min_v = std::numeric_limits<double>::max();
  double max_v = std::numeric_limits<double>::lowest();

  for (const auto &p : winding) {
    double pu = uaxis.axis.dot(p);
    double pv = vaxis.axis.dot(p);
    if (pu < min_u) min_u = pu;
    if (pu > max_u) max_u = pu;
    if (pv < min_v) min_v = pv;
    if (pv > max_v) max_v = pv;
  }

  double span_u = max_u - min_u;
  double span_v = max_v - min_v;

  if (mode == TextureJustify::Fit) {
    if (span_u > 1e-5) {
      uaxis.scale = span_u / static_cast<double>(tex_width);
      uaxis.offset = -min_u / uaxis.scale;
    }
    if (span_v > 1e-5) {
      vaxis.scale = span_v / static_cast<double>(tex_height);
      vaxis.offset = -min_v / vaxis.scale;
    }
    return;
  }

  double su = (std::abs(uaxis.scale) < 1e-9) ? 0.25 : uaxis.scale;
  double sv = (std::abs(vaxis.scale) < 1e-9) ? 0.25 : vaxis.scale;

  switch (mode) {
    case TextureJustify::Left:
      uaxis.offset = -min_u / su;
      break;
    case TextureJustify::Right:
      uaxis.offset = static_cast<double>(tex_width) - max_u / su;
      break;
    case TextureJustify::Top:
      vaxis.offset = -min_v / sv;
      break;
    case TextureJustify::Bottom:
      vaxis.offset = static_cast<double>(tex_height) - max_v / sv;
      break;
    case TextureJustify::Center:
      uaxis.offset = 0.5 * static_cast<double>(tex_width) - 0.5 * (min_u + max_u) / su;
      vaxis.offset = 0.5 * static_cast<double>(tex_height) - 0.5 * (min_v + max_v) / sv;
      break;
    case TextureJustify::Fit:
      break;
  }
}

bool Valve220UV::is_valid(const Vec3 &face_normal) const {
  if (uaxis.axis.length_sq() < 1e-6 || vaxis.axis.length_sq() < 1e-6) {
    return false;
  }
  if (std::abs(uaxis.scale) < 1e-6 || std::abs(vaxis.scale) < 1e-6) {
    return false;
  }
  Vec3 uv_norm = uaxis.axis.cross(vaxis.axis);
  if (uv_norm.length_sq() < 1e-6) {
    return false;
  }
  // Must not be perpendicular to the face (degenerate projection)
  if (std::abs(uv_norm.normalized().dot(face_normal.normalized())) < 1e-4) {
    return false;
  }
  return true;
}

}  // namespace source_core
