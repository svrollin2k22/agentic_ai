"""Runtime settings, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent

VISION_PROVIDERS = ("auto", "openai", "azure", "mock")
BLENDER_PROTOCOLS = ("auto", "blender-lab", "blender-mcp")


def load_dotenv_files() -> None:
    """Load `.env` from the repo root and backend dir without overriding real env vars."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - python-dotenv is a declared dependency
        return
    for candidate in (REPO_ROOT / ".env", BACKEND_DIR / ".env"):
        if candidate.is_file():
            load_dotenv(candidate, override=False)


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _float(env: Mapping[str, str], key: str, default: float) -> float:
    raw = _clean(env.get(key))
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {key} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class Settings:
    vision_provider: str = "auto"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o"
    openai_base_url: str | None = None
    azure_openai_endpoint: str | None = None
    azure_openai_api_key: str | None = None
    azure_openai_deployment: str | None = None
    azure_openai_api_version: str = "2024-10-21"
    vision_timeout: float = 120.0
    blender_host: str = "127.0.0.1"
    blender_port: int = 9876
    blender_protocol: str = "auto"
    blender_connect_timeout: float = 3.0
    blender_timeout: float = 180.0
    data_dir: Path = BACKEND_DIR / "data"
    max_upload_mb: float = 10.0
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        if env is None:
            load_dotenv_files()
            env = os.environ
        provider = (_clean(env.get("VISION_PROVIDER")) or "auto").lower()
        if provider not in VISION_PROVIDERS:
            raise ValueError(
                f"VISION_PROVIDER must be one of {', '.join(VISION_PROVIDERS)}; got {provider!r}"
            )
        port_raw = _clean(env.get("BLENDER_MCP_PORT")) or "9876"
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise ValueError(f"BLENDER_MCP_PORT must be an integer, got {port_raw!r}") from exc
        protocol = (_clean(env.get("BLENDER_MCP_PROTOCOL")) or "auto").lower()
        if protocol not in BLENDER_PROTOCOLS:
            raise ValueError(
                f"BLENDER_MCP_PROTOCOL must be one of {', '.join(BLENDER_PROTOCOLS)}; got {protocol!r}"
            )
        data_dir = _clean(env.get("DATA_DIR"))
        frontend_dist = _clean(env.get("FRONTEND_DIST"))
        return cls(
            vision_provider=provider,
            openai_api_key=_clean(env.get("OPENAI_API_KEY")),
            openai_model=_clean(env.get("OPENAI_MODEL")) or cls.openai_model,
            openai_base_url=_clean(env.get("OPENAI_BASE_URL")),
            azure_openai_endpoint=_clean(env.get("AZURE_OPENAI_ENDPOINT")),
            azure_openai_api_key=_clean(env.get("AZURE_OPENAI_API_KEY")),
            azure_openai_deployment=_clean(env.get("AZURE_OPENAI_DEPLOYMENT")),
            azure_openai_api_version=_clean(env.get("AZURE_OPENAI_API_VERSION"))
            or cls.azure_openai_api_version,
            vision_timeout=_float(env, "VISION_TIMEOUT_SECONDS", cls.vision_timeout),
            blender_host=_clean(env.get("BLENDER_MCP_HOST")) or cls.blender_host,
            blender_port=port,
            blender_protocol=protocol,
            blender_connect_timeout=_float(
                env, "BLENDER_CONNECT_TIMEOUT_SECONDS", cls.blender_connect_timeout
            ),
            blender_timeout=_float(env, "BLENDER_TIMEOUT_SECONDS", cls.blender_timeout),
            data_dir=Path(data_dir) if data_dir else cls.data_dir,
            max_upload_mb=_float(env, "MAX_UPLOAD_MB", cls.max_upload_mb),
            frontend_dist=Path(frontend_dist) if frontend_dist else cls.frontend_dist,
        )
