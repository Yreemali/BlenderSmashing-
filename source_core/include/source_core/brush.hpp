#pragma once

#include "source_core/math.hpp"
#include "source_core/uv220.hpp"
#include "source_core/vmf.hpp"

#include <optional>
#include <string>
#include <vector>

namespace source_core {

struct Winding {
  std::vector<Vec3> pts;

  bool empty() const { return pts.empty(); }
  size_t size() const { return pts.size(); }
  Vec3 center() const;
  double area() const;
};

struct BrushSide {
  int id = 0;
  Plane plane;
  std::string material = "DEV/DEV_MEASUREGENERIC01B";
  Valve220UV uv;
  Winding winding;
  bool has_dispinfo = false;
};

struct BrushSolid {
  int id = 0;
  std::vector<BrushSide> sides;

  bool build_windings(double epsilon = kOnEpsilon);
  bool is_valid_convex() const;
  BBox bounds() const;

  // Clip solid by a plane: keeps half-space where signed_distance(p) <= 0
  // Returns false if the solid is completely clipped away.
  bool clip_by_plane(const Plane &clip_plane, const std::string &cap_material = "TOOLS/TOOLSNODRAW");

  // Snap plane points to grid/integer precision to avoid floating-point drift (Hammerpatch behavior)
  void snap_planes_to_grid(double grid_size = 1.0);

  // Create an axis-aligned box brush guaranteed valid & convex
  static BrushSolid create_box(const Vec3 &mins, const Vec3 &maxs,
                               const std::string &material = "DEV/DEV_MEASUREGENERIC01B",
                               int solid_id = 1, int first_side_id = 1);

  static bool from_vmf(const VmfBlock &solid_block, BrushSolid &out, std::string *err = nullptr);
  VmfBlock to_vmf() const;
};

Winding base_winding_for_plane(const Plane &plane, double extent = kMaxCoordExtent);
bool chop_winding_in_place(Winding &w, const Plane &plane, double epsilon = kOnEpsilon);
bool parse_vmf_plane_string(const std::string &str, Plane &out);
std::string format_vmf_plane_string(const Plane &plane);

}  // namespace source_core
