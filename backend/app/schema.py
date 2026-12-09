"""The part schematic: the structured JSON contract between the vision LLM, the
technical-drawing renderer and the Blender builder.

The model is constructive solid geometry (CSG) with axis-aligned primitives:
    part = union(features where operation == "add") - union(features where operation == "subtract")

Coordinate convention (right-handed, Z up, all values in `units`):
    X = length (left/right in the front view), Y = width/depth, Z = height.
    Origin at the center of the part's footprint, bottom face at z = 0.

The schema is kept compatible with OpenAI "strict" structured outputs: every field is
required, there are no defaults, and numeric limits are enforced by validators instead of
JSON-schema keywords.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FEATURES = 64

Axis = Literal["x", "y", "z"]
Operation = Literal["add", "subtract"]
View = Literal["front", "top", "right"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Vec3(_Strict):
    x: float
    y: float
    z: float


class Size3(_Strict):
    x: float = Field(description="Extent along X")
    y: float = Field(description="Extent along Y")
    z: float = Field(description="Extent along Z")

    @field_validator("x", "y", "z")
    @classmethod
    def _positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be greater than 0")
        return value


class _FeatureBase(_Strict):
    id: str = Field(description="Short unique identifier, e.g. 'body', 'bore', 'bolt_hole_1'")
    label: str = Field(description="Human readable name, e.g. 'Center bore'")
    operation: Operation = Field(
        description="'add' for material, 'subtract' for holes, bores, slots and pockets"
    )
    center: Vec3 = Field(
        description="Center of the feature's bounding box (for cylinders/cones: midpoint of the axis)"
    )

    @field_validator("id")
    @classmethod
    def _id_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be greater than 0")


class BoxFeature(_FeatureBase):
    shape: Literal["box"]
    size: Size3


class CylinderFeature(_FeatureBase):
    shape: Literal["cylinder"]
    diameter: float
    height: float = Field(description="Length along the axis")
    axis: Axis

    @model_validator(mode="after")
    def _check(self) -> "CylinderFeature":
        _require_positive("diameter", self.diameter)
        _require_positive("height", self.height)
        return self


class ConeFeature(_FeatureBase):
    shape: Literal["cone"]
    bottom_diameter: float = Field(description="Diameter at the negative end of the axis")
    top_diameter: float = Field(description="Diameter at the positive end of the axis (0 = point)")
    height: float = Field(description="Length along the axis")
    axis: Axis

    @model_validator(mode="after")
    def _check(self) -> "ConeFeature":
        _require_positive("height", self.height)
        if self.bottom_diameter < 0 or self.top_diameter < 0:
            raise ValueError("cone diameters must not be negative")
        if max(self.bottom_diameter, self.top_diameter) <= 0:
            raise ValueError("at least one cone diameter must be greater than 0")
        return self


class SphereFeature(_FeatureBase):
    shape: Literal["sphere"]
    diameter: float

    @model_validator(mode="after")
    def _check(self) -> "SphereFeature":
        _require_positive("diameter", self.diameter)
        return self


Feature = Union[BoxFeature, CylinderFeature, ConeFeature, SphereFeature]


class Overall(_Strict):
    length: float = Field(description="Bounding-box extent along X")
    width: float = Field(description="Bounding-box extent along Y")
    height: float = Field(description="Bounding-box extent along Z")

    @model_validator(mode="after")
    def _check(self) -> "Overall":
        for name in ("length", "width", "height"):
            _require_positive(name, getattr(self, name))
        return self


class EdgeFinish(_Strict):
    type: Literal["none", "fillet", "chamfer"]
    size: float = Field(description="Fillet radius or chamfer distance; 0 when type is 'none'")

    @field_validator("size")
    @classmethod
    def _non_negative(cls, value: float) -> float:
        if value < 0:
            raise ValueError("must not be negative")
        return value


class Callout(_Strict):
    label: str = Field(description="What is measured, e.g. 'Flange diameter'")
    kind: Literal["linear", "diameter", "radius", "angle"]
    value: float
    view: View = Field(description="Orthographic view where the dimension is best shown")


class PartSchematic(_Strict):
    name: str
    description: str
    units: Literal["mm", "in"]
    material: str = Field(description="Best guess, e.g. 'steel', 'aluminum', 'ABS plastic'")
    overall: Overall
    features: list[Feature] = Field(
        description="Axis-aligned CSG primitives. Result = union(add) - union(subtract)."
    )
    edge_finish: EdgeFinish
    callouts: list[Callout] = Field(description="Key dimensions a drafter would annotate")
    assumptions: list[str] = Field(description="Guesses made, e.g. assumed scale or hidden geometry")
    confidence: float = Field(description="0 to 1: how well the photo supports this schematic")

    @field_validator("confidence")
    @classmethod
    def _unit_interval(cls, value: float) -> float:
        if not 0 <= value <= 1:
            raise ValueError("must be between 0 and 1")
        return value

    @model_validator(mode="after")
    def _check_features(self) -> "PartSchematic":
        if not self.features:
            raise ValueError("at least one feature is required")
        if len(self.features) > MAX_FEATURES:
            raise ValueError(f"at most {MAX_FEATURES} features are supported")
        if not any(f.operation == "add" for f in self.features):
            raise ValueError("at least one feature must have operation 'add'")
        seen: set[str] = set()
        for feature in self.features:
            if feature.id in seen:
                raise ValueError(f"duplicate feature id {feature.id!r}")
            seen.add(feature.id)
        return self


Bounds = tuple[tuple[float, float, float], tuple[float, float, float]]

_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def feature_bounds(feature: Feature) -> Bounds:
    """Axis-aligned bounding box (min, max) of a single feature."""
    c = (feature.center.x, feature.center.y, feature.center.z)
    if isinstance(feature, BoxFeature):
        half = (feature.size.x / 2, feature.size.y / 2, feature.size.z / 2)
    elif isinstance(feature, SphereFeature):
        r = feature.diameter / 2
        half = (r, r, r)
    else:
        if isinstance(feature, CylinderFeature):
            r = feature.diameter / 2
        else:
            r = max(feature.bottom_diameter, feature.top_diameter) / 2
        half_list = [r, r, r]
        half_list[_AXIS_INDEX[feature.axis]] = feature.height / 2
        half = (half_list[0], half_list[1], half_list[2])
    lo = (c[0] - half[0], c[1] - half[1], c[2] - half[2])
    hi = (c[0] + half[0], c[1] + half[1], c[2] + half[2])
    return lo, hi


def part_bounds(schematic: PartSchematic) -> Bounds:
    """Bounding box of the union of all 'add' features (the solid's outer envelope)."""
    boxes = [feature_bounds(f) for f in schematic.features if f.operation == "add"]
    lo = tuple(min(b[0][i] for b in boxes) for i in range(3))
    hi = tuple(max(b[1][i] for b in boxes) for i in range(3))
    return (lo[0], lo[1], lo[2]), (hi[0], hi[1], hi[2])


@lru_cache(maxsize=1)
def _sample_text() -> str:
    return resources.files("app.samples").joinpath("flanged_bushing.json").read_text("utf-8")


def load_sample_schematic() -> PartSchematic:
    """The bundled example used by the mock vision provider and the tests."""
    return PartSchematic.model_validate(json.loads(_sample_text()))
