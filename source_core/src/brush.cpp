#include "source_core/brush.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <iomanip>
#include <sstream>

namespace source_core {

namespace {

std::string format_coord(double v) {
  if (std::abs(v) < 1e-6) {
    v = 0.0;
  }
  double r = std::round(v);
  if (std::abs(v - r) < 1e-5) {
    std::ostringstream oss;
    oss << static_cast<long long>(r);
    return oss.str();
  }
  std::ostringstream oss;
  oss << std::setprecision(7) << v;
  return oss.str();
}

}  // namespace

Vec3 Winding::center() const {
  if (pts.empty()) return {};
  Vec3 sum{};
  for (const auto &p : pts) {
    sum += p;
  }
  return sum / static_cast<double>(pts.size());
}

double Winding::area() const {
  if (pts.size() < 3) return 0.0;
  double total = 0.0;
  for (size_t i = 1; i + 1 < pts.size(); ++i) {
    Vec3 d1 = pts[i] - pts[0];
    Vec3 d2 = pts[i + 1] - pts[0];
    total += 0.5 * d1.cross(d2).length();
  }
  return total;
}

Winding base_winding_for_plane(const Plane &plane, double extent) {
  Vec3 n = plane.normal;
  int max_axis = 0;
  double max_val = std::abs(n.x);
  if (std::abs(n.y) > max_val) {
    max_val = std::abs(n.y);
    max_axis = 1;
  }
  if (std::abs(n.z) > max_val) {
    max_axis = 2;
  }

  Vec3 vup = (max_axis == 2) ? Vec3{1.0, 0.0, 0.0} : Vec3{0.0, 0.0, 1.0};
  double v = vup.dot(n);
  vup = (vup - n * v).normalized();

  Vec3 org = n * plane.dist;
  Vec3 vright = vup.cross(n).normalized();

  vup = vup * extent;
  vright = vright * extent;

  Winding w;
  w.pts.reserve(4);
  w.pts.push_back(org - vright + vup);
  w.pts.push_back(org + vright + vup);
  w.pts.push_back(org + vright - vup);
  w.pts.push_back(org - vright - vup);
  return w;
}

bool chop_winding_in_place(Winding &w, const Plane &plane, double epsilon) {
  if (w.pts.size() < 3) {
    w.pts.clear();
    return false;
  }

  enum Side { Front = 0, Back = 1, On = 2 };
  std::vector<double> dists(w.pts.size() + 1);
  std::vector<Side> sides(w.pts.size() + 1);
  int counts[3] = {0, 0, 0};

  for (size_t i = 0; i < w.pts.size(); ++i) {
    // Keep back side: signed_distance(p) <= 0 (inside the brush)
    double d = plane.signed_distance(w.pts[i]);
    dists[i] = d;
    if (d > epsilon) {
      sides[i] = Front;
    } else if (d < -epsilon) {
      sides[i] = Back;
    } else {
      sides[i] = On;
    }
    counts[sides[i]]++;
  }
  dists[w.pts.size()] = dists[0];
  sides[w.pts.size()] = sides[0];

  if (counts[Front] == 0) {
    // Entirely on back/on side -> keep as is
    return true;
  }
  if (counts[Back] == 0) {
    // Entirely clipped away
    w.pts.clear();
    return false;
  }

  std::vector<Vec3> out;
  out.reserve(w.pts.size() + 4);

  for (size_t i = 0; i < w.pts.size(); ++i) {
    const Vec3 &p1 = w.pts[i];
    if (sides[i] == Back || sides[i] == On) {
      out.push_back(p1);
    }
    if (sides[i] == On || sides[i + 1] == On || sides[i] == sides[i + 1]) {
      continue;
    }
    const Vec3 &p2 = w.pts[(i + 1) % w.pts.size()];
    double denom = dists[i] - dists[i + 1];
    double frac = (std::abs(denom) > 1e-12) ? (dists[i] / denom) : 0.0;
    Vec3 mid = p1 + (p2 - p1) * frac;
    out.push_back(mid);
  }

  // Deduplicate near-identical consecutive vertices
  std::vector<Vec3> cleaned;
  cleaned.reserve(out.size());
  for (size_t i = 0; i < out.size(); ++i) {
    const Vec3 &curr = out[i];
    const Vec3 &prev = out[(i + out.size() - 1) % out.size()];
    if ((curr - prev).length_sq() > 1e-6) {
      cleaned.push_back(curr);
    }
  }

  if (cleaned.size() < 3) {
    w.pts.clear();
    return false;
  }
  w.pts = std::move(cleaned);
  return true;
}

bool BrushSolid::build_windings(double epsilon) {
  if (sides.size() < 4) {
    return false;
  }
  bool any_valid = false;
  for (size_t i = 0; i < sides.size(); ++i) {
    if (!sides[i].plane.is_valid()) {
      sides[i].winding.pts.clear();
      return false;
    }
    Winding w = base_winding_for_plane(sides[i].plane);
    for (size_t j = 0; j < sides.size(); ++j) {
      if (i == j) continue;
      if (!chop_winding_in_place(w, sides[j].plane, epsilon)) {
        break;
      }
    }
    sides[i].winding = std::move(w);
    if (sides[i].winding.size() >= 3) {
      any_valid = true;
    }
  }
  return any_valid && is_valid_convex();
}

bool BrushSolid::is_valid_convex() const {
  if (sides.size() < 4) {
    return false;
  }
  int valid_faces = 0;
  for (const auto &side : sides) {
    if (!side.plane.is_valid()) {
      return false;
    }
    if (side.winding.size() < 3 || side.winding.area() < 1e-3) {
      continue;
    }
    ++valid_faces;
    // Verify every vertex of this face lies on the back/on side of all planes
    for (const auto &pt : side.winding.pts) {
      for (const auto &other : sides) {
        if (other.plane.signed_distance(pt) > 0.25) {
          return false;
        }
      }
    }
  }
  return valid_faces >= 4;
}

BBox BrushSolid::bounds() const {
  BBox b;
  for (const auto &side : sides) {
    for (const auto &p : side.winding.pts) {
      b.expand(p);
    }
  }
  return b;
}

bool BrushSolid::clip_by_plane(const Plane &clip_plane, const std::string &cap_material) {
  if (!clip_plane.is_valid()) {
    return false;
  }
  BrushSide cap;
  cap.id = 0;
  for (const auto &s : sides) {
    if (s.id >= cap.id) cap.id = s.id + 1;
  }
  cap.plane = clip_plane;
  cap.material = cap_material;
  cap.uv.align_to_world(clip_plane.normal);
  sides.push_back(std::move(cap));

  if (!build_windings()) {
    return false;
  }

  // Prune redundant planes that produced empty windings
  sides.erase(
      std::remove_if(sides.begin(), sides.end(),
                     [](const BrushSide &s) { return s.winding.size() < 3 || s.winding.area() < 1e-3; }),
      sides.end());
  return sides.size() >= 4;
}

void BrushSolid::snap_planes_to_grid(double grid_size) {
  for (auto &side : sides) {
    for (auto &pt : side.plane.pts) {
      pt = snap_to_grid(pt, grid_size);
    }
    Plane snapped = Plane::from_points(side.plane.pts[0], side.plane.pts[1], side.plane.pts[2]);
    if (snapped.is_valid()) {
      side.plane = snapped;
    }
  }
  build_windings();
}

BrushSolid BrushSolid::create_box(const Vec3 &mins, const Vec3 &maxs, const std::string &material,
                                  int solid_id, int first_side_id) {
  BrushSolid solid;
  solid.id = solid_id;
  double x0 = std::min(mins.x, maxs.x), x1 = std::max(mins.x, maxs.x);
  double y0 = std::min(mins.y, maxs.y), y1 = std::max(mins.y, maxs.y);
  double z0 = std::min(mins.z, maxs.z), z1 = std::max(mins.z, maxs.z);

  auto add_side = [&](const Vec3 &p0, const Vec3 &p1, const Vec3 &p2, int idx) {
    BrushSide s;
    s.id = first_side_id + idx;
    s.plane = Plane::from_points(p0, p1, p2);
    s.material = material;
    s.uv.align_to_world(s.plane.normal);
    solid.sides.push_back(std::move(s));
  };

  // Top (+Z), Bottom (-Z), Left (-X), Right (+X), Front (-Y), Back (+Y)
  add_side({x0, y1, z1}, {x1, y1, z1}, {x1, y0, z1}, 0);  // +Z
  add_side({x0, y0, z0}, {x1, y0, z0}, {x1, y1, z0}, 1);  // -Z
  add_side({x0, y1, z1}, {x0, y0, z1}, {x0, y0, z0}, 2);  // -X
  add_side({x1, y1, z0}, {x1, y0, z0}, {x1, y0, z1}, 3);  // +X
  add_side({x1, y1, z1}, {x0, y1, z1}, {x0, y1, z0}, 4);  // +Y
  add_side({x1, y0, z0}, {x0, y0, z0}, {x0, y0, z1}, 5);  // -Y

  solid.build_windings();
  return solid;
}

bool parse_vmf_plane_string(const std::string &str, Plane &out) {
  double x0, y0, z0, x1, y1, z1, x2, y2, z2;
  if (std::sscanf(str.c_str(), " ( %lf %lf %lf ) ( %lf %lf %lf ) ( %lf %lf %lf )", &x0, &y0, &z0,
                  &x1, &y1, &z1, &x2, &y2, &z2) != 9) {
    return false;
  }
  out = Plane::from_points({x0, y0, z0}, {x1, y1, z1}, {x2, y2, z2});
  return out.is_valid();
}

std::string format_vmf_plane_string(const Plane &plane) {
  std::ostringstream oss;
  for (int i = 0; i < 3; ++i) {
    if (i > 0) oss << ' ';
    oss << '(' << format_coord(plane.pts[i].x) << ' ' << format_coord(plane.pts[i].y) << ' '
        << format_coord(plane.pts[i].z) << ')';
  }
  return oss.str();
}

bool BrushSolid::from_vmf(const VmfBlock &solid_block, BrushSolid &out, std::string *err) {
  out = BrushSolid{};
  if (auto id_str = solid_block.get_property("id")) {
    out.id = std::stoi(*id_str);
  }
  for (const auto *side_blk : solid_block.find_children("side")) {
    BrushSide s;
    if (auto sid = side_blk->get_property("id")) {
      s.id = std::stoi(*sid);
    }
    auto pstr = side_blk->get_property("plane");
    if (!pstr || !parse_vmf_plane_string(*pstr, s.plane)) {
      if (err) *err = "Invalid plane on side id=" + std::to_string(s.id);
      return false;
    }
    if (auto mat = side_blk->get_property("material")) {
      s.material = *mat;
    }
    if (auto ua = side_blk->get_property("uaxis")) {
      TextureAxis::parse(*ua, s.uv.uaxis);
    }
    if (auto va = side_blk->get_property("vaxis")) {
      TextureAxis::parse(*va, s.uv.vaxis);
    }
    if (auto rot = side_blk->get_property("rotation")) {
      s.uv.rotation = std::stod(*rot);
    }
    if (auto lm = side_blk->get_property("lightmapscale")) {
      s.uv.lightmap_scale = std::stoi(*lm);
    }
    if (auto sg = side_blk->get_property("smoothing_groups")) {
      s.uv.smoothing_groups = std::stoi(*sg);
    }
    s.has_dispinfo = (side_blk->find_child("dispinfo") != nullptr);
    out.sides.push_back(std::move(s));
  }
  if (!out.build_windings()) {
    if (err) *err = "Solid id=" + std::to_string(out.id) + " failed convex winding reconstruction";
    return false;
  }
  return true;
}

VmfBlock BrushSolid::to_vmf() const {
  VmfBlock blk;
  blk.name = "solid";
  blk.add_property("id", std::to_string(id));
  for (const auto &s : sides) {
    VmfBlock sb;
    sb.name = "side";
    sb.add_property("id", std::to_string(s.id));
    sb.add_property("plane", format_vmf_plane_string(s.plane));
    sb.add_property("material", s.material);
    sb.add_property("uaxis", s.uv.uaxis.format());
    sb.add_property("vaxis", s.uv.vaxis.format());
    sb.add_property("rotation", format_coord(s.uv.rotation));
    sb.add_property("lightmapscale", std::to_string(s.uv.lightmap_scale));
    sb.add_property("smoothing_groups", std::to_string(s.uv.smoothing_groups));
    blk.children.push_back(std::move(sb));
  }
  return blk;
}

}  // namespace source_core
