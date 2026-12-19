#include "source_core/brush.hpp"
#include "source_core/bsp.hpp"
#include "source_core/disp.hpp"
#include "source_core/vmf.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iostream>
#include <queue>
#include <sstream>
#include <unordered_map>

using namespace source_core;

namespace {

bool point_inside_brush(const Vec3 &p, const BrushSolid &b, double eps = 0.05) {
  for (const auto &s : b.sides) {
    if (s.plane.signed_distance(p) > eps) return false;
  }
  return true;
}

bool segment_hits_brush(const Vec3 &a, const Vec3 &b, const BrushSolid &brush, double eps = 0.05) {
  // Exact Cyrus-Beck segment [a, b] vs convex half-space brush intersection.
  // Catches arbitrarily thin walls (even 1 unit thick) regardless of voxel step size!
  double t_enter = 0.0;
  double t_exit = 1.0;
  Vec3 d = b - a;
  for (const auto &s : brush.sides) {
    double da = s.plane.signed_distance(a);
    double denom = s.plane.normal.dot(d);
    if (std::abs(denom) < 1e-9) {
      if (da > eps) return false;  // parallel and strictly outside
      continue;
    }
    double t = -da / denom;
    if (denom < 0.0) {
      // Entering half-space
      if (t > t_enter) t_enter = t;
    } else {
      // Exiting half-space
      if (t < t_exit) t_exit = t;
    }
    if (t_enter > t_exit + 1e-6) return false;
  }
  return t_enter <= t_exit + 1e-6 && t_exit >= 0.0 && t_enter <= 1.0;
}

bool detect_leak_and_write_pointfile(const std::vector<BrushSolid> &world_brushes,
                                     const std::vector<Vec3> &entity_origins,
                                     const BBox &world_bounds, const std::string &lin_path) {
  if (entity_origins.empty() || !world_bounds.valid()) return false;

  // Precompute per-brush AABBs for fast spatial rejection during segment tests
  std::vector<BBox> brush_boxes;
  brush_boxes.reserve(world_brushes.size());
  for (const auto &b : world_brushes) {
    brush_boxes.push_back(b.bounds());
  }

  auto edge_blocked = [&](const Vec3 &p0, const Vec3 &p1) -> bool {
    double minx = std::min(p0.x, p1.x) - 1.0, maxx = std::max(p0.x, p1.x) + 1.0;
    double miny = std::min(p0.y, p1.y) - 1.0, maxy = std::max(p0.y, p1.y) + 1.0;
    double minz = std::min(p0.z, p1.z) - 1.0, maxz = std::max(p0.z, p1.z) + 1.0;
    for (size_t i = 0; i < world_brushes.size(); ++i) {
      const BBox &bb = brush_boxes[i];
      if (bb.maxs.x < minx || bb.mins.x > maxx || bb.maxs.y < miny || bb.mins.y > maxy ||
          bb.maxs.z < minz || bb.mins.z > maxz) {
        continue;
      }
      if (segment_hits_brush(p0, p1, world_brushes[i])) {
        return true;
      }
    }
    return false;
  };

  Vec3 size = world_bounds.size();
  double step = std::max({32.0, size.x / 40.0, size.y / 40.0, size.z / 40.0});
  Vec3 pad{step * 2.0, step * 2.0, step * 2.0};
  Vec3 gmin = world_bounds.mins - pad;
  Vec3 gmax = world_bounds.maxs + pad;

  int nx = std::max(4, static_cast<int>(std::ceil((gmax.x - gmin.x) / step)) + 1);
  int ny = std::max(4, static_cast<int>(std::ceil((gmax.y - gmin.y) / step)) + 1);
  int nz = std::max(4, static_cast<int>(std::ceil((gmax.z - gmin.z) / step)) + 1);

  auto idx_of = [&](int x, int y, int z) { return (z * ny + y) * nx + x; };
  auto cell_center = [&](int x, int y, int z) -> Vec3 {
    return {gmin.x + (x + 0.5) * step, gmin.y + (y + 0.5) * step, gmin.z + (z + 0.5) * step};
  };

  // Test up to 8 interior entities (avoid redundant flood fills on 500-entity maps)
  size_t tested = 0;
  for (const auto &org : entity_origins) {
    if (tested >= 8) break;
    int sx = std::clamp(static_cast<int>((org.x - gmin.x) / step), 0, nx - 1);
    int sy = std::clamp(static_cast<int>((org.y - gmin.y) / step), 0, ny - 1);
    int sz = std::clamp(static_cast<int>((org.z - gmin.z) / step), 0, nz - 1);
    Vec3 scenter = cell_center(sx, sy, sz);
    if (edge_blocked(org, scenter)) continue;
    ++tested;

    std::vector<int> parent(static_cast<size_t>(nx) * ny * nz, -1);
    std::queue<int> q;
    int start = idx_of(sx, sy, sz);
    parent[start] = start;
    q.push(start);

    int leaked_cell = -1;
    const int dx[6] = {1, -1, 0, 0, 0, 0};
    const int dy[6] = {0, 0, 1, -1, 0, 0};
    const int dz[6] = {0, 0, 0, 0, 1, -1};

    while (!q.empty()) {
      int cur = q.front();
      q.pop();
      int cx = cur % nx;
      int cy = (cur / nx) % ny;
      int cz = cur / (nx * ny);
      if (cx == 0 || cy == 0 || cz == 0 || cx == nx - 1 || cy == ny - 1 || cz == nz - 1) {
        leaked_cell = cur;
        break;
      }
      Vec3 cpos = cell_center(cx, cy, cz);
      for (int d = 0; d < 6; ++d) {
        int tx = cx + dx[d], ty = cy + dy[d], tz = cz + dz[d];
        int tidx = idx_of(tx, ty, tz);
        if (parent[tidx] == -1 && !edge_blocked(cpos, cell_center(tx, ty, tz))) {
          parent[tidx] = cur;
          q.push(tidx);
        }
      }
    }

    if (leaked_cell != -1) {
      std::vector<Vec3> path;
      int cur = leaked_cell;
      while (cur != start) {
        int cx = cur % nx;
        int cy = (cur / nx) % ny;
        int cz = cur / (nx * ny);
        path.push_back(cell_center(cx, cy, cz));
        cur = parent[cur];
      }
      path.push_back(org);
      std::reverse(path.begin(), path.end());

      std::ofstream ofs(lin_path, std::ios::trunc);
      for (const auto &p : path) {
        ofs << p.x << ' ' << p.y << ' ' << p.z << '\n';
      }
      return true;
    }
  }
  return false;
}

struct SmartHintPlane {
  int axis = 0;       // 0=X, 1=Y, 2=Z
  double coord = 0.0; // split coordinate along axis
  double score = 0.0; // visibility culling gain score
  std::string kind;   // "roofline", "corner", "user_hint"
};

std::vector<SmartHintPlane> compute_smart_hint_planes(const std::vector<BrushSolid> &world_brushes,
                                                      const BBox &world_bounds,
                                                      int max_budget = 24,
                                                      double min_spacing = 256.0) {
  std::vector<SmartHintPlane> candidates;
  if (!world_bounds.valid() || world_brushes.empty()) return candidates;

  auto snap16 = [](double v) { return std::round(v / 16.0) * 16.0; };
  double z_sky = world_bounds.maxs.z;
  double z_floor = world_bounds.mins.z;

  // 1. Collect explicit user TOOLS/TOOLSHINT planes first (highest priority!)
  for (const auto &b : world_brushes) {
    for (const auto &s : b.sides) {
      std::string ml = s.material;
      std::transform(ml.begin(), ml.end(), ml.begin(), ::tolower);
      if (ml.find("toolshint") != std::string::npos) {
        double ax = std::abs(s.plane.normal.x);
        double ay = std::abs(s.plane.normal.y);
        double az = std::abs(s.plane.normal.z);
        int axis = (az >= ax && az >= ay) ? 2 : ((ax >= ay) ? 0 : 1);
        double coord = snap16(s.plane.dist * (axis == 0 ? (s.plane.normal.x >= 0 ? 1 : -1)
                                                        : (axis == 1 ? (s.plane.normal.y >= 0 ? 1 : -1)
                                                                     : (s.plane.normal.z >= 0 ? 1 : -1))));
        candidates.push_back({axis, coord, 1e9, "user_hint"});
      }
    }
  }

  // 2. Roofline Horizontal Hint: cluster top-Z of tall walls strictly below skybox ceiling
  std::unordered_map<int, double> z_hist;
  std::unordered_map<int, double> x_hist;
  std::unordered_map<int, double> y_hist;
  for (const auto &b : world_brushes) {
    BBox bb = b.bounds();
    if (!bb.valid()) continue;
    Vec3 sz = bb.size();
    double h = sz.z;
    if (h >= 96.0 && bb.maxs.z < z_sky - 64.0 && bb.maxs.z > z_floor + 96.0) {
      int zb = static_cast<int>(snap16(bb.maxs.z + 8.0));
      z_hist[zb] += std::max(sz.x, sz.y) * h;
    }
    // Tall structural walls contribute corner/corridor X & Y vis-blocking edges
    if (h >= 96.0) {
      if (sz.y >= 128.0 && sz.x <= 96.0) {
        int xb = static_cast<int>(snap16((bb.mins.x + bb.maxs.x) * 0.5));
        if (xb > world_bounds.mins.x + 128.0 && xb < world_bounds.maxs.x - 128.0) {
          x_hist[xb] += sz.y * h;
        }
      }
      if (sz.x >= 128.0 && sz.y <= 96.0) {
        int yb = static_cast<int>(snap16((bb.mins.y + bb.maxs.y) * 0.5));
        if (yb > world_bounds.mins.y + 128.0 && yb < world_bounds.maxs.y - 128.0) {
          y_hist[yb] += sz.x * h;
        }
      }
    }
  }

  // Pick dominant roofline Z
  if (!z_hist.empty()) {
    auto best_z = std::max_element(z_hist.begin(), z_hist.end(),
                                   [](const auto &a, const auto &b) { return a.second < b.second; });
    candidates.push_back({2, static_cast<double>(best_z->first), best_z->second * 2.5, "roofline"});
  }
  for (const auto &[xb, sc] : x_hist) {
    candidates.push_back({0, static_cast<double>(xb), sc, "corner"});
  }
  for (const auto &[yb, sc] : y_hist) {
    candidates.push_back({1, static_cast<double>(yb), sc, "corner"});
  }

  // Sort by culling gain descending and enforce anti-over-splitting min_spacing + budget
  std::sort(candidates.begin(), candidates.end(),
            [](const SmartHintPlane &a, const SmartHintPlane &b) { return a.score > b.score; });

  std::vector<SmartHintPlane> chosen;
  for (const auto &c : candidates) {
    if (static_cast<int>(chosen.size()) >= max_budget) break;
    bool too_close = false;
    for (const auto &ex : chosen) {
      if (ex.axis == c.axis && std::abs(ex.coord - c.coord) < min_spacing) {
        too_close = true;
        break;
      }
    }
    if (!too_close) chosen.push_back(c);
  }
  return chosen;
}

}  // namespace

