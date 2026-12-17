#include "source_core/assets.hpp"
#include "source_core/brush.hpp"
#include "source_core/bsp.hpp"
#include "source_core/check.hpp"
#include "source_core/disp.hpp"
#include "source_core/fgd.hpp"
#include "source_core/uv220.hpp"
#include "source_core/vmf.hpp"

#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iostream>
#include <string>

#define CHECK(cond)                                                                      \
  do {                                                                                   \
    if (!(cond)) {                                                                       \
      std::cerr << "CHECK FAILED at " << __FILE__ << ":" << __LINE__ << ": " #cond "\n"; \
      std::exit(1);                                                                      \
    }                                                                                    \
  } while (0)
#undef assert
#define assert(cond) CHECK(cond)

using namespace source_core;

namespace {

bool blocks_equal(const VmfBlock &a, const VmfBlock &b) {
  if (a.name != b.name) return false;
  if (a.properties.size() != b.properties.size()) return false;
  for (size_t i = 0; i < a.properties.size(); ++i) {
    if (a.properties[i].key != b.properties[i].key ||
        a.properties[i].value != b.properties[i].value) {
      return false;
    }
  }
  if (a.children.size() != b.children.size()) return false;
  for (size_t i = 0; i < a.children.size(); ++i) {
    if (!blocks_equal(a.children[i], b.children[i])) return false;
  }
  return true;
}

void test_vmf_round_trip_and_bsp_compile() {
  std::cout << "[TEST] VMF Round-Trip + vbsp/vvis/vrad pipeline...\n";
  std::filesystem::path fixture = std::filesystem::path(HAMMERPP_TEST_FIXTURE_DIR) / "hammerpp_sample.vmf";
  std::string err;
  VmfDocument doc1 = VmfDocument::load_file(fixture.string(), &err);
  assert(err.empty());
  assert(doc1.find_block("versioninfo") != nullptr);
  assert(doc1.find_block("visgroups") != nullptr);
  assert(doc1.find_block("viewsettings") != nullptr);
  assert(doc1.find_block("world") != nullptr);
  assert(doc1.find_block("cameras") != nullptr);
  assert(doc1.find_block("cordons") != nullptr);
  assert(doc1.find_block("hidden") != nullptr);

  // Verify duplicate I/O connections preserved
  auto ents = doc1.find_blocks("entity");
  assert(ents.size() == 3);
  const VmfBlock *conns = ents[2]->find_child("connections");
  assert(conns != nullptr);
  assert(conns->properties.size() == 2);
  assert(conns->properties[0].key == "OnStartTouch");
  assert(conns->properties[1].key == "OnStartTouch");

  // Save round-trip copy
  std::filesystem::path rt_vmf = std::filesystem::path(HAMMERPP_COMPILER_BIN_DIR) / "roundtrip_test.vmf";
  assert(doc1.save_file(rt_vmf.string(), &err));

  // Re-load and compare entire DOM tree
  VmfDocument doc2 = VmfDocument::load_file(rt_vmf.string(), &err);
  assert(err.empty());
  assert(doc1.blocks.size() == doc2.blocks.size());
  for (size_t i = 0; i < doc1.blocks.size(); ++i) {
    assert(blocks_equal(doc1.blocks[i], doc2.blocks[i]));
  }

  // Verify Check for Problems reports 0 errors on clean sealed map
  auto problems = check_vmf_for_problems(doc2);
  assert(problems.empty());

  // Verify displacement reconstruction from round-tripped VMF
  const VmfBlock *floor_solid_blk = doc2.find_block("world")->find_children("solid")[0];
  BrushSolid floor_solid;
  assert(BrushSolid::from_vmf(*floor_solid_blk, floor_solid, &err));
  assert(floor_solid.is_valid_convex());
  assert(floor_solid.sides[0].has_dispinfo);
  const VmfBlock *disp_blk = floor_solid_blk->find_children("side")[0]->find_child("dispinfo");
  Displacement disp;
  assert(Displacement::from_vmf(*disp_blk, disp, &err));
  assert(disp.power == 2 && disp.side_verts() == 5);
  assert(floor_solid.sides[0].winding.size() == 4);
  std::array<Vec3, 4> quad = {floor_solid.sides[0].winding.pts[0], floor_solid.sides[0].winding.pts[1],
                              floor_solid.sides[0].winding.pts[2], floor_solid.sides[0].winding.pts[3]};
  auto dverts = disp.build_vertices(quad, floor_solid.sides[0].plane.normal);
  assert(dverts.size() == 25);
  assert(std::abs(dverts[12].z - 16.0) < 1e-4);  // center vertex elevated by 16 units

  // Compile round-tripped VMF through native vbsp -> vvis -> vrad
  std::filesystem::path bin_dir(HAMMERPP_COMPILER_BIN_DIR);
  auto make_cmd = [&](const char *exe_name, const std::filesystem::path &arg_path) -> std::string {
#ifdef _WIN32
    auto exe = (bin_dir / (std::string(exe_name) + ".exe")).make_preferred().string();
    auto arg = std::filesystem::path(arg_path).make_preferred().string();
    // Windows cmd.exe /c strips outer quotes when both executable and arg are quoted
    return "\"\"" + exe + "\" \"" + arg + "\"\"";
#else
    return "\"" + (bin_dir / exe_name).string() + "\" \"" + arg_path.string() + "\"";
#endif
  };
  std::string cmd_vbsp = make_cmd("vbsp", rt_vmf);
  std::string cmd_vvis = make_cmd("vvis", rt_vmf);
  std::string cmd_vrad = make_cmd("vrad", rt_vmf);
  assert(std::system(cmd_vbsp.c_str()) == 0);
  assert(std::system(cmd_vvis.c_str()) == 0);
  assert(std::system(cmd_vrad.c_str()) == 0);

  // Verify no leak (.lin must not exist) and valid BSP v20 lumps
  std::filesystem::path rt_lin = rt_vmf;
  rt_lin.replace_extension(".lin");
  assert(!std::filesystem::exists(rt_lin));

  std::filesystem::path rt_bsp = rt_vmf;
  rt_bsp.replace_extension(".bsp");
  BspFile bsp;
  assert(bsp.load(rt_bsp.string(), &err));
  assert(bsp.version == kBspVersion);
  assert(!bsp.lumps[LUMP_ENTITIES].empty());
  assert(!bsp.lumps[LUMP_FACES].empty());
  assert(!bsp.lumps[LUMP_VERTEXES].empty());
  assert(!bsp.lumps[LUMP_VISIBILITY].empty());
  assert(!bsp.lumps[LUMP_LIGHTING].empty());

  // Leak detection test: remove a wall solid and verify vbsp writes .lin pointfile
  VmfDocument leaked_doc = doc2;
  auto *world_mut = leaked_doc.find_block_mut("world");
  world_mut->children.pop_back();  // remove south wall
  std::filesystem::path leak_vmf = bin_dir / "leaked_test.vmf";
  assert(leaked_doc.save_file(leak_vmf.string(), &err));
  std::string cmd_leak = make_cmd("vbsp", leak_vmf);
  assert(std::system(cmd_leak.c_str()) == 0);
  std::filesystem::path leak_lin = leak_vmf;
  leak_lin.replace_extension(".lin");
  assert(std::filesystem::exists(leak_lin));
  auto pts = load_pointfile(leak_lin.string(), &err);
  assert(pts.size() >= 2);
  std::cout << "  PASS (round-trip exact, BSP v20 valid, leak pointfile " << pts.size() << " pts)\n";
}

void test_brush_math_and_uv220() {
  std::cout << "[TEST] Brush Solid Math & Valve 220 UV...\n";
  BrushSolid box = BrushSolid::create_box({0, 0, 0}, {128, 128, 64});
  assert(box.is_valid_convex());
  assert(box.sides.size() == 6);
  for (const auto &s : box.sides) {
    assert(s.winding.size() == 4);
  }

  // Clip diagonally: keep x + y <= 128
  Plane diag = Plane::from_points({128, 0, 0}, {0, 128, 0}, {0, 128, 64});
  assert(box.clip_by_plane(diag));
  assert(box.is_valid_convex());
  assert(box.sides.size() == 5);  // triangular prism!

  // Valve 220 UV + Texture Lock test
  Valve220UV uv;
  uv.align_to_world({0, 0, 1});
  Vec2 uv0 = uv.compute_uv({64, 32, 0}, 256, 256);
  // With Texture Lock ON, translating by (+32, -16, 0) must keep UV identical at translated point
  uv.shift_for_translation({32, -16, 0}, true);
  Vec2 uv1 = uv.compute_uv({96, 16, 0}, 256, 256);
  assert(std::abs(uv0.x - uv1.x) < 1e-6);
  assert(std::abs(uv0.y - uv1.y) < 1e-6);

  // Justify Fit test
  std::vector<Vec3> quad = {{0, 0, 0}, {128, 0, 0}, {128, 128, 0}, {0, 128, 0}};
  uv.justify(quad, 256, 256, TextureJustify::Fit);
  Vec2 c_min = uv.compute_uv({0, 0, 0}, 256, 256);
  Vec2 c_max = uv.compute_uv({128, 128, 0}, 256, 256);
  assert(std::abs(c_min.x - 0.0) < 1e-5);
  assert(std::abs(c_max.x - 1.0) < 1e-5);
  std::cout << "  PASS\n";
}

void test_fgd_and_assets() {
  std::cout << "[TEST] FGD Parser & VMT/VTF Asset Loaders...\n";
  const char *fgd_src = R"(
@mapsize(-16384, 16384)
@BaseClass = Targetname [
  targetname(target_source) : "Name" : : "The name that other entities refer to this entity by."
  input Kill(void) : "Removes this entity from the world."
]
@PointClass base(Targetname) iconsprite("editor/light.vmt") color(255 255 0) size(-8 -8 -8, 8 8 8) = light : "An invisible omnidirectional lightsource." [
  _light(color255) : "Brightness" : "255 255 255 200"
  spawnflags(flags) = [
    1 : "Initially dark" : 0
  ]
  input TurnOn(void) : "Turn light on."
  output OnUser1(void) : "Fired in response to FireUser1."
]
)";
  FgdDatabase fgd;
  std::string err;
  assert(fgd.parse_string(fgd_src, "", &err));
  fgd.resolve_inheritance();
  const FgdClass *light = fgd.find_class("light");
  assert(light != nullptr);
  assert(light->icon_sprite == "editor/light.vmt");
  assert(light->properties.size() == 3);  // inherited targetname + _light + spawnflags
  assert(light->inputs.size() == 2);      // inherited Kill + TurnOn
  assert(light->outputs.size() == 1);

