"""LLM clients.

The agent only depends on the small ``LLM`` protocol below, so the real
Anthropic client can be swapped for a scripted fake in tests and benchmarks.
The Anthropic client talks to the Messages API over plain HTTPS (``requests``)
to keep dependencies minimal.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import requests

API_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2023-06-01"
DEFAULT_MODEL = os.environ.get("ISSUE2PR_MODEL", "claude-sonnet-5-5")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.calls += other.calls

    def cost(self, usd_per_mtok_in: float, usd_per_mtok_out: float) -> float:
        return (self.input_tokens * usd_per_mtok_in + self.output_tokens * usd_per_mtok_out) / 1e6


@dataclass
class LLMResponse:
    """Normalised Messages API response."""

    content: list[dict[str, Any]]  # raw content blocks (text / tool_use)
    stop_reason: str
    usage: Usage = field(default_factory=Usage)

    @property
    def text(self) -> str:
        return "".join(b.get("text", "") for b in self.content if b.get("type") == "text")

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        return [b for b in self.content if b.get("type") == "tool_use"]


class LLM(Protocol):
    def create(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 4096,
    ) -> LLMResponse: ...


class LLMError(RuntimeError):
    pass


class AnthropicLLM:
    """Minimal Messages API client with retry/backoff on 429/5xx."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        max_retries: int = 5,
        timeout: float = 120.0,
    ) -> None:
        self.model = model
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        self.max_retries = max_retries
        self.timeout = timeout
        self.session = requests.Session()

    def create(self, *, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }
        delay = 2.0
        for attempt in range(self.max_retries + 1):
            try:
                r = self.session.post(API_URL, json=payload, headers=headers, timeout=self.timeout)
            except requests.RequestException as e:  # network blip
                if attempt == self.max_retries:
                    raise LLMError(f"request failed: {e}") from e
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code in (429, 500, 502, 503, 529) and attempt < self.max_retries:
                retry_after = r.headers.get("retry-after")
                time.sleep(float(retry_after) if retry_after else delay)
                delay *= 2
                continue
            if r.status_code != 200:
                raise LLMError(f"API error {r.status_code}: {r.text[:500]}")
            data = r.json()
            u = data.get("usage", {})
            return LLMResponse(
                content=data.get("content", []),
                stop_reason=data.get("stop_reason", ""),
                usage=Usage(u.get("input_tokens", 0), u.get("output_tokens", 0), 1),
            )
        raise LLMError("exhausted retries")


Step = Callable[[list[dict[str, Any]]], LLMResponse]


class ScriptedLLM:
    """Deterministic fake LLM for tests and offline demos.

    Give it a list of responses (or callables that receive the message history
    and return a response); each ``create`` call pops the next one.
    """

    def __init__(self, script: list[LLMResponse | Step]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def create(self, *, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        self.calls.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        if not self.script:
            raise LLMError("ScriptedLLM ran out of responses")
        step = self.script.pop(0)
        return step(messages) if callable(step) else step


def tool_use(name: str, input: dict[str, Any], id: str | None = None, text: str = "") -> LLMResponse:
    """Helper to build a fake response that calls one tool."""
    blocks: list[dict[str, Any]] = []
    if text:
        blocks.append({"type": "text", "text": text})
    blocks.append({"type": "tool_use", "id": id or f"toolu_{name}_{abs(hash(str(input))) % 10**8}", "name": name, "input": input})
    return LLMResponse(content=blocks, stop_reason="tool_use", usage=Usage(100, 50, 1))


def text_reply(text: str) -> LLMResponse:
    return LLMResponse(content=[{"type": "text", "text": text}], stop_reason="end_turn", usage=Usage(100, 50, 1))
