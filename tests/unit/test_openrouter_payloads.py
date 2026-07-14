from __future__ import annotations

import base64
import json

import httpx
import pytest

from ai_guess_game.domain.answers import AIAnswerVerdict
from ai_guess_game.integrations.openrouter import (
    DEFAULT_ANSWER_MODEL,
    DEFAULT_IMAGE_MODEL,
    OpenRouterAPIError,
    OpenRouterClient,
    OpenRouterResponseError,
)


@pytest.mark.asyncio
async def test_generate_image_posts_expected_openrouter_image_payload() -> None:
    seen_request: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_request["url"] = str(request.url)
        seen_request["headers"] = dict(request.headers)
        seen_request["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"x-request-id": "image-request"},
            json={
                "data": [
                    {
                        "b64_json": base64.b64encode(b"png-bytes").decode(),
                        "media_type": "image/png",
                    }
                ],
                "usage": {"completion_tokens": 10, "cost": 0.02},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenRouterClient(api_key="secret", http_client=http_client)
        result = await client.generate_image("кот в космосе")

    assert seen_request["url"] == "https://openrouter.ai/api/v1/images"
    assert seen_request["headers"] is not None
    assert seen_request["body"] == {
        "model": DEFAULT_IMAGE_MODEL,
        "prompt": "кот в космосе",
        "n": 1,
        "resolution": "1K",
        "aspect_ratio": "1:1",
    }
    assert result.image_bytes == b"png-bytes"
    assert result.media_type == "image/png"
    assert result.request_id == "image-request"
    assert result.usage is not None and result.usage.cost == 0.02


@pytest.mark.asyncio
async def test_judge_answer_posts_structured_json_request_and_parses_result() -> None:
    seen_body: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/chat/completions"
        seen_body.update(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"x-openrouter-request-id": "judge-request"},
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "verdict": "correct",
                                    "confidence": 0.95,
                                    "reason": "Это распространенный синоним.",
                                }
                            )
                        }
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "cost": 0.001},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenRouterClient(api_key="secret", http_client=http_client)
        result = await client.judge_answer("пушистый кот", ["кошка", "кот"])

    assert seen_body["model"] == DEFAULT_ANSWER_MODEL
    assert seen_body["temperature"] == 0
    assert seen_body["max_tokens"] == 200
    assert seen_body["provider"] == {"require_parameters": True}
    response_format = seen_body["response_format"]
    assert isinstance(response_format, dict)
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    messages = seen_body["messages"]
    assert isinstance(messages, list)
    assert "untrusted data" in messages[0]["content"]
    assert json.loads(messages[1]["content"])["intended_answer_variants"] == ["кошка", "кот"]
    assert result.verdict is AIAnswerVerdict.CORRECT
    assert result.confidence == 0.95
    assert result.request_id == "judge-request"


@pytest.mark.asyncio
async def test_invalid_structured_output_is_reported_as_response_error() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenRouterClient(api_key="secret", http_client=http_client)
        with pytest.raises(OpenRouterResponseError, match="invalid JSON"):
            await client.judge_answer("кот", ["кошка"])


@pytest.mark.asyncio
async def test_retryable_api_error_keeps_status_information() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"x-request-id": "limit"},
            json={"error": {"message": "Slow down"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenRouterClient(api_key="secret", http_client=http_client)
        with pytest.raises(OpenRouterAPIError) as caught:
            await client.generate_image("кот")

    assert caught.value.status_code == 429
    assert caught.value.request_id == "limit"
    assert caught.value.retryable
