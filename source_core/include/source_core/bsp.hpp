#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace source_core {

constexpr uint32_t kBspIdent = 0x50534256u;  // "VBSP"
constexpr int32_t kBspVersion = 20;
constexpr size_t kHeaderLumps = 64;

enum BspLumpId : size_t {
  LUMP_ENTITIES = 0,
  LUMP_PLANES = 1,
  LUMP_TEXDATA = 2,
  LUMP_VERTEXES = 3,
  LUMP_VISIBILITY = 4,
  LUMP_NODES = 5,
  LUMP_TEXINFO = 6,
  LUMP_FACES = 7,
  LUMP_LIGHTING = 8,
  LUMP_LEAFS = 10,
  LUMP_EDGES = 12,
  LUMP_SURFEDGES = 13,
  LUMP_MODELS = 14,
  LUMP_LEAFFACES = 16,
  LUMP_LEAFBRUSHES = 17,
  LUMP_BRUSHES = 18,
  LUMP_BRUSHSIDES = 19,
  LUMP_AREAS = 20,
  LUMP_AREAPORTALS = 21,
  LUMP_DISPINFO = 26,
  LUMP_ORIGINALFACES = 27,
  LUMP_DISP_VERTS = 33,
  LUMP_TEXDATA_STRING_DATA = 43,
  LUMP_TEXDATA_STRING_TABLE = 44,
  LUMP_DISP_TRIS = 48
};

#pragma pack(push, 1)
struct BspLumpDirEntry {
  int32_t fileofs = 0;
  int32_t filelen = 0;
  int32_t version = 0;
  char fourCC[4] = {0, 0, 0, 0};
};

struct BspHeader {
  uint32_t ident = kBspIdent;
  int32_t version = kBspVersion;
  BspLumpDirEntry lumps[kHeaderLumps]{};
  int32_t mapRevision = 1;
};

struct BspPlane {
  float normal[3] = {0, 0, 1};
  float dist = 0;
  int32_t type = 0;
};

struct BspVertex {
  float point[3] = {0, 0, 0};
};

struct BspEdge {
  uint16_t v[2] = {0, 0};
};

struct BspTexInfo {
  float textureVecs[2][4] = {};
  float lightmapVecs[2][4] = {};
  int32_t flags = 0;
  int32_t texdata = 0;
};

struct BspTexData {
  float reflectivity[3] = {0.5f, 0.5f, 0.5f};
  int32_t nameStringTableID = 0;
  int32_t width = 512;
  int32_t height = 512;
  int32_t view_width = 512;
  int32_t view_height = 512;
};

struct BspFace {
  uint16_t planenum = 0;
  uint8_t side = 0;
  uint8_t onNode = 0;
  int32_t firstedge = 0;
  int16_t numedges = 0;
  int16_t texinfo = 0;
  int16_t dispinfo = -1;
  int16_t surfaceFogVolumeID = 0;
  uint8_t styles[4] = {0, 255, 255, 255};
  int32_t lightofs = -1;
  float area = 0.0f;
  int32_t lightmapTextureMinsInLuxels[2] = {0, 0};
  int32_t lightmapTextureSizeInLuxels[2] = {4, 4};
  int32_t origFace = -1;
  uint16_t numPrims = 0;
  uint16_t firstPrimID = 0;
  uint32_t smoothingGroups = 0;
};

struct BspNode {
  int32_t planenum = 0;
  int32_t children[2] = {-1, -2};
  int16_t mins[3] = {0, 0, 0};
  int16_t maxs[3] = {0, 0, 0};
  uint16_t firstface = 0;
  uint16_t numfaces = 0;
  int16_t area = 0;
  int16_t padding = 0;
};

struct BspLeaf {
  int32_t contents = 0;
  int16_t cluster = 0;
  int16_t area_flags = 0;
  int16_t mins[3] = {0, 0, 0};
  int16_t maxs[3] = {0, 0, 0};
  uint16_t firstleafface = 0;
  uint16_t numleaffaces = 0;
  uint16_t firstleafbrush = 0;
  uint16_t numleafbrushes = 0;
  int16_t leafWaterDataID = -1;
  int16_t padding = 0;
};

struct BspBrush {
  int32_t firstside = 0;
  int32_t numsides = 0;
  int32_t contents = 1;  // CONTENTS_SOLID
};

struct BspBrushSide {
  uint16_t planenum = 0;
  int16_t texinfo = 0;
  int16_t dispinfo = -1;
  int16_t bevel = 0;
};

struct BspArea {
  int32_t numareaportals = 0;
  int32_t firstareaportal = 0;
};

struct BspAreaPortal {
  uint16_t m_PortalKey = 0;
  uint16_t otherarea = 0;
  uint16_t m_FirstClipPortalVert = 0;
  uint16_t m_nClipPortalVerts = 0;
  int32_t planenum = 0;
};

struct BspModel {
  float mins[3] = {};
  float maxs[3] = {};
  float origin[3] = {};
  int32_t headnode = 0;
  int32_t firstface = 0;
  int32_t numfaces = 0;
};

struct ColorRGBExp32 {
  uint8_t r = 0;
  uint8_t g = 0;
  uint8_t b = 0;
  int8_t exponent = 0;
};
#pragma pack(pop)

struct BspFile {
  int32_t version = kBspVersion;
  int32_t map_revision = 1;
  std::array<std::vector<uint8_t>, kHeaderLumps> lumps;

  template <typename T>
  void set_lump_vec(BspLumpId id, const std::vector<T> &vec) {
    auto &dst = lumps[id];
    dst.resize(vec.size() * sizeof(T));
    if (!vec.empty()) {
      std::memcpy(dst.data(), vec.data(), dst.size());
    }
  }

  template <typename T>
  std::vector<T> get_lump_vec(BspLumpId id) const {
    const auto &src = lumps[id];
    size_t count = src.size() / sizeof(T);
    std::vector<T> out(count);
    if (count > 0) {
      std::memcpy(out.data(), src.data(), count * sizeof(T));
    }
    return out;
  }

  bool load(const std::string &path, std::string *err = nullptr);
  bool save(const std::string &path, std::string *err = nullptr) const;
};

}  // namespace source_core
