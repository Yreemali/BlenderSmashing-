#include "source_core/fgd.hpp"

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <unordered_set>

namespace source_core {

namespace {

struct FgdLexer {
  const std::string &src;
  size_t pos = 0;

  void skip_ws() {
    while (pos < src.size()) {
      char c = src[pos];
      if (std::isspace(static_cast<unsigned char>(c))) {
        ++pos;
      } else if (c == '/' && pos + 1 < src.size() && src[pos + 1] == '/') {
        pos += 2;
        while (pos < src.size() && src[pos] != '\n') ++pos;
      } else {
        break;
      }
    }
  }

  bool eof() {
    skip_ws();
    return pos >= src.size();
  }

  char peek() {
    skip_ws();
    return pos < src.size() ? src[pos] : '\0';
  }

  std::string next_token() {
    skip_ws();
    if (pos >= src.size()) return {};
    char c = src[pos];
    if (c == '"') {
      ++pos;
      std::string out;
      while (pos < src.size() && src[pos] != '"') {
        if (src[pos] == '\\' && pos + 1 < src.size()) {
          char esc = src[++pos];
          if (esc == 'n') out.push_back('\n');
          else out.push_back(esc);
          ++pos;
        } else {
          out.push_back(src[pos++]);
        }
      }
      if (pos < src.size()) ++pos;
      // Handle FGD string concatenation with '+'
      skip_ws();
      while (pos < src.size() && src[pos] == '+') {
        ++pos;
        skip_ws();
        if (pos < src.size() && src[pos] == '"') {
          ++pos;
          while (pos < src.size() && src[pos] != '"') {
            out.push_back(src[pos++]);
          }
          if (pos < src.size()) ++pos;
          skip_ws();
        }
      }
      return out;
    }
    if (c == '(' || c == ')' || c == '[' || c == ']' || c == '=' || c == ':' || c == ',') {
      ++pos;
      return std::string(1, c);
    }
    std::string out;
    while (pos < src.size()) {
      char ch = src[pos];
      if (std::isspace(static_cast<unsigned char>(ch)) || ch == '(' || ch == ')' || ch == '[' ||
          ch == ']' || ch == '=' || ch == ':' || ch == ',' || ch == '"') {
        break;
      }
      out.push_back(ch);
      ++pos;
    }
    return out;
  }

