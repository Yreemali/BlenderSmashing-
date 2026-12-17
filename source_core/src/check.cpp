#include "source_core/check.hpp"
#include "source_core/brush.hpp"

#include <cmath>
#include <fstream>
#include <set>
#include <sstream>
#include <unordered_set>

namespace source_core {

namespace {

void check_solid_block(const VmfBlock &solid_blk, std::unordered_set<int> &seen_face_ids,
                       std::vector<MapProblem> &out) {
  int solid_id = -1;
  if (auto id_str = solid_blk.get_property("id")) {
    solid_id = std::stoi(*id_str);
  }

  BrushSolid solid;
  std::string err;
  if (!BrushSolid::from_vmf(solid_blk, solid, &err)) {
    out.push_back({MapErrorType::SolidStructure, solid_id,
                   "Invalid solid structure: " + err, false});
    return;
  }

  // Duplicate planes check
  for (size_t i = 0; i < solid.sides.size(); ++i) {
    const auto &si = solid.sides[i];
    if (si.id > 0 && !seen_face_ids.insert(si.id).second) {
      out.push_back({MapErrorType::DuplicateFaceIDs, si.id,
                     "Duplicate face ID " + std::to_string(si.id), true});
    }
    if (si.material.empty()) {
      out.push_back({MapErrorType::InvalidTexture, si.id,
                     "Empty material on face " + std::to_string(si.id), true});
    }
    if (!si.uv.is_valid(si.plane.normal)) {
      out.push_back({MapErrorType::InvalidTextureAxes, si.id,
                     "Texture axis perpendicular to face " + std::to_string(si.id), true});
    }
    for (size_t j = i + 1; j < solid.sides.size(); ++j) {
      const auto &sj = solid.sides[j];
      if (si.plane.normal.dot(sj.plane.normal) > 0.9999 &&
          std::abs(si.plane.dist - sj.plane.dist) < 0.05) {
        out.push_back({MapErrorType::DuplicatePlanes, solid_id,
                       "Duplicate coplanar planes on solid " + std::to_string(solid_id), true});
      }
    }
  }
}

}  // namespace

std::vector<MapProblem> check_vmf_for_problems(const VmfDocument &doc) {
  std::vector<MapProblem> problems;
  std::unordered_set<int> seen_face_ids;
  std::unordered_set<std::string> targetnames;
  bool has_player_start = false;

  // First pass: collect targetnames and player starts
  for (const auto *ent : doc.find_blocks("entity")) {
    if (auto cls = ent->get_property("classname")) {
      if (cls->rfind("info_player_", 0) == 0) {
        has_player_start = true;
      }
    }
    if (auto tn = ent->get_property("targetname")) {
      if (!tn->empty()) {
        targetnames.insert(*tn);
      }
    }
  }

  if (!has_player_start) {
    problems.push_back({MapErrorType::NoPlayerStart, -1,
                        "There is no player start (info_player_start) in the map.", false});
  }

  // Check world solids
  if (const auto *world = doc.find_block("world")) {
    for (const auto *solid : world->find_children("solid")) {
      check_solid_block(*solid, seen_face_ids, problems);
    }
  }

  // Check entities
  for (const auto *ent : doc.find_blocks("entity")) {
    int ent_id = -1;
    if (auto id_str = ent->get_property("id")) ent_id = std::stoi(*id_str);
    auto cls = ent->get_property("classname");
    if (!cls || cls->empty()) {
      problems.push_back({MapErrorType::EmptyEntity, ent_id,
                          "Entity " + std::to_string(ent_id) + " has empty classname.", true});
    }

    // Check brush entity solids & displacement mixing
    for (const auto *solid : ent->find_children("solid")) {
      check_solid_block(*solid, seen_face_ids, problems);
      for (const auto *side : solid->find_children("side")) {
        if (side->find_child("dispinfo") != nullptr) {
          problems.push_back({MapErrorType::MixedFaceDisplacement, ent_id,
                              "Entity " + std::to_string(ent_id) +
                                  " contains a displacement (displacements must be world brushes).",
                              false});
        }
      }
    }

    // Check I/O connections (format: "target,input,param,delay,refire" or "\x1b"-delimited)
    if (const auto *conns = ent->find_child("connections")) {
      for (const auto &prop : conns->properties) {
        char sep = (prop.value.find('\x1b') != std::string::npos) ? '\x1b' : ',';
        std::vector<std::string> parts;
        std::stringstream ss(prop.value);
        std::string item;
        while (std::getline(ss, item, sep)) {
          parts.push_back(item);
        }
        if (parts.size() < 2 || parts[0].empty() || parts[1].empty()) {
          problems.push_back({MapErrorType::BadConnection, ent_id,
                              "Malformed I/O connection '" + prop.key + "' on entity " +
                                  std::to_string(ent_id),
                              false});
          continue;
        }
        const std::string &target = parts[0];
        const std::string &input = parts[1];
        if (target[0] != '!' && target.find('*') == std::string::npos &&
            targetnames.find(target) == targetnames.end()) {
          problems.push_back({MapErrorType::MissingTarget, ent_id,
                              "Connection target '" + target + "' does not exist (entity " +
                                  std::to_string(ent_id) + ")",
                              false});
        }
        if (input == "Kill" && parts.size() >= 4) {
          double delay = 0.0;
          try {
            delay = std::stod(parts[3]);
          } catch (...) {
          }
          if (delay == 0.0 && target == "!self") {
            problems.push_back({MapErrorType::KillInputRaceCondition, ent_id,
                                "Instant Kill on !self may cause I/O race condition (entity " +
                                    std::to_string(ent_id) + ")",
                                false});
          }
        }
      }
    }
  }

  return problems;
}

int fix_vmf_problems(VmfDocument &doc) {
  int fixed = 0;
  int max_face_id = 0;
  auto scan_max_id = [&](const VmfBlock &parent) {
    for (const auto *solid : parent.find_children("solid")) {
      for (const auto *side : solid->find_children("side")) {
        if (auto id_str = side->get_property("id")) {
          max_face_id = std::max(max_face_id, std::stoi(*id_str));
        }
      }
    }
  };
  if (const auto *w = doc.find_block("world")) scan_max_id(*w);
  for (const auto *e : doc.find_blocks("entity")) scan_max_id(*e);

  std::unordered_set<int> seen_ids;
  auto fix_parent = [&](VmfBlock &parent) {
    for (auto *solid : parent.find_children_mut("solid")) {
      for (auto *side : solid->find_children_mut("side")) {
        int fid = 0;
        if (auto id_str = side->get_property("id")) fid = std::stoi(*id_str);
        if (fid <= 0 || !seen_ids.insert(fid).second) {
          fid = ++max_face_id;
          side->set_property("id", std::to_string(fid));
          ++fixed;
        }
        auto mat = side->get_property("material");
        if (!mat || mat->empty()) {
          side->set_property("material", "DEV/DEV_MEASUREGENERIC01B");
          ++fixed;
        }
        Plane pl;
        if (auto pstr = side->get_property("plane"); pstr && parse_vmf_plane_string(*pstr, pl)) {
          Valve220UV uv;
          if (auto ua = side->get_property("uaxis")) TextureAxis::parse(*ua, uv.uaxis);
          if (auto va = side->get_property("vaxis")) TextureAxis::parse(*va, uv.vaxis);
          if (!uv.is_valid(pl.normal)) {
            uv.align_to_world(pl.normal);
            side->set_property("uaxis", uv.uaxis.format());
            side->set_property("vaxis", uv.vaxis.format());
            ++fixed;
          }
        }
      }
    }
  };

  if (auto *w = doc.find_block_mut("world")) fix_parent(*w);
  for (auto &b : doc.blocks) {
    if (b.name == "entity") fix_parent(b);
  }
  return fixed;
}

std::vector<Vec3> load_pointfile(const std::string &path, std::string *err) {
  std::ifstream ifs(path);
  if (!ifs) {
    if (err) *err = "Failed to open pointfile: " + path;
    return {};
  }
  std::vector<Vec3> pts;
  std::string line;
  while (std::getline(ifs, line)) {
    double x, y, z;
    std::istringstream iss(line);
    if (iss >> x >> y >> z) {
      pts.push_back({x, y, z});
    }
  }
  return pts;
}

}  // namespace source_core
