#include "source_core/disp.hpp"

#include <cmath>
#include <cstdio>
#include <iomanip>
#include <sstream>

namespace source_core {

namespace {

std::string fmt_num(double v) {
  if (std::abs(v) < 1e-6) v = 0.0;
  double r = std::round(v);
  if (std::abs(v - r) < 1e-5) {
    std::ostringstream oss;
    oss << static_cast<long long>(r);
    return oss.str();
  }
  std::ostringstream oss;
  oss << std::setprecision(6) << v;
  return oss.str();
}

}  // namespace

void Displacement::init_flat(int power_val, const Vec3 &start_pos) {
  power = (power_val < 2) ? 2 : (power_val > 4 ? 4 : power_val);
  start_position = start_pos;
  elevation = 0.0;
  subdiv = 0;
  flags = 0;
  int n = num_verts();
  int sv = side_verts();
  normals.assign(n, {0.0, 0.0, 1.0});
  distances.assign(n, 0.0);
  offsets.assign(n, {0.0, 0.0, 0.0});
  offset_normals.assign(n, {0.0, 0.0, 1.0});
  alphas.assign(n, 0.0);
  triangle_tags.assign(2 * (sv - 1) * (sv - 1), 0);
  allowed_verts.fill(-1);
}

std::vector<Vec3> Displacement::build_vertices(const std::array<Vec3, 4> &face_quad,
                                               const Vec3 &face_normal) const {
  int sv = side_verts();
  int n = num_verts();
  std::vector<Vec3> out(n);

  // Find corner index closest to start_position (Valve CMapDisp convention)
  int start_idx = 0;
  double best_dist = (face_quad[0] - start_position).length_sq();
  for (int i = 1; i < 4; ++i) {
    double d = (face_quad[i] - start_position).length_sq();
    if (d < best_dist) {
      best_dist = d;
      start_idx = i;
    }
  }

  Vec3 c0 = face_quad[(start_idx + 0) % 4];
  Vec3 c1 = face_quad[(start_idx + 1) % 4];
  Vec3 c2 = face_quad[(start_idx + 2) % 4];
  Vec3 c3 = face_quad[(start_idx + 3) % 4];

  Vec3 elev = face_normal.normalized() * elevation;

  for (int r = 0; r < sv; ++r) {
    double v = static_cast<double>(r) / static_cast<double>(sv - 1);
    Vec3 edge_l = c0 + (c1 - c0) * v;
    Vec3 edge_r = c3 + (c2 - c3) * v;
    for (int c = 0; c < sv; ++c) {
      double u = static_cast<double>(c) / static_cast<double>(sv - 1);
      int idx = r * sv + c;
      Vec3 base = edge_l + (edge_r - edge_l) * u;
      Vec3 disp = elev;
      if (idx < static_cast<int>(normals.size()) && idx < static_cast<int>(distances.size())) {
        disp += normals[idx] * distances[idx];
      }
      if (idx < static_cast<int>(offsets.size())) {
        disp += offsets[idx];
      }
      out[idx] = base + disp;
    }
  }
  return out;
}

bool Displacement::from_vmf(const VmfBlock &disp_block, Displacement &out, std::string *err) {
  int p = 3;
  if (auto ps = disp_block.get_property("power")) {
    p = std::stoi(*ps);
  }
  Vec3 sp{};
  if (auto sps = disp_block.get_property("startposition")) {
    std::sscanf(sps->c_str(), " [ %lf %lf %lf ]", &sp.x, &sp.y, &sp.z);
  }
  out.init_flat(p, sp);
  if (auto el = disp_block.get_property("elevation")) out.elevation = std::stod(*el);
  if (auto sd = disp_block.get_property("subdiv")) out.subdiv = std::stoi(*sd);
  if (auto fl = disp_block.get_property("flags")) out.flags = std::stoi(*fl);

  int sv = out.side_verts();
  auto parse_vec3_rows = [&](const char *child_name, std::vector<Vec3> &dst) {
    const VmfBlock *blk = disp_block.find_child(child_name);
    if (!blk) return;
    for (int r = 0; r < sv; ++r) {
      auto row_str = blk->get_property("row" + std::to_string(r));
      if (!row_str) continue;
      std::istringstream iss(*row_str);
      for (int c = 0; c < sv; ++c) {
        double x = 0, y = 0, z = 0;
        if (iss >> x >> y >> z) {
          dst[r * sv + c] = {x, y, z};
        }
      }
    }
  };

  auto parse_double_rows = [&](const char *child_name, std::vector<double> &dst) {
    const VmfBlock *blk = disp_block.find_child(child_name);
    if (!blk) return;
    for (int r = 0; r < sv; ++r) {
      auto row_str = blk->get_property("row" + std::to_string(r));
      if (!row_str) continue;
      std::istringstream iss(*row_str);
      for (int c = 0; c < sv; ++c) {
        double v = 0;
        if (iss >> v) {
          dst[r * sv + c] = v;
        }
      }
    }
  };

  parse_vec3_rows("normals", out.normals);
  parse_double_rows("distances", out.distances);
  parse_vec3_rows("offsets", out.offsets);
  parse_vec3_rows("offset_normals", out.offset_normals);
  parse_double_rows("alphas", out.alphas);

  if (const VmfBlock *tt = disp_block.find_child("triangle_tags")) {
    for (int r = 0; r < sv - 1; ++r) {
      auto row_str = tt->get_property("row" + std::to_string(r));
      if (!row_str) continue;
      std::istringstream iss(*row_str);
      for (int c = 0; c < 2 * (sv - 1); ++c) {
        int v = 0;
        if (iss >> v) {
          out.triangle_tags[r * 2 * (sv - 1) + c] = v;
        }
      }
    }
  }

  if (const VmfBlock *av = disp_block.find_child("allowed_verts")) {
    if (auto v10 = av->get_property("10")) {
      std::istringstream iss(*v10);
      for (int i = 0; i < 10; ++i) {
        int32_t v = -1;
        if (iss >> v) out.allowed_verts[i] = v;
      }
    }
  }
  (void)err;
  return true;
}

VmfBlock Displacement::to_vmf() const {
  VmfBlock blk;
  blk.name = "dispinfo";
  blk.add_property("power", std::to_string(power));
  {
    std::ostringstream oss;
    oss << "[" << fmt_num(start_position.x) << " " << fmt_num(start_position.y) << " "
        << fmt_num(start_position.z) << "]";
    blk.add_property("startposition", oss.str());
  }
  blk.add_property("flags", std::to_string(flags));
  blk.add_property("elevation", fmt_num(elevation));
  blk.add_property("subdiv", std::to_string(subdiv));

  int sv = side_verts();
  auto emit_vec3_rows = [&](const char *name, const std::vector<Vec3> &src) {
    VmfBlock ch;
    ch.name = name;
    for (int r = 0; r < sv; ++r) {
      std::ostringstream oss;
      for (int c = 0; c < sv; ++c) {
        if (c > 0) oss << ' ';
        const Vec3 &v = src[r * sv + c];
        oss << fmt_num(v.x) << ' ' << fmt_num(v.y) << ' ' << fmt_num(v.z);
      }
      ch.add_property("row" + std::to_string(r), oss.str());
    }
    blk.children.push_back(std::move(ch));
  };

  auto emit_double_rows = [&](const char *name, const std::vector<double> &src) {
    VmfBlock ch;
    ch.name = name;
    for (int r = 0; r < sv; ++r) {
      std::ostringstream oss;
      for (int c = 0; c < sv; ++c) {
        if (c > 0) oss << ' ';
        oss << fmt_num(src[r * sv + c]);
      }
      ch.add_property("row" + std::to_string(r), oss.str());
    }
    blk.children.push_back(std::move(ch));
  };

  emit_vec3_rows("normals", normals);
  emit_double_rows("distances", distances);
  emit_vec3_rows("offsets", offsets);
  emit_vec3_rows("offset_normals", offset_normals);
  emit_double_rows("alphas", alphas);

  {
    VmfBlock tt;
    tt.name = "triangle_tags";
    for (int r = 0; r < sv - 1; ++r) {
      std::ostringstream oss;
      for (int c = 0; c < 2 * (sv - 1); ++c) {
        if (c > 0) oss << ' ';
        oss << triangle_tags[r * 2 * (sv - 1) + c];
      }
      tt.add_property("row" + std::to_string(r), oss.str());
    }
    blk.children.push_back(std::move(tt));
  }
  {
    VmfBlock av;
    av.name = "allowed_verts";
    std::ostringstream oss;
    for (int i = 0; i < 10; ++i) {
      if (i > 0) oss << ' ';
      oss << allowed_verts[i];
    }
    av.add_property("10", oss.str());
    blk.children.push_back(std::move(av));
  }

  return blk;
}

}  // namespace source_core