  std::vector<std::string> read_paren_args() {
    std::vector<std::string> args;
    if (peek() != '(') return args;
    next_token();  // '('
    std::string cur;
    int depth = 1;
    while (!eof() && depth > 0) {
      std::string t = next_token();
      if (t == "(") {
        ++depth;
        if (!cur.empty()) cur += " ";
        cur += t;
      } else if (t == ")") {
        --depth;
        if (depth == 0) {
          if (!cur.empty()) args.push_back(cur);
          break;
        }
        cur += t;
      } else if (t == "," && depth == 1) {
        args.push_back(cur);
        cur.clear();
      } else {
        if (!cur.empty()) cur += " ";
        cur += t;
      }
    }
    return args;
  }
};

std::string to_lower(std::string s) {
  std::transform(s.begin(), s.end(), s.begin(),
                 [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
  return s;
}

void skip_bracket_block(FgdLexer &lex) {
  if (lex.peek() != '[') return;
  lex.next_token();
  int depth = 1;
  while (!lex.eof() && depth > 0) {
    std::string t = lex.next_token();
    if (t == "[") ++depth;
    else if (t == "]") --depth;
  }
}

}  // namespace

bool FgdDatabase::parse_string(const std::string &text, const std::string &base_dir,
                               std::string *error_out) {
  FgdLexer lex{text};
  while (!lex.eof()) {
    std::string tok = lex.next_token();
    if (tok.empty()) break;

    if (tok[0] != '@') {
      continue;
    }

    std::string directive = to_lower(tok);
    if (directive == "@include") {
      std::string inc = lex.next_token();
      if (!base_dir.empty() && !inc.empty()) {
        std::filesystem::path p = std::filesystem::path(base_dir) / inc;
        if (std::filesystem::exists(p)) {
          load_file(p.string(), error_out);
        }
      }
      continue;
    }
    if (directive == "@mapsize") {
      auto args = lex.read_paren_args();
      if (args.size() >= 2) {
        try {
          map_min = std::stoi(args[0]);
          map_max = std::stoi(args[1]);
        } catch (...) {
        }
      }
      continue;
    }
    if (directive == "@materialexclusion" || directive == "@autovisgroup") {
      if (directive == "@autovisgroup" && lex.peek() == '=') {
        lex.next_token();
        lex.next_token();  // group name
      }
      skip_bracket_block(lex);
      continue;
    }

    // Class definition: @PointClass ... = classname : "desc" [ ... ]
    FgdClass cls;
    cls.kind = tok.substr(1);

    // Read class attributes/helpers until '='
    while (!lex.eof() && lex.peek() != '=') {
      std::string hname = lex.next_token();
      FgdHelper helper;
      helper.name = hname;
      if (lex.peek() == '(') {
        helper.args = lex.read_paren_args();
      }
      std::string hl = to_lower(hname);
      if (hl == "base") {
        for (const auto &a : helper.args) {
          if (!a.empty()) cls.bases.push_back(a);
        }
      } else if (hl == "color" && !helper.args.empty()) {
        std::istringstream iss(helper.args[0]);
        int r = 220, g = 30, b = 220;
        if (iss >> r >> g >> b) {
          cls.has_color = true;
          cls.color = {r, g, b};
        }
      } else if (hl == "size" && helper.args.size() >= 2) {
        std::istringstream i1(helper.args[0]), i2(helper.args[1]);
        if ((i1 >> cls.size_min.x >> cls.size_min.y >> cls.size_min.z) &&
            (i2 >> cls.size_max.x >> cls.size_max.y >> cls.size_max.z)) {
          cls.has_size = true;
        }
      } else if (hl == "studio" && !helper.args.empty()) {
        cls.studio_model = helper.args[0];
      } else if (hl == "iconsprite" && !helper.args.empty()) {
        cls.icon_sprite = helper.args[0];
      }
      cls.helpers.push_back(std::move(helper));
    }

    if (lex.peek() == '=') {
      lex.next_token();  // '='
    }
    cls.name = lex.next_token();
    if (lex.peek() == ':') {
      lex.next_token();
      cls.description = lex.next_token();
    }

    if (lex.peek() == '[') {
      lex.next_token();  // '['
      while (!lex.eof() && lex.peek() != ']') {
        std::string item = lex.next_token();
        std::string il = to_lower(item);

        if (il == "input" || il == "output") {
          FgdIO io;
          io.name = lex.next_token();
          auto args = lex.read_paren_args();
          if (!args.empty()) io.param_type = args[0];
          if (lex.peek() == ':') {
            lex.next_token();
            io.description = lex.next_token();
          }
          if (il == "input") cls.inputs.push_back(std::move(io));
          else cls.outputs.push_back(std::move(io));
          continue;
        }

        // Property: name(type) [readonly] : "display" : default : "desc" [= [ ... ]]
        FgdProperty prop;
        prop.name = item;
        auto type_args = lex.read_paren_args();
        if (!type_args.empty()) prop.type = to_lower(type_args[0]);

        if (lex.peek() != ':' && lex.peek() != '=' && lex.peek() != ']') {
          std::string mod = to_lower(lex.next_token());
          if (mod == "readonly") prop.readonly = true;
        }
        if (lex.peek() == ':') {
          lex.next_token();
          prop.display_name = lex.next_token();
        }
        if (lex.peek() == ':') {
          lex.next_token();
          if (lex.peek() != ':' && lex.peek() != '=' && lex.peek() != ']') {
            prop.default_value = lex.next_token();
          }
        }
        if (lex.peek() == ':') {
          lex.next_token();
          if (lex.peek() != '=' && lex.peek() != ']') {
            prop.description = lex.next_token();
          }
        }
        if (lex.peek() == '=') {
          lex.next_token();  // '='
          if (lex.peek() == '[') {
            lex.next_token();  // '['
            while (!lex.eof() && lex.peek() != ']') {
              std::string val = lex.next_token();
              std::string label;
              bool def_on = false;
              if (lex.peek() == ':') {
                lex.next_token();
                label = lex.next_token();
              }
              if (lex.peek() == ':') {
                lex.next_token();
                std::string d = lex.next_token();
                def_on = (d == "1");
              }
              if (prop.type == "flags") {
                try {
                  prop.flags.push_back({std::stoi(val), label, def_on});
                } catch (...) {
                }
              } else {
                prop.choices.push_back({val, label});
              }
            }
            if (lex.peek() == ']') lex.next_token();
          }
        }
        cls.properties.push_back(std::move(prop));
      }
      if (lex.peek() == ']') lex.next_token();
    }

    if (!cls.name.empty()) {
      classes[cls.name] = std::move(cls);
    }
  }
  return true;
}

bool FgdDatabase::load_file(const std::string &path, std::string *error_out) {
  std::ifstream ifs(path);
  if (!ifs) {
    if (error_out) *error_out = "Failed to open FGD file: " + path;
    return false;
  }
  std::ostringstream oss;
  oss << ifs.rdbuf();
  std::string dir = std::filesystem::path(path).parent_path().string();
  return parse_string(oss.str(), dir, error_out);
}

void FgdDatabase::resolve_inheritance() {
  std::unordered_set<std::string> resolved;
  std::unordered_set<std::string> visiting;

  auto resolve_one = [&](auto &self, const std::string &name) -> void {
    if (resolved.count(name) || visiting.count(name)) return;
    auto it = classes.find(name);
    if (it == classes.end()) return;
    visiting.insert(name);

    FgdClass &cls = it->second;
    std::vector<FgdProperty> merged_props;
    std::vector<FgdIO> merged_inputs;
    std::vector<FgdIO> merged_outputs;
    std::vector<FgdHelper> merged_helpers;

    auto add_prop = [&](const FgdProperty &p) {
      for (auto &ex : merged_props) {
        if (ex.name == p.name) {
          ex = p;
          return;
        }
      }
      merged_props.push_back(p);
    };

    for (const auto &base_name : cls.bases) {
      self(self, base_name);
      auto bit = classes.find(base_name);
      if (bit == classes.end()) continue;
      const FgdClass &base = bit->second;
      for (const auto &p : base.properties) add_prop(p);
      for (const auto &in : base.inputs) merged_inputs.push_back(in);
      for (const auto &out : base.outputs) merged_outputs.push_back(out);
      for (const auto &h : base.helpers) merged_helpers.push_back(h);
      if (!cls.has_color && base.has_color) {
        cls.has_color = true;
        cls.color = base.color;
      }
      if (!cls.has_size && base.has_size) {
        cls.has_size = true;
        cls.size_min = base.size_min;
        cls.size_max = base.size_max;
      }
      if (cls.studio_model.empty() && !base.studio_model.empty()) {
        cls.studio_model = base.studio_model;
      }
      if (cls.icon_sprite.empty() && !base.icon_sprite.empty()) {
        cls.icon_sprite = base.icon_sprite;
      }
    }

    for (const auto &p : cls.properties) add_prop(p);
    for (const auto &in : cls.inputs) merged_inputs.push_back(in);
    for (const auto &out : cls.outputs) merged_outputs.push_back(out);
    for (const auto &h : cls.helpers) merged_helpers.push_back(h);

    cls.properties = std::move(merged_props);
    cls.inputs = std::move(merged_inputs);
    cls.outputs = std::move(merged_outputs);
    cls.helpers = std::move(merged_helpers);

    visiting.erase(name);
    resolved.insert(name);
  };

  std::vector<std::string> names;
  names.reserve(classes.size());
  for (const auto &[k, _] : classes) names.push_back(k);
  for (const auto &n : names) resolve_one(resolve_one, n);
}

const FgdClass *FgdDatabase::find_class(const std::string &name) const {
  auto it = classes.find(name);
  return it != classes.end() ? &it->second : nullptr;
}

}  // namespace source_core
