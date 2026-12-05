"""SSEイベント型定義 — チャットストリーミング用 dataclass群。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


def _sse_encode(event_type: str, data: dict) -> str:
    def _default(obj):
        try:
            return str(obj)
        except Exception:
            return "<not serializable>"

    payload = json.dumps({"type": event_type, **data}, ensure_ascii=False, default=_default)
    return f"data: {payload}\n\n"


async def collect_text_from_sse(events: AsyncIterator[str]) -> str:
    """SSE 文字列の流れから本文（``text_delta``）を連結する。

    自走ターンの本文回収はこれを通す。``isinstance(ev, TextDeltaSSE)`` で拾おうと
    すると**一つも取れない**（``chat()`` も ``turn_events()`` も ``to_sse()`` の
    文字列を yield するので型が一致しない。実測: 予定の自走ターンが常に空文字を
    返し、話しかけずにタスクだけ消費していた）。

    失敗（``error`` イベント）は空文字を返す。呼び出し側は「走ったが何も言わな
    かった」と区別できないので、自発発言としては何も残さない方を選ぶ。
    """
    parts: list[str] = []
    async for sse in events:
        if not sse.startswith("data: "):
            continue
        try:
            payload = json.loads(sse.removeprefix("data: "))
        except ValueError:
            continue
        kind = payload.get("type")
        if kind == "error":
            return ""
        if kind == "text_delta":
            parts.append(str(payload.get("content") or ""))
    return "".join(parts).strip()


@dataclass
class TextDeltaSSE:
    content: str

    def to_sse(self) -> str:
        return _sse_encode("text_delta", {"content": self.content})


@dataclass
class ThinkingDeltaSSE:
    content: str

    def to_sse(self) -> str:
        return _sse_encode("thinking_delta", {"content": self.content})


@dataclass
class ToolCallSSE:
    name: str
    input: dict
    id: str

    def to_sse(self) -> str:
        return _sse_encode("tool_call", {"name": self.name, "input": self.input, "id": self.id})


@dataclass
class ToolResultSSE:
    name: str
    result: object
    id: str

    def to_sse(self) -> str:
        return _sse_encode("tool_result", {"name": self.name, "result": self.result, "id": self.id})


@dataclass
class UIEventSSE:
    """Pi 拡張の UI 要求（setStatus / setWidget / notify）。"""

    method: str
    params: dict

    def to_sse(self) -> str:
        return _sse_encode("ui_event", {"method": self.method, "params": self.params})


@dataclass
class DebugInfoSSE:
    data: dict

    def to_sse(self) -> str:
        return _sse_encode("debug_info", self.data)


@dataclass
class DoneSSE:
    message: str = "completed"
    truncated: bool = False
    usage: dict | None = None
    user_msg_id: str = ""
    assistant_msg_id: str = ""

    def to_sse(self) -> str:
        data: dict = {"message": self.message, "truncated": self.truncated}
        if self.usage:
            data["usage"] = self.usage
        if self.user_msg_id:
            data["user_msg_id"] = self.user_msg_id
        if self.assistant_msg_id:
            data["assistant_msg_id"] = self.assistant_msg_id
        return _sse_encode("done", data)


@dataclass
class ErrorSSE:
    message: str

    def to_sse(self) -> str:
        return _sse_encode("error", {"message": self.message})


@dataclass
class MemoryActivitySSE:
    """Memory retrieval and save activity for this turn."""

    retrieved: list  # list of {"content": str, "score": float, "importance": float}
    saved: list  # list of {"content": str, "tags": list}
    preliminary: bool = False  # True: fast pre-retrieval; frontend must not clear saved

    def to_sse(self) -> str:
        return _sse_encode(
            "memory_activity",
            {
                "retrieved": self.retrieved,
                "saved": self.saved,
                "preliminary": self.preliminary,
            },
        )


@dataclass
class SessionSummarizedSSE:
    summary: str

    def to_sse(self) -> str:
        return _sse_encode("session_summarized", {"summary": self.summary})


@dataclass
class ContextUpdateSSE:
    """Persona state changes detected during turn processing."""

    update: dict  # {"emotion": "...", "mental_state": "...", "physical_state": "...", etc}

    def to_sse(self) -> str:
        return _sse_encode("context_update", {"update": self.update})


@dataclass
class InventoryUpdateSSE:
    """Equipment/inventory changes detected during turn processing."""

    update: dict  # {"equip": {...}, "unequip": [...], "add_items": [...], ...}

    def to_sse(self) -> str:
        return _sse_encode("inventory_update", {"update": self.update})


@dataclass
class ContextCompressedSSE:
    """Notification when context compression occurs."""

    before_tokens: int
    after_tokens: int
    budget: int
    mode: str  # "light"|"normal"|"aggressive" — which compression stage applied

    def to_sse(self) -> str:
        return _sse_encode(
            "context_compressed",
            {
                "before_tokens": self.before_tokens,
                "after_tokens": self.after_tokens,
                "budget": self.budget,
                "mode": self.mode,
            },
        )


@dataclass
class ImageGenStartSSE:
    """画像生成開始イベント"""

    provider: str  # "comfyui"
    prompt: str  # 生成プロンプト（先頭100文字）
    n: int  # 生成枚数
    type: str = "image_gen_start"

    def to_sse(self) -> str:
        return _sse_encode(
            "image_gen_start",
            {"provider": self.provider, "prompt": self.prompt, "n": self.n},
        )


@dataclass
class ImageGenResultSSE:
    """画像生成結果イベント"""

    images: list  # [{base64: str, revised_prompt: str, size: str}]
    provider: str  # "comfyui"
    tool_use_id: str = ""  # 対応する tool_call の ID（並列ツール時の順序正規化用）
    self_portrait: bool = False  # self-portrait 生成時は True（Overview 自動更新用）
    type: str = "image_gen_result"

    def to_sse(self) -> str:
        return _sse_encode(
            "image_gen_result",
            {
                "images": self.images,
                "provider": self.provider,
                "tool_use_id": self.tool_use_id,
                # f1: フラグ名統一 — 新旧両キーを送出（self_portrait正典）
                "self_portrait": self.self_portrait,
                "is_self_portrait": self.self_portrait,
            },
        )


@dataclass
class AttachmentSSE:
    """エージェントがユーザーに渡したファイル（attach_file ツール結果）。"""

    attachments: list  # [{filename, url, mime_type, size, caption?}]
    tool_use_id: str = ""
    type: str = "file_attach"

    def to_sse(self) -> str:
        return _sse_encode(
            "file_attach",
            {"attachments": self.attachments, "tool_use_id": self.tool_use_id},
        )
