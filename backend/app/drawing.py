"""Stage 2: PartSchematic -> SVG technical drawing.

Renders three orthographic views in third-angle projection (top above front, right view to
the right of front) with:
  * solid outlines for material ('add') features,
  * solid outlines for cuts that break through the face toward the viewer, dashed hidden
    lines for cuts that don't,
  * centerlines / center marks for round features,
  * overall dimensions and diameter callouts,
  * a title block with key dimensions and notes.

Geometry for dimensions is derived from the features themselves so the drawing always
matches the 3D model that Blender builds from the same schematic.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from xml.sax.saxutils import escape

from .schema import (
    BoxFeature,
    ConeFeature,
    CylinderFeature,
    Feature,
    PartSchematic,
    SphereFeature,
    feature_bounds,
    part_bounds,
)

SHEET_W = 1100
SHEET_H = 780
PANEL_X = 830
AREA_X, AREA_Y, AREA_W, AREA_H = 20, 20, 790, 740
LEFT_PAD, GAP, BOTTOM_PAD, TOP_PAD = 70, 95, 75, 30
EPS = 1e-6

INK = "#1b2733"
CUT_FILL = "#ffffff"
SOLID_FILL = "#dde6ef"
CENTER = "#b03a2e"
DIM = "#2457a6"

_AXIS = {"x": 0, "y": 1, "z": 2}


@dataclass(frozen=True)
class _View:
    name: str
    u: int  # model axis mapped to paper +x
    v: int  # model axis mapped to paper +y (up)
    depth: int  # model axis along the line of sight
    toward_viewer: int  # +1 if the viewer sits at +depth, -1 if at -depth
    ox: float  # paper x of the view's u-min
    oy: float  # paper y of the view's v-min (SVG y grows downward)


def fmt(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def _truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


class _Svg:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def add(self, element: str) -> None:
        self.parts.append(element)

    def line(self, x1, y1, x2, y2, cls: str) -> None:
        self.add(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" class="{cls}"/>')

    def rect(self, x, y, w, h, cls: str) -> None:
        self.add(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" class="{cls}"/>')

    def circle(self, cx, cy, r, cls: str) -> None:
        self.add(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" class="{cls}"/>')

    def polygon(self, points: list[tuple[float, float]], cls: str) -> None:
        pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
        self.add(f'<polygon points="{pts}" class="{cls}"/>')

    def text(self, x, y, content: str, cls: str, anchor: str = "start", rotate: float | None = None) -> None:
        transform = f' transform="rotate({rotate:.1f} {x:.2f} {y:.2f})"' if rotate is not None else ""
        self.add(
            f'<text x="{x:.2f}" y="{y:.2f}" class="{cls}" text-anchor="{anchor}"{transform}>'
            f"{escape(content)}</text>"
        )


class _Drawing:
    def __init__(self, schematic: PartSchematic):
        self.s = schematic
        self.lo, self.hi = part_bounds(schematic)
        ext = [self.hi[i] - self.lo[i] for i in range(3)]
        length, width, height = (max(e, EPS) for e in ext)
        self.ext = (length, width, height)
        scale_w = (AREA_W - LEFT_PAD - GAP - 20) / (length + width)
        scale_h = (AREA_H - TOP_PAD - GAP - BOTTOM_PAD) / (width + height)
        self.scale = min(scale_w, scale_h)
        k = self.scale
        x0 = AREA_X + LEFT_PAD
        front_bottom = AREA_Y + AREA_H - BOTTOM_PAD
        front_top = front_bottom - height * k
        top_bottom = front_top - GAP
        right_x0 = x0 + length * k + GAP
        self.views = [
            _View("FRONT", u=0, v=2, depth=1, toward_viewer=-1, ox=x0, oy=front_bottom),
            _View("TOP", u=0, v=1, depth=2, toward_viewer=+1, ox=x0, oy=top_bottom),
            _View("RIGHT", u=1, v=2, depth=0, toward_viewer=+1, ox=right_x0, oy=front_bottom),
        ]
        self.svg = _Svg()

    # -- coordinate helpers -------------------------------------------------
    def px(self, view: _View, u: float) -> float:
        return view.ox + (u - self.lo[view.u]) * self.scale

    def py(self, view: _View, v: float) -> float:
        return view.oy - (v - self.lo[view.v]) * self.scale

    def view_box(self, view: _View) -> tuple[float, float, float, float]:
        """Paper-space (left, top, right, bottom) of a view's part envelope."""
        return (
            self.px(view, self.lo[view.u]),
            self.py(view, self.hi[view.v]),
            self.px(view, self.hi[view.u]),
            self.py(view, self.lo[view.v]),
        )

    def _cut_is_visible(self, view: _View, feature: Feature) -> bool:
        """A cut is drawn as visible when it reaches the nearest material surface in its
        footprint (bounding-box approximation); otherwise it is a hidden line."""
        lo, hi = feature_bounds(feature)
        nearest = None
        for add in self.s.features:
            if add.operation != "add":
                continue
            alo, ahi = feature_bounds(add)
            overlaps = all(
                alo[i] < hi[i] - EPS and ahi[i] > lo[i] + EPS for i in (view.u, view.v)
            )
            if not overlaps:
                continue
            face = ahi[view.depth] if view.toward_viewer > 0 else alo[view.depth]
            if nearest is None:
                nearest = face
            elif view.toward_viewer > 0:
                nearest = max(nearest, face)
            else:
                nearest = min(nearest, face)
        if nearest is None:
            return True
        if view.toward_viewer > 0:
            return hi[view.depth] >= nearest - 1e-3
        return lo[view.depth] <= nearest + 1e-3

    # -- feature rendering ----------------------------------------------------
    def draw_feature(self, view: _View, feature: Feature, cls: str, fill_only: bool = False) -> None:
        svg = self.svg
        c = (feature.center.x, feature.center.y, feature.center.z)
        cu, cv = self.px(view, c[view.u]), self.py(view, c[view.v])
        k = self.scale

        if isinstance(feature, SphereFeature):
            svg.circle(cu, cv, feature.diameter / 2 * k, cls)
            if not fill_only:
                self._center_mark(cu, cv, feature.diameter / 2 * k)
            return

        if isinstance(feature, BoxFeature):
            lo, hi = feature_bounds(feature)
            x1, x2 = self.px(view, lo[view.u]), self.px(view, hi[view.u])
            y1, y2 = self.py(view, hi[view.v]), self.py(view, lo[view.v])
            svg.rect(x1, y1, x2 - x1, y2 - y1, cls)
            return

        axis = _AXIS[feature.axis]
        if isinstance(feature, CylinderFeature):
            r_neg = r_pos = feature.diameter / 2
        else:
            assert isinstance(feature, ConeFeature)
            r_neg, r_pos = feature.bottom_diameter / 2, feature.top_diameter / 2

        if axis == view.depth:
            for r in sorted({r_neg, r_pos}, reverse=True):
                if r > EPS:
                    svg.circle(cu, cv, r * k, cls)
            if not fill_only:
                self._center_mark(cu, cv, max(r_neg, r_pos) * k)
            return

        half = feature.height / 2
        if axis == view.u:
            a0, a1 = self.px(view, c[axis] - half), self.px(view, c[axis] + half)
            points = [(a0, cv - r_neg * k), (a1, cv - r_pos * k), (a1, cv + r_pos * k), (a0, cv + r_neg * k)]
            centerline = (a0 - 8, cv, a1 + 8, cv)
        else:
            a0, a1 = self.py(view, c[axis] - half), self.py(view, c[axis] + half)
            points = [(cu - r_neg * k, a0), (cu - r_pos * k, a1), (cu + r_pos * k, a1), (cu + r_neg * k, a0)]
            centerline = (cu, a0 + 8, cu, a1 - 8)
        svg.polygon(points, cls)
        if not fill_only:
            svg.line(*centerline, "center")

    def _center_mark(self, cx: float, cy: float, r: float) -> None:
        ext = r + 6
        self.svg.line(cx - ext, cy, cx + ext, cy, "center")
        self.svg.line(cx, cy - ext, cx, cy + ext, "center")

    # -- dimensions -------------------------------------------------------------
    def dim_horizontal(self, x1: float, x2: float, y_ref: float, offset: float, value: float) -> None:
        y = y_ref + offset
        self.svg.line(x1, y_ref + 4, x1, y + 6, "ext")
        self.svg.line(x2, y_ref + 4, x2, y + 6, "ext")
        self.svg.line(x1, y, x2, y, "dim")
        self.svg.text((x1 + x2) / 2, y - 5, fmt(value), "dimtext", "middle")

    def dim_vertical(self, y1: float, y2: float, x_ref: float, offset: float, value: float) -> None:
        x = x_ref - offset
        self.svg.line(x_ref - 4, y1, x - 6, y1, "ext")
        self.svg.line(x_ref - 4, y2, x - 6, y2, "ext")
        self.svg.line(x, y1, x, y2, "dim")
        self.svg.text(x - 6, (y1 + y2) / 2, fmt(value), "dimtext", "middle", rotate=-90)

    def diameter_callouts(self) -> None:
        groups: dict[tuple[str, float], list[tuple[_View, Feature]]] = {}
        for feature in self.s.features:
            if isinstance(feature, SphereFeature):
                view, diameter = self.views[0], feature.diameter
            elif isinstance(feature, CylinderFeature):
                view = next(v for v in self.views if v.depth == _AXIS[feature.axis])
                diameter = feature.diameter
            else:
                continue
            groups.setdefault((view.name, round(diameter, 4)), []).append((view, feature))

        # Concentric circles get leaders in different directions so labels don't collide.
        angles = (45, 135, -45, -135, 70, 110, -70, -110)
        centers: list[tuple[float, float]] = []
        for (_, diameter), members in groups.items():
            view, feature = members[0]
            c = (feature.center.x, feature.center.y, feature.center.z)
            cx, cy = self.px(view, c[view.u]), self.py(view, c[view.v])
            r = diameter / 2 * self.scale
            same = sum(1 for px_, py_ in centers if abs(px_ - cx) < 1 and abs(py_ - cy) < 1)
            centers.append((cx, cy))
            theta = math.radians(angles[same % len(angles)])
            dx, dy = math.cos(theta), -math.sin(theta)
            sx, sy = cx + r * dx, cy + r * dy
            ex, ey = sx + 24 * dx, sy + 24 * dy
            label = ("%d\u00d7 " % len(members) if len(members) > 1 else "") + "\u00d8" + fmt(diameter)
            run = 8 + len(label) * 7.5
            if dx >= 0:
                self.svg.line(sx, sy, ex, ey, "leader")
                self.svg.line(ex, ey, ex + run, ey, "leader")
                self.svg.text(ex + 8, ey - 4, label, "dimtext")
            else:
                self.svg.line(sx, sy, ex, ey, "leader")
                self.svg.line(ex, ey, ex - run, ey, "leader")
                self.svg.text(ex - 8, ey - 4, label, "dimtext", "end")

    # -- sheet ------------------------------------------------------------------
    def render(self) -> str:
        svg = self.svg
        svg.rect(5, 5, SHEET_W - 10, SHEET_H - 10, "frame")
        adds = [f for f in self.s.features if f.operation == "add"]
        cuts = [f for f in self.s.features if f.operation == "subtract"]

        for view in self.views:
            svg.add(f'<g id="view-{view.name.lower()}">')
            for feature in adds:
                self.draw_feature(view, feature, "solid-fill", fill_only=True)
            for feature in cuts:
                if self._cut_is_visible(view, feature):
                    self.draw_feature(view, feature, "cut-fill", fill_only=True)
            for feature in adds:
                self.draw_feature(view, feature, "outline")
            for feature in cuts:
                cls = "outline-thin" if self._cut_is_visible(view, feature) else "hidden"
                self.draw_feature(view, feature, cls)
            left, top, right, bottom = self.view_box(view)
            svg.text((left + right) / 2, bottom + 58, view.name, "viewlabel", "middle")
            svg.add("</g>")

        length, width, height = self.ext
        front, top_view, right_view = self.views
        left, top, right, bottom = self.view_box(front)
        self.dim_horizontal(left, right, bottom, 28, length)
        self.dim_vertical(top, bottom, left, 28, height)
        left, top, right, bottom = self.view_box(top_view)
        self.dim_vertical(top, bottom, left, 28, width)
        left, top, right, bottom = self.view_box(right_view)
        self.dim_horizontal(left, right, bottom, 28, width)
        self.diameter_callouts()
        self.title_panel()

        header = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SHEET_W} {SHEET_H}" '
            f'width="{SHEET_W}" height="{SHEET_H}" font-family="Consolas, \'DejaVu Sans Mono\', monospace">'
        )
        background = '<rect width="100%" height="100%" fill="#ffffff"/>'
        return "\n".join([header, _STYLE, _DEFS, background, *svg.parts, "</svg>"])

    def title_panel(self) -> None:
        svg, s = self.svg, self.s
        x, w = PANEL_X, SHEET_W - PANEL_X - 15
        svg.line(x - 10, 5, x - 10, SHEET_H - 5, "frame-thin")

        y = 40
        svg.text(x, y, "KEY DIMENSIONS", "heading")
        y += 22
        for callout in s.callouts[:14]:
            prefix = "\u00d8" if callout.kind == "diameter" else ("R" if callout.kind == "radius" else "")
            suffix = "\u00b0" if callout.kind == "angle" else ""
            svg.text(x, y, _truncate(callout.label, 24), "small")
            svg.text(x + w, y, f"{prefix}{fmt(callout.value)}{suffix}", "small", "end")
            y += 18
        if len(s.callouts) > 14:
            svg.text(x, y, f"\u2026 {len(s.callouts) - 14} more", "small")
            y += 18
        if not s.callouts:
            svg.text(x, y, "(none provided)", "small")
            y += 18

        y += 16
        svg.text(x, y, "NOTES", "heading")
        y += 22
        notes = [f"ALL DIMENSIONS IN {s.units.upper()}", "THIRD-ANGLE PROJECTION", "NOT TO SCALE"]
        if s.edge_finish.type != "none" and s.edge_finish.size > 0:
            notes.append(f"BREAK EDGES: {s.edge_finish.type.upper()} {fmt(s.edge_finish.size)}")
        notes.append(f"{len([f for f in s.features if f.operation == 'subtract'])} CUT FEATURE(S)")
        for note in notes:
            svg.text(x, y, _truncate(note, 34), "small")
            y += 18

        # Title block anchored to the bottom of the panel.
        rows = [
            ("PART", s.name),
            ("MATERIAL", s.material),
            ("UNITS", s.units),
            ("ENVELOPE", f"{fmt(self.ext[0])} \u00d7 {fmt(self.ext[1])} \u00d7 {fmt(self.ext[2])}"),
            ("CONFIDENCE", f"{round(s.confidence * 100)}%"),
            ("SOURCE", "Image-to-3D pipeline"),
        ]
        row_h = 30
        top = SHEET_H - 20 - row_h * len(rows)
        svg.rect(x - 5, top, w + 10, row_h * len(rows), "frame-thin")
        for i, (key, value) in enumerate(rows):
            ry = top + i * row_h
            if i:
                svg.line(x - 5, ry, x + w + 5, ry, "frame-thin")
            svg.text(x, ry + 11, key, "tiny")
            svg.text(x, ry + 25, _truncate(value, 30), "value")


