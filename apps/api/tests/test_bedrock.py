"""AWS Bedrock adapter tests with fake boto3 clients."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from app.errors import ProviderError
from app.services.providers.base import ChatMessage, Usage
from app.services.providers.bedrock import (
    BedrockProvider,
    parse_bedrock_region,
    split_bedrock_credentials,
)
from app.services.providers.registry import build_provider
from tests.conftest import csrf_headers, register


def test_credential_and_region_parsing() -> None:
    assert split_bedrock_credentials("AKIAEXAMPLE:secret+with/special=chars") == (
        "AKIAEXAMPLE",
        "secret+with/special=chars",
    )
    with pytest.raises(ProviderError) as exc:
        split_bedrock_credentials("no-colon-here")
    assert exc.value.code == "provider_key_invalid"

    assert parse_bedrock_region("eu-west-1") == "eu-west-1"
    assert parse_bedrock_region("https://bedrock-runtime.ap-south-1.amazonaws.com") == "ap-south-1"
    assert parse_bedrock_region("") == "us-east-1"
    assert parse_bedrock_region("garbage") == "us-east-1"


def test_registry_builds_bedrock_with_settings_region(settings) -> None:
    provider = build_provider("bedrock", "AKID:secret", None, settings)
    assert isinstance(provider, BedrockProvider)
    assert provider.region == settings.bedrock_region
    assert provider.access_key == "AKID"


class _FakeRuntime:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def converse_stream(self, **kwargs):
        self.calls.append(kwargs)
        events = [
            {"messageStart": {"role": "assistant"}},
            {"contentBlockDelta": {"delta": {"text": "Hello "}, "contentBlockIndex": 0}},
            {"contentBlockDelta": {"delta": {"text": "Bedrock"}, "contentBlockIndex": 0}},
            {"messageStop": {"stopReason": "end_turn"}},
            {"metadata": {"usage": {"inputTokens": 11, "outputTokens": 4}}},
        ]
        return {"stream": events}


async def test_bedrock_streaming_and_system_split() -> None:
    provider = BedrockProvider("AKID:secret", "us-east-1")
    fake = _FakeRuntime()
    provider._runtime_client = lambda: fake  # type: ignore[attr-defined]

    deltas = [
        delta
        async for delta in provider.stream_chat(
            [
                ChatMessage(role="system", content="Be brief."),
                ChatMessage(role="user", content="hi"),
                ChatMessage(role="assistant", content="hello"),
                ChatMessage(role="user", content="again"),
            ],
            "anthropic.claude-3-5-haiku-20241022-v1:0",
            max_tokens=64,
            temperature=0.2,
        )
    ]
    assert "".join(delta.text for delta in deltas) == "Hello Bedrock"
    assert deltas[-1].usage == Usage(input_tokens=11, output_tokens=4)
    params = fake.calls[0]
    assert params["system"] == [{"text": "Be brief."}]
    assert [m["role"] for m in params["messages"]] == ["user", "assistant", "user"]
    assert params["inferenceConfig"] == {"maxTokens": 64, "temperature": 0.2}


class _FakeManagement:
    def list_foundation_models(self):
        return {
            "modelSummaries": [
                {
                    "modelId": "anthropic.claude-3-5-haiku-20241022-v1:0",
                    "providerName": "Anthropic",
                    "outputModalities": ["TEXT"],
                },
                {
                    "modelId": "amazon.titan-image-generator-v2:0",
                    "providerName": "Amazon",
                    "outputModalities": ["IMAGE"],
                },
                {
                    "modelId": "stability.stable-diffusion-xl-v1",
                    "providerName": "Stability AI",
                    "outputModalities": ["IMAGE"],
                },
                {"modelId": "meta.llama3-1-8b-instruct-v1:0", "providerName": "Meta", "outputModalities": ["TEXT"]},
            ]
        }


async def test_bedrock_list_models_filters_text_providers() -> None:
    provider = BedrockProvider("AKID:secret", "eu-central-1")
    provider._management_client = lambda: _FakeManagement()  # type: ignore[attr-defined]
    await provider.validate_key()
    models = await provider.list_models()
    assert [model.id for model in models] == [
        "anthropic.claude-3-5-haiku-20241022-v1:0",
        "meta.llama3-1-8b-instruct-v1:0",
    ]


async def test_bedrock_auth_error_mapping() -> None:
    class _Denied:
        def list_foundation_models(self):
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "not authorized"}},
                "ListFoundationModels",
            )

    provider = BedrockProvider("AKID:secret", "us-east-1")
    provider._management_client = lambda: _Denied()  # type: ignore[attr-defined]
    with pytest.raises(ProviderError) as exc:
        await provider.validate_key()
    assert exc.value.code == "provider_auth_failed"


async def test_router_rejects_bad_bedrock_inputs(client) -> None:
    await register(client)
    bad_key = await client.post(
        "/api/v1/providers",
        json={"provider": "bedrock", "api_key": "no-colon", "base_url": "us-east-1"},
        headers=csrf_headers(client),
    )
    assert bad_key.status_code == 400, bad_key.text

    bad_region = await client.post(
        "/api/v1/providers",
        json={"provider": "bedrock", "api_key": "AKID:secret", "base_url": "not a region!!"},
        headers=csrf_headers(client),
    )
    assert bad_region.status_code == 400, bad_region.text
    assert bad_region.json()["error"]["code"] == "invalid_region"
