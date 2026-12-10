"""File-backed job store. Each job lives in DATA_DIR/jobs/<id>/ with its artifacts:
input.<ext>, schematic.json, drawing.svg, model.glb and job.json (status)."""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
STAGES = ("vision", "drawing", "blender")
STAGE_STATUSES = ("pending", "running", "done", "error", "unavailable", "skipped")
ACTIVE_STATUSES = ("pending", "running")

IMAGE_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
ARTIFACT_FILES = {"schematic": "schematic.json", "drawing": "drawing.svg", "model": "model.glb"}
ARTIFACT_ROUTES = {"image": "image", "schematic": "schematic", "drawing": "drawing.svg", "model": "model.glb"}


def sniff_image_type(data: bytes) -> str | None:
    """Detect the image type from magic bytes rather than trusting the upload's headers."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@dataclass
class Stage:
    status: str = "pending"
    message: str | None = None
    detail: str | None = None
    started_at: float | None = None
    finished_at: float | None = None


@dataclass
class Job:
    id: str
    created_at: float
    image_name: str
    image_type: str
    stages: dict[str, Stage] = field(default_factory=lambda: {name: Stage() for name in STAGES})
    provider: str | None = None
    blender_stats: dict[str, Any] | None = None
    revision: int = 0

    @property
    def finished(self) -> bool:
        return all(stage.status not in ACTIVE_STATUSES for stage in self.stages.values())


class JobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()

    # -- paths -----------------------------------------------------------------
    def job_dir(self, job_id: str) -> Path:
        if not JOB_ID_RE.match(job_id):
            raise KeyError(job_id)
        return self.root / job_id

    def image_path(self, job: Job) -> Path:
        return self.job_dir(job.id) / f"input.{IMAGE_EXTENSIONS[job.image_type]}"

    def artifact_path(self, job_id: str, artifact: str) -> Path:
        return self.job_dir(job_id) / ARTIFACT_FILES[artifact]

    # -- lifecycle ---------------------------------------------------------------
    def create(self, image: bytes, image_type: str, filename: str) -> Job:
        if image_type not in IMAGE_EXTENSIONS:
            raise ValueError(f"unsupported image type {image_type}")
        job = Job(
            id=uuid.uuid4().hex,
            created_at=time.time(),
            image_name=os.path.basename(filename or "upload")[:120] or "upload",
            image_type=image_type,
        )
        directory = self.job_dir(job.id)
        directory.mkdir(parents=True, exist_ok=False)
        self.image_path(job).write_bytes(image)
        with self._lock:
            self._jobs[job.id] = job
            self._save(job)
        return job

    def get(self, job_id: str) -> Job | None:
        if not JOB_ID_RE.match(job_id or ""):
            return None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                job = self._load(job_id)
                if job is not None:
                    self._jobs[job_id] = job
            return job

    def set_stage(
        self, job_id: str, stage: str, status: str, message: str | None = None, detail: str | None = None
    ) -> None:
        if stage not in STAGES or status not in STAGE_STATUSES:
            raise ValueError(f"invalid stage update {stage}={status}")
        with self._lock:
            job = self._require(job_id)
            state = job.stages[stage]
            now = time.time()
            if status == "running":
                state.started_at, state.finished_at = now, None
            elif status == "pending":
                state.started_at = state.finished_at = None
            else:
                state.finished_at = now
            state.status, state.message, state.detail = status, message, detail
            job.revision += 1
            self._save(job)

    def requeue_stage(self, job_id: str, stage: str, message: str) -> bool:
        """Atomically move a stage of a finished job back to pending; False if the job is busy."""
        with self._lock:
            job = self._require(job_id)
            if not job.finished:
                return False
            self.set_stage(job_id, stage, "pending", message)
            return True

    def update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._require(job_id)
            for key, value in fields.items():
                if not hasattr(job, key) or key in ("id", "stages"):
                    raise AttributeError(key)
                setattr(job, key, value)
            job.revision += 1
            self._save(job)

    def write_artifact(self, job_id: str, artifact: str, data: bytes | str) -> None:
        path = self.artifact_path(job_id, artifact)
        tmp = path.with_suffix(path.suffix + ".tmp")
        if isinstance(data, str):
            tmp.write_text(data, encoding="utf-8")
        else:
            tmp.write_bytes(data)
        os.replace(tmp, path)

    def remove_artifact(self, job_id: str, artifact: str) -> None:
        self.artifact_path(job_id, artifact).unlink(missing_ok=True)

    def has_artifact(self, job_id: str, artifact: str) -> bool:
        return self.artifact_path(job_id, artifact).is_file()

    def to_dict(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            job = copy.deepcopy(self._require(job_id))
        artifacts: dict[str, str | None] = {}
        base = f"/api/jobs/{job.id}"
        for name, route in ARTIFACT_ROUTES.items():
            path = self.image_path(job) if name == "image" else self.artifact_path(job.id, name)
            try:
                # The file's mtime busts browser caches only when the artifact really changes
                # (e.g. a rebuilt model), so polling doesn't re-download or reload anything.
                artifacts[name] = f"{base}/{route}?v={path.stat().st_mtime_ns}"
            except OSError:
                artifacts[name] = None
        schematic = None
        if artifacts["schematic"]:
            try:
                schematic = json.loads(self.artifact_path(job.id, "schematic").read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                schematic = None
        return {
            "id": job.id,
            "created_at": job.created_at,
            "image_name": job.image_name,
            "provider": job.provider,
            "finished": job.finished,
            "revision": job.revision,
            "stages": {name: asdict(stage) for name, stage in job.stages.items()},
            "artifacts": artifacts,
            "schematic": schematic,
            "blender": job.blender_stats,
        }

    # -- persistence ---------------------------------------------------------------
    def _require(self, job_id: str) -> Job:
        job = self.get(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def _save(self, job: Job) -> None:
        path = self.job_dir(job.id) / "job.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(asdict(job), indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def _load(self, job_id: str) -> Job | None:
        path = self.job_dir(job_id) / "job.json"
        try:
            raw = json.loads(path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        stages = {name: Stage(**raw.get("stages", {}).get(name, {})) for name in STAGES}
        for stage in stages.values():
            # A job interrupted by a server restart can never resume its running stage.
            if stage.status in ACTIVE_STATUSES:
                stage.status = "error"
                stage.message = "Interrupted because the server restarted."
        raw["stages"] = stages
        try:
            return Job(**raw)
        except TypeError:
            return None
