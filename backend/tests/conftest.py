import base64
import json
import socket
import threading
import time

import pytest

from app.blender_script import GLB_BEGIN, GLB_END, STATS_BEGIN, STATS_END
from app.schema import load_sample_schematic

FAKE_GLB = b"glTF" + b"\x02\x00\x00\x00" + b"\x00" * 64


def fake_build_output(glb: bytes = FAKE_GLB, stats: dict | None = None) -> str:
    stats = stats if stats is not None else {"vertices": 8, "blender_version": "fake"}
    encoded = base64.b64encode(glb).decode()
    return f"{GLB_BEGIN}{encoded}{GLB_END}\n{STATS_BEGIN}{json.dumps(stats)}{STATS_END}\n"


def closed_port() -> int:
    """A localhost port with nothing listening on it."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeBlenderServer:
    """Speaks an add-on protocol on an ephemeral localhost port.

    protocol="blender-mcp": MCP for Blender (unframed JSON, {"type", "params"} commands).
    protocol="blender-lab": Blender Lab MCP extension (NUL-framed {"type": "execute", "code"}).
    """

    def __init__(self, protocol: str = "blender-mcp"):
        self.protocol = protocol
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.commands: list[dict] = []
        self.handlers = {
            "ping": lambda params: {"status": "success", "result": {"pong": True}},
            "execute_code": lambda params: {
                "status": "success",
                "result": {"executed": True, "result": fake_build_output()},
            },
        }
        self.lab_handler = lambda code: {"status": "ok", "result": {}, "stdout": fake_build_output()}
        self.silent = False  # accept connections but never answer (a stalled add-on)
        self.chunk_size: int | None = None
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            conn.settimeout(5)
            buffer = b""
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buffer += chunk
                if self.protocol == "blender-lab":
                    if b"\0" not in buffer:
                        continue
                    command = json.loads(buffer[: buffer.index(b"\0")])
                    break
                try:
                    command = json.loads(buffer)
                    break
                except ValueError:
                    continue
            self.commands.append(command)
            if self.silent:
                self._stop.wait(10)
                return
            if self.protocol == "blender-lab":
                if command.get("type") != "execute":
                    reply = {"status": "error", "message": f"Unknown request type: {command.get('type')!r}"}
                else:
                    reply = self.lab_handler(command["code"])
                conn.sendall(json.dumps(reply).encode() + b"\0")
                return
            handler = self.handlers.get(command["type"])
            reply = (
                handler(command.get("params", {}))
                if handler
                else {"status": "error", "message": f"Unknown command type: {command['type']}"}
            )
            data = json.dumps(reply).encode()
            if self.chunk_size:
                for i in range(0, len(data), self.chunk_size):
                    conn.sendall(data[i : i + self.chunk_size])
                    time.sleep(0.001)
            else:
                conn.sendall(data)

    def command_types(self) -> list[str]:
        return [c["type"] for c in self.commands]

    def close(self):
        self._stop.set()
        self.sock.close()


@pytest.fixture
def fake_blender():
    server = FakeBlenderServer()
    yield server
    server.close()


@pytest.fixture
def fake_blender_lab(monkeypatch):
    from app import blender_client

    monkeypatch.setattr(blender_client, "_PROBE_SECONDS", 0.2)  # keep protocol detection quick
    server = FakeBlenderServer(protocol="blender-lab")
    yield server
    server.close()


@pytest.fixture
def sample():
    return load_sample_schematic()


@pytest.fixture
def sample_dict(sample):
    return sample.model_dump(mode="json")
