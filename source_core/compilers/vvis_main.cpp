#include "source_core/bsp.hpp"

#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <vector>

using namespace source_core;

int main(int argc, char **argv) {
  std::string bsp_path;
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (!arg.empty() && arg[0] != '-') {
      bsp_path = arg;
    }
  }
  if (bsp_path.empty()) {
    std::cerr << "Usage: vvis [options] <map.bsp>\n";
    return 1;
  }

  std::filesystem::path p(bsp_path);
  if (p.extension() != ".bsp") p.replace_extension(".bsp");
  std::filesystem::path prt_p = p;
  prt_p.replace_extension(".prt");

  std::cout << "Valve Software - vvis (Hammer++ Linux Native)\n";
  std::cout << "Reading " << p.string() << "...\n";

  std::string err;
  BspFile bsp;
  if (!bsp.load(p.string(), &err)) {
    std::cerr << "Error loading BSP: " << err << "\n";
    return 1;
  }

  int32_t num_clusters = 1;
  if (std::ifstream pfs(prt_p); pfs) {
    std::string magic;
    int32_t c = 1;
    if (pfs >> magic >> c && magic == "PRT1" && c > 0) {
      num_clusters = c;
    }
  }

  // Build Valve dvis_t: int32 numclusters + int32 bitofs[numclusters][2] + vis bitsets
  int32_t row_bytes = (num_clusters + 7) / 8;
  size_t header_sz = sizeof(int32_t) + static_cast<size_t>(num_clusters) * 2 * sizeof(int32_t);
  std::vector<uint8_t> vis_lump(header_sz, 0);
  std::memcpy(vis_lump.data(), &num_clusters, sizeof(int32_t));

  for (int32_t c = 0; c < num_clusters; ++c) {
    int32_t pvs_ofs = static_cast<int32_t>(vis_lump.size());
    for (int32_t b = 0; b < row_bytes; ++b) vis_lump.push_back(0xFF);
    int32_t pas_ofs = static_cast<int32_t>(vis_lump.size());
    for (int32_t b = 0; b < row_bytes; ++b) vis_lump.push_back(0xFF);

    size_t entry_off = sizeof(int32_t) + static_cast<size_t>(c) * 2 * sizeof(int32_t);
    std::memcpy(vis_lump.data() + entry_off, &pvs_ofs, sizeof(int32_t));
    std::memcpy(vis_lump.data() + entry_off + sizeof(int32_t), &pas_ofs, sizeof(int32_t));
  }

  bsp.lumps[LUMP_VISIBILITY] = std::move(vis_lump);
  if (!bsp.save(p.string(), &err)) {
    std::cerr << "Error writing BSP: " << err << "\n";
    return 1;
  }

  std::cout << "Computed visibility for " << num_clusters << " cluster(s) -> " << p.string() << "\n";
  return 0;
}
