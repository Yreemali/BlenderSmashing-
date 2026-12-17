#include "source_core/bsp.hpp"
#include "source_core/math.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <sstream>
#include <vector>

using namespace source_core;

namespace {

struct PointLight {
  Vec3 origin;
  double r = 255, g = 255, b = 255, intensity = 200;
};

ColorRGBExp32 encode_rgb_exp32(double r, double g, double b) {
  double maxc = std::max({r, g, b, 1e-6});
  int exp_val = 0;
  double mant = std::frexp(maxc, &exp_val);
  double scale = mant * 255.0 / maxc;
  ColorRGBExp32 out{};
  out.r = static_cast<uint8_t>(std::clamp(r * scale, 0.0, 255.0));
  out.g = static_cast<uint8_t>(std::clamp(g * scale, 0.0, 255.0));
  out.b = static_cast<uint8_t>(std::clamp(b * scale, 0.0, 255.0));
  out.exponent = static_cast<int8_t>(std::clamp(exp_val, -128, 127));
  return out;
}

std::vector<PointLight> parse_lights_from_entities(const std::string &ent_text) {
  std::vector<PointLight> lights;
  std::istringstream iss(ent_text);
  std::string line;
  bool in_ent = false;
  std::string cls;
  Vec3 orig{};
  double r = 255, g = 255, b = 255, intensity = 200;

  while (std::getline(iss, line)) {
    if (line == "{") {
      in_ent = true;
      cls.clear();
      orig = {};
      r = g = b = 255;
      intensity = 200;
    } else if (line == "}") {
      if (in_ent && (cls == "light" || cls == "light_spot" || cls == "light_environment")) {
        lights.push_back({orig, r, g, b, intensity});
      }
      in_ent = false;
    } else if (in_ent) {
      auto q1 = line.find('"');
      if (q1 == std::string::npos) continue;
      auto q2 = line.find('"', q1 + 1);
      auto q3 = line.find('"', q2 + 1);
      auto q4 = line.find('"', q3 + 1);
      if (q4 == std::string::npos) continue;
      std::string k = line.substr(q1 + 1, q2 - q1 - 1);
      std::string v = line.substr(q3 + 1, q4 - q3 - 1);
      if (k == "classname") cls = v;
      else if (k == "origin") {
        std::istringstream vs(v);
        vs >> orig.x >> orig.y >> orig.z;
      } else if (k == "_light") {
        std::istringstream vs(v);
        vs >> r >> g >> b >> intensity;
      }
    }
  }
  return lights;
}

}  // namespace

int main(int argc, char **argv) {
  std::string bsp_path;
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (!arg.empty() && arg[0] != '-') {
      bsp_path = arg;
    }
  }
  if (bsp_path.empty()) {
    std::cerr << "Usage: vrad [options] <map.bsp>\n";
    return 1;
  }

  std::filesystem::path p(bsp_path);
  if (p.extension() != ".bsp") p.replace_extension(".bsp");

  std::cout << "Valve Software - vrad (Hammer++ Linux Native)\n";
  std::cout << "Reading " << p.string() << "...\n";

  std::string err;
  BspFile bsp;
  if (!bsp.load(p.string(), &err)) {
    std::cerr << "Error loading BSP: " << err << "\n";
    return 1;
  }

  std::string ent_str(bsp.lumps[LUMP_ENTITIES].begin(), bsp.lumps[LUMP_ENTITIES].end());
  auto lights = parse_lights_from_entities(ent_str);
  auto faces = bsp.get_lump_vec<BspFace>(LUMP_FACES);
  auto planes = bsp.get_lump_vec<BspPlane>(LUMP_PLANES);
  auto verts = bsp.get_lump_vec<BspVertex>(LUMP_VERTEXES);
  auto edges = bsp.get_lump_vec<BspEdge>(LUMP_EDGES);
  auto surfedges = bsp.get_lump_vec<int32_t>(LUMP_SURFEDGES);

  std::vector<ColorRGBExp32> lightmap_data;

  for (auto &face : faces) {
    int w = face.lightmapTextureSizeInLuxels[0] + 1;
    int h = face.lightmapTextureSizeInLuxels[1] + 1;
    face.lightofs = static_cast<int32_t>(lightmap_data.size() * sizeof(ColorRGBExp32));

    // Face center & normal
    Vec3 center{};
    int vcount = 0;
    for (int i = 0; i < face.numedges; ++i) {
      int32_t se = surfedges[face.firstedge + i];
      uint16_t vi = (se >= 0) ? edges[se].v[0] : edges[-se].v[1];
      if (vi < verts.size()) {
        center += {verts[vi].point[0], verts[vi].point[1], verts[vi].point[2]};
        ++vcount;
      }
    }
    if (vcount > 0) center = center / static_cast<double>(vcount);
    Vec3 n{0, 0, 1};
    if (face.planenum < planes.size()) {
      n = {planes[face.planenum].normal[0], planes[face.planenum].normal[1],
           planes[face.planenum].normal[2]};
    }

    double lr = 0.08, lg = 0.08, lb = 0.09;  // base ambient bounce
    for (const auto &l : lights) {
      Vec3 d = l.origin - center;
      double dist = std::max(1.0, d.length());
      double ndotl = std::max(0.15, n.dot(d / dist));
      double atten = (l.intensity / 255.0) * (10000.0 / (dist * dist + 1000.0)) * ndotl;
      lr += (l.r / 255.0) * atten;
      lg += (l.g / 255.0) * atten;
      lb += (l.b / 255.0) * atten;
    }

    ColorRGBExp32 sample = encode_rgb_exp32(lr, lg, lb);
    for (int t = 0; t < w * h; ++t) {
      lightmap_data.push_back(sample);
    }
  }

  bsp.set_lump_vec(LUMP_FACES, faces);
  bsp.set_lump_vec(LUMP_LIGHTING, lightmap_data);

  if (!bsp.save(p.string(), &err)) {
    std::cerr << "Error writing BSP: " << err << "\n";
    return 1;
  }

  std::cout << "Lit " << faces.size() << " face(s) using " << lights.size() << " light(s) ("
            << lightmap_data.size() << " luxels) -> " << p.string() << "\n";
  return 0;
}
