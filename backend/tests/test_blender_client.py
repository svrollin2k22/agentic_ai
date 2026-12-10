import json

import pytest

from app.blender_client import (
    BlenderCommandError,
    BlenderMCPClient,
    BlenderTimeoutError,
    BlenderUnavailableError,
)
from tests.conftest import closed_port


def client_for(port: int, timeout: float = 5) -> BlenderMCPClient:
    return BlenderMCPClient("127.0.0.1", port, connect_timeout=1, timeout=timeout)


def test_execute_code_reassembles_a_large_chunked_reply(fake_blender):
    big = "x" * 300_000 + "\u00e9"  # multi-byte char may straddle a chunk boundary
    fake_blender.handlers["execute_code"] = lambda p: {"status": "success", "result": {"result": big}}
    fake_blender.chunk_size = 4096
    assert client_for(fake_blender.port).execute_code("print('hi')") == big
    assert fake_blender.commands[-1] == {"type": "execute_code", "params": {"code": "print('hi')"}}


def test_nothing_listening_is_reported_as_unavailable():
    with pytest.raises(BlenderUnavailableError, match="Could not connect"):
        client_for(closed_port()).execute_code("pass")


def test_connected_but_silent_blender_times_out(fake_blender):
    fake_blender.silent = True
    with pytest.raises(BlenderTimeoutError):
        client_for(fake_blender.port, timeout=0.3).execute_code("pass")


def test_script_errors_carry_the_traceback(fake_blender):
    fake_blender.handlers["execute_code"] = lambda p: {
        "status": "error",
        "message": json.dumps(
            {"exception_type": "RuntimeError", "message": "boom", "traceback": "Traceback (most recent call last)"}
        ),
    }
    with pytest.raises(BlenderCommandError) as info:
        client_for(fake_blender.port).execute_code("raise RuntimeError('boom')")
    assert "RuntimeError: boom" in str(info.value)
    assert info.value.detail.startswith("Traceback")


def test_ping_falls_back_to_scene_info_for_older_addons(fake_blender):
    del fake_blender.handlers["ping"]
    fake_blender.handlers["get_scene_info"] = lambda p: {"status": "success", "result": {"name": "Scene"}}
    assert client_for(fake_blender.port).ping() == {
        "protocol": "blender-mcp",
        "command": "get_scene_info",
        "scene": "Scene",
    }
    assert fake_blender.command_types() == ["ping", "get_scene_info"]


def test_detects_blender_lab_extension_and_uses_its_framing(fake_blender_lab):
    fake_blender_lab.lab_handler = lambda code: {"status": "ok", "result": {}, "stdout": f"ran {len(code)}\n"}
    client = client_for(fake_blender_lab.port)

    assert client.ping() == {"protocol": "blender-lab", "command": "ping"}
    assert client.execute_code("print('hi')") == "ran 11\n"
    assert fake_blender_lab.commands[-1] == {"type": "execute", "code": "print('hi')", "strict_json": True}


def test_blender_lab_tracebacks_are_summarized(fake_blender_lab):
    traceback = 'Traceback (most recent call last):\n  File "<string>", line 1\nRuntimeError: boom\n'
    fake_blender_lab.lab_handler = lambda code: {"status": "error", "message": traceback}
    with pytest.raises(BlenderCommandError) as info:
        client_for(fake_blender_lab.port).execute_code("raise RuntimeError('boom')")
    assert str(info.value) == "Blender script failed - RuntimeError: boom"
    assert info.value.detail.startswith("Traceback")
