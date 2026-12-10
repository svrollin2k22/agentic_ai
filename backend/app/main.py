"""FastAPI app: upload a photo, poll the job, fetch the drawing and the GLB model.

Run:  uvicorn app.main:app --reload   (from the backend/ directory)
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .blender_client import PROTOCOL_LABELS, BlenderError, BlenderMCPClient, BlenderTimeoutError
from .config import Settings
from .jobs import JobStore, sniff_image_type
from .pipeline import Pipeline, blender_setup_hint
from .vision import VisionProvider, build_vision_provider, vision_status

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

SVG_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
    "X-Content-Type-Options": "nosniff",
}

_FRONTEND_MISSING = """<!doctype html><meta charset="utf-8"><title>Image to 3D</title>
<body style="font-family:system-ui;max-width:40rem;margin:3rem auto">
<h1>Image &rarr; Schematic &rarr; Blender &rarr; Three.js</h1>
<p>The API is running, but the web UI has not been built.</p>
<ul><li>Development: <code>cd frontend &amp;&amp; npm install &amp;&amp; npm run dev</code>, then open
<a href="http://localhost:5173">http://localhost:5173</a></li>
<li>Production: <code>cd frontend &amp;&amp; npm run build</code>, then reload this page.</li></ul>
<p>API health: <a href="/api/health">/api/health</a></p></body>"""


def create_app(
    settings: Settings | None = None,
    *,
    vision_factory: Callable[[], VisionProvider] | None = None,
    blender_client: BlenderMCPClient | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = JobStore(settings.data_dir / "jobs")
    blender = blender_client or BlenderMCPClient(
        settings.blender_host,
        settings.blender_port,
        connect_timeout=settings.blender_connect_timeout,
        timeout=settings.blender_timeout,
        protocol=settings.blender_protocol,
    )
    pipeline = Pipeline(store, vision_factory or (lambda: build_vision_provider(settings)), blender)
    max_upload = int(settings.max_upload_mb * 1024 * 1024)

    app = FastAPI(title="Image to 3D", version="0.1.0")
    app.state.settings = settings
    app.state.store = store
    app.state.pipeline = pipeline

    def require_job(job_id: str):
        job = store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return job

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        protocol = None
        try:
            protocol = blender.ping()["protocol"]
            blender_state = {
                "reachable": True,
                "busy": False,
                "message": f"Connected to the {PROTOCOL_LABELS[protocol]} in Blender at {blender.address}.",
            }
        except BlenderTimeoutError:
            blender_state = {
                "reachable": True,
                "busy": True,
                "message": (
                    f"Blender at {blender.address} accepted the connection but did not answer: it is "
                    "busy building, showing a dialog, or the add-on's server has stalled."
                ),
            }
        except BlenderError as exc:
            blender_state = {
                "reachable": False,
                "busy": False,
                "message": f"{exc} {blender_setup_hint(blender.address)}",
            }
        return {
            "vision": vision_status(settings),
            "blender": {"address": blender.address, "protocol": protocol, **blender_state},
            "max_upload_mb": settings.max_upload_mb,
        }

    @app.post("/api/jobs", status_code=202)
    async def create_job(background: BackgroundTasks, image: UploadFile = File(...)) -> dict[str, Any]:
        data = await image.read(max_upload + 1)
        if not data:
            raise HTTPException(status_code=400, detail="The uploaded file is empty.")
        if len(data) > max_upload:
            raise HTTPException(
                status_code=413, detail=f"The image is larger than {settings.max_upload_mb:g} MB."
            )
        image_type = sniff_image_type(data)
        if image_type is None:
            raise HTTPException(status_code=415, detail="Unsupported file type. Upload a PNG, JPEG or WebP image.")
        job = store.create(data, image_type, image.filename or "upload")
        background.add_task(pipeline.run, job.id)
        return store.to_dict(job.id)

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        require_job(job_id)
        return store.to_dict(job_id)

    @app.post("/api/jobs/{job_id}/retry-blender", status_code=202)
    def retry_blender(job_id: str, background: BackgroundTasks) -> dict[str, Any]:
        require_job(job_id)
        if not store.has_artifact(job_id, "schematic"):
            raise HTTPException(status_code=409, detail="This job has no schematic to build.")
        if not store.requeue_stage(job_id, "blender", "Queued for another build attempt."):
            raise HTTPException(status_code=409, detail="The job is still running.")
        background.add_task(pipeline.run_blender_only, job_id)
        return store.to_dict(job_id)

    @app.get("/api/jobs/{job_id}/image")
    def get_image(job_id: str) -> FileResponse:
        job = require_job(job_id)
        return FileResponse(store.image_path(job), media_type=job.image_type)

    def artifact_response(job_id: str, artifact: str, media_type: str, headers=None, filename=None):
        require_job(job_id)
        path = store.artifact_path(job_id, artifact)
        if not path.is_file():
            raise HTTPException(status_code=404, detail=f"No {artifact} for this job yet.")
        return FileResponse(path, media_type=media_type, headers=headers, filename=filename)

    @app.get("/api/jobs/{job_id}/schematic")
    def get_schematic(job_id: str) -> FileResponse:
        return artifact_response(job_id, "schematic", "application/json")

    @app.get("/api/jobs/{job_id}/drawing.svg")
    def get_drawing(job_id: str) -> FileResponse:
        return artifact_response(job_id, "drawing", "image/svg+xml", headers=SVG_HEADERS)

    @app.get("/api/jobs/{job_id}/model.glb")
    def get_model(job_id: str) -> FileResponse:
        return artifact_response(job_id, "model", "model/gltf-binary")

    if (settings.frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")
    else:

        @app.get("/", include_in_schema=False)
        def frontend_missing() -> HTMLResponse:
            return HTMLResponse(_FRONTEND_MISSING)

    return app


app = create_app()
