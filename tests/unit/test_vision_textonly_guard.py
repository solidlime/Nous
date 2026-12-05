"""Regression: text-only models must never receive image_url parts (400 guard)."""

from __future__ import annotations

from nous.infrastructure.llm.base import LLMMessage
from nous.infrastructure.llm.openai_compat import OpenAICompatProvider, _is_vision_model


def _provider(model: str) -> OpenAICompatProvider:
    return OpenAICompatProvider(api_key="test-key", model=model)


def test_deepseek_flash_not_vision():
    assert _is_vision_model("deepseek-v4-flash") is False


def test_deepseek_vision_exp_is_vision():
    assert _is_vision_model("deepseek-v4-flash-vision-exp") is True


def test_to_api_messages_strips_images_for_text_only():
    p = OpenAICompatProvider(api_key="k", model="deepseek-v4-flash")
    msgs = [
        LLMMessage(
            role="user",
            content="analyze",
            content_parts=[
                {"type": "text", "text": "analyze"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA", "detail": "auto"}},
            ],
        )
    ]
    out = p._to_api_messages(msgs)
    assert out[0]["role"] == "user"
    content = out[0]["content"]
    assert isinstance(content, str)
    assert "AAA" not in content
    assert "analyze" in content


def test_to_api_messages_keeps_images_for_vision():
    p = OpenAICompatProvider(api_key="k", model="gpt-4o")
    parts = [
        {"type": "text", "text": "analyze"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA", "detail": "auto"}},
    ]
    out = p._to_api_messages([LLMMessage(role="user", content="analyze", content_parts=parts)])
    assert out[0]["content"] == parts
