#include "source_core/assets.hpp"

#include <algorithm>
#include <cctype>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>

namespace source_core {

namespace {

std::string normalize_rel_path(std::string p) {
  std::replace(p.begin(), p.end(), '\\', '/');
  std::transform(p.begin(), p.end(), p.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  while (!p.empty() && p.front() == '/') p.erase(p.begin());
  return p;
}

template <typename T>
bool read_pod(const uint8_t *data, size_t size, size_t offset, T &out) {
  if (offset + sizeof(T) > size) return false;
  std::memcpy(&out, data + offset, sizeof(T));
  return true;
}

std::string read_cstr(std::ifstream &ifs) {
  std::string s;
  char c = 0;
  while (ifs.get(c) && c != '\0') {
    s.push_back(c);
  }
  return s;
}

void unpack_rgb565(uint16_t c, uint8_t &r, uint8_t &g, uint8_t &b) {
  r = static_cast<uint8_t>(((c >> 11) & 31) * 255 / 31);
  g = static_cast<uint8_t>(((c >> 5) & 63) * 255 / 63);
  b = static_cast<uint8_t>((c & 31) * 255 / 31);
}

void decode_dxt_color_block(const uint8_t *blk, uint8_t out_rgba[16][4], bool dxt1_alpha) {
  uint16_t c0 = static_cast<uint16_t>(blk[0] | (blk[1] << 8));
  uint16_t c1 = static_cast<uint16_t>(blk[2] | (blk[3] << 8));
  uint8_t col[4][4];
  unpack_rgb565(c0, col[0][0], col[0][1], col[0][2]);
  col[0][3] = 255;
  unpack_rgb565(c1, col[1][0], col[1][1], col[1][2]);
  col[1][3] = 255;

  if (!dxt1_alpha || c0 > c1) {
    for (int i = 0; i < 3; ++i) {
      col[2][i] = static_cast<uint8_t>((2 * col[0][i] + col[1][i]) / 3);
      col[3][i] = static_cast<uint8_t>((col[0][i] + 2 * col[1][i]) / 3);
    }
    col[2][3] = 255;
    col[3][3] = 255;
  } else {
    for (int i = 0; i < 3; ++i) {
      col[2][i] = static_cast<uint8_t>((col[0][i] + col[1][i]) / 2);
      col[3][i] = 0;
    }
    col[2][3] = 255;
    col[3][3] = 0;
  }

  uint32_t bits = static_cast<uint32_t>(blk[4]) | (static_cast<uint32_t>(blk[5]) << 8) |
                  (static_cast<uint32_t>(blk[6]) << 16) | (static_cast<uint32_t>(blk[7]) << 24);
  for (int i = 0; i < 16; ++i) {
    uint32_t idx = (bits >> (2 * i)) & 3;
    std::memcpy(out_rgba[i], col[idx], 4);
  }
}

void decode_dxt5_alpha_block(const uint8_t *blk, uint8_t out_rgba[16][4]) {
  uint8_t a[8];
  a[0] = blk[0];
  a[1] = blk[1];
  if (a[0] > a[1]) {
    for (int i = 1; i <= 6; ++i) {
      a[1 + i] = static_cast<uint8_t>(((7 - i) * a[0] + i * a[1]) / 7);
    }
  } else {
    for (int i = 1; i <= 4; ++i) {
      a[1 + i] = static_cast<uint8_t>(((5 - i) * a[0] + i * a[1]) / 5);
    }
    a[6] = 0;
    a[7] = 255;
  }
  uint64_t bits = 0;
  for (int i = 0; i < 6; ++i) {
    bits |= static_cast<uint64_t>(blk[2 + i]) << (8 * i);
  }
  for (int i = 0; i < 16; ++i) {
    out_rgba[i][3] = a[(bits >> (3 * i)) & 7];
  }
}

size_t vtf_mip_size(uint32_t w, uint32_t h, uint32_t fmt) {
  w = std::max(1u, w);
  h = std::max(1u, h);
  switch (fmt) {
    case 0:   // RGBA8888
    case 1:   // ABGR8888
    case 12:  // BGRA8888
    case 16:  // BGRX8888
      return static_cast<size_t>(w) * h * 4;
    case 2:   // RGB888
    case 3:   // BGR888
      return static_cast<size_t>(w) * h * 3;
    case 5:   // I8
      return static_cast<size_t>(w) * h;
    case 6:   // IA88
    case 11:  // UV88 (legacy)
    case 17:  // BGR565
    case 18:  // BGRX5551
    case 19:  // BGRA4444
    case 21:  // BGRA5551
    case 22:  // UV88 (Valve official)
      return static_cast<size_t>(w) * h * 2;
    case 13:  // DXT1
    case 20:  // DXT1_ONEBITALPHA
      return static_cast<size_t>((w + 3) / 4) * ((h + 3) / 4) * 8;
    case 14:  // DXT3
    case 15:  // DXT5
      return static_cast<size_t>((w + 3) / 4) * ((h + 3) / 4) * 16;
    default:
      return 0;
  }
}

}  // namespace

// ==================== VPK ====================

bool VpkArchive::open(const std::string &dir_vpk_path, std::string *err) {
  entries_.clear();
  std::ifstream ifs(dir_vpk_path, std::ios::binary);
  if (!ifs) {
    if (err) *err = "Cannot open VPK: " + dir_vpk_path;
    return false;
  }
  uint32_t sig = 0;
  ifs.read(reinterpret_cast<char *>(&sig), 4);
  if (sig != 0x55aa1234u) {
    if (err) *err = "Invalid VPK signature";
    return false;
  }
  ifs.read(reinterpret_cast<char *>(&version_), 4);
  ifs.read(reinterpret_cast<char *>(&tree_size_), 4);
  if (version_ == 1) {
    header_size_ = 12;
  } else if (version_ == 2) {
    uint32_t extra[4];
    ifs.read(reinterpret_cast<char *>(extra), 16);
    header_size_ = 28;
  } else {
    if (err) *err = "Unsupported VPK version: " + std::to_string(version_);
    return false;
  }

  // Derive base path for numbered archive files (strip "_dir.vpk")
  base_path_ = dir_vpk_path;
  auto pos = base_path_.rfind("_dir.vpk");
  if (pos != std::string::npos) {
    base_path_ = base_path_.substr(0, pos);
  }

  while (ifs) {
    std::string ext = read_cstr(ifs);
    if (ext.empty()) break;
    while (ifs) {
      std::string dir = read_cstr(ifs);
      if (dir.empty()) break;
      while (ifs) {
        std::string name = read_cstr(ifs);
        if (name.empty()) break;

        VpkEntry entry;
        uint16_t preload_bytes = 0;
        uint16_t terminator = 0;
        ifs.read(reinterpret_cast<char *>(&entry.crc), 4);
        ifs.read(reinterpret_cast<char *>(&preload_bytes), 2);
        ifs.read(reinterpret_cast<char *>(&entry.archive_index), 2);
        ifs.read(reinterpret_cast<char *>(&entry.entry_offset), 4);
        ifs.read(reinterpret_cast<char *>(&entry.entry_length), 4);
        ifs.read(reinterpret_cast<char *>(&terminator), 2);
        if (preload_bytes > 0) {
          entry.preload_bytes.resize(preload_bytes);
          ifs.read(reinterpret_cast<char *>(entry.preload_bytes.data()), preload_bytes);
        }

        std::string full;
        if (dir != " ") full += dir + "/";
        full += name;
        if (ext != " ") full += "." + ext;
        entries_[normalize_rel_path(full)] = std::move(entry);
      }
    }
  }
  return true;
}

bool VpkArchive::exists(const std::string &rel_path) const {
  return entries_.count(normalize_rel_path(rel_path)) > 0;
}

bool VpkArchive::read_file(const std::string &rel_path, std::vector<uint8_t> &out,
                           std::string *err) const {
  auto it = entries_.find(normalize_rel_path(rel_path));
  if (it == entries_.end()) return false;
  const VpkEntry &e = it->second;
  out = e.preload_bytes;
  if (e.entry_length == 0) return true;

  std::string archive_path;
  size_t offset = e.entry_offset;
  if (e.archive_index == 0x7fff) {
    archive_path = base_path_ + "_dir.vpk";
    offset += header_size_ + tree_size_;
  } else {
    char buf[16];
    std::snprintf(buf, sizeof(buf), "_%03u.vpk", static_cast<unsigned>(e.archive_index));
    archive_path = base_path_ + buf;
  }

  std::ifstream ifs(archive_path, std::ios::binary);
  if (!ifs) {
    if (err) *err = "Cannot open VPK data archive: " + archive_path;
    return false;
  }
  ifs.seekg(static_cast<std::streamoff>(offset));
  size_t prev = out.size();
  out.resize(prev + e.entry_length);
  ifs.read(reinterpret_cast<char *>(out.data() + prev), e.entry_length);
  return static_cast<bool>(ifs);
}

std::vector<std::string> VpkArchive::list_files(const std::string &prefix) const {
  std::string p = normalize_rel_path(prefix);
  std::vector<std::string> out;
  for (const auto &[k, _] : entries_) {
    if (p.empty() || k.rfind(p, 0) == 0) {
      out.push_back(k);
    }
  }
  std::sort(out.begin(), out.end());
  return out;
}

// ==================== VMT ====================

bool VmtMaterial::parse(const std::string &text, VmtMaterial &out) {
  out = VmtMaterial{};
  size_t pos = 0;
  auto skip = [&]() {
    while (pos < text.size()) {
      if (std::isspace(static_cast<unsigned char>(text[pos]))) {
        ++pos;
      } else if (text[pos] == '/' && pos + 1 < text.size() && text[pos + 1] == '/') {
        pos += 2;
        while (pos < text.size() && text[pos] != '\n') ++pos;
      } else {
        break;
      }
    }
  };
  auto next_tok = [&]() -> std::string {
    skip();
    if (pos >= text.size()) return {};
    if (text[pos] == '{' || text[pos] == '}') return std::string(1, text[pos++]);
    if (text[pos] == '"') {
      ++pos;
      std::string s;
      while (pos < text.size() && text[pos] != '"') s.push_back(text[pos++]);
      if (pos < text.size()) ++pos;
      return s;
    }
    std::string s;
    while (pos < text.size() && !std::isspace(static_cast<unsigned char>(text[pos])) &&
           text[pos] != '{' && text[pos] != '}' && text[pos] != '"') {
      s.push_back(text[pos++]);
    }
    return s;
  };

  out.shader = next_tok();
  if (out.shader.empty()) return false;
  if (next_tok() != "{") return false;

  int depth = 1;
  while (depth > 0) {
    std::string k = next_tok();
    if (k.empty()) break;
    if (k == "}") {
      --depth;
      continue;
    }
    if (k == "{") {
      ++depth;
      continue;
    }
    std::string v = next_tok();
    if (v == "{") {
      ++depth;
      continue;
    }
    if (depth == 1) {
      std::string kl = normalize_rel_path(k);
      out.params[kl] = v;
      if (kl == "$basetexture") out.basetexture = normalize_rel_path(v);
      else if (kl == "$basetexture2") out.basetexture2 = normalize_rel_path(v);
      else if (kl == "$bumpmap") out.bumpmap = normalize_rel_path(v);
      else if (kl == "%tooltexture") out.tooltexture = normalize_rel_path(v);
      else if (kl == "%keywords") out.keywords = v;
      else if (kl == "$translucent") out.translucent = (v == "1");
      else if (kl == "$alphatest") out.alphatest = (v == "1");
      else if (kl == "$nocull") out.nocull = (v == "1");
      else if (kl == "$selfillum") out.selfillum = (v == "1");
    }
  }
  return true;
}

// ==================== VTF ====================

bool VtfImage::decode(const std::vector<uint8_t> &bytes, VtfImage &out, std::string *err) {
  if (bytes.size() < 64 || std::memcmp(bytes.data(), "VTF\0", 4) != 0) {
    if (err) *err = "Invalid VTF header";
    return false;
  }
  const uint8_t *d = bytes.data();
  size_t n = bytes.size();

  uint32_t ver_maj = 0, ver_min = 0, header_size = 0, flags = 0;
  uint16_t width = 0, height = 0, frames = 1, depth = 1;
  uint32_t hi_fmt = 0, lo_fmt = 0;
  uint8_t mip_count = 1, lo_w = 0, lo_h = 0;

  read_pod(d, n, 4, ver_maj);
  read_pod(d, n, 8, ver_min);
  read_pod(d, n, 12, header_size);
  read_pod(d, n, 16, width);
  read_pod(d, n, 18, height);
  read_pod(d, n, 20, flags);
  read_pod(d, n, 24, frames);
  read_pod(d, n, 52, hi_fmt);
  read_pod(d, n, 56, mip_count);
  read_pod(d, n, 57, lo_fmt);
  read_pod(d, n, 61, lo_w);
  read_pod(d, n, 62, lo_h);
  if (ver_maj > 7 || (ver_maj == 7 && ver_min >= 2)) {
    read_pod(d, n, 63, depth);
  }
  depth = std::max<uint16_t>(1, depth);

  if (width == 0 || height == 0 || header_size > n) {
    if (err) *err = "Corrupt VTF dimensions";
    return false;
  }

  size_t data_offset = header_size;
  bool found_rsrc_offset = false;
  if (ver_maj > 7 || (ver_maj == 7 && ver_min >= 3)) {
    uint32_t num_resources = 0;
    read_pod(d, n, 76, num_resources);
    for (uint32_t r = 0; r < num_resources; ++r) {
      size_t roff = 80 + static_cast<size_t>(r) * 8;
      if (roff + 8 > n) break;
      if (d[roff] == 0x30 && d[roff + 1] == 0x00 && d[roff + 2] == 0x00) {
        uint32_t img_off = 0;
        read_pod(d, n, roff + 4, img_off);
        data_offset = img_off;
        found_rsrc_offset = true;
        break;
      }
    }
  }
  if (!found_rsrc_offset && lo_w > 0 && lo_h > 0 && lo_fmt != 0xFFFFFFFFu) {
    data_offset += vtf_mip_size(lo_w, lo_h, lo_fmt);
  }

  // VTF stores mipmaps smallest-to-largest; skip all smaller mips to reach mip 0
  uint32_t num_frames = std::max<uint32_t>(1, frames);
  uint32_t num_faces = (flags & 0x4000u) ? 6u : 1u;  // TEXTUREFLAGS_ENVMAP
  for (int m = static_cast<int>(mip_count) - 1; m >= 1; --m) {
    uint32_t mw = std::max(1u, static_cast<uint32_t>(width) >> m);
    uint32_t mh = std::max(1u, static_cast<uint32_t>(height) >> m);
    uint32_t md = std::max(1u, static_cast<uint32_t>(depth) >> m);
    data_offset += vtf_mip_size(mw, mh, hi_fmt) * num_frames * num_faces * md;
  }

  size_t mip0_sz = vtf_mip_size(width, height, hi_fmt);
  if (mip0_sz == 0 || data_offset + mip0_sz > n) {
    if (err) *err = "Unsupported VTF format or truncated mip0 (fmt=" + std::to_string(hi_fmt) + ")";
    return false;
  }

  out.width = width;
  out.height = height;
  out.format = hi_fmt;
  out.version_major = ver_maj;
  out.version_minor = ver_min;
  out.rgba.assign(static_cast<size_t>(width) * height * 4, 255);

  const uint8_t *src = d + data_offset;
  uint8_t *dst = out.rgba.data();
  size_t pixels = static_cast<size_t>(width) * height;

  switch (hi_fmt) {
    case 0:  // RGBA8888
      std::memcpy(dst, src, pixels * 4);
      break;
    case 1:  // ABGR8888
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = src[i * 4 + 3];
        dst[i * 4 + 1] = src[i * 4 + 2];
        dst[i * 4 + 2] = src[i * 4 + 1];
        dst[i * 4 + 3] = src[i * 4 + 0];
      }
      break;
    case 2:  // RGB888
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = src[i * 3 + 0];
        dst[i * 4 + 1] = src[i * 3 + 1];
        dst[i * 4 + 2] = src[i * 3 + 2];
        dst[i * 4 + 3] = 255;
      }
      break;
    case 3:  // BGR888
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = src[i * 3 + 2];
        dst[i * 4 + 1] = src[i * 3 + 1];
        dst[i * 4 + 2] = src[i * 3 + 0];
        dst[i * 4 + 3] = 255;
      }
      break;
    case 12:  // BGRA8888
    case 16:  // BGRX8888
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = src[i * 4 + 2];
        dst[i * 4 + 1] = src[i * 4 + 1];
        dst[i * 4 + 2] = src[i * 4 + 0];
        dst[i * 4 + 3] = (hi_fmt == 12) ? src[i * 4 + 3] : 255;
      }
      break;
    case 5:  // I8
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = dst[i * 4 + 1] = dst[i * 4 + 2] = src[i];
        dst[i * 4 + 3] = 255;
      }
      break;
    case 6:  // IA88
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = dst[i * 4 + 1] = dst[i * 4 + 2] = src[i * 2 + 0];
        dst[i * 4 + 3] = src[i * 2 + 1];
      }
      break;
    case 11:  // UV88
    case 22:  // UV88 (official)
      for (size_t i = 0; i < pixels; ++i) {
        dst[i * 4 + 0] = src[i * 2 + 0];
        dst[i * 4 + 1] = src[i * 2 + 1];
        dst[i * 4 + 2] = 128;
        dst[i * 4 + 3] = 255;
      }
      break;
    case 17:  // BGR565
      for (size_t i = 0; i < pixels; ++i) {
        uint16_t c = static_cast<uint16_t>(src[i * 2] | (src[i * 2 + 1] << 8));
        unpack_rgb565(c, dst[i * 4 + 0], dst[i * 4 + 1], dst[i * 4 + 2]);
        dst[i * 4 + 3] = 255;
      }
      break;
    case 19:  // BGRA4444
      for (size_t i = 0; i < pixels; ++i) {
        uint16_t c = static_cast<uint16_t>(src[i * 2] | (src[i * 2 + 1] << 8));
        dst[i * 4 + 2] = static_cast<uint8_t>((c & 0xF) * 17);
        dst[i * 4 + 1] = static_cast<uint8_t>(((c >> 4) & 0xF) * 17);
        dst[i * 4 + 0] = static_cast<uint8_t>(((c >> 8) & 0xF) * 17);
        dst[i * 4 + 3] = static_cast<uint8_t>(((c >> 12) & 0xF) * 17);
      }
      break;
    case 18:  // BGRX5551
    case 21:  // BGRA5551
      for (size_t i = 0; i < pixels; ++i) {
        uint16_t c = static_cast<uint16_t>(src[i * 2] | (src[i * 2 + 1] << 8));
        dst[i * 4 + 2] = static_cast<uint8_t>((c & 31) * 255 / 31);
        dst[i * 4 + 1] = static_cast<uint8_t>(((c >> 5) & 31) * 255 / 31);
        dst[i * 4 + 0] = static_cast<uint8_t>(((c >> 10) & 31) * 255 / 31);
        dst[i * 4 + 3] = (hi_fmt == 21) ? ((c >> 15) ? 255 : 0) : 255;
      }
      break;
    case 13:  // DXT1
    case 20:  // DXT1_ONEBITALPHA
    case 14:  // DXT3
    case 15:  // DXT5
    {
      uint32_t bw = (width + 3) / 4;
      uint32_t bh = (height + 3) / 4;
      size_t blk_sz = (hi_fmt == 13 || hi_fmt == 20) ? 8 : 16;
      for (uint32_t by = 0; by < bh; ++by) {
        for (uint32_t bx = 0; bx < bw; ++bx) {
          const uint8_t *blk = src + (by * bw + bx) * blk_sz;
          uint8_t px[16][4];
          if (hi_fmt == 13 || hi_fmt == 20) {
            decode_dxt_color_block(blk, px, true);
          } else if (hi_fmt == 14) {
            decode_dxt_color_block(blk + 8, px, false);
            for (int i = 0; i < 16; ++i) {
              uint8_t a4 = (blk[i / 2] >> ((i & 1) * 4)) & 0xF;
              px[i][3] = static_cast<uint8_t>(a4 * 17);
            }
          } else {
            decode_dxt_color_block(blk + 8, px, false);
            decode_dxt5_alpha_block(blk, px);
          }
          for (uint32_t py = 0; py < 4; ++py) {
            uint32_t y = by * 4 + py;
            if (y >= height) continue;
            for (uint32_t px_i = 0; px_i < 4; ++px_i) {
              uint32_t x = bx * 4 + px_i;
              if (x >= width) continue;
              std::memcpy(dst + (y * width + x) * 4, px[py * 4 + px_i], 4);
            }
          }
        }
      }
      break;
    }
    default:
      if (err) *err = "Unsupported VTF format";
      return false;
  }
  return true;
}

