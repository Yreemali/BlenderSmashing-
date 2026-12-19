#include "source_core/bsp.hpp"

#include <cstring>
#include <fstream>

namespace source_core {

bool BspFile::load(const std::string &path, std::string *err) {
  std::ifstream ifs(path, std::ios::binary);
  if (!ifs) {
    if (err) *err = "Cannot open BSP file: " + path;
    return false;
  }
  BspHeader hdr{};
  ifs.read(reinterpret_cast<char *>(&hdr), sizeof(hdr));
  if (!ifs || hdr.ident != kBspIdent) {
    if (err) *err = "Invalid BSP header (expected VBSP)";
    return false;
  }
  version = hdr.version;
  map_revision = hdr.mapRevision;

  for (size_t i = 0; i < kHeaderLumps; ++i) {
    lumps[i].clear();
    if (hdr.lumps[i].filelen > 0 && hdr.lumps[i].fileofs > 0) {
      lumps[i].resize(static_cast<size_t>(hdr.lumps[i].filelen));
      ifs.seekg(hdr.lumps[i].fileofs);
      ifs.read(reinterpret_cast<char *>(lumps[i].data()), hdr.lumps[i].filelen);
    }
  }
  return true;
}

bool BspFile::save(const std::string &path, std::string *err) const {
  std::ofstream ofs(path, std::ios::binary | std::ios::trunc);
  if (!ofs) {
    if (err) *err = "Cannot write BSP file: " + path;
    return false;
  }
  BspHeader hdr{};
  hdr.ident = kBspIdent;
  hdr.version = version;
  hdr.mapRevision = map_revision;

  int32_t offset = static_cast<int32_t>(sizeof(BspHeader));
  for (size_t i = 0; i < kHeaderLumps; ++i) {
    if (!lumps[i].empty()) {
      // 4-byte alignment per Valve VBSP spec
      offset = (offset + 3) & ~3;
      hdr.lumps[i].fileofs = offset;
      hdr.lumps[i].filelen = static_cast<int32_t>(lumps[i].size());
      // Source BSP v20: LUMP_LEAFS (32-byte dleaf_t) & LUMP_FACES / LUMP_LIGHTING use version 1
      hdr.lumps[i].version = (i == LUMP_LEAFS || i == LUMP_FACES || i == LUMP_LIGHTING) ? 1 : 0;
      offset += hdr.lumps[i].filelen;
    }
  }

  ofs.write(reinterpret_cast<const char *>(&hdr), sizeof(hdr));
  for (size_t i = 0; i < kHeaderLumps; ++i) {
    if (!lumps[i].empty()) {
      auto cur = static_cast<int32_t>(ofs.tellp());
      while (cur < hdr.lumps[i].fileofs) {
        char zero = 0;
        ofs.write(&zero, 1);
        ++cur;
      }
      ofs.write(reinterpret_cast<const char *>(lumps[i].data()),
                static_cast<std::streamsize>(lumps[i].size()));
    }
  }
  return static_cast<bool>(ofs);
}

}  // namespace source_core
