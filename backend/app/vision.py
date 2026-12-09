"""Stage 1: photo -> PartSchematic using a vision LLM (OpenAI / Azure OpenAI) or a mock."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import ValidationError

from .config import Settings
from .schema import MAX_FEATURES, PartSchematic, load_sample_schematic

SYSTEM_PROMPT = f"""You are a senior mechanical drafter. From a single photo of a mechanical part or
object, produce a constructive-solid-geometry (CSG) schematic that can be drawn as a
technical drawing and rebuilt as a 3D model.

Conventions:
- Right-handed coordinates, Z up. Origin at the center of the part's footprint; the bottom
  face of the part sits on z = 0.
- X = length (left/right as seen in the front view), Y = width/depth, Z = height.
- Every feature is axis-aligned. Cylinders and cones run along axis x, y or z, and their
  `center` is the midpoint of that axis. Box `center` is the box center.
- The finished part = union of all 'add' features minus union of all 'subtract' features.
  Use 'subtract' for holes, bores, slots, keyways, pockets and cut-outs.
- Make through-holes and cuts slightly longer (about 1-2 units) than the material they cut so
  the result is clean.
- Estimate real-world dimensions from visual cues (fasteners, standard sizes, threads,
  proportions). If there is no scale reference, choose a plausible size and say so in
  `assumptions`.
- Prefer a small number of meaningful features (typically 2-20, never more than {MAX_FEATURES}).
- `overall` is the bounding box of the finished part.
- `callouts` are the key dimensions a drafter would annotate.
- `edge_finish` describes a uniform fillet/chamfer on sharp edges if one is visible, else 'none'.
- `confidence` (0-1) reflects how well the photo supports the schematic.
If the photo does not clearly show a manufactured part, still return your best guess and use a
low confidence."""

USER_PROMPT = "Create the CSG schematic for the part shown in this photo."


class VisionError(Exception):
    """The vision stage failed; the message is safe to show to users."""


class VisionNotConfiguredError(VisionError):
    pass


class VisionProvider(Protocol):
    name: str

    def describe(self, image: bytes, mime_type: str) -> PartSchematic: ...


@dataclass
class MockVisionProvider:
    """Returns the bundled sample schematic without calling any API."""

    name: str = "mock"

    def describe(self, image: bytes, mime_type: str) -> PartSchematic:
        return load_sample_schematic()


class OpenAIVisionProvider:
    """Calls an OpenAI-compatible chat-completions endpoint with strict structured outputs."""

    def __init__(self, client: Any, model: str, name: str, timeout: float = 120.0):
        self.client = client
        self.model = model
        self.name = name
        self.timeout = timeout

    def build_messages(self, image: bytes, mime_type: str) -> list[dict[str, Any]]:
        data_url = f"data:{mime_type};base64,{base64.b64encode(image).decode('ascii')}"
        return [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": USER_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url, "detail": "high"}},
                ],
            },
        ]

    def describe(self, image: bytes, mime_type: str) -> PartSchematic:
        import openai

        try:
            completion = self.client.chat.completions.parse(
                model=self.model,
                messages=self.build_messages(image, mime_type),
                response_format=PartSchematic,
                timeout=self.timeout,
            )
        except ValidationError as exc:
            raise VisionError(
                f"The model returned a schematic that failed validation: {_summarize(exc)}"
            ) from exc
        except openai.LengthFinishReasonError as exc:
            raise VisionError("The model's response was cut off before the schematic was complete.") from exc
        except openai.AuthenticationError as exc:
            raise VisionError(
                f"{self.name} rejected the credentials (HTTP 401). Check the API key in your .env."
            ) from exc
        except openai.NotFoundError as exc:
            raise VisionError(
                f"{self.name} returned 404 for model/deployment '{self.model}'. "
                "Check OPENAI_MODEL or AZURE_OPENAI_DEPLOYMENT."
            ) from exc
        except openai.APIConnectionError as exc:
            raise VisionError(
                f"Could not reach the {self.name} endpoint ({exc}). Check network access and "
                "HTTPS_PROXY if you are behind a proxy."
            ) from exc
        except openai.APIStatusError as exc:
            raise VisionError(f"{self.name} returned HTTP {exc.status_code}: {exc.message}") from exc
        except openai.OpenAIError as exc:
            raise VisionError(f"{self.name} request failed: {exc}") from exc

        message = completion.choices[0].message
        if getattr(message, "refusal", None):
            raise VisionError(f"The model declined to describe the image: {message.refusal}")
        if message.parsed is None:
            raise VisionError("The model did not return a schematic.")
        return message.parsed


def _summarize(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(p) for p in err.get("loc", ()))
        parts.append(f"{loc}: {err.get('msg')}" if loc else str(err.get("msg")))
    return "; ".join(parts)


NOT_CONFIGURED_MESSAGE = (
    "No vision LLM is configured. Set OPENAI_API_KEY (OpenAI) or AZURE_OPENAI_ENDPOINT, "
    "AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT (Azure OpenAI) in .env, or set "
    "VISION_PROVIDER=mock to try the app with a bundled demo schematic."
)


def resolve_provider_name(settings: Settings) -> str | None:
    """Pick the provider for VISION_PROVIDER=auto; None means nothing is configured."""
    choice = settings.vision_provider
    if choice != "auto":
        return choice
    if settings.azure_openai_endpoint and settings.azure_openai_api_key:
        return "azure"
    if settings.openai_api_key:
        return "openai"
    return None


def _missing_settings(settings: Settings, provider: str) -> list[str]:
    if provider == "openai":
        return [] if settings.openai_api_key else ["OPENAI_API_KEY"]
    if provider == "azure":
        required = {
            "AZURE_OPENAI_ENDPOINT": settings.azure_openai_endpoint,
            "AZURE_OPENAI_API_KEY": settings.azure_openai_api_key,
            "AZURE_OPENAI_DEPLOYMENT": settings.azure_openai_deployment,
        }
        return [key for key, value in required.items() if not value]
    return []


def vision_status(settings: Settings) -> dict[str, Any]:
    provider = resolve_provider_name(settings)
    if provider is None:
        return {"provider": None, "configured": False, "message": NOT_CONFIGURED_MESSAGE}
    missing = _missing_settings(settings, provider)
    if missing:
        return {
            "provider": provider,
            "configured": False,
            "message": f"VISION_PROVIDER={provider} but {', '.join(missing)} is not set.",
        }
    if provider == "mock":
        message = "Demo mode: every upload returns the bundled sample schematic."
    elif provider == "azure":
        message = f"Azure OpenAI deployment '{settings.azure_openai_deployment}'."
    else:
        message = f"OpenAI model '{settings.openai_model}'."
    return {"provider": provider, "configured": True, "message": message}


def build_vision_provider(settings: Settings) -> VisionProvider:
    status = vision_status(settings)
    if not status["configured"]:
        raise VisionNotConfiguredError(status["message"])
    provider = status["provider"]
    if provider == "mock":
        return MockVisionProvider()

    import openai

    if provider == "azure":
        client = openai.AzureOpenAI(
            api_key=settings.azure_openai_api_key,
            azure_endpoint=settings.azure_openai_endpoint,
            api_version=settings.azure_openai_api_version,
        )
        return OpenAIVisionProvider(
            client, settings.azure_openai_deployment or "", "Azure OpenAI", settings.vision_timeout
        )
    client = openai.OpenAI(api_key=settings.openai_api_key, base_url=settings.openai_base_url)
    return OpenAIVisionProvider(client, settings.openai_model, "OpenAI", settings.vision_timeout)
