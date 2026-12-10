import ast
import base64
import contextlib
import io
import json

import pytest

from app.blender_script import (
    GLB_BEGIN,
    GLB_END,
    BlenderOutputError,
    build_plan,
    generate_script,
    parse_output,
)
from app.schema import PartSchematic
from tests.conftest import FAKE_GLB, fake_build_output


def _embedded_plan(script: str) -> dict:
    """Find `PLAN = json.loads(<literal>)` and decode the literal without executing anything."""
    for node in ast.parse(script).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "PLAN":
            return json.loads(ast.literal_eval(node.value.args[0]))
    raise AssertionError("PLAN assignment not found")


def test_plan_puts_unions_before_cuts_and_converts_to_meters(sample):
    plan = build_plan(sample)
    ops = [f["operation"] for f in plan["features"]]
    assert ops == sorted(ops, key=lambda op: op != "add")
    assert plan["scale"] == 0.001
    assert plan["edge_finish"] == {"type": "chamfer", "width": pytest.approx(0.0008)}
    assert plan["material"]["metallic"] == 1.0


def test_schematic_text_is_embedded_only_as_data(sample, sample_dict):
    payload = "x'''\"\"\"\nimport os; os.system('calc')  # end"
    sample_dict["features"][0]["id"] = payload
    sample_dict["name"] = payload
    script = generate_script(PartSchematic.model_validate(sample_dict))
    clean = generate_script(sample)

    # Same program structure as for a harmless name: the payload never became code.
    assert len(ast.parse(script).body) == len(ast.parse(clean).body)
    plan = _embedded_plan(script)
    assert payload in [f["id"] for f in plan["features"]]
    assert "read_factory_settings" not in script  # the add-on refuses scripts containing it


def test_parse_output_extracts_model_and_stats():
    glb, stats = parse_output("noise\n" + fake_build_output(stats={"vertices": 3}))
    assert glb == FAKE_GLB
    assert stats == {"vertices": 3}


@pytest.mark.parametrize(
    "output",
    [
        "",
        "Traceback: something went wrong",
        f"{GLB_BEGIN}not base64!{GLB_END}",
        f"{GLB_BEGIN}{base64.b64encode(b'PK-not-a-glb').decode()}{GLB_END}",
    ],
)
def test_parse_output_rejects_missing_or_bad_models(output):
    with pytest.raises(BlenderOutputError):
        parse_output(output)


@pytest.mark.blender
def test_script_builds_the_sample_in_real_blender(sample):
    bpy = pytest.importorskip("bpy", reason="install the `bpy` wheel to run Blender in-process")
    script = generate_script(sample)

    def run():
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exec(script, {"bpy": bpy})
        return parse_output(buffer.getvalue())

    glb, stats = run()
    assert glb[:4] == b"glTF"
    assert stats["dimensions_m"] == pytest.approx([0.07, 0.07, 0.05], abs=1e-4)
    assert stats["vertices"] > 100  # holes and keyway were cut

    meshes_before = len(bpy.data.meshes)
    run()  # a rebuild replaces the previous part instead of accumulating data
    assert len(bpy.data.meshes) == meshes_before
    assert [o.name for o in bpy.data.collections["ImageTo3D"].objects] == ["Flanged bushing"]
