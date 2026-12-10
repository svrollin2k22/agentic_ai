from types import SimpleNamespace

import openai
import pytest

from app.config import Settings
from app.vision import (
    OpenAIVisionProvider,
    VisionError,
    VisionNotConfiguredError,
    build_vision_provider,
    vision_status,
)

AZURE = {
    "azure_openai_endpoint": "https://example.openai.azure.com",
    "azure_openai_api_key": "k",
    "azure_openai_deployment": "gpt-4o",
}


@pytest.mark.parametrize(
    "settings,provider,configured",
    [
        (Settings(), None, False),
        (Settings(openai_api_key="k"), "openai", True),
        (Settings(openai_api_key="k", **AZURE), "azure", True),  # Azure wins in auto mode
        (Settings(vision_provider="azure", azure_openai_api_key="k"), "azure", False),
        (Settings(vision_provider="mock"), "mock", True),
    ],
)
def test_provider_resolution(settings, provider, configured):
    status = vision_status(settings)
    assert (status["provider"], status["configured"]) == (provider, configured)


def test_unconfigured_provider_explains_which_env_vars_to_set():
    with pytest.raises(VisionNotConfiguredError, match="VISION_PROVIDER=mock"):
        build_vision_provider(Settings())
    with pytest.raises(VisionNotConfiguredError, match="AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_DEPLOYMENT"):
        build_vision_provider(Settings(vision_provider="azure", azure_openai_api_key="k"))


class StubCompletions:
    def __init__(self, message=None, error=None):
        self.message, self.error, self.calls = message, error, []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(message=self.message)])


def provider_with(completions):
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return OpenAIVisionProvider(client, "gpt-test", "OpenAI")


def test_sends_the_photo_and_requests_the_schematic_schema(sample):
    stub = StubCompletions(SimpleNamespace(parsed=sample, refusal=None))
    assert provider_with(stub).describe(b"\x89PNG", "image/png") is sample
    call = stub.calls[0]
    assert call["model"] == "gpt-test"
    assert call["response_format"].__name__ == "PartSchematic"
    image_part = call["messages"][1]["content"][1]
    assert image_part["image_url"]["url"] == "data:image/png;base64,iVBORw=="


def test_refusal_becomes_a_readable_error():
    stub = StubCompletions(SimpleNamespace(parsed=None, refusal="I can't help with that."))
    with pytest.raises(VisionError, match="declined"):
        provider_with(stub).describe(b"x", "image/png")


def test_network_errors_point_at_proxy_settings():
    try:  # openai 3.x ships httpx2; 1.x uses httpx
        import httpx2 as httpx
    except ImportError:
        import httpx
    error = openai.APIConnectionError(request=httpx.Request("POST", "https://api.openai.com/v1"))
    with pytest.raises(VisionError, match="HTTPS_PROXY"):
        provider_with(StubCompletions(error=error)).describe(b"x", "image/png")
