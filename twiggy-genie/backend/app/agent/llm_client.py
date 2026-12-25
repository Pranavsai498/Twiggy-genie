"""Configurable multi-provider LLM client with real tool calling and usage tracking.

Supported providers:
- gemini            (Google Gemini REST generateContent with function calling)
- openai_compatible (OpenAI, Groq, OpenRouter, Together, vLLM, Ollama /v1)
- anthropic         (Anthropic Messages API with tool_use)

No API keys are ever exposed to the frontend, and no fake AI responses are generated.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import DomainError


class LLMNotConfiguredError(DomainError):
    def __init__(self, message: str = "LLM API key is not configured on the backend.") -> None:
        super().__init__(message, code="LLM_NOT_CONFIGURED", status_code=503)


class LLMProviderError(DomainError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, code="LLM_PROVIDER_ERROR", status_code=502, details=details)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    estimated_cost_usd: float | None = None
    provider: str = ""
    model: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "provider": self.provider,
            "model": self.model,
        }


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: TokenUsage = field(default_factory=TokenUsage)
    raw_assistant_content: Any = None


def resolve_api_key(settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    if cfg.llm_api_key.strip():
        return cfg.llm_api_key.strip()
    provider = cfg.llm_provider.strip().lower()
    env_candidates = {
        "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "openai_compatible": ("OPENAI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"),
        "anthropic": ("ANTHROPIC_API_KEY",),
    }.get(provider, ())
    for name in env_candidates:
        val = os.getenv(name, "").strip()
        if val:
            return val
    return ""


def _compute_cost(
    input_tokens: int | None,
    output_tokens: int | None,
    settings: Settings,
) -> float | None:
    if (
        input_tokens is None
        or output_tokens is None
        or settings.llm_input_cost_per_1m is None
        or settings.llm_output_cost_per_1m is None
    ):
        return None
    cost = (input_tokens / 1_000_000.0) * settings.llm_input_cost_per_1m + (
        output_tokens / 1_000_000.0
    ) * settings.llm_output_cost_per_1m
    return round(cost, 8)


def _strip_schema_unsupported_keys(schema: Any) -> Any:
    """Remove JSON Schema keywords rejected by Gemini's function parameter validator."""
    if isinstance(schema, list):
        return [_strip_schema_unsupported_keys(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    cleaned: dict[str, Any] = {}
    for k, v in schema.items():
        if k in ("$defs", "definitions", "$schema", "additionalProperties", "title", "default"):
            continue
        if k == "anyOf" and isinstance(v, list):
            non_null = [opt for opt in v if not (isinstance(opt, dict) and opt.get("type") == "null")]
            if len(non_null) == 1:
                cleaned.update(_strip_schema_unsupported_keys(non_null[0]))
                continue
        cleaned[k] = _strip_schema_unsupported_keys(v)
    return cleaned


class ConfigurableLLMClient:
    """Unified async tool-calling client over Gemini, OpenAI-compatible, and Anthropic APIs."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.provider = self.settings.llm_provider.strip().lower()
        self.model = self.settings.llm_model.strip()
        self.api_key = resolve_api_key(self.settings)

    def ensure_configured(self) -> None:
        if not self.api_key:
            raise LLMNotConfiguredError(
                f"No API key found for LLM provider '{self.provider}'. "
                "Set LLM_API_KEY in backend .env (never in the frontend) and retry."
            )

    async def complete(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolDefinition],
    ) -> LLMResponse:
        import asyncio

        self.ensure_configured()
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                    if self.provider == "gemini":
                        return await self._call_gemini(client, system_prompt, messages, tools)
                    if self.provider == "openai_compatible":
                        return await self._call_openai_compatible(client, system_prompt, messages, tools)
                    if self.provider == "anthropic":
                        return await self._call_anthropic(client, system_prompt, messages, tools)
                    raise LLMProviderError(f"Unsupported LLM_PROVIDER '{self.provider}'.")
            except LLMNotConfiguredError:
                raise
            except LLMProviderError as exc:
                last_exc = exc
                is_transient = any(code in exc.message for code in ("HTTP 502", "HTTP 503", "HTTP 504"))
                if is_transient and attempt == 0:
                    await asyncio.sleep(1.5)
                    continue
                raise
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(1.0)
                    continue
        raise LLMProviderError(
            f"Network error contacting LLM provider '{self.provider}': {last_exc}",
        ) from last_exc

    async def _call_openai_compatible(
        self,
        client: httpx.AsyncClient,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolDefinition],
    ) -> LLMResponse:
        base_url = (self.settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
        url = f"{base_url}/chat/completions"

        oai_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            role = msg["role"]
            if role == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": json.dumps(msg["result"], ensure_ascii=False),
                    }
                )
            elif role == "assistant" and msg.get("tool_calls"):
                oai_messages.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in msg["tool_calls"]
                        ],
                    }
                )
            else:
                oai_messages.append({"role": role, "content": msg.get("content", "")})

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                },
            }
            for t in tools
        ]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "temperature": 0.2,
        }
        if oai_tools:
            payload["tools"] = oai_tools
            payload["tool_choice"] = "auto"

        resp = await client.post(
            url,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMProviderError(f"LLM API returned HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise LLMProviderError("LLM API returned no choices.")
        choice = choices[0].get("message")
        if not isinstance(choice, dict):
            raise LLMProviderError("LLM API returned malformed choice message.")
        text = (choice.get("content") or "").strip()
        tool_calls: list[ToolCall] = []
        for raw_tc in choice.get("tool_calls") or []:
            fn = raw_tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(
                ToolCall(
                    id=raw_tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                    name=str(fn.get("name", "")),
                    arguments=args if isinstance(args, dict) else {},
                )
            )

        raw_usage = data.get("usage") or {}
        in_tok = raw_usage.get("prompt_tokens")
        out_tok = raw_usage.get("completion_tokens")
        tot_tok = raw_usage.get("total_tokens")
        usage = TokenUsage(
            input_tokens=int(in_tok) if in_tok is not None else None,
            output_tokens=int(out_tok) if out_tok is not None else None,
            total_tokens=int(tot_tok) if tot_tok is not None else None,
            estimated_cost_usd=_compute_cost(in_tok, out_tok, self.settings),
            provider=self.provider,
            model=self.model,
        )
        return LLMResponse(text=text, tool_calls=tool_calls, usage=usage)

    async def _call_gemini(
        self,
        client: httpx.AsyncClient,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolDefinition],
    ) -> LLMResponse:
        base_url = (
            self.settings.llm_base_url or "https://generativelanguage.googleapis.com/v1beta"
        ).rstrip("/")
        url = f"{base_url}/models/{self.model}:generateContent"

        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = msg["role"]
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": msg.get("content", "")}]})
            elif role == "assistant":
                if msg.get("raw_assistant_content"):
                    contents.append(msg["raw_assistant_content"])
                else:
                    parts: list[dict[str, Any]] = []
                    if msg.get("content"):
                        parts.append({"text": msg["content"]})
                    for tc in msg.get("tool_calls") or []:
                        parts.append({"functionCall": {"name": tc.name, "args": tc.arguments}})
                    contents.append({"role": "model", "parts": parts})
            elif role == "tool":
                fr_part = {
                    "functionResponse": {
                        "name": msg["tool_name"],
                        "response": msg["result"]
                        if isinstance(msg["result"], dict)
                        else {"output": msg["result"]},
                    }
                }
                if contents and contents[-1]["role"] == "user" and any(
                    "functionResponse" in p for p in contents[-1]["parts"]
                ):
                    contents[-1]["parts"].append(fr_part)
                else:
                    contents.append({"role": "user", "parts": [fr_part]})

        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.2},
        }
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": _strip_schema_unsupported_keys(t.parameters),
                        }
                        for t in tools
                    ]
                }
            ]

        resp = await client.post(
            url,
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMProviderError(f"Gemini API returned HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMProviderError("Gemini API returned no candidates.")

        content_obj = candidates[0].get("content") or {"role": "model", "parts": []}
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for part in content_obj.get("parts") or []:
            if "text" in part and part["text"]:
                text_parts.append(str(part["text"]))
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    ToolCall(
                        id=f"call_{uuid.uuid4().hex[:8]}",
                        name=str(fc.get("name", "")),
                        arguments=dict(fc.get("args") or {}),
                    )
                )

        meta = data.get("usageMetadata") or {}
        in_tok = meta.get("promptTokenCount")
        out_tok = meta.get("candidatesTokenCount")
        tot_tok = meta.get("totalTokenCount")
        usage = TokenUsage(
            input_tokens=int(in_tok) if in_tok is not None else None,
            output_tokens=int(out_tok) if out_tok is not None else None,
            total_tokens=int(tot_tok) if tot_tok is not None else None,
            estimated_cost_usd=_compute_cost(in_tok, out_tok, self.settings),
            provider=self.provider,
            model=self.model,
        )
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            usage=usage,
            raw_assistant_content=content_obj,
        )

    async def _call_anthropic(
        self,
        client: httpx.AsyncClient,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolDefinition],
    ) -> LLMResponse:
        base_url = (self.settings.llm_base_url or "https://api.anthropic.com").rstrip("/")
        url = f"{base_url}/v1/messages"

        ant_messages: list[dict[str, Any]] = []
        for msg in messages:
            role = msg["role"]
            if role == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": msg["tool_call_id"],
                    "content": json.dumps(msg["result"], ensure_ascii=False),
                }
                if ant_messages and ant_messages[-1]["role"] == "user" and isinstance(
                    ant_messages[-1]["content"], list
                ):
                    ant_messages[-1]["content"].append(block)
                else:
                    ant_messages.append({"role": "user", "content": [block]})
            elif role == "assistant" and msg.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg["tool_calls"]:
                    blocks.append(
                        {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments}
                    )
                ant_messages.append({"role": "assistant", "content": blocks})
            else:
                ant_messages.append({"role": role, "content": msg.get("content", "")})

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 1024,
            "system": system_prompt,
            "messages": ant_messages,
        }
        if tools:
            payload["tools"] = [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                }
                for t in tools
            ]

        resp = await client.post(
            url,
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code >= 400:
            raise LLMProviderError(f"Anthropic API returned HTTP {resp.status_code}: {resp.text[:400]}")

        data = resp.json()
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                text_parts.append(str(block.get("text", "")))
            elif block.get("type") == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=str(block.get("id", f"call_{uuid.uuid4().hex[:8]}")),
                        name=str(block.get("name", "")),
                        arguments=dict(block.get("input") or {}),
                    )
                )

        raw_usage = data.get("usage") or {}
        in_tok = raw_usage.get("input_tokens")
        out_tok = raw_usage.get("output_tokens")
        tot_tok = (int(in_tok) + int(out_tok)) if (in_tok is not None and out_tok is not None) else None
        usage = TokenUsage(
            input_tokens=int(in_tok) if in_tok is not None else None,
            output_tokens=int(out_tok) if out_tok is not None else None,
            total_tokens=tot_tok,
            estimated_cost_usd=_compute_cost(in_tok, out_tok, self.settings),
            provider=self.provider,
            model=self.model,
        )
        return LLMResponse(text="\n".join(text_parts).strip(), tool_calls=tool_calls, usage=usage)
