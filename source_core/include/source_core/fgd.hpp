#pragma once

#include "source_core/math.hpp"

#include <string>
#include <unordered_map>
#include <vector>

namespace source_core {

struct FgdHelper {
  std::string name;  // studio, iconsprite, lightprop, sphere, cylinder, wirebox, line, color, size...
  std::vector<std::string> args;
};

struct FgdChoice {
  std::string value;
  std::string display_name;
};

struct FgdFlag {
  int bit = 0;
  std::string display_name;
  bool default_on = false;
};

struct FgdProperty {
  std::string name;
  std::string type;
  std::string display_name;
  std::string default_value;
  std::string description;
  bool readonly = false;
  std::vector<FgdChoice> choices;
  std::vector<FgdFlag> flags;
};

struct FgdIO {
  std::string name;
  std::string param_type;
  std::string description;
};

struct FgdClass {
  std::string kind;  // BaseClass, PointClass, SolidClass, NPCClass, KeyFrameClass, MoveClass, FilterClass
  std::string name;
  std::string description;
  std::vector<std::string> bases;
  std::vector<FgdHelper> helpers;
  std::vector<FgdProperty> properties;
  std::vector<FgdIO> inputs;
  std::vector<FgdIO> outputs;

  bool has_color = false;
  std::array<int, 3> color{220, 30, 220};
  bool has_size = false;
  Vec3 size_min{-8, -8, -8};
  Vec3 size_max{8, 8, 8};
  std::string studio_model;
  std::string icon_sprite;
};

struct FgdDatabase {
  int map_min = -16384;
  int map_max = 16384;
  std::unordered_map<std::string, FgdClass> classes;

  bool parse_string(const std::string &text, const std::string &base_dir = "",
                    std::string *error_out = nullptr);
  bool load_file(const std::string &path, std::string *error_out = nullptr);
  void resolve_inheritance();

  const FgdClass *find_class(const std::string &name) const;
};

}  // namespace source_core
