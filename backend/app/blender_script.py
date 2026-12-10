"""Stage 3a: PartSchematic -> a self-contained Blender Python (bpy) script.

The script is sent to a running Blender through the blender-mcp add-on's `execute_code`
command. It builds the part with bmesh primitives and Boolean modifiers, bakes the result,
applies a material and edge finish, exports a GLB and prints it base64-encoded between
markers so it travels back over the same socket (works even when Blender runs on another
machine).

Security: the schematic only ever enters the script as a JSON *string literal* that the
script parses with `json.loads`; no text from the LLM is executed as code.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any

from .schema import BoxFeature, ConeFeature, CylinderFeature, PartSchematic, SphereFeature

GLB_BEGIN = "@@IMAGE_TO_3D_GLB_BEGIN@@"
GLB_END = "@@IMAGE_TO_3D_GLB_END@@"
STATS_BEGIN = "@@IMAGE_TO_3D_STATS_BEGIN@@"
STATS_END = "@@IMAGE_TO_3D_STATS_END@@"
COLLECTION_NAME = "ImageTo3D"

UNIT_TO_METERS = {"mm": 0.001, "in": 0.0254}

# (keywords, (base color RGB, metallic, roughness)); first match wins.
_MATERIALS: list[tuple[tuple[str, ...], tuple[tuple[float, float, float], float, float]]] = [
    (("stainless",), ((0.70, 0.71, 0.73), 1.0, 0.25)),
    (("steel", "iron", "metal", "chrome"), ((0.56, 0.57, 0.58), 1.0, 0.35)),
    (("aluminum", "aluminium", "titanium"), ((0.80, 0.81, 0.83), 1.0, 0.30)),
    (("brass", "bronze", "gold"), ((0.78, 0.61, 0.27), 1.0, 0.30)),
    (("copper",), ((0.80, 0.45, 0.30), 1.0, 0.30)),
    (("rubber", "silicone"), ((0.06, 0.06, 0.06), 0.0, 0.90)),
    (("wood", "oak", "pine", "plywood"), ((0.55, 0.37, 0.21), 0.0, 0.70)),
    (("glass", "acrylic"), ((0.85, 0.90, 0.95), 0.0, 0.05)),
    (
        ("plastic", "abs", "pla", "nylon", "polymer", "delrin", "acetal", "pvc", "resin"),
        ((0.13, 0.15, 0.18), 0.0, 0.50),
    ),
]
_DEFAULT_MATERIAL = ((0.62, 0.64, 0.67), 0.5, 0.40)


class BlenderOutputError(Exception):
    """The script ran but its output did not contain a model."""


def material_params(material: str) -> dict[str, Any]:
    text = material.lower()
    color, metallic, roughness = _DEFAULT_MATERIAL
    for keywords, params in _MATERIALS:
        if any(k in text for k in keywords):
            color, metallic, roughness = params
            break
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "", material).strip()[:40] or "part"
    return {
        "name": f"ImageTo3D {safe}",
        "color": list(color),
        "metallic": metallic,
        "roughness": roughness,
    }


def _feature_plan(feature) -> dict[str, Any]:
    base = {
        "id": feature.id,
        "operation": feature.operation,
        "shape": feature.shape,
        "center": [feature.center.x, feature.center.y, feature.center.z],
    }
    if isinstance(feature, BoxFeature):
        base["size"] = [feature.size.x, feature.size.y, feature.size.z]
    elif isinstance(feature, SphereFeature):
        base["radius"] = feature.diameter / 2
    elif isinstance(feature, CylinderFeature):
        base.update(
            radius1=feature.diameter / 2, radius2=feature.diameter / 2, depth=feature.height, axis=feature.axis
        )
    elif isinstance(feature, ConeFeature):
        base.update(
            radius1=feature.bottom_diameter / 2,
            radius2=feature.top_diameter / 2,
            depth=feature.height,
            axis=feature.axis,
        )
    else:  # pragma: no cover - guarded by the schema
        raise TypeError(f"unsupported feature {feature!r}")
    return base


def build_plan(schematic: PartSchematic) -> dict[str, Any]:
    """Plain-data description of what the Blender script should build."""
    scale = UNIT_TO_METERS[schematic.units]
    features = [_feature_plan(f) for f in schematic.features]
    # Unions first, then cuts: part = union(add) - union(subtract).
    features.sort(key=lambda f: 0 if f["operation"] == "add" else 1)
    name = re.sub(r"\s+", " ", re.sub(r"[^\w .,()+-]", "", schematic.name)).strip()[:60] or "Part"
    return {
        "collection": COLLECTION_NAME,
        "name": name,
        "scale": scale,
        "features": features,
        "material": material_params(schematic.material),
        "edge_finish": {
            "type": schematic.edge_finish.type,
            "width": schematic.edge_finish.size * scale,
        },
    }


_SCRIPT_TEMPLATE = r'''
import base64
import json
import math
import os
import shutil
import tempfile

import bmesh
import bpy
from mathutils import Matrix, Vector

PLAN = json.loads(__PLAN_LITERAL__)
SEGMENTS = 64


def remove_unreferenced_mesh(mesh):
    # `users` can stay > 0 after export (evaluated copies), so check object references instead.
    if mesh is not None and not any(obj.data == mesh for obj in bpy.data.objects):
        bpy.data.meshes.remove(mesh)


def reset_collection(name):
    scene = bpy.context.scene
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
    if scene.collection.children.get(coll.name) is None:
        scene.collection.children.link(coll)
    for obj in list(coll.objects):
        data = obj.data if isinstance(obj.data, bpy.types.Mesh) else None
        bpy.data.objects.remove(obj, do_unlink=True)
        remove_unreferenced_mesh(data)
    return coll


def axis_rotation(axis):
    if axis == "x":
        return Matrix.Rotation(math.radians(90.0), 4, "Y")
    if axis == "y":
        return Matrix.Rotation(math.radians(-90.0), 4, "X")
    return Matrix.Identity(4)


def create_cone(bm, r1, r2, depth):
    try:
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=SEGMENTS,
                              radius1=r1, radius2=r2, depth=depth)
    except TypeError:  # Blender < 3.0 named the radii "diameter"
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=SEGMENTS,
                              diameter1=r1, diameter2=r2, depth=depth)
    if min(r1, r2) <= 1e-9:
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)


def create_sphere(bm, r):
    try:
        bmesh.ops.create_uvsphere(bm, u_segments=SEGMENTS, v_segments=SEGMENTS // 2, radius=r)
    except TypeError:
        bmesh.ops.create_uvsphere(bm, u_segments=SEGMENTS, v_segments=SEGMENTS // 2, diameter=r)


def make_mesh(feature):
    bm = bmesh.new()
    shape = feature["shape"]
    if shape == "box":
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=Vector(feature["size"]), verts=bm.verts)
    elif shape == "sphere":
        create_sphere(bm, feature["radius"])
    else:
        create_cone(bm, feature["radius1"], feature["radius2"], feature["depth"])
        bmesh.ops.transform(bm, matrix=axis_rotation(feature["axis"]), verts=bm.verts)
    bmesh.ops.translate(bm, vec=Vector(feature["center"]), verts=bm.verts)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("ImageTo3D_" + feature["id"])
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def new_object(coll, name, mesh):
    obj = bpy.data.objects.new(name, mesh)
    coll.objects.link(obj)
    return obj


def shade_smooth_by_angle(mesh, degrees=30.0):
    mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    if hasattr(mesh, "set_sharp_from_angle"):  # Blender 4.1+
        mesh.set_sharp_from_angle(angle=math.radians(degrees))
    elif hasattr(mesh, "use_auto_smooth"):
        mesh.use_auto_smooth = True
        mesh.auto_smooth_angle = math.radians(degrees)


def apply_material(obj, spec):
    mat = bpy.data.materials.get(spec["name"]) or bpy.data.materials.new(spec["name"])
    rgba = tuple(spec["color"]) + (1.0,)
    mat.diffuse_color = rgba
    mat.metallic = spec["metallic"]
    mat.roughness = spec["roughness"]
    if bpy.app.version < (5, 0, 0):  # node materials are always on (and the flag deprecated) in 5.x
        mat.use_nodes = True
    tree = getattr(mat, "node_tree", None)
    if tree is not None:
        bsdf = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            for key, value in (("Base Color", rgba), ("Metallic", spec["metallic"]),
                               ("Roughness", spec["roughness"])):
                if key in bsdf.inputs:
                    bsdf.inputs[key].default_value = value
    obj.data.materials.clear()
    obj.data.materials.append(mat)


def build():
    coll = reset_collection(PLAN["collection"])
    features = PLAN["features"]
    adds = [f for f in features if f["operation"] == "add"]
    cuts = [f for f in features if f["operation"] == "subtract"]

    temp = []
    base = new_object(coll, "ImageTo3D_work", make_mesh(adds[0]))
    temp.append(base)
    for feature, operation in [(f, "UNION") for f in adds[1:]] + [(f, "DIFFERENCE") for f in cuts]:
        tool = new_object(coll, "ImageTo3D_tool_" + feature["id"], make_mesh(feature))
        tool.display_type = "WIRE"
        temp.append(tool)
        mod = base.modifiers.new(name=operation.lower() + "_" + feature["id"], type="BOOLEAN")
        mod.operation = operation
        mod.object = tool
        try:
            mod.solver = "EXACT"
        except Exception:
            pass

    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = base.evaluated_get(depsgraph)
    mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=False, depsgraph=depsgraph)
    for obj in temp:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        remove_unreferenced_mesh(data)

    if len(mesh.vertices) == 0:
        bpy.data.meshes.remove(mesh)
        raise RuntimeError("The Boolean operations produced an empty mesh; check the schematic's features.")

    mesh.name = PLAN["name"]
    mesh.transform(Matrix.Scale(PLAN["scale"], 4))
    shade_smooth_by_angle(mesh)
    part = new_object(coll, PLAN["name"], mesh)
    apply_material(part, PLAN["material"])

    edge = PLAN["edge_finish"]
    if edge["type"] != "none" and edge["width"] > 0:
        bevel = part.modifiers.new(name="edge_finish", type="BEVEL")
        bevel.width = edge["width"]
        bevel.segments = 3 if edge["type"] == "fillet" else 1
        bevel.limit_method = "ANGLE"
        bevel.angle_limit = math.radians(30.0)
    return part


def export_glb(part):
    tmpdir = tempfile.mkdtemp(prefix="image_to_3d_")
    path = os.path.join(tmpdir, "model.glb")
    try:
        for obj in bpy.context.view_layer.objects:
            try:
                obj.select_set(False)
            except Exception:
                pass
        part.select_set(True)
        bpy.context.view_layer.objects.active = part
        bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_apply=True)
        with open(path, "rb") as handle:
            return handle.read()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


part = build()
glb = export_glb(part)
stats = {
    "object": part.name,
    "vertices": len(part.data.vertices),
    "faces": len(part.data.polygons),
    "dimensions_m": [round(v, 6) for v in part.dimensions],
    "glb_bytes": len(glb),
    "blender_version": bpy.app.version_string,
}
print("__GLB_BEGIN__" + base64.b64encode(glb).decode("ascii") + "__GLB_END__")
print("__STATS_BEGIN__" + json.dumps(stats) + "__STATS_END__")
'''


def generate_script(schematic: PartSchematic) -> str:
    template = (
        _SCRIPT_TEMPLATE.replace("__GLB_BEGIN__", GLB_BEGIN)
        .replace("__GLB_END__", GLB_END)
        .replace("__STATS_BEGIN__", STATS_BEGIN)
        .replace("__STATS_END__", STATS_END)
    )
    plan_literal = repr(json.dumps(build_plan(schematic)))
    return template.replace("__PLAN_LITERAL__", plan_literal).lstrip()


def _between(text: str, begin: str, end: str) -> str | None:
    start = text.find(begin)
    if start < 0:
        return None
    start += len(begin)
    stop = text.find(end, start)
    return None if stop < 0 else text[start:stop]


def parse_output(output: str) -> tuple[bytes, dict[str, Any]]:
    """Extract (glb_bytes, stats) from the script's captured stdout."""
    encoded = _between(output, GLB_BEGIN, GLB_END)
    if encoded is None:
        snippet = output.strip()[-500:] or "(no output)"
        raise BlenderOutputError(f"Blender ran the script but returned no model. Output: {snippet}")
    try:
        glb = base64.b64decode(encoded.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise BlenderOutputError("Blender returned a model that is not valid base64.") from exc
    if glb[:4] != b"glTF":
        raise BlenderOutputError("Blender returned data that is not a GLB file.")
    stats_text = _between(output, STATS_BEGIN, STATS_END)
    stats: dict[str, Any] = {}
    if stats_text:
        try:
            stats = json.loads(stats_text)
        except json.JSONDecodeError:
            stats = {}
    return glb, stats
