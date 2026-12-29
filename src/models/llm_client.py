"""OpenAI-compatible transport. The SDK owns retries. Domain agents validate semantics."""
import json
import logging
import os
from functools import lru_cache

from dotenv import load_dotenv
from openai import AsyncOpenAI, OpenAI

load_dotenv()
logger = logging.getLogger(__name__)


class LLMResponseError(RuntimeError):
    """The provider failed or returned a structurally invalid result."""


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _invalid_number(value):
    raise ValueError("non-finite number")


def _parse_object(raw: str) -> dict:
    try:
        data = json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        if not isinstance(data, dict) or not data or "error" in data:
            raise ValueError("missing object or provider error")
        return data
    except (ValueError, TypeError, RecursionError):
        # Raw responses and JSON fragments can contain patient data.
        return {"error": "模型未返回有效的 JSON 对象"}


def _failure(exc: Exception) -> dict:
    logger.warning("Model request failed (%s)", type(exc).__name__)
    return {"error": "模型服务暂不可用"}


class LLMClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None):
        config = dict(
            base_url=base_url or os.getenv("LLM_BASE_URL", "http://localhost:8000/v1"),
            api_key=api_key or os.getenv("LLM_API_KEY", "EMPTY"),
            timeout=45.0,
            max_retries=1,
        )
        self.model = model or os.getenv("LLM_MODEL", "Baichuan-M2-32B-GPTQ-Int4")
        self.sync_client = OpenAI(**config)
        self.async_client = AsyncOpenAI(**config)

    def _params(self, messages, temperature, max_tokens, response_format):
        args = dict(model=self.model, messages=messages, temperature=temperature, max_tokens=max_tokens)
        if response_format:
            args["response_format"] = response_format
            if response_format.get("type") == "json_object" and not any(
                "json" in str(m.get("content", "")).lower() for m in messages
            ):
                args["messages"] = [{"role": "system", "content": "请以 JSON 对象返回。"}, *messages]
        return args

    def chat(self, messages: list, temperature: float = 0.1, max_tokens: int = 2048,
             response_format: dict | None = None) -> str:
        params = self._params(messages, temperature, max_tokens, response_format)
        response = self.sync_client.chat.completions.create(**params)
        if response.usage:
            logger.debug("LLM model=%s total_tokens=%d", self.model, response.usage.total_tokens)
        return response.choices[0].message.content or ""

    async def achat(self, messages: list, temperature: float = 0.1, max_tokens: int = 2048,
                    response_format: dict | None = None) -> str:
        params = self._params(messages, temperature, max_tokens, response_format)
        response = await self.async_client.chat.completions.create(**params)
        return response.choices[0].message.content or ""

    def chat_json(self, messages: list, temperature: float = 0.1, max_tokens: int = 2048) -> dict:
        try:
            return _parse_object(self.chat(messages=messages, temperature=temperature, max_tokens=max_tokens,
                                           response_format={"type": "json_object"}))
        except Exception as exc:
            return _failure(exc)

    async def achat_json(self, messages: list, temperature: float = 0.1, max_tokens: int = 2048) -> dict:
        try:
            return _parse_object(await self.achat(messages=messages, temperature=temperature, max_tokens=max_tokens,
                                                  response_format={"type": "json_object"}))
        except Exception as exc:
            return _failure(exc)


@lru_cache(maxsize=1)
def get_llm_client() -> LLMClient:
    return LLMClient()
