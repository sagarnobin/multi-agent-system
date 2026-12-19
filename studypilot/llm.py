"""The only module that talks to Lehmus: agent model, JSON completions and embeddings."""

import json
import logging
import os
import re
from collections.abc import Callable, Iterator

# Use LiteLLM's bundled price list instead of downloading one at import time.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from google.adk.models.lite_llm import LiteLlm
from google.genai.types import GenerateContentConfig

from studypilot.config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """A model call failed or returned something unusable."""


def require_key() -> str:
    """Return the API key, or raise a clear error if it is missing."""
    if not settings.LEHMUS_API_KEY:
        raise LLMError("LEHMUS_API_KEY is empty. Paste the course API key into .env.")
    return settings.LEHMUS_API_KEY


def agent_model() -> LiteLlm:
    """Return the chat model used by every agent."""
    return LiteLlm(
        model=f"openai/{settings.CHAT_MODEL}",
        api_base=settings.LEHMUS_BASE_URL,
        api_key=settings.LEHMUS_API_KEY or "missing",
        timeout=settings.MODEL_TIMEOUT,
    )


def gen_config(temperature: float) -> GenerateContentConfig:
    """Return the sampling settings passed to an agent."""
    return GenerateContentConfig(temperature=temperature)


def _call(function: Callable, model: str, **kwargs):
    """Call a LiteLLM function on Lehmus, turning every failure into a key-free LLMError."""
    key = require_key()
    try:
        return function(
            model=f"openai/{model}",
            api_base=settings.LEHMUS_BASE_URL,
            api_key=key,
            timeout=settings.MODEL_TIMEOUT,
            **kwargs,
        )
    except Exception as error:
        reason = str(error).replace(key, "***")[:300]
        raise LLMError(f"{type(error).__name__}: {reason}") from None


def _chat(messages: list[dict], **kwargs):
    """Return the assistant message of one chat completion."""
    return _call(litellm.completion, settings.CHAT_MODEL, messages=messages, **kwargs).choices[0].message


def parse_json(text: str) -> dict:
    """Parse a JSON object from a model reply, ignoring code fences around it."""
    body = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text or "")
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def chat_json(system: str, user: str, temperature: float) -> dict:
    """Return the model's reply as a JSON object; retries once if the JSON is invalid."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for attempt in (1, 2):
        reply = _chat(messages, temperature=temperature, response_format={"type": "json_object"})
        try:
            return parse_json(reply.content)
        except ValueError as error:
            log.warning("Invalid JSON from the model (attempt %d): %s", attempt, error)
    raise LLMError("The model did not return valid JSON after two attempts.")


def embed(texts: list[str]) -> list[list[float]]:
    """Return one embedding vector per text, calling the model in batches."""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), settings.EMBED_BATCH):
        batch = texts[start : start + settings.EMBED_BATCH]
        data = _call(litellm.embedding, settings.EMBED_MODEL, input=batch).data
        vectors += [item["embedding"] for item in sorted(data, key=lambda item: item["index"])]
    return vectors


def _smoke_chat() -> str:
    reply = _chat([{"role": "user", "content": "Reply with the single word: ready"}], temperature=0)
    if not (reply.content or "").strip():
        raise LLMError("empty reply")
    return f"reply: {reply.content.strip()[:60]}"


def _smoke_tool_call() -> str:
    tool = {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Return the current weather in a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }
    question = [{"role": "user", "content": "What is the weather in Oulu? Use the tool."}]
    calls = _chat(question, temperature=0, tools=[tool]).tool_calls
    if not calls or calls[0].function.name != "get_weather":
        raise LLMError("the model did not call get_weather")
    return f"get_weather({calls[0].function.arguments})"


def _smoke_embeddings() -> str:
    vectors = embed(["Gradient descent minimises a loss.", "Plants turn light into energy."])
    if len(vectors) != 2 or len(vectors[0]) != len(vectors[1]):
        raise LLMError("expected two vectors of equal length")
    return f"vector size {len(vectors[0])}"


def smoke_checks() -> Iterator[tuple[str, bool, str]]:
    """Yield (check name, passed, detail) for a chat reply, a tool call and embeddings."""
    checks = {"chat": _smoke_chat, "tool call": _smoke_tool_call, "embeddings": _smoke_embeddings}
    for name, check in checks.items():
        try:
            yield name, True, check()
        except LLMError as error:
            yield name, False, str(error)
