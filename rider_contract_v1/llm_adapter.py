"""OpenAI-compatible LLM adapter with primary/backup failover, deterministic FakeLLM & PII spy."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class LLMClientConfig:
    base_url: str
    model: str
    api_key: str = "local-mock-key"
    timeout_seconds: float = 5.0

    @classmethod
    def from_env(cls, prefix: str = "OPENAI") -> LLMClientConfig:
        return cls(
            base_url=os.getenv(f"{prefix}_BASE_URL", "http://local-mock/v1"),
            model=os.getenv(f"{prefix}_MODEL", "domestic-mock-chat-v1"),
            api_key=os.getenv(f"{prefix}_API_KEY", "local-mock-key"),
            timeout_seconds=float(os.getenv(f"{prefix}_TIMEOUT_SECONDS", "5.0")),
        )


@dataclass(frozen=True)
class LLMCompletionResult:
    content: str
    model: str
    provider_role: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float


@dataclass
class LLMCallRecord:
    provider_role: str
    model: str
    messages: list[dict[str, str]]
    latency_ms: float
    prompt_tokens: int
    completion_tokens: int
    ok: bool
    error: str | None = None


class FakeLLMProvider:
    """Deterministic zero-cost offline provider for CI and reproducible evaluations."""

    def __init__(
        self,
        *,
        model: str = "fake-domestic-llm-v1",
        fail_always: bool = False,
        fail_times: int = 0,
        responder: Callable[[list[dict[str, str]]], str] | None = None,
    ) -> None:
        self.model = model
        self.fail_always = fail_always
        self._remaining_failures = fail_times
        self._responder = responder

    def complete(self, messages: list[dict[str, str]], *, provider_role: str = "primary") -> LLMCompletionResult:
        t0 = time.perf_counter()
        if self.fail_always or self._remaining_failures > 0:
            if self._remaining_failures > 0:
                self._remaining_failures -= 1
            raise TimeoutError(f"{provider_role} LLM timed out")
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        reply = self._responder(messages) if self._responder else f"已收到您的消息：{last_user[:80]}"
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LLMCompletionResult(
            content=reply,
            model=self.model,
            provider_role=provider_role,
            prompt_tokens=max(1, sum(len(m.get("content", "")) for m in messages) // 2),
            completion_tokens=max(1, len(reply) // 2),
            latency_ms=latency_ms,
        )


class OpenAICompatibleAdapter:
    """HTTP adapter targeting OpenAI-compatible domestic endpoints (vLLM / DeepSeek / Qwen)."""

    def __init__(self, config: LLMClientConfig) -> None:
        self.config = config

    def complete(self, messages: list[dict[str, str]], *, provider_role: str = "primary") -> LLMCompletionResult:
        t0 = time.perf_counter()
        url = f"{self.config.base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": 0.0,
        }
        with httpx.Client(timeout=self.config.timeout_seconds) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        choice = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return LLMCompletionResult(
            content=str(choice),
            model=str(data.get("model", self.config.model)),
            provider_role=provider_role,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            latency_ms=latency_ms,
        )


@dataclass
class ResilientLLMRouter:
    """Routes primary -> backup -> deterministic form fallback while logging every outbound payload."""

    primary: FakeLLMProvider | OpenAICompatibleAdapter
    backup: FakeLLMProvider | OpenAICompatibleAdapter | None = None
    call_log: list[LLMCallRecord] = field(default_factory=list)

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        form_fallback: Callable[[], str],
    ) -> tuple[str, str]:
        """Return (reply_text, mode) where mode in {'primary', 'backup', 'form_fallback'}."""
        for role, provider in (("primary", self.primary), ("backup", self.backup)):
            if provider is None:
                continue
            t0 = time.perf_counter()
            try:
                res = provider.complete(messages, provider_role=role)
                self.call_log.append(
                    LLMCallRecord(
                        provider_role=role,
                        model=res.model,
                        messages=messages,
                        latency_ms=res.latency_ms,
                        prompt_tokens=res.prompt_tokens,
                        completion_tokens=res.completion_tokens,
                        ok=True,
                    )
                )
                return res.content, role
            except Exception as exc:  # noqa: BLE001
                elapsed = round((time.perf_counter() - t0) * 1000.0, 3)
                self.call_log.append(
                    LLMCallRecord(
                        provider_role=role,
                        model=getattr(provider, "model", "unknown"),
                        messages=messages,
                        latency_ms=elapsed,
                        prompt_tokens=0,
                        completion_tokens=0,
                        ok=False,
                        error=str(exc),
                    )
                )
        return form_fallback(), "form_fallback"
