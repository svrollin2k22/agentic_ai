import xml.etree.ElementTree as ET

from app.drawing import render_drawing
from app.schema import PartSchematic

NS = {"svg": "http://www.w3.org/2000/svg"}


def _view(root, name):
    return root.find(f".//svg:g[@id='view-{name}']", NS)


def _classes(group):
    return [el.get("class") for el in group.iter() if el.get("class")]


def test_sample_drawing_has_three_views_dimensions_and_callouts(sample):
    svg = render_drawing(sample)
    root = ET.fromstring(svg)
    for name in ("front", "top", "right"):
        assert _view(root, name) is not None
    texts = [el.text for el in root.iter("{http://www.w3.org/2000/svg}text")]
    assert {"70", "50"} <= set(texts)  # overall length/width and height
    assert "4\u00d7 \u00d87" in texts  # four identical bolt holes grouped into one callout
    assert "\u00d822" in texts


def test_cuts_are_hidden_lines_only_where_material_covers_them(sample):
    root = ET.fromstring(render_drawing(sample))
    # From the top every cut (bore, keyway, bolt holes through the flange) is visible.
    assert "hidden" not in _classes(_view(root, "top"))
    # From the front and side they are inside the material.
    assert "hidden" in _classes(_view(root, "front"))
    assert "hidden" in _classes(_view(root, "right"))


def test_text_from_the_model_is_escaped(sample_dict):
    sample_dict["name"] = "<script>alert(1)</script>"
    sample_dict["material"] = 'steel" onload="x'
    svg = render_drawing(PartSchematic.model_validate(sample_dict))
    root = ET.fromstring(svg)
    assert "<script" not in svg
    assert all("onload" not in el.attrib for el in root.iter())
