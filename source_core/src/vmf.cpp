#include "source_core/vmf.hpp"

#include <cctype>
#include <fstream>
#include <sstream>

namespace source_core {

std::optional<std::string> VmfBlock::get_property(const std::string &key) const {
  for (const auto &prop : properties) {
    if (prop.key == key) {
      return prop.value;
    }
  }
  return std::nullopt;
}

void VmfBlock::set_property(const std::string &key, const std::string &value) {
  for (auto &prop : properties) {
    if (prop.key == key) {
      prop.value = value;
      return;
    }
  }
  properties.push_back({key, value});
}

void VmfBlock::add_property(const std::string &key, const std::string &value) {
  properties.push_back({key, value});
}

std::vector<const VmfBlock *> VmfBlock::find_children(const std::string &block_name) const {
  std::vector<const VmfBlock *> out;
  for (const auto &ch : children) {
    if (ch.name == block_name) {
      out.push_back(&ch);
    }
  }
  return out;
}

std::vector<VmfBlock *> VmfBlock::find_children_mut(const std::string &block_name) {
  std::vector<VmfBlock *> out;
  for (auto &ch : children) {
    if (ch.name == block_name) {
      out.push_back(&ch);
    }
  }
  return out;
}

const VmfBlock *VmfBlock::find_child(const std::string &block_name) const {
  for (const auto &ch : children) {
    if (ch.name == block_name) {
      return &ch;
    }
  }
  return nullptr;
}

VmfBlock *VmfBlock::find_child_mut(const std::string &block_name) {
  for (auto &ch : children) {
    if (ch.name == block_name) {
      return &ch;
    }
  }
  return nullptr;
}

const VmfBlock *VmfDocument::find_block(const std::string &name) const {
  for (const auto &b : blocks) {
    if (b.name == name) {
      return &b;
    }
  }
  return nullptr;
}

VmfBlock *VmfDocument::find_block_mut(const std::string &name) {
  for (auto &b : blocks) {
    if (b.name == name) {
      return &b;
    }
  }
  return nullptr;
}

std::vector<const VmfBlock *> VmfDocument::find_blocks(const std::string &name) const {
  std::vector<const VmfBlock *> out;
  for (const auto &b : blocks) {
    if (b.name == name) {
      out.push_back(&b);
    }
  }
  return out;
}

namespace {

struct VmfLexer {
  const std::string &src;
  size_t pos = 0;
  int line = 1;

  void skip_ws_and_comments() {
    while (pos < src.size()) {
      unsigned char c = static_cast<unsigned char>(src[pos]);
      if (c == ' ' || c == '\t' || c == '\r') {
        ++pos;
      } else if (c == '\n') {
        ++pos;
        ++line;
      } else if (c == '/' && pos + 1 < src.size() && src[pos + 1] == '/') {
        pos += 2;
        while (pos < src.size() && src[pos] != '\n') {
          ++pos;
        }
      } else {
        break;
      }
    }
  }

  bool eof() {
    skip_ws_and_comments();
    return pos >= src.size();
  }

  char peek() {
    skip_ws_and_comments();
    return pos < src.size() ? src[pos] : '\0';
  }

