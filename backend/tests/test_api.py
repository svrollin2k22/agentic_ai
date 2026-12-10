import json

import pytest
from fastapi.testclient import TestClient

from app import pipeline as pipeline_module
from app.blender_client import BlenderMCPClient
from app.config import Settings
from app.main import create_app
from tests.conftest import closed_port

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def make_client(tmp_path, port, **overrides):
    settings = Settings(
        **{"vision_provider": "mock", "data_dir": tmp_path, "frontend_dist": tmp_path / "no-dist", **overrides}
    )
    blender = BlenderMCPClient("127.0.0.1", port, connect_timeout=0.5, timeout=5)
    return TestClient(create_app(settings, blender_client=blender)), blender


def run_job(client, data=PNG):
    created = client.post("/api/jobs", files={"image": ("part.png", data, "image/png")})
    assert created.status_code == 202, created.text
    return client.get(f"/api/jobs/{created.json()['id']}").json()


def statuses(job):
    return {name: stage["status"] for name, stage in job["stages"].items()}


def test_photo_becomes_schematic_drawing_and_model(tmp_path, fake_blender):
    client, _ = make_client(tmp_path, fake_blender.port)
    job = run_job(client)

    assert job["finished"] and statuses(job) == {"vision": "done", "drawing": "done", "blender": "done"}
    assert job["schematic"]["name"] == "Flanged bushing"
    drawing = client.get(job["artifacts"]["drawing"])
    assert drawing.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in drawing.headers["content-security-policy"]
    assert client.get(job["artifacts"]["model"]).content.startswith(b"glTF")
    assert client.get(job["artifacts"]["image"]).content == PNG
    assert fake_blender.command_types() == ["ping", "execute_code"]
    assert "Flanged bushing" in fake_blender.commands[1]["params"]["code"]


def test_builds_through_the_blender_lab_extension(tmp_path, fake_blender_lab):
    client, _ = make_client(tmp_path, fake_blender_lab.port)
    job = run_job(client)

    assert job["stages"]["blender"]["status"] == "done"
    assert "Blender Lab MCP extension" in job["stages"]["blender"]["message"]
    assert client.get(job["artifacts"]["model"]).content.startswith(b"glTF")
    executed = [c for c in fake_blender_lab.commands if c.get("type") == "execute"]
    assert len(executed) == 1 and "Flanged bushing" in executed[0]["code"]
    assert client.get("/api/health").json()["blender"]["protocol"] == "blender-lab"


def test_blender_down_is_reported_and_retry_builds_the_model(tmp_path, fake_blender):
    client, blender = make_client(tmp_path, closed_port())
    job = run_job(client)

    assert statuses(job) == {"vision": "done", "drawing": "done", "blender": "unavailable"}
    assert "Connect to MCP server" in job["stages"]["blender"]["message"]
    assert job["artifacts"]["model"] is None and job["artifacts"]["drawing"]

    blender.port = fake_blender.port  # the user starts Blender, then clicks Retry
    retried = client.post(f"/api/jobs/{job['id']}/retry-blender")
    assert retried.status_code == 202
    job = client.get(f"/api/jobs/{job['id']}").json()
    assert job["stages"]["blender"]["status"] == "done"
    assert client.get(job["artifacts"]["model"]).content.startswith(b"glTF")


def test_stalled_blender_fails_fast_without_sending_the_build(tmp_path, fake_blender, monkeypatch):
    monkeypatch.setattr(pipeline_module, "PREFLIGHT_TIMEOUT_SECONDS", 0.3)
    fake_blender.silent = True
    client, _ = make_client(tmp_path, fake_blender.port)
    job = run_job(client)

    assert job["stages"]["blender"]["status"] == "unavailable"
    assert "not processing commands" in job["stages"]["blender"]["message"]
    assert "execute_code" not in fake_blender.command_types()


def test_blender_script_failure_is_surfaced_with_traceback(tmp_path, fake_blender):
    fake_blender.handlers["execute_code"] = lambda p: {
        "status": "error",
        "message": json.dumps({"exception_type": "RuntimeError", "message": "boom", "traceback": "Traceback ..."}),
    }
    client, _ = make_client(tmp_path, fake_blender.port)
    stage = run_job(client)["stages"]["blender"]
    assert stage["status"] == "error"
    assert "RuntimeError: boom" in stage["message"]
    assert stage["detail"] == "Traceback ..."


def test_missing_llm_credentials_stop_the_pipeline_with_guidance(tmp_path):
    client, _ = make_client(tmp_path, closed_port(), vision_provider="auto")
    job = run_job(client)

    assert statuses(job) == {"vision": "error", "drawing": "skipped", "blender": "skipped"}
    assert "OPENAI_API_KEY" in job["stages"]["vision"]["message"]
    assert "VISION_PROVIDER=mock" in job["stages"]["vision"]["message"]
    assert client.post(f"/api/jobs/{job['id']}/retry-blender").status_code == 409


@pytest.mark.parametrize(
    "data,status",
    [(b"", 400), (b"GIF89a" + b"\x00" * 20, 415), (b"<svg onload='x'/>", 415)],
)
def test_rejects_empty_or_unsupported_uploads(tmp_path, data, status):
    client, _ = make_client(tmp_path, closed_port())
    response = client.post("/api/jobs", files={"image": ("x.png", data, "image/png")})
    assert response.status_code == status


def test_rejects_oversized_uploads(tmp_path):
    client, _ = make_client(tmp_path, closed_port(), max_upload_mb=0.00001)
    response = client.post("/api/jobs", files={"image": ("x.png", PNG, "image/png")})
    assert response.status_code == 413


@pytest.mark.parametrize("path", ["/api/jobs/" + "0" * 32, "/api/jobs/not-a-job/model.glb", "/api/jobs/..%2F..%2Fetc"])
def test_unknown_or_malformed_job_ids_are_404(tmp_path, path):
    client, _ = make_client(tmp_path, closed_port())
    assert client.get(path).status_code == 404


def test_health_reports_vision_and_blender_state(tmp_path, fake_blender):
    client, blender = make_client(tmp_path, fake_blender.port)
    health = client.get("/api/health").json()
    assert health["vision"] == {"provider": "mock", "configured": True, "message": health["vision"]["message"]}
    assert health["blender"]["reachable"] is True

    blender.port = closed_port()
    health = client.get("/api/health").json()
    assert health["blender"]["reachable"] is False
    assert "MCP for Blender" in health["blender"]["message"]
