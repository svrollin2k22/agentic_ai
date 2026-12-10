"""Stage 3b: a minimal client for the Blender MCP add-ons' TCP sockets.

Two add-ons are supported. Both run a socket server inside Blender, default 127.0.0.1:9876,
that executes Python on Blender's main thread:

* ``blender-lab``: Blender Lab's official "MCP" extension (https://www.blender.org/lab/mcp-server/,
  Blender 5.1+). One request per connection:
  ``{"type": "execute", "code": ..., "strict_json": true}`` followed by a NUL byte, answered by
  ``{"status": "ok"|"error", "result": {...}, "message": ..., "stdout": ...}`` plus a NUL byte.
* ``blender-mcp``: the community "MCP for Blender" add-on (https://github.com/ahujasid/blender-mcp).
  Requests are ``{"type": ..., "params": {...}}`` and replies ``{"status": "success"|"error", ...}``,
  with no framing at all, so a reply is read until it parses.

With ``protocol="auto"`` the client detects which one is listening on a single connection. It sends
an unframed ``ping``: MCP for Blender answers it right away, while Blender Lab waits for the NUL
terminator. If there's no answer, it sends the NUL, and Blender Lab then replies
"Unknown request type". These are the same sockets the add-ons' own MCP servers use; the app
connects directly, so it needs no MCP host process.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from typing import Any

PROTOCOL_AUTO = "auto"
PROTOCOL_BLENDER_LAB = "blender-lab"
PROTOCOL_BLENDER_MCP = "blender-mcp"
PROTOCOLS = (PROTOCOL_AUTO, PROTOCOL_BLENDER_LAB, PROTOCOL_BLENDER_MCP)
PROTOCOL_LABELS = {
    PROTOCOL_BLENDER_LAB: "Blender Lab MCP extension",
    PROTOCOL_BLENDER_MCP: "MCP for Blender add-on",
}

# How long to wait for an unframed reply before assuming a NUL-framed (Blender Lab) server.
_PROBE_SECONDS = 1.0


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
        host: str = "127.0.0.1",
        port: int = 9876,
        connect_timeout: float = 3.0,
        timeout: float = 180.0,
        protocol: str = PROTOCOL_AUTO,
    ):
        if protocol not in PROTOCOLS:
            raise ValueError(f"protocol must be one of {', '.join(PROTOCOLS)}")
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        self.protocol = protocol
        # Last protocol seen on the socket (auto mode); re-detected by every ping.
        self.detected_protocol: str | None = None if protocol == PROTOCOL_AUTO else protocol
        # Blender runs commands one at a time on its main thread; serialize ours so one
        # job's long build doesn't eat into another job's timeout.
        self._lock = threading.Lock()

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def protocol_label(self) -> str | None:
        return PROTOCOL_LABELS.get(self.detected_protocol or "")

    # -- public API ------------------------------------------------------------------
    def ping(self, timeout: float | None = None, exclusive: bool = False) -> dict[str, Any]:
        """Check Blender answers (and, in auto mode, which add-on is listening).

        Not serialized with builds by default, so a health check reports "busy"
        (BlenderTimeoutError) while a build runs instead of blocking behind it."""
        timeout = self.connect_timeout if timeout is None else timeout
        with self._guard(exclusive):
            reply: dict[str, Any] = {}
            if self.protocol == PROTOCOL_BLENDER_LAB:
                self._lab_execute("result = {'pong': True}", timeout)
                protocol = PROTOCOL_BLENDER_LAB
            elif self.protocol == PROTOCOL_BLENDER_MCP:
                protocol, reply = PROTOCOL_BLENDER_MCP, self._mcp_request("ping", {}, timeout)
            else:
                protocol, reply = self._detect(timeout)
            self.detected_protocol = protocol

            info: dict[str, Any] = {"protocol": protocol, "command": "ping"}
            if protocol == PROTOCOL_BLENDER_MCP and reply.get("status") == "error":
                message = str(reply.get("message", ""))
                if "unknown command" not in message.lower():
                    raise _mcp_error(message)
                # Older MCP for Blender versions have no ping command.
                result = _mcp_result(self._mcp_request("get_scene_info", {}, timeout))
                info["command"] = "get_scene_info"
                if isinstance(result, dict) and "name" in result:
                    info["scene"] = result["name"]
            return info

    def execute_code(self, code: str, timeout: float | None = None) -> str:
        """Run Python inside Blender and return its captured stdout."""
        timeout = self.timeout if timeout is None else timeout
        with self._lock:
            protocol = self.detected_protocol
            if protocol is None:
                protocol, _ = self._detect(max(self.connect_timeout, 2 * _PROBE_SECONDS))
                self.detected_protocol = protocol
            if protocol == PROTOCOL_BLENDER_LAB:
                return self._lab_execute(code, timeout)
            result = _mcp_result(self._mcp_request("execute_code", {"code": code}, timeout))
        if isinstance(result, dict):
            return str(result.get("result", ""))
        return "" if result is None else str(result)

    def send_command(self, command_type: str, params: dict[str, Any] | None = None, timeout: float | None = None):
        """Send a raw MCP for Blender command (only meaningful for that add-on)."""
        timeout = self.timeout if timeout is None else timeout
        with self._lock:
            return _mcp_result(self._mcp_request(command_type, params or {}, timeout))

    # -- protocol implementations -------------------------------------------------------
    def _guard(self, exclusive: bool):
        return self._lock if exclusive else contextlib.nullcontext()

    def _connect(self) -> socket.socket:
        try:
            return socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        except OSError as exc:
            raise BlenderUnavailableError(
                f"Could not connect to a Blender MCP add-on at {self.address} ({_reason(exc)})."
            ) from exc

    def _timeout_error(self, timeout: float) -> BlenderTimeoutError:
        return BlenderTimeoutError(
            f"Blender at {self.address} did not answer within {timeout:g} s. It may be busy or showing "
            "a modal dialog; increase BLENDER_TIMEOUT_SECONDS for large parts."
        )

    def _lost(self, exc: OSError) -> BlenderUnavailableError:
        return BlenderUnavailableError(f"The connection to Blender at {self.address} was lost ({_reason(exc)}).")

    def _mcp_request(self, command_type: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        payload = json.dumps({"type": command_type, "params": params}).encode("utf-8")
        with self._connect() as sock:
            try:
                sock.settimeout(timeout)
                sock.sendall(payload)
                reply, _ = _read_reply(sock)
            except socket.timeout as exc:
                raise self._timeout_error(timeout) from exc
            except OSError as exc:
                raise self._lost(exc) from exc
        return _as_dict(reply)

    def _lab_execute(self, code: str, timeout: float) -> str:
        payload = json.dumps({"type": "execute", "code": code, "strict_json": True}).encode("utf-8") + b"\0"
        with self._connect() as sock:
            try:
                sock.settimeout(timeout)
                sock.sendall(payload)
                reply, _ = _read_reply(sock)
            except socket.timeout as exc:
                raise self._timeout_error(timeout) from exc
            except OSError as exc:
                raise self._lost(exc) from exc
        reply = _as_dict(reply)
        if reply.get("status") != "ok":
            raise _lab_error(str(reply.get("message", "Unknown error")), reply)
        return str(reply.get("stdout", ""))

    def _detect(self, timeout: float) -> tuple[str, dict[str, Any]]:
        """Identify the add-on with one connection (see the module docstring)."""
        deadline = time.monotonic() + timeout
        with self._connect() as sock:
            try:
                sock.settimeout(min(_PROBE_SECONDS, timeout / 2))
                sock.sendall(json.dumps({"type": "ping", "params": {}}).encode("utf-8"))
                try:
                    reply, framed = _read_reply(sock)
                except socket.timeout:
                    sock.settimeout(max(deadline - time.monotonic(), 0.05))
                    sock.sendall(b"\0")
                    reply, framed = _read_reply(sock)
            except socket.timeout as exc:
                raise self._timeout_error(timeout) from exc
            except OSError as exc:
                raise self._lost(exc) from exc
        return (PROTOCOL_BLENDER_LAB if framed else PROTOCOL_BLENDER_MCP), _as_dict(reply)


def _read_reply(sock: socket.socket) -> tuple[Any, bool]:
    """Read one JSON reply; returns (value, framed_by_nul)."""
    buffer = b""
    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buffer += chunk
        if b"\0" in buffer:
            body = buffer[: buffer.index(b"\0")]
            try:
                return json.loads(body.decode("utf-8")), True
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise BlenderCommandError(
                    "Blender sent a reply that is not valid JSON.", detail=body[-2000:].decode("utf-8", "replace")
                ) from exc
        if not buffer.rstrip().endswith(b"}"):
            continue
        try:
            return json.loads(buffer.decode("utf-8")), False
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
    if buffer:
        raise BlenderCommandError(
            "Blender closed the connection before sending a complete reply.",
            detail=buffer[-2000:].decode("utf-8", "replace"),
        )
    raise BlenderUnavailableError("Blender closed the connection without replying.")


def _as_dict(reply: Any) -> dict[str, Any]:
    if not isinstance(reply, dict):
        raise BlenderCommandError("Blender sent an unexpected reply.", detail=repr(reply)[:2000])
    return reply


def _mcp_result(reply: dict[str, Any]) -> Any:
    if reply.get("status") == "error":
        raise _mcp_error(str(reply.get("message", "Unknown error")))
    return reply.get("result")


def _reason(exc: OSError) -> str:
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused"
    if isinstance(exc, socket.timeout):
        return "timed out"
    return exc.strerror or exc.__class__.__name__


def _mcp_error(message: str) -> BlenderCommandError:
    """MCP for Blender reports script failures as a JSON string with type/message/traceback."""
    try:
        parsed = json.loads(message)
    except (json.JSONDecodeError, TypeError):
        parsed = None
    if isinstance(parsed, dict) and "message" in parsed:
        summary = f"{parsed.get('exception_type', 'Error')}: {parsed['message']}"
        return BlenderCommandError(f"Blender script failed - {summary}", detail=parsed.get("traceback"))
    return BlenderCommandError(f"Blender reported an error: {message}")


def _lab_error(message: str, reply: dict[str, Any]) -> BlenderCommandError:
    """Blender Lab reports script failures as a full traceback string."""
    lines = [line for line in message.strip().splitlines() if line.strip()]
    if len(lines) > 1 and lines[0].startswith("Traceback"):
        detail = message
        stderr = str(reply.get("stderr", "")).strip()
        if stderr:
            detail += "\n--- stderr ---\n" + stderr
        return BlenderCommandError(f"Blender script failed - {lines[-1].strip()}", detail=detail)
    return BlenderCommandError(f"Blender reported an error: {message.strip() or 'Unknown error'}")
