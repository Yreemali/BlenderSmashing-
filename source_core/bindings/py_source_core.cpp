#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "source_core/assets.hpp"
#include "source_core/brush.hpp"
#include "source_core/bsp.hpp"
#include "source_core/check.hpp"
#include "source_core/disp.hpp"
#include "source_core/fgd.hpp"
#include "source_core/math.hpp"
#include "source_core/uv220.hpp"
#include "source_core/vmf.hpp"

namespace py = pybind11;
using namespace source_core;

PYBIND11_MODULE(_source_core, m) {
  m.doc() = "Native C++20 Source Engine core library for Hammer++ Linux";

  py::class_<Vec2>(m, "Vec2")
      .def(py::init<>())
      .def(py::init<double, double>())
      .def_readwrite("x", &Vec2::x)
      .def_readwrite("y", &Vec2::y);

  py::class_<Vec3>(m, "Vec3")
      .def(py::init<>())
      .def(py::init<double, double, double>())
      .def_readwrite("x", &Vec3::x)
      .def_readwrite("y", &Vec3::y)
      .def_readwrite("z", &Vec3::z)
      .def("dot", &Vec3::dot)
      .def("cross", &Vec3::cross)
      .def("length", &Vec3::length)
      .def("normalized", &Vec3::normalized);

  py::class_<Plane>(m, "Plane")
      .def(py::init<>())
      .def_readwrite("normal", &Plane::normal)
      .def_readwrite("dist", &Plane::dist)
      .def_readwrite("pts", &Plane::pts)
      .def_static("from_points", &Plane::from_points)
      .def("signed_distance", &Plane::signed_distance)
      .def("is_valid", &Plane::is_valid);

  py::class_<VmfProperty>(m, "VmfProperty")
      .def(py::init<>())
      .def_readwrite("key", &VmfProperty::key)
      .def_readwrite("value", &VmfProperty::value);

  py::class_<VmfBlock>(m, "VmfBlock")
      .def(py::init<>())
      .def_readwrite("name", &VmfBlock::name)
      .def_readwrite("properties", &VmfBlock::properties)
      .def_readwrite("children", &VmfBlock::children)
      .def("get_property", &VmfBlock::get_property)
      .def("set_property", &VmfBlock::set_property)
      .def("add_property", &VmfBlock::add_property);

  py::class_<VmfDocument>(m, "VmfDocument")
      .def(py::init<>())
      .def_readwrite("blocks", &VmfDocument::blocks)
      .def_static("parse", [](const std::string &text) {
        std::string err;
        auto doc = VmfDocument::parse(text, &err);
        if (!err.empty()) throw std::runtime_error(err);
        return doc;
      })
      .def_static("load_file", [](const std::string &path) {
        std::string err;
        auto doc = VmfDocument::load_file(path, &err);
        if (!err.empty()) throw std::runtime_error(err);
        return doc;
      })
      .def("serialize", &VmfDocument::serialize)
      .def("save_file", [](const VmfDocument &doc, const std::string &path) {
        std::string err;
        if (!doc.save_file(path, &err)) throw std::runtime_error(err);
        return true;
      });

  py::class_<TextureAxis>(m, "TextureAxis")
      .def(py::init<>())
      .def_readwrite("axis", &TextureAxis::axis)
      .def_readwrite("offset", &TextureAxis::offset)
      .def_readwrite("scale", &TextureAxis::scale)
      .def("format", &TextureAxis::format);

  py::enum_<TextureJustify>(m, "TextureJustify")
      .value("Fit", TextureJustify::Fit)
      .value("Left", TextureJustify::Left)
      .value("Right", TextureJustify::Right)
      .value("Top", TextureJustify::Top)
      .value("Bottom", TextureJustify::Bottom)
      .value("Center", TextureJustify::Center);

  py::class_<Valve220UV>(m, "Valve220UV")
      .def(py::init<>())
      .def_readwrite("uaxis", &Valve220UV::uaxis)
      .def_readwrite("vaxis", &Valve220UV::vaxis)
      .def_readwrite("rotation", &Valve220UV::rotation)
      .def_readwrite("lightmap_scale", &Valve220UV::lightmap_scale)
      .def_readwrite("smoothing_groups", &Valve220UV::smoothing_groups)
      .def("compute_uv", &Valve220UV::compute_uv)
      .def("align_to_world", &Valve220UV::align_to_world)
      .def("align_to_face", &Valve220UV::align_to_face)
      .def("apply_rotation", &Valve220UV::apply_rotation)
      .def("shift_for_translation", &Valve220UV::shift_for_translation)
      .def("scale_for_resize", &Valve220UV::scale_for_resize)
      .def("justify", &Valve220UV::justify)
      .def("is_valid", &Valve220UV::is_valid);

  py::class_<Winding>(m, "Winding")
      .def(py::init<>())
      .def_readwrite("pts", &Winding::pts)
      .def("area", &Winding::area)
      .def("center", &Winding::center);

  py::class_<BrushSide>(m, "BrushSide")
      .def(py::init<>())
      .def_readwrite("id", &BrushSide::id)
      .def_readwrite("plane", &BrushSide::plane)
      .def_readwrite("material", &BrushSide::material)
      .def_readwrite("uv", &BrushSide::uv)
      .def_readwrite("winding", &BrushSide::winding)
      .def_readwrite("has_dispinfo", &BrushSide::has_dispinfo);

  py::class_<BrushSolid>(m, "BrushSolid")
      .def(py::init<>())
      .def_readwrite("id", &BrushSolid::id)
      .def_readwrite("sides", &BrushSolid::sides)
      .def("build_windings", &BrushSolid::build_windings, py::arg("epsilon") = kOnEpsilon)
      .def("is_valid_convex", &BrushSolid::is_valid_convex)
      .def("clip_by_plane", &BrushSolid::clip_by_plane, py::arg("clip_plane"),
           py::arg("cap_material") = "TOOLS/TOOLSNODRAW")
      .def("snap_planes_to_grid", &BrushSolid::snap_planes_to_grid, py::arg("grid_size") = 1.0)
      .def_static("create_box", &BrushSolid::create_box, py::arg("mins"), py::arg("maxs"),
                  py::arg("material") = "DEV/DEV_MEASUREGENERIC01B", py::arg("solid_id") = 1,
                  py::arg("first_side_id") = 1)
      .def_static("from_vmf", [](const VmfBlock &blk) {
        BrushSolid out;
        std::string err;
        if (!BrushSolid::from_vmf(blk, out, &err)) throw std::runtime_error(err);
        return out;
      })
      .def("to_vmf", &BrushSolid::to_vmf);

  py::class_<Displacement>(m, "Displacement")
      .def(py::init<>())
      .def_readwrite("power", &Displacement::power)
      .def_readwrite("start_position", &Displacement::start_position)
      .def_readwrite("elevation", &Displacement::elevation)
      .def("init_flat", &Displacement::init_flat)
      .def("side_verts", &Displacement::side_verts)
      .def("build_vertices", &Displacement::build_vertices)
      .def_static("from_vmf", [](const VmfBlock &blk) {
        Displacement out;
        std::string err;
        if (!Displacement::from_vmf(blk, out, &err)) throw std::runtime_error(err);
        return out;
      })
      .def("to_vmf", &Displacement::to_vmf);

  py::enum_<MapErrorType>(m, "MapErrorType")
      .value("NoPlayerStart", MapErrorType::NoPlayerStart)
      .value("SolidStructure", MapErrorType::SolidStructure)
      .value("DuplicatePlanes", MapErrorType::DuplicatePlanes)
      .value("DuplicateFaceIDs", MapErrorType::DuplicateFaceIDs)
      .value("InvalidTexture", MapErrorType::InvalidTexture)
      .value("InvalidTextureAxes", MapErrorType::InvalidTextureAxes)
      .value("EmptyEntity", MapErrorType::EmptyEntity)
      .value("BadConnection", MapErrorType::BadConnection)
      .value("MissingTarget", MapErrorType::MissingTarget)
      .value("KillInputRaceCondition", MapErrorType::KillInputRaceCondition)
      .value("MixedFaceDisplacement", MapErrorType::MixedFaceDisplacement);

  py::class_<MapProblem>(m, "MapProblem")
      .def_readonly("type", &MapProblem::type)
      .def_readonly("object_id", &MapProblem::object_id)
      .def_readonly("description", &MapProblem::description)
      .def_readonly("can_fix", &MapProblem::can_fix);

  m.def("check_vmf_for_problems", &check_vmf_for_problems);
  m.def("fix_vmf_problems", &fix_vmf_problems);
  m.def("load_pointfile", [](const std::string &path) {
    std::string err;
    auto pts = load_pointfile(path, &err);
    if (!err.empty()) throw std::runtime_error(err);
    return pts;
  });

  py::class_<FgdProperty>(m, "FgdProperty")
      .def_readonly("name", &FgdProperty::name)
      .def_readonly("type", &FgdProperty::type)
      .def_readonly("display_name", &FgdProperty::display_name)
      .def_readonly("default_value", &FgdProperty::default_value)
      .def_readonly("description", &FgdProperty::description);

  py::class_<FgdIO>(m, "FgdIO")
      .def_readonly("name", &FgdIO::name)
      .def_readonly("param_type", &FgdIO::param_type)
      .def_readonly("description", &FgdIO::description);

  py::class_<FgdClass>(m, "FgdClass")
      .def_readonly("kind", &FgdClass::kind)
      .def_readonly("name", &FgdClass::name)
      .def_readonly("description", &FgdClass::description)
      .def_readonly("color", &FgdClass::color)
      .def_readonly("size_min", &FgdClass::size_min)
      .def_readonly("size_max", &FgdClass::size_max)
      .def_readonly("studio_model", &FgdClass::studio_model)
      .def_readonly("icon_sprite", &FgdClass::icon_sprite)
      .def_readonly("properties", &FgdClass::properties)
      .def_readonly("inputs", &FgdClass::inputs)
      .def_readonly("outputs", &FgdClass::outputs);

  py::class_<FgdDatabase>(m, "FgdDatabase")
      .def(py::init<>())
      .def("load_file", [](FgdDatabase &db, const std::string &path) {
        std::string err;
        if (!db.load_file(path, &err)) throw std::runtime_error(err);
        db.resolve_inheritance();
        return true;
      })
      .def("parse_string", [](FgdDatabase &db, const std::string &txt) {
        std::string err;
        if (!db.parse_string(txt, "", &err)) throw std::runtime_error(err);
        db.resolve_inheritance();
        return true;
      })
      .def("find_class", &FgdDatabase::find_class, py::return_value_policy::reference_internal)
      .def("class_names", [](const FgdDatabase &db) {
        std::vector<std::string> out;
        for (const auto &[k, _] : db.classes) out.push_back(k);
        return out;
      });

  py::class_<VmtMaterial>(m, "VmtMaterial")
      .def_readonly("shader", &VmtMaterial::shader)
      .def_readonly("basetexture", &VmtMaterial::basetexture)
      .def_readonly("basetexture2", &VmtMaterial::basetexture2)
      .def_readonly("tooltexture", &VmtMaterial::tooltexture)
      .def_readonly("bumpmap", &VmtMaterial::bumpmap)
      .def_readonly("keywords", &VmtMaterial::keywords)
      .def_readonly("translucent", &VmtMaterial::translucent)
      .def_readonly("alphatest", &VmtMaterial::alphatest)
      .def_readonly("nocull", &VmtMaterial::nocull);

  py::class_<VtfImage>(m, "VtfImage")
      .def_readonly("width", &VtfImage::width)
      .def_readonly("height", &VtfImage::height)
      .def_readonly("format", &VtfImage::format)
      .def("rgba_bytes", [](const VtfImage &img) {
        return py::bytes(reinterpret_cast<const char *>(img.rgba.data()), img.rgba.size());
      });

  py::class_<MdlVertex>(m, "MdlVertex")
      .def_readonly("pos", &MdlVertex::pos)
      .def_readonly("normal", &MdlVertex::normal)
      .def_readonly("uv", &MdlVertex::uv);

  py::class_<MdlModel>(m, "MdlModel")
      .def_readonly("name", &MdlModel::name)
      .def_readonly("version", &MdlModel::version)
      .def_readonly("hull_min", &MdlModel::hull_min)
      .def_readonly("hull_max", &MdlModel::hull_max)
      .def_readonly("materials", &MdlModel::materials)
      .def_readonly("vertices", &MdlModel::vertices)
      .def_readonly("indices", &MdlModel::indices)
      .def_readonly("face_materials", &MdlModel::face_materials);

  py::class_<AssetManager>(m, "AssetManager")
      .def(py::init<>())
      .def("add_search_dir", &AssetManager::add_search_dir)
      .def("add_vpk", [](AssetManager &am, const std::string &path) {
        std::string err;
        if (!am.add_vpk(path, &err)) throw std::runtime_error(err);
        return true;
      })
      .def("add_gma", [](AssetManager &am, const std::string &path) {
        std::string err;
        if (!am.add_gma(path, &err)) throw std::runtime_error(err);
        return true;
      })
      .def("load_vmt", [](const AssetManager &am, const std::string &mat) -> py::object {
        VmtMaterial out;
        if (!am.load_vmt(mat, out)) return py::none();
        return py::cast(out);
      })
      .def("load_vtf", [](const AssetManager &am, const std::string &tex) -> py::object {
        VtfImage out;
        if (!am.load_vtf(tex, out)) return py::none();
        return py::cast(out);
      })
      .def("load_mdl", [](const AssetManager &am, const std::string &mdl_path) -> py::object {
        MdlModel out;
        if (!am.load_mdl(mdl_path, out)) return py::none();
        return py::cast(out);
      });
}
