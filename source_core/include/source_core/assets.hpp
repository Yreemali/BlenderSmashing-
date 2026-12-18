#pragma once

#include "source_core/math.hpp"

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace source_core {

// ---- VPK Archive ----
struct VpkEntry {
  uint32_t crc = 0;
  uint16_t archive_index = 0;
  uint32_t entry_offset = 0;
  uint32_t entry_length = 0;
  std::vector<uint8_t> preload_bytes;
};

class VpkArchive {
 public:
  bool open(const std::string &dir_vpk_path, std::string *err = nullptr);
  bool exists(const std::string &rel_path) const;
  bool read_file(const std::string &rel_path, std::vector<uint8_t> &out, std::string *err = nullptr) const;
  std::vector<std::string> list_files(const std::string &prefix = "") const;

 private:
  std::string base_path_;
  uint32_t version_ = 0;
  uint32_t tree_size_ = 0;
  uint32_t header_size_ = 0;
  std::unordered_map<std::string, VpkEntry> entries_;
};

// ---- GMA (Garry's Mod Addon) Archive ----
struct GmaEntry {
  uint64_t offset = 0;
  uint64_t size = 0;
};

class GmaArchive {
 public:
  bool open(const std::string &gma_path, std::string *err = nullptr);
  bool exists(const std::string &rel_path) const;
  bool read_file(const std::string &rel_path, std::vector<uint8_t> &out) const;

 private:
  std::string path_;
  std::unordered_map<std::string, GmaEntry> entries_;
};

// ---- VMT Material ----
struct VmtMaterial {
  std::string shader;
  std::string basetexture;
  std::string basetexture2;
  std::string bumpmap;
  std::string tooltexture;
  std::string keywords;
  bool translucent = false;
  bool alphatest = false;
  bool nocull = false;
  bool selfillum = false;
  std::unordered_map<std::string, std::string> params;

  static bool parse(const std::string &text, VmtMaterial &out);
};

// ---- VTF Texture ----
struct VtfImage {
  uint32_t width = 0;
  uint32_t height = 0;
  uint32_t format = 0;
  uint32_t version_major = 7;
  uint32_t version_minor = 2;
  // Decoded top-level mipmap in RGBA8888 (width * height * 4 bytes)
  std::vector<uint8_t> rgba;

  static bool decode(const std::vector<uint8_t> &bytes, VtfImage &out, std::string *err = nullptr);
};

// ---- MDL StudioModel ----
struct MdlVertex {
  Vec3 pos;
  Vec3 normal;
  Vec2 uv;
};

struct MdlModel {
  std::string name;
  int version = 0;
  Vec3 hull_min{};
  Vec3 hull_max{};
  std::vector<std::string> cd_dirs;
  std::vector<std::string> materials;
  std::vector<MdlVertex> vertices;
  std::vector<uint32_t> indices;
  std::vector<int32_t> face_materials;

  static bool load_from_memory(const std::vector<uint8_t> &mdl_bytes,
                               const std::vector<uint8_t> &vvd_bytes,
                               const std::vector<uint8_t> &vtx_bytes,
                               MdlModel &out, std::string *err = nullptr);
};

// ---- PCF Particle ----
struct PcfFile {
  std::string format_header;
  std::vector<std::string> system_names;

  static bool parse(const std::vector<uint8_t> &bytes, PcfFile &out, std::string *err = nullptr);
};

// ---- Unified Virtual Asset Manager ----
class AssetManager {
 public:
  void add_search_dir(const std::string &dir_path);
  bool add_vpk(const std::string &dir_vpk_path, std::string *err = nullptr);
  bool add_gma(const std::string &gma_path, std::string *err = nullptr);

  bool read_bytes(const std::string &rel_path, std::vector<uint8_t> &out) const;
  bool load_vmt(const std::string &material_name, VmtMaterial &out) const;
  bool load_vtf(const std::string &texture_name, VtfImage &out) const;
  bool load_mdl(const std::string &model_path, MdlModel &out) const;
  bool load_pcf(const std::string &pcf_path, PcfFile &out) const;

 private:
  std::vector<std::string> search_dirs_;
  std::vector<VpkArchive> vpks_;
  std::vector<GmaArchive> gmas_;
};

}  // namespace source_core