  // VMT parse
  VmtMaterial vmt;
  assert(VmtMaterial::parse("\"LightmappedGeneric\" { \"$basetexture\" \"dev/dev_measuregeneric01b\" \"%keywords\" \"dev\" \"$translucent\" \"1\" }", vmt));
  assert(vmt.basetexture == "dev/dev_measuregeneric01b");
  assert(vmt.translucent);

  // Synthetic 2x2 RGBA8888 VTF v7.2 decode
  std::vector<uint8_t> vtf_bytes(64 + 16, 0);
  std::memcpy(vtf_bytes.data(), "VTF\0", 4);
  uint32_t v7 = 7, v2 = 2, hsz = 64, fmt = 0;
  uint16_t w = 2, h = 2, frames = 1;
  uint8_t mips = 1;
  uint32_t no_lo = 0xFFFFFFFFu;
  std::memcpy(vtf_bytes.data() + 4, &v7, 4);
  std::memcpy(vtf_bytes.data() + 8, &v2, 4);
  std::memcpy(vtf_bytes.data() + 12, &hsz, 4);
  std::memcpy(vtf_bytes.data() + 16, &w, 2);
  std::memcpy(vtf_bytes.data() + 18, &h, 2);
  std::memcpy(vtf_bytes.data() + 24, &frames, 2);
  std::memcpy(vtf_bytes.data() + 52, &fmt, 4);
  vtf_bytes[56] = mips;
  std::memcpy(vtf_bytes.data() + 57, &no_lo, 4);
  vtf_bytes[64] = 255;
  vtf_bytes[65] = 128;
  vtf_bytes[66] = 64;
  vtf_bytes[67] = 255;

  VtfImage img;
  assert(VtfImage::decode(vtf_bytes, img, &err));
  assert(img.width == 2 && img.height == 2);
  assert(img.rgba[0] == 255 && img.rgba[1] == 128 && img.rgba[2] == 64 && img.rgba[3] == 255);
  std::cout << "  PASS\n";
}

}  // namespace

int main() {
  test_vmf_round_trip_and_bsp_compile();
  test_brush_math_and_uv220();
  test_fgd_and_assets();
  std::cout << "ALL STAGE 2 TESTS PASSED!\n";
  return 0;
}
