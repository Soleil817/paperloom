"""LLM 客户端（OpenAI 兼容协议）。

支持 DeepSeek / Qwen / OpenAI / 本地 vLLM 等任意 OpenAI 风格服务；
未配置密钥时不报错，由上层走「离线抽取式」模式，保证评审环境零配置可演示。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self) -> None:
        self.base_url = settings.llm_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model

    @property
    def live(self) -> bool:
        return bool(self.api_key.strip())

    def _payload(self, messages: list[dict], stream: bool, temperature: float | None) -> dict:
        return {
            "model": self.model,
            "messages": messages,
            "temperature": settings.llm_temperature if temperature is None else temperature,
            "max_tokens": settings.llm_max_tokens,
            "stream": stream,
        }

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def stream(
        self,
        messages: list[dict],
        temperature: float | None = None,
    ) -> AsyncGenerator[str, None]:
        """Token 级流式输出。"""
        if not self.live:
            raise LLMError("未配置 LLM_API_KEY，无法调用在线模型")
        url = f"{self.base_url}/chat/completions"
        async with (
            httpx.AsyncClient(timeout=settings.llm_timeout) as client,
            client.stream(
                "POST", url, headers=self._headers(), json=self._payload(messages, True, temperature)
            ) as resp,
        ):
            if resp.status_code >= 400:
                body = await resp.aread()
                raise LLMError(f"LLM 流式请求失败 {resp.status_code}: {body[:300]!r}")
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data in ("", "[DONE]"):
                    if data == "[DONE]":
                        break
                    continue
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                text = delta.get("content")
                if text:
                    yield text

    async def complete(
        self,
        messages: list[dict],
        temperature: float | None = None,
        json_mode: bool = False,
    ) -> str:
        if not self.live:
            raise LLMError("未配置 LLM_API_KEY，无法调用在线模型")
        url = f"{self.base_url}/chat/completions"
        payload = self._payload(messages, False, temperature)
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
            resp = await client.post(url, headers=self._headers(), json=payload)
            if resp.status_code >= 400:
                raise LLMError(f"LLM 请求失败 {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
        return (data["choices"][0]["message"]["content"] or "").strip()

    async def complete_with_tools(
        self,
        messages: list[dict],
        tools: list[dict],
        temperature: float = 0.0,
    ) -> dict:
        """原生 Function Calling：返回完整 assistant message（含 tool_calls）。"""
        if not self.live:
            raise LLMError("未配置 LLM_API_KEY，无法调用在线模型")
        payload = self._payload(messages, False, temperature)
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
        async with httpx.AsyncClient(timeout=settings.llm_timeout) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions", headers=self._headers(), json=payload
            )
            if resp.status_code >= 400:
                raise LLMError(f"LLM 工具调用失败 {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("LLM 工具调用未返回 choices")
        return choices[0].get("message") or {}

    async def complete_json(self, messages: list[dict]) -> dict:
        """要求模型输出 JSON，并做一次宽松解析。"""
        raw = await self.complete(messages, temperature=0.0, json_mode=True)
        return parse_json_loose(raw)


def parse_json_loose(raw: str) -> dict:
    """宽松解析：去掉 ```json 围栏，截取首个 JSON 对象。"""
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start : end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.warning("JSON 解析失败，返回空对象: %s", raw[:200])
        return {}


_llm: LLMClient | None = None


def get_llm() -> LLMClient:
    global _llm
    if _llm is None:
        _llm = LLMClient()
    return _llm
