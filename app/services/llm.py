"""Thin client for any OpenAI-compatible chat completions API (no SDK dependency)."""

from __future__ import annotations

import httpx

from app.config import Settings, get_settings


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, settings: Settings | None = None, transport: httpx.BaseTransport | None = None):
        self.settings = settings or get_settings()
        self._transport = transport

    @property
    def available(self) -> bool:
        return self.settings.llm_provider == "openai" and bool(self.settings.openai_api_key)

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Return the assistant message dict (may contain tool_calls)."""
        if not self.available:
            raise LLMError("LLM provider not configured")
        payload: dict = {"model": self.settings.openai_model, "messages": messages, "temperature": 0.2}
        if tools:
            payload["tools"] = tools
        try:
            with httpx.Client(timeout=30, transport=self._transport) as client:
                resp = client.post(
                    f"{self.settings.openai_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                    json=payload,
                )
                resp.raise_for_status()
                return resp.json()["choices"][0]["message"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise LLMError(f"LLM request failed: {exc}") from exc

    def complete(self, messages: list[dict]) -> str:
        return self.chat(messages).get("content") or ""