// ==================== MDL ====================

bool MdlModel::load_from_memory(const std::vector<uint8_t> &mdl_bytes,
                                const std::vector<uint8_t> &vvd_bytes,
                                const std::vector<uint8_t> &vtx_bytes, MdlModel &out,
                                std::string *err) {
  out = MdlModel{};
  if (mdl_bytes.size() < 240 || std::memcmp(mdl_bytes.data(), "IDST", 4) != 0) {
    if (err) *err = "Invalid MDL header (expected IDST)";
    return false;
  }
  const uint8_t *d = mdl_bytes.data();
  size_t n = mdl_bytes.size();

  int32_t ver = 0;
  read_pod(d, n, 4, ver);
  out.version = ver;

  char name_buf[65] = {};
  std::memcpy(name_buf, d + 12, 64);
  out.name = name_buf;

  float hull_min_f[3] = {}, hull_max_f[3] = {};
  read_pod(d, n, 104, hull_min_f);
  read_pod(d, n, 116, hull_max_f);
  out.hull_min = {hull_min_f[0], hull_min_f[1], hull_min_f[2]};
  out.hull_max = {hull_max_f[0], hull_max_f[1], hull_max_f[2]};

  // Read cdmaterials (texture search directories) at studiohdr_t offset 212/216
  int32_t num_cd = 0, cd_idx = 0;
  read_pod(d, n, 212, num_cd);
  read_pod(d, n, 216, cd_idx);
  if (num_cd > 0 && cd_idx > 0 &&
      static_cast<size_t>(cd_idx) + static_cast<size_t>(num_cd) * 4 <= n) {
    for (int32_t i = 0; i < num_cd; ++i) {
      int32_t dir_off = 0;
      read_pod(d, n, static_cast<size_t>(cd_idx) + static_cast<size_t>(i) * 4, dir_off);
      if (dir_off > 0 && static_cast<size_t>(dir_off) < n) {
        std::string dir_s(reinterpret_cast<const char *>(d + dir_off));
        dir_s = normalize_rel_path(dir_s);
        if (!dir_s.empty() && dir_s.back() != '/') dir_s.push_back('/');
        out.cd_dirs.push_back(std::move(dir_s));
      }
    }
  }

  int32_t num_textures = 0, texture_index = 0;
  read_pod(d, n, 204, num_textures);
  read_pod(d, n, 208, texture_index);
  if (num_textures > 0 && texture_index > 0 &&
      static_cast<size_t>(texture_index) + static_cast<size_t>(num_textures) * 64 <= n) {
    for (int32_t i = 0; i < num_textures; ++i) {
      size_t tex_off = static_cast<size_t>(texture_index) + static_cast<size_t>(i) * 64;
      int32_t name_off = 0;
      read_pod(d, n, tex_off, name_off);
      size_t abs_off = tex_off + static_cast<size_t>(name_off);
      if (abs_off < n) {
        std::string mat_name(reinterpret_cast<const char *>(d + abs_off));
        out.materials.push_back(std::move(mat_name));
      }
    }
  }

  // Parse VVD (IDSV) vertices with full LOD 0 vertexFileFixup_t support
  if (vvd_bytes.size() >= 64 && std::memcmp(vvd_bytes.data(), "IDSV", 4) == 0) {
    const uint8_t *vd = vvd_bytes.data();
    size_t vn = vvd_bytes.size();
    int32_t num_lod0 = 0, num_fixups = 0, fixup_off = 0, vert_off = 0;
    read_pod(vd, vn, 16, num_lod0);
    read_pod(vd, vn, 48, num_fixups);
    read_pod(vd, vn, 52, fixup_off);
    read_pod(vd, vn, 56, vert_off);

    auto read_vvd_vert = [&](int32_t src_idx, MdlVertex &mv) -> bool {
      if (src_idx < 0 || vert_off <= 0) return false;
      size_t o = static_cast<size_t>(vert_off) + static_cast<size_t>(src_idx) * 48;
      if (o + 48 > vn) return false;
      float pos[3], norm[3], uv[2];
      read_pod(vd, vn, o + 16, pos);
      read_pod(vd, vn, o + 28, norm);
      read_pod(vd, vn, o + 40, uv);
      mv = {{pos[0], pos[1], pos[2]}, {norm[0], norm[1], norm[2]}, {uv[0], uv[1]}};
      return true;
    };

    if (num_fixups > 0 && fixup_off > 0 &&
        static_cast<size_t>(fixup_off) + static_cast<size_t>(num_fixups) * 12 <= vn) {
      if (num_lod0 > 0) out.vertices.reserve(static_cast<size_t>(num_lod0));
      for (int32_t f = 0; f < num_fixups; ++f) {
        size_t fo = static_cast<size_t>(fixup_off) + static_cast<size_t>(f) * 12;
        int32_t f_lod = 0, f_src = 0, f_cnt = 0;
        read_pod(vd, vn, fo + 0, f_lod);
        read_pod(vd, vn, fo + 4, f_src);
        read_pod(vd, vn, fo + 8, f_cnt);
        if (f_lod >= 0 && f_cnt > 0) {
          for (int32_t k = 0; k < f_cnt; ++k) {
            MdlVertex mv{};
            if (read_vvd_vert(f_src + k, mv)) {
              out.vertices.push_back(mv);
            }
          }
        }
      }
    } else if (num_lod0 > 0 && vert_off > 0 &&
               static_cast<size_t>(vert_off) + static_cast<size_t>(num_lod0) * 48 <= vn) {
      out.vertices.reserve(static_cast<size_t>(num_lod0));
      for (int32_t i = 0; i < num_lod0; ++i) {
        MdlVertex mv{};
        if (read_vvd_vert(i, mv)) {
          out.vertices.push_back(mv);
        }
      }
    }
  }

  // Parse VTX (.dx90.vtx OptimizedModel v7) LOD 0 triangle indices (supports TRILIST + TRISTRIP + multi-material)
  if (vtx_bytes.size() >= 36 && !out.vertices.empty()) {
    const uint8_t *xd = vtx_bytes.data();
    size_t xn = vtx_bytes.size();
    int32_t vtx_ver = 0, num_bp = 0, bp_off = 0;
    read_pod(xd, xn, 0, vtx_ver);
    read_pod(xd, xn, 28, num_bp);
    read_pod(xd, xn, 32, bp_off);

    struct MdlMeshInfo {
      int32_t base_voff = 0;
      int32_t material_idx = 0;
    };
    // mdl_meshes[bp][model][mesh]
    std::vector<std::vector<std::vector<MdlMeshInfo>>> mdl_meshes;
    int32_t mdl_num_bp = 0, mdl_bp_off = 0;
    read_pod(d, n, 232, mdl_num_bp);
    read_pod(d, n, 236, mdl_bp_off);
    int32_t running_voff = 0;
    for (int32_t bp = 0; bp < mdl_num_bp; ++bp) {
      size_t bo = static_cast<size_t>(mdl_bp_off) + static_cast<size_t>(bp) * 16;
      if (bo + 16 > n) break;
      int32_t num_models = 0, model_idx = 0;
      read_pod(d, n, bo + 4, num_models);
      read_pod(d, n, bo + 12, model_idx);
      std::vector<std::vector<MdlMeshInfo>> bp_models;
      for (int32_t m = 0; m < num_models; ++m) {
        size_t mo = bo + static_cast<size_t>(model_idx) + static_cast<size_t>(m) * 148;
        if (mo + 148 > n) break;
        int32_t num_meshes = 0, mesh_idx = 0;
        read_pod(d, n, mo + 72, num_meshes);
        read_pod(d, n, mo + 76, mesh_idx);
        std::vector<MdlMeshInfo> model_meshes;
        for (int32_t ms = 0; ms < num_meshes; ++ms) {
          size_t mso = mo + static_cast<size_t>(mesh_idx) + static_cast<size_t>(ms) * 116;
          if (mso + 116 > n) break;
          int32_t mat_idx = 0, mv_num = 0, mv_off = 0;
          read_pod(d, n, mso + 0, mat_idx);
          read_pod(d, n, mso + 16, mv_num);
          read_pod(d, n, mso + 20, mv_off);
          model_meshes.push_back({running_voff + mv_off, mat_idx});
        }
        int32_t model_num_verts = 0;
        read_pod(d, n, mo + 80, model_num_verts);
        running_voff += model_num_verts;
        bp_models.push_back(std::move(model_meshes));
      }
      mdl_meshes.push_back(std::move(bp_models));
    }

    // MDL v49 (CS:GO / newer compilers) adds 8 bytes (numTopologyIndices + topologyOffset) to StripGroupHeader & StripHeader
    const size_t sg_stride = (out.version >= 49) ? 33 : 25;
    const size_t st_stride = (out.version >= 49) ? 35 : 27;

    if (vtx_ver == 7 && num_bp > 0 && bp_off > 0) {
      for (int32_t bp = 0; bp < num_bp; ++bp) {
        size_t bo = static_cast<size_t>(bp_off) + static_cast<size_t>(bp) * 8;
        if (bo + 8 > xn) break;
        int32_t num_models = 0, model_off = 0;
        read_pod(xd, xn, bo, num_models);
        read_pod(xd, xn, bo + 4, model_off);
        // Only emit default bodygroup submodel (m == 0) to match Hammer's default body=0 rendering
        int32_t emit_models = std::min<int32_t>(num_models, 1);
        for (int32_t m = 0; m < emit_models; ++m) {
          size_t mo = bo + static_cast<size_t>(model_off) + static_cast<size_t>(m) * 8;
          if (mo + 8 > xn) break;
          int32_t num_lods = 0, lod_off = 0;
          read_pod(xd, xn, mo, num_lods);
          read_pod(xd, xn, mo + 4, lod_off);
          if (num_lods <= 0) continue;
          // LOD 0
          size_t lo = mo + static_cast<size_t>(lod_off);
          if (lo + 12 > xn) continue;
          int32_t num_meshes = 0, mesh_off = 0;
          read_pod(xd, xn, lo, num_meshes);
          read_pod(xd, xn, lo + 4, mesh_off);
          for (int32_t ms = 0; ms < num_meshes; ++ms) {
            MdlMeshInfo minfo{};
            if (bp < static_cast<int32_t>(mdl_meshes.size()) &&
                m < static_cast<int32_t>(mdl_meshes[bp].size()) &&
                ms < static_cast<int32_t>(mdl_meshes[bp][m].size())) {
              minfo = mdl_meshes[bp][m][ms];
            }
            size_t mso = lo + static_cast<size_t>(mesh_off) + static_cast<size_t>(ms) * 9;
            if (mso + 9 > xn) break;
            int32_t num_sg = 0, sg_off = 0;
            read_pod(xd, xn, mso, num_sg);
            read_pod(xd, xn, mso + 4, sg_off);
            for (int32_t sg = 0; sg < num_sg; ++sg) {
              size_t sgo = mso + static_cast<size_t>(sg_off) + static_cast<size_t>(sg) * sg_stride;
              if (sgo + 25 > xn) break;
              int32_t sg_num_v = 0, sg_v_off = 0, sg_num_i = 0, sg_i_off = 0;
              int32_t sg_num_st = 0, sg_st_off = 0;
              read_pod(xd, xn, sgo + 0, sg_num_v);
              read_pod(xd, xn, sgo + 4, sg_v_off);
              read_pod(xd, xn, sgo + 8, sg_num_i);
              read_pod(xd, xn, sgo + 12, sg_i_off);
              read_pod(xd, xn, sgo + 16, sg_num_st);
              read_pod(xd, xn, sgo + 20, sg_st_off);
              size_t v_base = sgo + static_cast<size_t>(sg_v_off);
              size_t i_base = sgo + static_cast<size_t>(sg_i_off);
              if (sg_num_v <= 0 || sg_num_i < 3) continue;
              if (v_base + static_cast<size_t>(sg_num_v) * 9 > xn ||
                  i_base + static_cast<size_t>(sg_num_i) * 2 > xn) {
                continue;
              }

              auto resolve_vert = [&](uint16_t local_idx, uint32_t &out_v) -> bool {
                if (local_idx >= static_cast<uint16_t>(sg_num_v)) return false;
                uint16_t orig_id = 0;
                // Vertex_t: 3 bytes boneWeightIndex, 1 byte numBones, 2 bytes origMeshVertID (+4)
                read_pod(xd, xn, v_base + static_cast<size_t>(local_idx) * 9 + 4, orig_id);
                uint32_t fv = static_cast<uint32_t>(minfo.base_voff + orig_id);
                if (fv >= out.vertices.size()) return false;
                out_v = fv;
                return true;
              };

              auto emit_tri = [&](uint16_t a, uint16_t b, uint16_t c) {
                uint32_t va = 0, vb = 0, vc = 0;
                if (!resolve_vert(a, va) || !resolve_vert(b, vb) || !resolve_vert(c, vc)) return;
                if (va == vb || vb == vc || va == vc) return;
                // Reverse winding CW -> CCW for OpenGL/Blender
                out.indices.push_back(va);
                out.indices.push_back(vc);
                out.indices.push_back(vb);
                out.face_materials.push_back(minfo.material_idx);
              };

              bool parsed_strips = false;
              if (sg_num_st > 0 && sg_st_off > 0) {
                size_t st_base = sgo + static_cast<size_t>(sg_st_off);
                if (st_base + static_cast<size_t>(sg_num_st) * st_stride <= xn) {
                  parsed_strips = true;
                  for (int32_t st = 0; st < sg_num_st; ++st) {
                    size_t sto = st_base + static_cast<size_t>(st) * st_stride;
                    int32_t st_num_i = 0, st_i_off = 0;
                    uint8_t st_flags = 0;
                    read_pod(xd, xn, sto + 0, st_num_i);
                    read_pod(xd, xn, sto + 4, st_i_off);
                    read_pod(xd, xn, sto + 18, st_flags);
                    if (st_num_i < 3 || st_i_off < 0 || st_i_off + st_num_i > sg_num_i) continue;
                    if (st_flags & 0x02) {
                      // STRIP_IS_TRISTRIP
                      for (int32_t k = 0; k + 2 < st_num_i; ++k) {
                        uint16_t t0 = 0, t1 = 0, t2 = 0;
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k) * 2, t0);
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k + 1) * 2, t1);
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k + 2) * 2, t2);
                        if ((k & 1) == 0) {
                          emit_tri(t0, t1, t2);
                        } else {
                          emit_tri(t1, t0, t2);
                        }
                      }
                    } else {
                      // STRIP_IS_TRILIST (0x01)
                      for (int32_t k = 0; k + 2 < st_num_i; k += 3) {
                        uint16_t t0 = 0, t1 = 0, t2 = 0;
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k) * 2, t0);
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k + 1) * 2, t1);
                        read_pod(xd, xn, i_base + static_cast<size_t>(st_i_off + k + 2) * 2, t2);
                        emit_tri(t0, t1, t2);
                      }
                    }
                  }
                }
              }
              if (!parsed_strips) {
                for (int32_t k = 0; k + 2 < sg_num_i; k += 3) {
                  uint16_t t0 = 0, t1 = 0, t2 = 0;
                  read_pod(xd, xn, i_base + static_cast<size_t>(k) * 2, t0);
                  read_pod(xd, xn, i_base + static_cast<size_t>(k + 1) * 2, t1);
                  read_pod(xd, xn, i_base + static_cast<size_t>(k + 2) * 2, t2);
                  emit_tri(t0, t1, t2);
                }
              }
            }
          }
        }
      }
    }
  }

  // Non-static animated MDLs (e.g. prop_door_rotating, prop_dynamic) store .vvd vertices in
  // +Y-forward SMD space while hull_min/hull_max and entity angles are in +X-forward Source space.
  // If STUDIOHDR_FLAGS_STATIC_PROP (0x10) is NOT set and a ±90° Z rotation aligns vertices to hull,
  // rotate vertices & normals to match Source's hull/entity orientation.
  int32_t hdr_flags = 0;
  read_pod(d, n, 152, hdr_flags);
  if ((hdr_flags & 0x00000010) == 0 && !out.vertices.empty()) {
    double min_x = out.vertices[0].pos.x, max_x = min_x;
    double min_y = out.vertices[0].pos.y, max_y = min_y;
    for (const auto &v : out.vertices) {
      if (v.pos.x < min_x) min_x = v.pos.x;
      if (v.pos.x > max_x) max_x = v.pos.x;
      if (v.pos.y < min_y) min_y = v.pos.y;
      if (v.pos.y > max_y) max_y = v.pos.y;
    }
    double hx = out.hull_max.x - out.hull_min.x;
    double hy = out.hull_max.y - out.hull_min.y;
    double vx = max_x - min_x;
    double vy = max_y - min_y;
    if (hx > 1.0 && hy > 1.0 && std::abs(vx - vy) > 4.0) {
      double err_raw = std::abs(vx - hx) + std::abs(vy - hy);
      double err_rot = std::abs(vy - hx) + std::abs(vx - hy);
      if (err_rot + 4.0 < err_raw) {
        double err_p90 = std::abs(-max_y - out.hull_min.x) + std::abs(-min_y - out.hull_max.x) +
                         std::abs(min_x - out.hull_min.y) + std::abs(max_x - out.hull_max.y);
        double err_m90 = std::abs(min_y - out.hull_min.x) + std::abs(max_y - out.hull_max.x) +
                         std::abs(-max_x - out.hull_min.y) + std::abs(-min_x - out.hull_max.y);
        bool plus90 = (err_p90 <= err_m90);
        for (auto &v : out.vertices) {
          double ox = v.pos.x, oy = v.pos.y;
          double nx = v.normal.x, ny = v.normal.y;
          if (plus90) {
            v.pos.x = -oy;
            v.pos.y = ox;
            v.normal.x = -ny;
            v.normal.y = nx;
          } else {
            v.pos.x = oy;
            v.pos.y = -ox;
            v.normal.x = ny;
            v.normal.y = -nx;
          }
        }
      }
    }
  }

  return true;
}

