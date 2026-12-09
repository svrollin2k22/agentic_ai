"""Stage 3b: a minimal client for the blender-mcp add-on's TCP socket.

The add-on (https://github.com/ahujasid/blender-mcp) runs a socket server inside Blender
(default localhost:9876). Each request is one JSON document `{"type": ..., "params": {...}}`
and each reply is one JSON document `{"status": "success", "result": ...}` or
`{"status": "error", "message": ...}`, with no framing, so we read until the reply parses.
This is the same socket the `blender-mcp` MCP server talks to; the app connects to it
directly so it needs no MCP host process.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
from typing import Any


class BlenderError(Exception):
    """Base class; messages are safe to show to users."""

    def __init__(self, message: str, detail: str | None = None):
        super().__init__(message)
        self.detail = detail


class BlenderUnavailableError(BlenderError):
    """Nothing is listening (Blender closed, add-on disabled or not connected)."""


class BlenderTimeoutError(BlenderError):
    """Blender accepted the connection but did not answer in time."""


class BlenderCommandError(BlenderError):
    """Blender answered with an error (e.g. the script raised)."""


class BlenderMCPClient:
    def __init__(
        self,
        host: str = "localhost",
        port: int = 9876,
        connect_timeout: float = 3.0,
        timeout: float = 180.0,
    ):
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        # Blender runs commands one at a time on its main thread; serialize ours so one
        # job's long build doesn't eat into another job's timeout.
        self._lock = threading.Lock()

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    def send_command(
        self,
        command_type: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
        exclusive: bool = True,
    ) -> Any:
        payload = json.dumps({"type": command_type, "params": params or {}}).encode("utf-8")
        timeout = self.timeout if timeout is None else timeout
        with self._lock if exclusive else contextlib.nullcontext():
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
            except OSError as exc:
                raise BlenderUnavailableError(
                    f"Could not connect to the Blender MCP add-on at {self.address} ({_reason(exc)})."
                ) from exc
            with sock:
                try:
                    sock.settimeout(timeout)
                    sock.sendall(payload)
                    reply = self._read_reply(sock)
                except socket.timeout as exc:
                    raise BlenderTimeoutError(
                        f"Blender at {self.address} did not answer within {timeout:g} s. It may be busy "
                        "or showing a modal dialog; increase BLENDER_TIMEOUT_SECONDS for large parts."
                    ) from exc
                except OSError as exc:
                    raise BlenderUnavailableError(
                        f"The connection to Blender at {self.address} was lost ({_reason(exc)})."
                    ) from exc

        if not isinstance(reply, dict):
            raise BlenderCommandError("Blender sent an unexpected reply.", detail=repr(reply)[:2000])
        if reply.get("status") == "error":
            raise _command_error(str(reply.get("message", "Unknown error")))
        return reply.get("result")

    @staticmethod
    def _read_reply(sock: socket.socket) -> Any:
        buffer = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
            if not buffer.rstrip().endswith(b"}"):
                continue
            try:
                return json.loads(buffer.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
        if buffer:
            raise BlenderCommandError(
                "Blender closed the connection before sending a complete reply.",
                detail=buffer[-2000:].decode("utf-8", "replace"),
            )
        raise BlenderUnavailableError("Blender closed the connection without replying.")

    def ping(self, timeout: float | None = None, exclusive: bool = False) -> dict[str, Any]:
        """Cheap liveness check; falls back to get_scene_info for older add-on versions.

        By default not serialized with builds, so a health check reports "busy"
        (BlenderTimeoutError) while a build runs instead of blocking behind it."""
        timeout = self.connect_timeout if timeout is None else timeout
        try:
            self.send_command("ping", timeout=timeout, exclusive=exclusive)
            return {"command": "ping"}
        except BlenderCommandError as exc:
            if "unknown command" not in str(exc).lower():
                raise
        result = self.send_command("get_scene_info", timeout=timeout, exclusive=exclusive)
        info: dict[str, Any] = {"command": "get_scene_info"}
        if isinstance(result, dict) and "name" in result:
            info["scene"] = result["name"]
        return info

    def execute_code(self, code: str, timeout: float | None = None) -> str:
        """Run Python inside Blender and return its captured stdout."""
        result = self.send_command("execute_code", {"code": code}, timeout=timeout)
        if isinstance(result, dict):
            return str(result.get("result", ""))
        return "" if result is None else str(result)


def _reason(exc: OSError) -> str:
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, socket.timeout):
        return "timed out"
    return exc.strerror or exc.__class__.__name__


def _command_error(message: str) -> BlenderCommandError:
    """The add-on reports script failures as a JSON string with type/message/traceback."""
    try:
        parsed = json.loads(message)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict) and "message" in parsed:
        summary = f"{parsed.get('exception_type', 'Error')}: {parsed['message']}"
        return BlenderCommandError(f"Blender script failed - {summary}", detail=parsed.get("traceback"))
    return BlenderCommandError(f"Blender reported an error: {message}")