_STYLE = f"""<style>
  .frame {{ fill: none; stroke: {INK}; stroke-width: 2; }}
  .frame-thin {{ fill: none; stroke: {INK}; stroke-width: 1; }}
  .solid-fill {{ fill: {SOLID_FILL}; stroke: none; }}
  .cut-fill {{ fill: {CUT_FILL}; stroke: none; }}
  .outline {{ fill: none; stroke: {INK}; stroke-width: 1.6; stroke-linejoin: round; }}
  .outline-thin {{ fill: none; stroke: {INK}; stroke-width: 1.1; }}
  .hidden {{ fill: none; stroke: {INK}; stroke-width: 0.9; stroke-dasharray: 6 4; }}
  .center {{ fill: none; stroke: {CENTER}; stroke-width: 0.7; stroke-dasharray: 14 3 3 3; }}
  .ext {{ stroke: {DIM}; stroke-width: 0.7; }}
  .dim {{ stroke: {DIM}; stroke-width: 0.9; marker-start: url(#arrow); marker-end: url(#arrow); }}
  .leader {{ stroke: {DIM}; stroke-width: 0.8; fill: none; }}
  .dimtext {{ fill: {DIM}; font-size: 13px; }}
  .viewlabel {{ fill: {INK}; font-size: 13px; font-weight: bold; letter-spacing: 2px; }}
  .heading {{ fill: {INK}; font-size: 13px; font-weight: bold; letter-spacing: 1px; }}
  .small {{ fill: {INK}; font-size: 12px; }}
  .tiny {{ fill: #5b6b7b; font-size: 9px; letter-spacing: 1px; }}
  .value {{ fill: {INK}; font-size: 13px; font-weight: bold; }}
</style>"""

_DEFS = f"""<defs>
  <marker id="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7"
          orient="auto-start-reverse">
    <path d="M 0 1 L 10 5 L 0 9 z" fill="{DIM}"/>
  </marker>
</defs>"""


def render_drawing(schematic: PartSchematic) -> str:
    """Return a standalone SVG document for the schematic."""
    return _Drawing(schematic).render()