// ==================== PCF ====================

bool PcfFile::parse(const std::vector<uint8_t> &bytes, PcfFile &out, std::string *err) {
  out = PcfFile{};
  if (bytes.size() < 20 || std::memcmp(bytes.data(), "<!-- dmx encoding ", 18) != 0) {
    if (err) *err = "Invalid PCF/DMX header";
    return false;
  }
  auto nl = std::find(bytes.begin(), bytes.end(), '\n');
  out.format_header.assign(bytes.begin(), nl);
  return true;
}

// ==================== GMA (Garry's Mod Addon) ====================

bool GmaArchive::open(const std::string &gma_path, std::string *err) {
  entries_.clear();
  path_ = gma_path;
  std::ifstream ifs(gma_path, std::ios::binary);
  if (!ifs) {
    if (err) *err = "Cannot open GMA: " + gma_path;
    return false;
  }
  char magic[4] = {};
  ifs.read(magic, 4);
  if (std::memcmp(magic, "GMAD", 4) != 0) {
    if (err) *err = "Invalid GMA magic";
    return false;
  }
  uint8_t ver = 0;
  ifs.read(reinterpret_cast<char *>(&ver), 1);
  ifs.seekg(16, std::ios::cur);  // steamid (8) + timestamp (8)
  if (ver > 1) {
    // Required content list (null-terminated strings ending with empty string)
    while (ifs) {
      std::string rc = read_cstr(ifs);
      if (rc.empty()) break;
    }
  }
  (void)read_cstr(ifs);  // addon name
  (void)read_cstr(ifs);  // addon desc
  (void)read_cstr(ifs);  // addon author
  int32_t addon_ver = 0;
  ifs.read(reinterpret_cast<char *>(&addon_ver), 4);

  struct RawEntry {
    std::string name;
    uint64_t size = 0;
  };
  std::vector<RawEntry> raw;
  while (ifs) {
    uint32_t fnum = 0;
    ifs.read(reinterpret_cast<char *>(&fnum), 4);
    if (!ifs || fnum == 0) break;
    std::string fname = read_cstr(ifs);
    int64_t fsize = 0;
    uint32_t crc = 0;
    ifs.read(reinterpret_cast<char *>(&fsize), 8);
    ifs.read(reinterpret_cast<char *>(&crc), 4);
    if (fsize >= 0) {
      raw.push_back({normalize_rel_path(fname), static_cast<uint64_t>(fsize)});
    }
  }

  uint64_t cur_off = static_cast<uint64_t>(ifs.tellg());
  for (const auto &r : raw) {
    entries_[r.name] = {cur_off, r.size};
    cur_off += r.size;
  }
  return true;
}

