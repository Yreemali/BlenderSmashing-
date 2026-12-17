#pragma once

#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace source_core {

struct VmfProperty {
  std::string key;
  std::string value;
};

struct VmfBlock {
  std::string name;
  std::vector<VmfProperty> properties;
  std::vector<VmfBlock> children;

  std::optional<std::string> get_property(const std::string &key) const;
  void set_property(const std::string &key, const std::string &value);
  void add_property(const std::string &key, const std::string &value);
  std::vector<const VmfBlock *> find_children(const std::string &block_name) const;
  std::vector<VmfBlock *> find_children_mut(const std::string &block_name);
  const VmfBlock *find_child(const std::string &block_name) const;
  VmfBlock *find_child_mut(const std::string &block_name);
};

struct VmfDocument {
  std::vector<VmfBlock> blocks;

  const VmfBlock *find_block(const std::string &name) const;
  VmfBlock *find_block_mut(const std::string &name);
  std::vector<const VmfBlock *> find_blocks(const std::string &name) const;

  static VmfDocument parse(const std::string &text, std::string *error_out = nullptr);
  static VmfDocument load_file(const std::string &path, std::string *error_out = nullptr);

  std::string serialize() const;
  bool save_file(const std::string &path, std::string *error_out = nullptr) const;
};

}  // namespace source_core
