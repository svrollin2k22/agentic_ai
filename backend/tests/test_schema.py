import copy

import pytest
from pydantic import ValidationError

from app.schema import PartSchematic, part_bounds


def test_sample_envelope_matches_its_overall_dimensions(sample):
    lo, hi = part_bounds(sample)
    assert [hi[i] - lo[i] for i in range(3)] == [
        sample.overall.length,
        sample.overall.width,
        sample.overall.height,
    ]
    assert lo[2] == 0  # bottom face sits on z = 0 per the schema convention


def _mutations():
    def no_add(d):
        for f in d["features"]:
            f["operation"] = "subtract"

    def duplicate_id(d):
        d["features"][1]["id"] = d["features"][0]["id"]

    def negative_diameter(d):
        d["features"][0]["diameter"] = -5

    def zero_box(d):
        d["features"][3]["size"]["y"] = 0

    def confidence_too_high(d):
        d["confidence"] = 1.5

    def flat_cone(d):
        d["features"][0] = {
            **{k: d["features"][0][k] for k in ("id", "label", "operation", "center", "axis", "height")},
            "shape": "cone",
            "bottom_diameter": 0,
            "top_diameter": 0,
        }

    def unknown_field(d):
        d["features"][0]["color"] = "red"

    def no_features(d):
        d["features"] = []

    return [
        no_add,
        duplicate_id,
        negative_diameter,
        zero_box,
        confidence_too_high,
        flat_cone,
        unknown_field,
        no_features,
    ]


@pytest.mark.parametrize("mutate", _mutations(), ids=lambda f: f.__name__)
def test_rejects_invalid_schematics(sample_dict, mutate):
    data = copy.deepcopy(sample_dict)
    mutate(data)
    with pytest.raises(ValidationError):
        PartSchematic.model_validate(data)


def test_schema_is_compatible_with_openai_strict_structured_outputs():
    from openai.lib._parsing._completions import type_to_response_format_param

    response_format = type_to_response_format_param(PartSchematic)
    assert response_format["json_schema"]["strict"] is True

    def walk(node):
        if isinstance(node, dict):
            assert "oneOf" not in node and "default" not in node
            if node.get("type") == "object":
                assert node.get("additionalProperties") is False
                assert set(node.get("required", [])) == set(node.get("properties", {}))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(response_format["json_schema"]["schema"])