bool GmaArchive::exists(const std::string &rel_path) const {
  return entries_.count(normalize_rel_path(rel_path)) > 0;
}

bool GmaArchive::read_file(const std::string &rel_path, std::vector<uint8_t> &out) const {
  auto it = entries_.find(normalize_rel_path(rel_path));
  if (it == entries_.end()) return false;
  std::ifstream ifs(path_, std::ios::binary);
  if (!ifs) return false;
  ifs.seekg(static_cast<std::streamoff>(it->second.offset));
  out.resize(static_cast<size_t>(it->second.size));
  ifs.read(reinterpret_cast<char *>(out.data()), static_cast<std::streamsize>(it->second.size));
  return static_cast<bool>(ifs);
}

// ==================== AssetManager ====================

namespace {

bool resolve_case_insensitive(const std::filesystem::path &base, const std::string &rel_norm,
                              std::filesystem::path &out) {
  std::filesystem::path direct = base / rel_norm;
  if (std::filesystem::exists(direct)) {
    out = direct;
    return true;
  }
  std::filesystem::path cur = base;
  std::istringstream iss(rel_norm);
  std::string seg;
  while (std::getline(iss, seg, '/')) {
    if (seg.empty()) continue;
    std::filesystem::path next = cur / seg;
    if (std::filesystem::exists(next)) {
      cur = next;
      continue;
    }
    bool found = false;
    std::error_code ec;
    for (const auto &entry : std::filesystem::directory_iterator(cur, ec)) {
      if (normalize_rel_path(entry.path().filename().string()) == seg) {
        cur = entry.path();
        found = true;
        break;
      }
    }
    if (!found) return false;
  }
  out = cur;
  return std::filesystem::exists(out);
}

}  // namespace

