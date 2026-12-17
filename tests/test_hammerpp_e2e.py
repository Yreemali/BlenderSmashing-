"""End-to-End verification inside the compiled native `hammerpp` binary."""
import os
import sys
import bpy

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "hammerpp_sample.vmf")
OUT_VMF = os.path.join(ROOT, "build", "source_core", "e2e_hammerpp_edited.vmf")
OUT_BSP = os.path.join(ROOT, "build", "source_core", "e2e_hammerpp_edited.bsp")
OUT_LIN = os.path.join(ROOT, "build", "source_core", "e2e_hammerpp_edited.lin")


def main():
    # 1. Verify Hammer++ auto-bootstrapped cleanly on startup
    assert hasattr(bpy.context.scene, "hammerpp"), "hammerpp state not registered!"
    assert hasattr(bpy.types, "HAMMERPP_MT_file"), "Hammer++ File menu missing!"
    assert hasattr(bpy.types, "HAMMERPP_PT_maptools"), "Hammer++ MapTools panel missing!"
    assert hasattr(bpy.types, "HAMMERPP_PT_filter_control"), "Hammer++ Filter Control missing!"
    assert hasattr(bpy.types, "HAMMERPP_PT_texture_group"), "Hammer++ Texture Group missing!"
    assert hasattr(bpy.types, "HAMMERPP_PT_new_objects"), "Hammer++ New Objects missing!"

    import hammerpp_app
    assert hammerpp_app.source_core is not None, "_source_core C++20 module failed to import!"

    # 2. Load real Hammer++ VMF into Hammer++ scene
    res = bpy.ops.hammerpp.open_vmf(filepath=FIXTURE)
    assert res == {"FINISHED"}, f"open_vmf failed: {res}"
    assert len(bpy.context.scene.objects) >= 9, f"Expected >= 9 objects, got {len(bpy.context.scene.objects)}"

    # 3. Create new convex block brush, apply Valve 220 UV, clip diagonally, tie to func_detail
    res = bpy.ops.hammerpp.create_box_brush(size_x=64.0, size_y=64.0, size_z=32.0)
    assert res == {"FINISHED"}
    res = bpy.ops.hammerpp.face_edit_sheet(material="DEV/DEV_MEASUREWALL01A", scale_u=0.25, scale_v=0.25)
    assert res == {"FINISHED"}
    res = bpy.ops.hammerpp.clip_brush(axis="DIAG", keep_mode="BACK")
    assert res == {"FINISHED"}
    res = bpy.ops.hammerpp.tie_to_entity(classname="func_detail")
    assert res == {"FINISHED"}

    # 4. Run Check for Problems (Alt+P)
    res = bpy.ops.hammerpp.check_problems()
    assert res == {"FINISHED"}

    # 5. Save edited VMF and compile via F9 Run Map (vbsp -> vvis -> vrad)
    res = bpy.ops.hammerpp.save_vmf(filepath=OUT_VMF)
    assert res == {"FINISHED"}
    assert os.path.exists(OUT_VMF)

    res = bpy.ops.hammerpp.run_map(run_vbsp=True, run_vvis=True, run_vrad=True)
    assert res == {"FINISHED"}, f"run_map failed:\n{bpy.context.scene.hammerpp.last_compile_log}"
    assert os.path.exists(OUT_BSP), "Compiled .bsp not created!"
    assert not os.path.exists(OUT_LIN), "Unexpected leak (.lin created) on sealed map!"

    with open(OUT_BSP, "rb") as f:
        magic = f.read(4)
    assert magic == b"VBSP", f"Invalid BSP magic: {magic!r}"

    print("HAMMERPP E2E TEST PASSED!")
    print(bpy.context.scene.hammerpp.last_compile_log)


if __name__ == "__main__":
    main()