  bool next_token(std::string &out, bool &was_quoted, std::string *err) {
    skip_ws_and_comments();
    out.clear();
    was_quoted = false;
    if (pos >= src.size()) {
      return false;
    }
    char c = src[pos];
    if (c == '{' || c == '}') {
      out.push_back(c);
      ++pos;
      return true;
    }
    if (c == '"') {
      was_quoted = true;
      ++pos;
      while (pos < src.size() && src[pos] != '"') {
        if (src[pos] == '\n') {
          ++line;
        }
        out.push_back(src[pos++]);
      }
      if (pos >= src.size()) {
        if (err) {
          *err = "Unterminated quoted string at line " + std::to_string(line);
        }
        return false;
      }
      ++pos;  // consume closing quote
      return true;
    }
    while (pos < src.size()) {
      char ch = src[pos];
      if (std::isspace(static_cast<unsigned char>(ch)) || ch == '{' || ch == '}' || ch == '"') {
        break;
      }
      out.push_back(ch);
      ++pos;
    }
    return true;
  }
};

bool parse_block_body(VmfLexer &lex, VmfBlock &block, std::string *err) {
  while (!lex.eof()) {
    char p = lex.peek();
    if (p == '}') {
      std::string tok;
      bool q = false;
      lex.next_token(tok, q, err);
      return true;
    }
    std::string key;
    bool key_quoted = false;
    if (!lex.next_token(key, key_quoted, err)) {
      if (err && err->empty()) {
        *err = "Unexpected EOF in block '" + block.name + "' at line " + std::to_string(lex.line);
      }
      return false;
    }
    if (lex.eof()) {
      if (err) {
        *err = "Unexpected EOF after token '" + key + "' at line " + std::to_string(lex.line);
      }
      return false;
    }
    if (lex.peek() == '{') {
      std::string brace;
      bool bq = false;
      lex.next_token(brace, bq, err);
      VmfBlock child;
      child.name = std::move(key);
      if (!parse_block_body(lex, child, err)) {
        return false;
      }
      block.children.push_back(std::move(child));
    } else {
      std::string val;
      bool val_quoted = false;
      if (!lex.next_token(val, val_quoted, err)) {
        if (err && err->empty()) {
          *err = "Missing value for key '" + key + "' at line " + std::to_string(lex.line);
        }
        return false;
      }
      block.properties.push_back({std::move(key), std::move(val)});
    }
  }
  if (err) {
    *err = "Unclosed block '" + block.name + "' at EOF";
  }
  return false;
}

void serialize_block(const VmfBlock &block, int indent, std::ostringstream &oss) {
  auto write_indent = [&](int n) {
    for (int i = 0; i < n; ++i) {
      oss << '\t';
    }
  };
  write_indent(indent);
  oss << block.name << '\n';
  write_indent(indent);
  oss << "{\n";
  for (const auto &prop : block.properties) {
    write_indent(indent + 1);
    oss << '"' << prop.key << "\" \"" << prop.value << "\"\n";
  }
  for (const auto &ch : block.children) {
    serialize_block(ch, indent + 1, oss);
  }
  write_indent(indent);
  oss << "}\n";
}

}  // namespace

VmfDocument VmfDocument::parse(const std::string &text, std::string *error_out) {
  VmfDocument doc;
  VmfLexer lex{text};
  while (!lex.eof()) {
    std::string name;
    bool quoted = false;
    if (!lex.next_token(name, quoted, error_out)) {
      return {};
    }
    if (lex.peek() != '{') {
      if (error_out) {
        *error_out = "Expected '{' after top-level block '" + name + "' at line " +
                     std::to_string(lex.line);
      }
      return {};
    }
    std::string brace;
    bool bq = false;
    lex.next_token(brace, bq, error_out);
    VmfBlock blk;
    blk.name = std::move(name);
    if (!parse_block_body(lex, blk, error_out)) {
      return {};
    }
    doc.blocks.push_back(std::move(blk));
  }
  return doc;
}

VmfDocument VmfDocument::load_file(const std::string &path, std::string *error_out) {
  std::ifstream ifs(path, std::ios::binary);
  if (!ifs) {
    if (error_out) {
      *error_out = "Failed to open VMF file: " + path;
    }
    return {};
  }
  std::ostringstream oss;
  oss << ifs.rdbuf();
  return parse(oss.str(), error_out);
}

std::string VmfDocument::serialize() const {
  std::ostringstream oss;
  for (const auto &blk : blocks) {
    serialize_block(blk, 0, oss);
  }
  return oss.str();
}

bool VmfDocument::save_file(const std::string &path, std::string *error_out) const {
  std::ofstream ofs(path, std::ios::binary | std::ios::trunc);
  if (!ofs) {
    if (error_out) {
      *error_out = "Failed to write VMF file: " + path;
    }
    return false;
  }
  std::string data = serialize();
  ofs.write(data.data(), static_cast<std::streamsize>(data.size()));
  if (!ofs) {
    if (error_out) {
      *error_out = "I/O error writing VMF file: " + path;
    }
    return false;
  }
  return true;
}

}  // namespace source_core