void AssetManager::add_search_dir(const std::string &dir_path) {
  search_dirs_.push_back(dir_path);
}

bool AssetManager::add_vpk(const std::string &dir_vpk_path, std::string *err) {
  VpkArchive vpk;
  if (!vpk.open(dir_vpk_path, err)) return false;
  vpks_.push_back(std::move(vpk));
  return true;
}

bool AssetManager::add_gma(const std::string &gma_path, std::string *err) {
  GmaArchive gma;
  if (!gma.open(gma_path, err)) return false;
  gmas_.push_back(std::move(gma));
  return true;
}

bool AssetManager::read_bytes(const std::string &rel_path, std::vector<uint8_t> &out) const {
  std::string norm = normalize_rel_path(rel_path);
  for (const auto &dir : search_dirs_) {
    std::filesystem::path full;
    if (resolve_case_insensitive(dir, norm, full)) {
      std::ifstream ifs(full, std::ios::binary);
      if (ifs) {
        out.assign(std::istreambuf_iterator<char>(ifs), std::istreambuf_iterator<char>());
        return true;
      }
    }
  }
  for (const auto &gma : gmas_) {
    if (gma.read_file(norm, out)) return true;
  }
  for (const auto &vpk : vpks_) {
    if (vpk.read_file(norm, out)) return true;
  }
  return false;
}