int main(int argc, char **argv) {
  std::string vmf_path;
  bool smart_hint = false;
  int smart_hint_budget = 24;
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "-smarthint") {
      smart_hint = true;
    } else if (arg == "-smarthint-budget" && i + 1 < argc) {
      smart_hint_budget = std::clamp(std::atoi(argv[++i]), 2, 128);
    } else if (!arg.empty() && arg[0] != '-') {
      vmf_path = arg;
    }
  }
  if (vmf_path.empty()) {
    std::cerr << "Usage: vbsp [options] <map.vmf>\n";
    return 1;
  }

  std::cout << "Valve Software - vbsp (Hammer++ Linux Native)\n";
  std::cout << "Loading " << vmf_path << "...\n";

  std::string err;
  VmfDocument doc = VmfDocument::load_file(vmf_path, &err);
  if (!err.empty() || doc.blocks.empty()) {
    std::cerr << "Error loading VMF: " << err << "\n";
    return 1;
  }

  std::vector<BrushSolid> world_brushes;
  std::vector<BspPlane> planes;
  std::vector<BspVertex> verts;
  std::vector<BspEdge> edges;
  std::vector<int32_t> surfedges;
  std::vector<BspFace> faces;
  std::vector<BspTexInfo> texinfos;
  std::vector<BspTexData> texdatas;
  std::vector<int32_t> texdata_string_table;
  std::string texdata_string_data;
  std::unordered_map<std::string, int32_t> mat_to_texdata;
  std::vector<BspBrush> bsp_brushes;
  std::vector<BspBrushSide> bsp_brushsides;
  std::vector<uint16_t> leaffaces;
  std::vector<uint16_t> leafbrushes;

  auto get_or_add_texdata = [&](const std::string &mat) -> int32_t {
    auto it = mat_to_texdata.find(mat);
    if (it != mat_to_texdata.end()) return it->second;
    int32_t str_id = static_cast<int32_t>(texdata_string_table.size());
    texdata_string_table.push_back(static_cast<int32_t>(texdata_string_data.size()));
    texdata_string_data += mat;
    texdata_string_data.push_back('\0');
    BspTexData td{};
    td.nameStringTableID = str_id;
    int32_t td_idx = static_cast<int32_t>(texdatas.size());
    texdatas.push_back(td);
    mat_to_texdata[mat] = td_idx;
    return td_idx;
  };

  auto is_non_rendering_material = [](const std::string &mat) -> bool {
    std::string ml = mat;
    std::transform(ml.begin(), ml.end(), ml.begin(), ::tolower);
    static const char *kSkipTokens[] = {
        "toolsnodraw", "toolsskip", "toolshint", "toolsclip", "toolsplayerclip",
        "toolsnpcclip", "toolstrigger", "toolsinvisible", "toolsblockbullets",
        "toolsblocklight", "toolsareaportal", "toolsoccluder", "toolsorigin",
        "toolsfog", "toolsblack",
    };
    for (const char *tok : kSkipTokens) {
      if (ml.find(tok) != std::string::npos) return true;
    }
    return false;
  };

  auto is_hint_or_skip_brush = [](const BrushSolid &solid) -> bool {
    for (const auto &s : solid.sides) {
      std::string ml = s.material;
      std::transform(ml.begin(), ml.end(), ml.begin(), ::tolower);
      if (ml.find("toolshint") != std::string::npos || ml.find("toolsskip") != std::string::npos) {
        return true;
      }
    }
    return false;
  };

  // Deduplication hash maps (matches original Valve vbsp limits: verts < 65535, texinfos < 12288, planes < 65535)
  std::unordered_map<std::string, uint16_t> vert_map;
  auto get_or_add_vertex = [&](double x, double y, double z) -> uint16_t {
    int64_t qx = static_cast<int64_t>(std::llround(x * 8.0));
    int64_t qy = static_cast<int64_t>(std::llround(y * 8.0));
    int64_t qz = static_cast<int64_t>(std::llround(z * 8.0));
    std::string key = std::to_string(qx) + "," + std::to_string(qy) + "," + std::to_string(qz);
    auto it = vert_map.find(key);
    if (it != vert_map.end()) return it->second;
    if (verts.size() >= 65534) return static_cast<uint16_t>(verts.size() - 1);
    uint16_t idx = static_cast<uint16_t>(verts.size());
    verts.push_back({{static_cast<float>(x), static_cast<float>(y), static_cast<float>(z)}});
    vert_map.emplace(std::move(key), idx);
    return idx;
  };

  std::unordered_map<std::string, uint16_t> plane_map;
  auto get_or_add_plane = [&](const Plane &pl) -> uint16_t {
    int64_t nx = static_cast<int64_t>(std::llround(pl.normal.x * 1000.0));
    int64_t ny = static_cast<int64_t>(std::llround(pl.normal.y * 1000.0));
    int64_t nz = static_cast<int64_t>(std::llround(pl.normal.z * 1000.0));
    int64_t dd = static_cast<int64_t>(std::llround(pl.dist * 16.0));
    std::string key = std::to_string(nx) + "," + std::to_string(ny) + "," + std::to_string(nz) + "," + std::to_string(dd);
    auto it = plane_map.find(key);
    if (it != plane_map.end()) return it->second;
    if (planes.size() >= 65534) return static_cast<uint16_t>(planes.size() - 1);
    uint16_t pnum = static_cast<uint16_t>(planes.size());
    BspPlane bp{};
    bp.normal[0] = static_cast<float>(pl.normal.x);
    bp.normal[1] = static_cast<float>(pl.normal.y);
    bp.normal[2] = static_cast<float>(pl.normal.z);
    bp.dist = static_cast<float>(pl.dist);
    planes.push_back(bp);
    plane_map.emplace(std::move(key), pnum);
    return pnum;
  };

  std::unordered_map<std::string, int16_t> texinfo_map;
  auto get_or_add_texinfo = [&](const BrushSide &s) -> int16_t {
    BspTexInfo ti{};
    double us = (std::abs(s.uv.uaxis.scale) > 1e-6) ? s.uv.uaxis.scale : 0.25;
    double vs = (std::abs(s.uv.vaxis.scale) > 1e-6) ? s.uv.vaxis.scale : 0.25;
    ti.textureVecs[0][0] = static_cast<float>(s.uv.uaxis.axis.x / us);
    ti.textureVecs[0][1] = static_cast<float>(s.uv.uaxis.axis.y / us);
    ti.textureVecs[0][2] = static_cast<float>(s.uv.uaxis.axis.z / us);
    ti.textureVecs[0][3] = static_cast<float>(s.uv.uaxis.offset);
    ti.textureVecs[1][0] = static_cast<float>(s.uv.vaxis.axis.x / vs);
    ti.textureVecs[1][1] = static_cast<float>(s.uv.vaxis.axis.y / vs);
    ti.textureVecs[1][2] = static_cast<float>(s.uv.vaxis.axis.z / vs);
    ti.textureVecs[1][3] = static_cast<float>(s.uv.vaxis.offset);
    std::memcpy(ti.lightmapVecs, ti.textureVecs, sizeof(ti.textureVecs));
    ti.texdata = get_or_add_texdata(s.material);

    // Quantize key so identical materials & aligned UVs share the same texinfo (< 12288 limit!)
    std::ostringstream ks;
    ks << ti.texdata << ':';
    for (int r = 0; r < 2; ++r)
      for (int c = 0; c < 4; ++c)
        ks << static_cast<int64_t>(std::llround(ti.textureVecs[r][c] * 100.0f)) << ',';
    std::string key = ks.str();
    auto it = texinfo_map.find(key);
    if (it != texinfo_map.end()) return it->second;
    if (texinfos.size() >= 12280) return static_cast<int16_t>(texinfos.size() - 1);
    int16_t ti_idx = static_cast<int16_t>(texinfos.size());
    texinfos.push_back(ti);
    texinfo_map.emplace(std::move(key), ti_idx);
    return ti_idx;
  };

  size_t culled_tool_faces = 0;
  auto add_brush = [&](const BrushSolid &solid, bool emit_render_faces = true) {
    // HINT/SKIP brushes are non-solid vis-splitters: never emit collision brushes or render faces
    if (is_hint_or_skip_brush(solid)) {
      culled_tool_faces += solid.sides.size();
      return;
    }

    BspBrush bb{};
    bb.firstside = static_cast<int32_t>(bsp_brushsides.size());
    bb.numsides = static_cast<int32_t>(solid.sides.size());
    bb.contents = 1;
    if (bsp_brushes.size() < 65534) {
      leafbrushes.push_back(static_cast<uint16_t>(bsp_brushes.size()));
    }
    bsp_brushes.push_back(bb);

    for (const auto &s : solid.sides) {
      uint16_t pnum = get_or_add_plane(s.plane);
      int16_t ti_idx = get_or_add_texinfo(s);

      BspBrushSide bbs{};
      bbs.planenum = pnum;
      bbs.texinfo = ti_idx;
      bsp_brushsides.push_back(bbs);

      if (!emit_render_faces || is_non_rendering_material(s.material)) {
        culled_tool_faces++;
        continue;
      }

      // Source Engine / Garry's Mod hard limit: MAX_MAP_SURFACES = 32768
      if (s.winding.size() >= 3 && faces.size() < 32760) {
        BspFace bf{};
        bf.planenum = pnum;
        bf.firstedge = static_cast<int32_t>(surfedges.size());
        bf.numedges = static_cast<int16_t>(s.winding.size());
        bf.texinfo = ti_idx;
        bf.area = static_cast<float>(s.winding.area());
        bf.smoothingGroups = static_cast<uint32_t>(s.uv.smoothing_groups);

        std::vector<uint16_t> face_verts;
        face_verts.reserve(s.winding.size());
        for (const auto &pt : s.winding.pts) {
          face_verts.push_back(get_or_add_vertex(pt.x, pt.y, pt.z));
        }
        for (size_t k = 0; k < face_verts.size(); ++k) {
          BspEdge e{};
          e.v[0] = face_verts[k];
          e.v[1] = face_verts[(k + 1) % face_verts.size()];
          int32_t e_idx = static_cast<int32_t>(edges.size());
          edges.push_back(e);
          surfedges.push_back(e_idx);
        }
        leaffaces.push_back(static_cast<uint16_t>(faces.size()));
        faces.push_back(bf);
      }
    }
  };

  // Edge 0 is reserved in Valve BSP format
  edges.push_back({{0, 0}});

  BBox world_bounds;
  if (const auto *world = doc.find_block("world")) {
    for (const auto *sblk : world->find_children("solid")) {
      BrushSolid solid;
      if (!BrushSolid::from_vmf(*sblk, solid, &err)) {
        std::cerr << "Warning: skipping invalid world solid: " << err << "\n";
        continue;
      }
      BBox sb = solid.bounds();
      if (sb.valid()) {
        world_bounds.expand(sb.mins);
        world_bounds.expand(sb.maxs);
      }
      add_brush(solid);
      world_brushes.push_back(std::move(solid));
    }
  }

  // Serialize entity lump text and collect point entity origins for leak check
  std::ostringstream ent_lump;
  auto emit_entity_kv = [&](const VmfBlock &blk) {
    ent_lump << "{\n";
    for (const auto &p : blk.properties) {
      if (p.key == "id") continue;
      ent_lump << '"' << p.key << "\" \"" << p.value << "\"\n";
    }
    if (const auto *conns = blk.find_child("connections")) {
      for (const auto &cp : conns->properties) {
        ent_lump << '"' << cp.key << "\" \"" << cp.value << "\"\n";
      }
    }
    ent_lump << "}\n";
  };

  if (const auto *world = doc.find_block("world")) {
    emit_entity_kv(*world);
  }

  std::vector<Vec3> entity_origins;
  for (const auto *ent : doc.find_blocks("entity")) {
    emit_entity_kv(*ent);
    if (auto orig = ent->get_property("origin")) {
      Vec3 p;
      std::istringstream iss(*orig);
      if (iss >> p.x >> p.y >> p.z) {
        entity_origins.push_back(p);
      }
    }
    std::string ecls;
    if (auto cls_p = ent->get_property("classname")) {
      ecls = *cls_p;
      std::transform(ecls.begin(), ecls.end(), ecls.begin(), ::tolower);
    }
    bool ent_renders = (ecls.rfind("trigger_", 0) != 0 &&
                        ecls.find("areaportal") == std::string::npos &&
                        ecls.find("occluder") == std::string::npos &&
                        ecls.find("viscluster") == std::string::npos &&
                        ecls.find("clip") == std::string::npos);
    for (const auto *sblk : ent->find_children("solid")) {
      BrushSolid solid;
      if (BrushSolid::from_vmf(*sblk, solid)) {
        add_brush(solid, ent_renders);
      }
    }
  }

  std::filesystem::path in_p(vmf_path);
  std::filesystem::path bsp_p = in_p;
  bsp_p.replace_extension(".bsp");
  std::filesystem::path prt_p = in_p;
  prt_p.replace_extension(".prt");
  std::filesystem::path lin_p = in_p;
  lin_p.replace_extension(".lin");

  bool leaked = detect_leak_and_write_pointfile(world_brushes, entity_origins, world_bounds,
                                                lin_p.string());
  if (leaked) {
    std::cout << "**** leaked ****\n";
    std::cout << "Wrote pointfile: " << lin_p.string() << "\n";
  } else {
    if (std::filesystem::exists(lin_p)) {
      std::filesystem::remove(lin_p);
    }
  }

  // Build BSP tree & PRT1 portals (multi-cluster smart-hint BSP when -smarthint is enabled!)
  std::vector<BspNode> nodes;
  std::vector<BspLeaf> leafs;
  std::vector<std::string> portal_lines;
  int num_clusters = 1;

  std::vector<SmartHintPlane> smart_planes;
  if (smart_hint && world_bounds.valid()) {
    smart_planes = compute_smart_hint_planes(world_brushes, world_bounds, smart_hint_budget, 256.0);
  }

  if (smart_planes.empty()) {
    nodes.resize(1);
    nodes[0].planenum = 0;
    nodes[0].children[0] = -2;  // leaf 1
    nodes[0].children[1] = -1;  // leaf 0
    if (world_bounds.valid()) {
      nodes[0].mins[0] = static_cast<int16_t>(std::clamp(world_bounds.mins.x, -32767.0, 32767.0));
      nodes[0].mins[1] = static_cast<int16_t>(std::clamp(world_bounds.mins.y, -32767.0, 32767.0));
      nodes[0].mins[2] = static_cast<int16_t>(std::clamp(world_bounds.mins.z, -32767.0, 32767.0));
      nodes[0].maxs[0] = static_cast<int16_t>(std::clamp(world_bounds.maxs.x, -32767.0, 32767.0));
      nodes[0].maxs[1] = static_cast<int16_t>(std::clamp(world_bounds.maxs.y, -32767.0, 32767.0));
      nodes[0].maxs[2] = static_cast<int16_t>(std::clamp(world_bounds.maxs.z, -32767.0, 32767.0));
    }
    nodes[0].firstface = 0;
    nodes[0].numfaces = 0;
    nodes[0].area = 1;

    leafs.resize(2);
    leafs[0].contents = 1;
    leafs[0].cluster = -1;
    leafs[0].area_flags = 0;
    leafs[1].contents = 0;
    leafs[1].cluster = 0;
    leafs[1].area_flags = 1;
    leafs[1].mins[0] = nodes[0].mins[0];
    leafs[1].mins[1] = nodes[0].mins[1];
    leafs[1].mins[2] = nodes[0].mins[2];
    leafs[1].maxs[0] = nodes[0].maxs[0];
    leafs[1].maxs[1] = nodes[0].maxs[1];
    leafs[1].maxs[2] = nodes[0].maxs[2];
    leafs[1].firstleafface = 0;
    leafs[1].numleaffaces = static_cast<uint16_t>(leaffaces.size());
    leafs[1].firstleafbrush = 0;
    leafs[1].numleafbrushes = static_cast<uint16_t>(leafbrushes.size());
  } else {
    // Leaf 0 = solid/void sentinel
    BspLeaf solid_leaf{};
    solid_leaf.contents = 1;
    solid_leaf.cluster = -1;
    leafs.push_back(solid_leaf);

    // Partition world_bounds along smart hint planes into balanced BSP nodes + visleaf clusters + PRT1 portals!
    struct LeafCell {
      BBox box;
      int cluster_id;
    };
    std::vector<LeafCell> cells;

    std::function<int32_t(const BBox &, size_t)> build_node = [&](const BBox &box, size_t p_idx) -> int32_t {
      while (p_idx < smart_planes.size()) {
        const auto &sp = smart_planes[p_idx];
        double bmin = (sp.axis == 0) ? box.mins.x : ((sp.axis == 1) ? box.mins.y : box.mins.z);
        double bmax = (sp.axis == 0) ? box.maxs.x : ((sp.axis == 1) ? box.maxs.y : box.maxs.z);
        if (sp.coord > bmin + 32.0 && sp.coord < bmax - 32.0) {
          break;
        }
        ++p_idx;
      }
      if (p_idx >= smart_planes.size() || cells.size() >= 64) {
        int cid = static_cast<int>(cells.size());
        cells.push_back({box, cid});
        BspLeaf lf{};
        lf.contents = 0;
        lf.cluster = static_cast<int16_t>(cid);
        lf.area_flags = 1;
        lf.mins[0] = static_cast<int16_t>(std::clamp(box.mins.x, -32767.0, 32767.0));
        lf.mins[1] = static_cast<int16_t>(std::clamp(box.mins.y, -32767.0, 32767.0));
        lf.mins[2] = static_cast<int16_t>(std::clamp(box.mins.z, -32767.0, 32767.0));
        lf.maxs[0] = static_cast<int16_t>(std::clamp(box.maxs.x, -32767.0, 32767.0));
        lf.maxs[1] = static_cast<int16_t>(std::clamp(box.maxs.y, -32767.0, 32767.0));
        lf.maxs[2] = static_cast<int16_t>(std::clamp(box.maxs.z, -32767.0, 32767.0));
        lf.firstleafface = 0;
        lf.numleaffaces = static_cast<uint16_t>(leaffaces.size());
        lf.firstleafbrush = 0;
        lf.numleafbrushes = static_cast<uint16_t>(leafbrushes.size());
        int32_t leaf_idx = static_cast<int32_t>(leafs.size());
        leafs.push_back(lf);
        return -(leaf_idx + 1);
      }

      const auto &sp = smart_planes[p_idx];
      BspPlane bp{};
      bp.normal[0] = (sp.axis == 0) ? 1.0f : 0.0f;
      bp.normal[1] = (sp.axis == 1) ? 1.0f : 0.0f;
      bp.normal[2] = (sp.axis == 2) ? 1.0f : 0.0f;
      bp.dist = static_cast<float>(sp.coord);
      int32_t pnum = static_cast<int32_t>(planes.size());
      planes.push_back(bp);

      BBox front = box, back = box;
      if (sp.axis == 0) {
        front.mins.x = sp.coord;
        back.maxs.x = sp.coord;
      } else if (sp.axis == 1) {
        front.mins.y = sp.coord;
        back.maxs.y = sp.coord;
      } else {
        front.mins.z = sp.coord;
        back.maxs.z = sp.coord;
      }

      int32_t node_idx = static_cast<int32_t>(nodes.size());
      nodes.push_back(BspNode{});
      nodes[node_idx].planenum = pnum;
      nodes[node_idx].mins[0] = static_cast<int16_t>(std::clamp(box.mins.x, -32767.0, 32767.0));
      nodes[node_idx].mins[1] = static_cast<int16_t>(std::clamp(box.mins.y, -32767.0, 32767.0));
      nodes[node_idx].mins[2] = static_cast<int16_t>(std::clamp(box.mins.z, -32767.0, 32767.0));
      nodes[node_idx].maxs[0] = static_cast<int16_t>(std::clamp(box.maxs.x, -32767.0, 32767.0));
      nodes[node_idx].maxs[1] = static_cast<int16_t>(std::clamp(box.maxs.y, -32767.0, 32767.0));
      nodes[node_idx].maxs[2] = static_cast<int16_t>(std::clamp(box.maxs.z, -32767.0, 32767.0));
      nodes[node_idx].firstface = 0;
      nodes[node_idx].numfaces = 0;
      nodes[node_idx].area = 1;
      int32_t c0 = build_node(front, p_idx + 1);
      int32_t c1 = build_node(back, p_idx + 1);
      nodes[node_idx].children[0] = c0;
      nodes[node_idx].children[1] = c1;
      return node_idx;
    };

    build_node(world_bounds, 0);
    num_clusters = static_cast<int>(cells.size());

    // Emit PRT1 visleaf portals between all adjacent cluster cells!
    for (size_t i = 0; i < cells.size(); ++i) {
      for (size_t j = i + 1; j < cells.size(); ++j) {
        const BBox &a = cells[i].box;
        const BBox &b = cells[j].box;
        for (int ax = 0; ax < 3; ++ax) {
          double a0 = (ax == 0) ? a.mins.x : ((ax == 1) ? a.mins.y : a.mins.z);
          double a1 = (ax == 0) ? a.maxs.x : ((ax == 1) ? a.maxs.y : a.maxs.z);
          double b0 = (ax == 0) ? b.mins.x : ((ax == 1) ? b.mins.y : b.mins.z);
          double b1 = (ax == 0) ? b.maxs.x : ((ax == 1) ? b.maxs.y : b.maxs.z);
          double plane_c = 0.0;
          if (std::abs(a1 - b0) < 1.0) plane_c = a1;
          else if (std::abs(b1 - a0) < 1.0) plane_c = b1;
          else continue;

          int u = (ax + 1) % 3, v = (ax + 2) % 3;
          double u0 = std::max(u == 0 ? a.mins.x : (u == 1 ? a.mins.y : a.mins.z),
                               u == 0 ? b.mins.x : (u == 1 ? b.mins.y : b.mins.z));
          double u1 = std::min(u == 0 ? a.maxs.x : (u == 1 ? a.maxs.y : a.maxs.z),
                               u == 0 ? b.maxs.x : (u == 1 ? b.maxs.y : b.maxs.z));
          double v0 = std::max(v == 0 ? a.mins.x : (v == 1 ? a.mins.y : a.mins.z),
                               v == 0 ? b.mins.x : (v == 1 ? b.mins.y : b.mins.z));
          double v1 = std::min(v == 0 ? a.maxs.x : (v == 1 ? a.maxs.y : a.maxs.z),
                               v == 0 ? b.maxs.x : (v == 1 ? b.maxs.y : b.maxs.z));
          if (u1 - u0 < 8.0 || v1 - v0 < 8.0) continue;

          auto mk = [&](double uc, double vc) {
            double c[3];
            c[ax] = plane_c;
            c[u] = uc;
            c[v] = vc;
            std::ostringstream os;
            os << "(" << c[0] << " " << c[1] << " " << c[2] << ")";
            return os.str();
          };
          std::ostringstream pl;
          pl << "4 " << cells[i].cluster_id << " " << cells[j].cluster_id << " "
             << mk(u0, v0) << " " << mk(u1, v0) << " " << mk(u1, v1) << " " << mk(u0, v1);
          portal_lines.push_back(pl.str());
        }
      }
    }

    std::cout << "[SmartHint] Injected " << smart_planes.size() << " smart hint plane(s) -> "
              << num_clusters << " visleaf cluster(s), " << portal_lines.size() << " portal(s)\n";
  }

  std::vector<BspModel> models(1);
  if (world_bounds.valid()) {
    models[0].mins[0] = static_cast<float>(world_bounds.mins.x);
    models[0].mins[1] = static_cast<float>(world_bounds.mins.y);
    models[0].mins[2] = static_cast<float>(world_bounds.mins.z);
    models[0].maxs[0] = static_cast<float>(world_bounds.maxs.x);
    models[0].maxs[1] = static_cast<float>(world_bounds.maxs.y);
    models[0].maxs[2] = static_cast<float>(world_bounds.maxs.z);
  }
  models[0].headnode = 0;
  models[0].firstface = 0;
  models[0].numfaces = static_cast<int32_t>(faces.size());

  BspFile bsp;
  std::string ent_str = ent_lump.str();
  ent_str.push_back('\0');
  bsp.lumps[LUMP_ENTITIES].assign(ent_str.begin(), ent_str.end());
  bsp.set_lump_vec(LUMP_PLANES, planes);
  bsp.set_lump_vec(LUMP_TEXDATA, texdatas);
  bsp.set_lump_vec(LUMP_VERTEXES, verts);
  bsp.set_lump_vec(LUMP_NODES, nodes);
  bsp.set_lump_vec(LUMP_TEXINFO, texinfos);
  bsp.set_lump_vec(LUMP_FACES, faces);
  bsp.set_lump_vec(LUMP_LEAFS, leafs);
  bsp.set_lump_vec(LUMP_EDGES, edges);
  bsp.set_lump_vec(LUMP_SURFEDGES, surfedges);
  bsp.set_lump_vec(LUMP_MODELS, models);
  bsp.set_lump_vec(LUMP_LEAFFACES, leaffaces);
  bsp.set_lump_vec(LUMP_LEAFBRUSHES, leafbrushes);
  std::vector<BspArea> areas(2);  // Area 0 sentinel + Area 1 world
  std::vector<BspAreaPortal> areaportals(1);

  bsp.set_lump_vec(LUMP_BRUSHES, bsp_brushes);
  bsp.set_lump_vec(LUMP_BRUSHSIDES, bsp_brushsides);
  bsp.set_lump_vec(LUMP_AREAS, areas);
  bsp.set_lump_vec(LUMP_AREAPORTALS, areaportals);
  bsp.set_lump_vec(LUMP_ORIGINALFACES, faces);
  bsp.lumps[LUMP_TEXDATA_STRING_DATA].assign(texdata_string_data.begin(), texdata_string_data.end());
  bsp.set_lump_vec(LUMP_TEXDATA_STRING_TABLE, texdata_string_table);

  if (!bsp.save(bsp_p.string(), &err)) {
    std::cerr << "Error writing BSP: " << err << "\n";
    return 1;
  }

  // Write PRT1 portal file for vvis & 3D Load Portal File (.prt) inspection
  {
    std::ofstream pfs(prt_p, std::ios::trunc);
    pfs << "PRT1\n" << num_clusters << "\n" << portal_lines.size() << "\n";
    for (const auto &pl : portal_lines) {
      pfs << pl << "\n";
    }
  }

  std::cout << "Writing " << bsp_p.string() << " (" << world_brushes.size() << " world brushes, "
            << faces.size() << " faces, " << verts.size() << " verts)\n";
  return 0;
}
