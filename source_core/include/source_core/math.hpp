#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <string>
#include <vector>

namespace source_core {

constexpr double kOnEpsilon = 0.01;
constexpr double kPlaneNormalEpsilon = 1e-5;
constexpr double kMaxCoordExtent = 16384.0;
constexpr double kMaxTraceLength = 1.732050807569 * 2.0 * kMaxCoordExtent;

struct Vec2 {
  double x = 0.0;
  double y = 0.0;

  Vec2() = default;
  Vec2(double x_, double y_) : x(x_), y(y_) {}
};

struct Vec3 {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;

  Vec3() = default;
  Vec3(double x_, double y_, double z_) : x(x_), y(y_), z(z_) {}

  Vec3 operator+(const Vec3 &o) const { return {x + o.x, y + o.y, z + o.z}; }
  Vec3 operator-(const Vec3 &o) const { return {x - o.x, y - o.y, z - o.z}; }
  Vec3 operator-() const { return {-x, -y, -z}; }
  Vec3 operator*(double s) const { return {x * s, y * s, z * s}; }
  Vec3 operator/(double s) const { return {x / s, y / s, z / s}; }
  Vec3 &operator+=(const Vec3 &o) {
    x += o.x;
    y += o.y;
    z += o.z;
    return *this;
  }
  Vec3 &operator-=(const Vec3 &o) {
    x -= o.x;
    y -= o.y;
    z -= o.z;
    return *this;
  }

  double dot(const Vec3 &o) const { return x * o.x + y * o.y + z * o.z; }
  Vec3 cross(const Vec3 &o) const {
    return {y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x};
  }
  double length_sq() const { return dot(*this); }
  double length() const { return std::sqrt(length_sq()); }
  Vec3 normalized() const {
    double l = length();
    if (l < 1e-12) {
      return {0.0, 0.0, 0.0};
    }
    return *this / l;
  }
  bool approx_eq(const Vec3 &o, double eps = 1e-4) const {
    return std::abs(x - o.x) <= eps && std::abs(y - o.y) <= eps && std::abs(z - o.z) <= eps;
  }
};

struct BBox {
  Vec3 mins{std::numeric_limits<double>::max(), std::numeric_limits<double>::max(),
            std::numeric_limits<double>::max()};
  Vec3 maxs{std::numeric_limits<double>::lowest(), std::numeric_limits<double>::lowest(),
            std::numeric_limits<double>::lowest()};

  void expand(const Vec3 &p) {
    if (p.x < mins.x) mins.x = p.x;
    if (p.y < mins.y) mins.y = p.y;
    if (p.z < mins.z) mins.z = p.z;
    if (p.x > maxs.x) maxs.x = p.x;
    if (p.y > maxs.y) maxs.y = p.y;
    if (p.z > maxs.z) maxs.z = p.z;
  }
  bool valid() const { return mins.x <= maxs.x && mins.y <= maxs.y && mins.z <= maxs.z; }
  Vec3 center() const { return (mins + maxs) * 0.5; }
  Vec3 size() const { return maxs - mins; }
};

struct Plane {
  Vec3 normal{0.0, 0.0, 1.0};
  double dist = 0.0;
  std::array<Vec3, 3> pts{};

  static Plane from_points(const Vec3 &p0, const Vec3 &p1, const Vec3 &p2) {
    Plane pl;
    pl.pts = {p0, p1, p2};
    // Exact sdk-2013-hammer GetNormalFromPoints convention: (p0 - p1) x (p2 - p1)
    Vec3 v1 = p0 - p1;
    Vec3 v2 = p2 - p1;
    pl.normal = v1.cross(v2).normalized();
    pl.dist = p0.dot(pl.normal);
    return pl;
  }

  double signed_distance(const Vec3 &p) const { return p.dot(normal) - dist; }
  bool is_valid() const { return normal.length_sq() > 0.5; }
};

inline double snap_to_grid(double v, double grid) {
  if (grid <= 0.0) return v;
  return std::round(v / grid) * grid;
}

inline Vec3 snap_to_grid(const Vec3 &v, double grid) {
  return {snap_to_grid(v.x, grid), snap_to_grid(v.y, grid), snap_to_grid(v.z, grid)};
}

}  // namespace source_core