bool AssetManager::load_vmt(const std::string &material_name, VmtMaterial &out) const {
  std::string path = normalize_rel_path(material_name);
  if (path.rfind("materials/", 0) != 0) path = "materials/" + path;
  if (path.size() < 4 || path.substr(path.size() - 4) != ".vmt") path += ".vmt";
  std::vector<uint8_t> bytes;
  if (!read_bytes(path, bytes)) return false;
  std::string text(bytes.begin(), bytes.end());
  if (!VmtMaterial::parse(text, out)) return false;

  // Handle "Patch" { "include" "materials/..." } VMT indirection
  if (out.basetexture.empty()) {
    auto it = out.params.find("include");
    if (it != out.params.end() && !it->second.empty()) {
      VmtMaterial base_vmt;
      if (load_vmt(it->second, base_vmt)) {
        if (!base_vmt.basetexture.empty()) out.basetexture = base_vmt.basetexture;
        if (out.bumpmap.empty() && !base_vmt.bumpmap.empty()) out.bumpmap = base_vmt.bumpmap;
      }
    }
  }
  return true;
}

bool AssetManager::load_vtf(const std::string &texture_name, VtfImage &out) const {
  std::string path = "materials/" + normalize_rel_path(texture_name);
  if (path.size() < 4 || path.substr(path.size() - 4) != ".vtf") path += ".vtf";
  std::vector<uint8_t> bytes;
  if (!read_bytes(path, bytes)) return false;
  return VtfImage::decode(bytes, out);
}

