"""M1: the model client, with LiteLLM replaced by fakes."""

from types import SimpleNamespace

import pytest

from studypilot import llm
from studypilot.__main__ import main


@pytest.fixture
def key(isolated_settings):
    object.__setattr__(isolated_settings, "LEHMUS_API_KEY", "top-secret")


def fake_completion(monkeypatch, *replies):
    """Make litellm.completion return the replies in turn; return the list of calls."""
    calls, queue = [], list(replies)

    def completion(**kwargs):
        calls.append(kwargs)
        message = SimpleNamespace(content=queue.pop(0), tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(llm.litellm, "completion", completion)
    return calls


def test_missing_key_fails_only_when_a_model_is_called():
    assert llm.agent_model().model.startswith("openai/")
    with pytest.raises(llm.LLMError, match="LEHMUS_API_KEY"):
        llm.chat_json("s", "u", 0)


def test_chat_json_strips_fences_and_passes_settings(monkeypatch, key):
    calls = fake_completion(monkeypatch, '```json\n{"a": 1}\n```')
    assert llm.chat_json("s", "u", 0.5) == {"a": 1}
    assert calls[0]["temperature"] == 0.5
    assert calls[0]["response_format"] == {"type": "json_object"}


def test_chat_json_retries_once_then_raises(monkeypatch, key):
    fake_completion(monkeypatch, "not json", '{"a": 1}')
    assert llm.chat_json("s", "u", 0) == {"a": 1}
    calls = fake_completion(monkeypatch, "not json", "[1]")
    with pytest.raises(llm.LLMError, match="valid JSON"):
        llm.chat_json("s", "u", 0)
    assert len(calls) == 2


def test_embed_batches_and_keeps_order(monkeypatch, key):
    sizes = []

    def embedding(**kwargs):
        sizes.append(len(kwargs["input"]))
        data = [{"index": i, "embedding": [float(t)]} for i, t in enumerate(kwargs["input"])]
        return SimpleNamespace(data=data[::-1])

    monkeypatch.setattr(llm.litellm, "embedding", embedding)
    assert llm.embed([str(n) for n in range(70)]) == [[float(n)] for n in range(70)]
    assert sizes == [32, 32, 6]


def test_smoke_reports_failures_without_the_key(monkeypatch, key, capsys):
    def refuse(**kwargs):
        raise RuntimeError(f"bad key {kwargs['api_key']}")

    monkeypatch.setattr(llm.litellm, "completion", refuse)
    monkeypatch.setattr(llm.litellm, "embedding", refuse)
    assert main(["smoke"]) == 1
    output = capsys.readouterr().out
    assert output.count("FAIL") == 3 and "top-secret" not in output
