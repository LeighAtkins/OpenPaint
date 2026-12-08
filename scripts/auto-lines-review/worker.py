"""Preview-only streaming adapter around the deployed SofaLines predictor."""
import importlib.util
import os
import sys
import subprocess
import tempfile
from pathlib import Path

import modal

sys.path.insert(0, "/mnt/c/dataset_pipeline_seg/line_pipeline/v2_pipeline/modal_deploy")
from modal_sofa_lines import image, vol

app = modal.App("sofapaint-review-trace")
# The base image already has mounted model files. Stage the Linux wheel for
# its Python 3.11 interpreter before deployment, alongside those mounts.
scipy_root = Path("/app")
if modal.is_local():
    scipy_stage = tempfile.TemporaryDirectory(prefix="sofapaint-scipy-")
    scipy_root = Path(scipy_stage.name)
    subprocess.run([
        sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
        "--no-deps", "--no-compile", "--only-binary=:all:", "--platform", "manylinux2014_x86_64",
        "--python-version", "3.11", "--implementation", "cp", "--abi", "cp311",
        "--target", str(scipy_root), "scipy==1.15.3",
    ], check=True)
for package in ("scipy", "scipy.libs", "scipy-1.15.3.dist-info"):
    image = image.add_local_dir(scipy_root / package, remote_path=f"/app/{package}",
                                ignore=lambda p: "tests" in p.parts or "__pycache__" in p.parts)

# Deploy environment dependencies: fonttools==4.59.0 and defusedxml==0.7.1.
for package in ("fontTools","defusedxml"):
    package_path=Path(f"/app/{package}")
    if modal.is_local():
        module=importlib.util.find_spec(package)
        if not module or not module.origin:
            raise RuntimeError(f"Install the deployment dependency {package}")
        package_path=Path(module.origin).parent
    image=image.add_local_dir(package_path,remote_path=f"/app/{package}",
                              ignore=lambda p: p.is_file() and p.suffix!=".py")
image = image.add_local_file(Path(__file__).with_name("guide_fit.py"), remote_path="/app/guide_fit.py")

image = image.add_local_file(Path(__file__).with_name("cap_contact.py"), remote_path="/app/cap_contact.py")
image = image.add_local_file(Path(__file__).with_name("rolled_welt.py"), remote_path="/app/rolled_welt.py")
image = image.add_local_file(Path(__file__).with_name("rolled_waist.py"), remote_path="/app/rolled_waist.py")
image = image.add_local_file(Path(__file__).with_name("slab_arm.py"), remote_path="/app/slab_arm.py")
image = image.add_local_file(Path(__file__).with_name("seat_back_corners.py"), remote_path="/app/seat_back_corners.py")
image = image.add_local_file(Path(__file__).with_name("cap_family_back.py"), remote_path="/app/cap_family_back.py")
image = image.add_local_file(Path(__file__).with_name("cap_turns.py"), remote_path="/app/cap_turns.py")
image = image.add_local_file(Path(__file__).with_name("paired_piping.py"), remote_path="/app/paired_piping.py")
image = image.add_local_file(Path(__file__).with_name("back_center_seam.py"), remote_path="/app/back_center_seam.py")
image = image.add_local_file(Path(__file__).with_name("rolled_cap_corroboration.py"), remote_path="/app/rolled_cap_corroboration.py")
image = image.add_local_file(Path(__file__).with_name("rolled_cap_printed_contacts.py"), remote_path="/app/rolled_cap_printed_contacts.py")
for module in ("square_prompt_family.py", "square_prompt_tape.py", "square_cap_texture.py", "square_cap_owner.py", "square_material_contour.py", "square_crown_weave.py",
               "cushion_span_contact.py", "generic_hem.py", "rolled_cap_section.py"):
    image = image.add_local_file(Path(__file__).with_name(module), remote_path=f"/app/{module}")
image = image.add_local_file(Path(__file__).with_name("folded_hem.py"), remote_path="/app/folded_hem.py")
image = image.add_local_file(Path(__file__).with_name("attached_arm.py"), remote_path="/app/attached_arm.py")

image = image.add_local_file(Path(__file__).with_name("sloped_side.py"), remote_path="/app/sloped_side.py")
image = image.add_local_file(Path(__file__).with_name("sloped_front_contact.py"), remote_path="/app/sloped_front_contact.py")
image = image.add_local_file(Path(__file__).with_name("rounded_t_cushion.py"), remote_path="/app/rounded_t_cushion.py")

for module in ("trace_api.py", "front_arm_observations.py", "rolled_front_guide.py", "rolled_cap_bilateral.py", "rolled_cord_inspection.py", "short_back_side.py", "knife_edge.py", "l_chaise.py", "rounded_l_cushion.py", "cap_visibility.py", "stable_cap_material.py", "under_roll.py", "front_apron.py", "inner_arm.py", "front_backrest.py", "front_frame_rail.py", "front_width_contact.py", "cushion_outline.py", "box_cushion.py", "box_front_edge.py", "box_center_depth.py", "box_depth_station.py", "box_projective_corners.py", "box_opposite_edge.py", "box_gusset.py", "box_seed_thickness.py", "roll_tapes.py", "roll_outline.py", "paired_roll.py", "front_crown_contact.py", "front_crown_visibility.py", "rear_slice.py", "rear_height_lip.py", "rear_width_contact.py", "rear_hem_junction.py", "rear_rail.py", "rear_return_conflict.py", "square_crown.py", "square_hem_contact.py", "square_hem_refine.py", "square_end_support.py", "square_cap_wall.py", "square_cap_material.py", "square_apron_contact.py", "square_shoulder.py", "vector_cap.py", "vector_panel.py", "vector_faces.json", "compile_vector_faces.py"):
    image = image.add_local_file(Path(__file__).with_name(module), remote_path=f"/app/{module}")

@app.cls(image=image, gpu="T4", volumes={"/models": vol}, secrets=[modal.Secret.from_name("sofa-lines-secret")], scaledown_window=120, timeout=150, enable_memory_snapshot=True)
class Review:
    @modal.enter(snap=True)
    def start(self):
        os.environ.update(SOFA_LINES_V2_DIR="/models/v2_pipeline", SOFA_LINES_V3_DIR="/models/v3_pipeline", SOFA_LINES_SEG_MODEL="/models/seg_best.pt")
        sys.path.insert(0, "/app")
        from serve_sofa_lines_v3 import SofaLinePipelineV3
        self.model = SofaLinePipelineV3(device_override="cpu")

    @modal.enter(snap=False)
    def activate(self):
        self.model.to_cuda()

    @modal.asgi_app()
    def api(self):
        from trace_api import create_app
        return create_app(self.model)