bool AssetManager::load_mdl(const std::string &model_path, MdlModel &out) const {
  std::string base = normalize_rel_path(model_path);
  if (base.size() > 4 && base.substr(base.size() - 4) == ".mdl") {
    base = base.substr(0, base.size() - 4);
  }
  std::vector<uint8_t> mdl, vvd, vtx;
  if (!read_bytes(base + ".mdl", mdl)) return false;
  read_bytes(base + ".vvd", vvd);
  if (!read_bytes(base + ".dx90.vtx", vtx)) {
    if (!read_bytes(base + ".dx80.vtx", vtx)) {
      read_bytes(base + ".sw.vtx", vtx);
    }
  }
  if (!MdlModel::load_from_memory(mdl, vvd, vtx, out)) return false;

  // Resolve each model material against ALL cd_dirs (preferring the first dir where .vmt exists)
  std::vector<uint8_t> probe;
  for (auto &mat_name : out.materials) {
    std::string norm = normalize_rel_path(mat_name);
    if (norm.find('/') != std::string::npos) {
      mat_name = norm;
      continue;
    }
    bool found = false;
    for (const auto &dir : out.cd_dirs) {
      std::string cand = dir + norm;
      if (read_bytes("materials/" + cand + ".vmt", probe)) {
        mat_name = cand;
        found = true;
        break;
      }
    }
    if (!found && !out.cd_dirs.empty()) {
      mat_name = out.cd_dirs[0] + norm;
    }
  }
  return true;
}

bool AssetManager::load_pcf(const std::string &pcf_path, PcfFile &out) const {
  std::vector<uint8_t> bytes;
  if (!read_bytes(pcf_path, bytes)) return false;
  return PcfFile::parse(bytes, out);
}

}  // namespace source_core
