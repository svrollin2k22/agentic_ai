"""Runs the three pipeline stages for a job and records their status."""

from __future__ import annotations

import logging
from collections.abc import Callable

from .blender_client import BlenderError, BlenderMCPClient, BlenderTimeoutError, BlenderUnavailableError
from .blender_script import BlenderOutputError, generate_script, parse_output
from .drawing import render_drawing
from .jobs import JobStore
from .schema import PartSchematic
from .vision import VisionError, VisionProvider

log = logging.getLogger("image_to_3d.pipeline")

SKIPPED_NO_SCHEMATIC = "Skipped because the vision stage did not produce a schematic."
# Before sending a build, check Blender answers at all, so a stalled add-on is reported in
# seconds instead of after the full build timeout.
PREFLIGHT_TIMEOUT_SECONDS = 15.0


def blender_setup_hint(address: str) -> str:
    return (
        f"Start Blender with an MCP add-on listening on {address}: either Blender Lab's 'MCP' extension "
        "(Blender 5.1+; enable it under Edit > Preferences > Add-ons) or the 'MCP for Blender' add-on "
        "(3D Viewport > N > 'MCP for Blender' tab > 'Connect to MCP server'). Both default to port 9876, "
        "so enable only one of them. Then click 'Retry 3D build'."
    )


def blender_stalled_hint(address: str) -> str:
    return (
        f"Blender accepted the connection at {address} but is not processing commands. Close any open "
        "dialog in Blender. If two MCP add-ons are enabled, they compete for port 9876: keep only one "
        "and restart Blender. Then click 'Retry 3D build'."
    )


class Pipeline:
    def __init__(
        self,
        store: JobStore,
        vision_factory: Callable[[], VisionProvider],
        blender: BlenderMCPClient,
    ):
        self.store = store
        self.vision_factory = vision_factory
        self.blender = blender

    def run(self, job_id: str) -> None:
        schematic = self._run_vision(job_id)
        if schematic is None:
            self.store.set_stage(job_id, "drawing", "skipped", SKIPPED_NO_SCHEMATIC)
            self.store.set_stage(job_id, "blender", "skipped", SKIPPED_NO_SCHEMATIC)
            return
        self._run_drawing(job_id, schematic)
        self._run_blender(job_id, schematic)

    def run_blender_only(self, job_id: str) -> None:
        path = self.store.artifact_path(job_id, "schematic")
        try:
            schematic = PartSchematic.model_validate_json(path.read_text("utf-8"))
        except Exception as exc:  # missing or corrupted file
            log.exception("could not load schematic for %s", job_id)
            self.store.set_stage(job_id, "blender", "error", f"Could not load the saved schematic: {exc}")
            return
        self._run_blender(job_id, schematic)

    # -- stages -------------------------------------------------------------------
    def _run_vision(self, job_id: str) -> PartSchematic | None:
        job = self.store.get(job_id)
        assert job is not None
        try:
            provider = self.vision_factory()
            self.store.update(job_id, provider=provider.name)
            self.store.set_stage(job_id, "vision", "running", f"Analyzing the photo with {provider.name}\u2026")
            image = self.store.image_path(job).read_bytes()
            schematic = provider.describe(image, job.image_type)
        except VisionError as exc:
            self.store.set_stage(job_id, "vision", "error", str(exc))
            return None
        except Exception as exc:
            log.exception("vision stage failed for %s", job_id)
            self.store.set_stage(job_id, "vision", "error", f"Unexpected error: {exc}")
            return None
        self.store.write_artifact(job_id, "schematic", schematic.model_dump_json(indent=2))
        self.store.set_stage(
            job_id,
            "vision",
            "done",
            f"{schematic.name}: {len(schematic.features)} feature(s), "
            f"confidence {round(schematic.confidence * 100)}%.",
        )
        return schematic

    def _run_drawing(self, job_id: str, schematic: PartSchematic) -> None:
        self.store.set_stage(job_id, "drawing", "running", "Rendering the technical drawing\u2026")
        try:
            svg = render_drawing(schematic)
        except Exception as exc:
            log.exception("drawing stage failed for %s", job_id)
            self.store.set_stage(job_id, "drawing", "error", f"Could not render the drawing: {exc}")
            return
        self.store.write_artifact(job_id, "drawing", svg)
        self.store.set_stage(job_id, "drawing", "done", "Front, top and right views rendered.")

    def _run_blender(self, job_id: str, schematic: PartSchematic) -> None:
        address = self.blender.address
        self.store.remove_artifact(job_id, "model")
        self.store.update(job_id, blender_stats=None)
        self.store.set_stage(job_id, "blender", "running", f"Building the model in Blender at {address}\u2026")
        try:
            try:
                self.blender.ping(timeout=PREFLIGHT_TIMEOUT_SECONDS, exclusive=True)
            except BlenderTimeoutError:
                self.store.set_stage(job_id, "blender", "unavailable", blender_stalled_hint(address))
                return
            output = self.blender.execute_code(generate_script(schematic))
            glb, stats = parse_output(output)
        except BlenderUnavailableError as exc:
            self.store.set_stage(job_id, "blender", "unavailable", f"{exc} {blender_setup_hint(address)}")
            return
        except BlenderTimeoutError as exc:
            self.store.set_stage(job_id, "blender", "error", str(exc))
            return
        except BlenderError as exc:
            self.store.set_stage(job_id, "blender", "error", str(exc), detail=exc.detail)
            return
        except BlenderOutputError as exc:
            self.store.set_stage(job_id, "blender", "error", str(exc))
            return
        except Exception as exc:
            log.exception("blender stage failed for %s", job_id)
            self.store.set_stage(job_id, "blender", "error", f"Unexpected error: {exc}")
            return
        self.store.write_artifact(job_id, "model", glb)
        self.store.update(job_id, blender_stats=stats)
        version = stats.get("blender_version")
        built_with = f"Blender {version}" if version else "Blender"
        via = f" via the {self.blender.protocol_label}" if self.blender.protocol_label else ""
        self.store.set_stage(
            job_id,
            "blender",
            "done",
            f"Model built with {built_with}{via} and exported as GLB ({len(glb):,} bytes).",
        )
