#pragma once

#include "source_core/math.hpp"
#include "source_core/vmf.hpp"

#include <string>
#include <vector>

namespace source_core {

enum class MapErrorType {
  NoPlayerStart,
  SolidStructure,
  DuplicatePlanes,
  DuplicateFaceIDs,
  InvalidTexture,
  InvalidTextureAxes,
  EmptyEntity,
  BadConnection,
  MissingTarget,
  KillInputRaceCondition,
  MixedFaceDisplacement
};

struct MapProblem {
  MapErrorType type;
  int object_id = -1;
  std::string description;
  bool can_fix = false;
};

std::vector<MapProblem> check_vmf_for_problems(const VmfDocument &doc);
int fix_vmf_problems(VmfDocument &doc);

// Load Source .lin pointfile (leak path polyline)
std::vector<Vec3> load_pointfile(const std::string &path, std::string *err = nullptr);

}  // namespace source_core
