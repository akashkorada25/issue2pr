import pytest

from issue2pr import llm as llm_mod
from issue2pr.llm import AnthropicLLM, LLMError


class FakeResp:
    def __init__(self, status, data=None, headers=None):
        self.status_code = status
        self._data = data or {}
        self.headers = headers or {}
        self.text = str(data)

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.posts = []

    def post(self, url, json, headers, timeout):
        self.posts.append({"url": url, "json": json, "headers": headers})
        return self.responses.pop(0)


OK = FakeResp(200, {"content": [{"type": "tool_use", "id": "t1", "name": "list_files", "input": {}}],
                    "stop_reason": "tool_use", "usage": {"input_tokens": 12, "output_tokens": 3}})


def test_request_shape_and_parsing(monkeypatch):
    client = AnthropicLLM(model="claude-test", api_key="k")
    client.session = FakeSession([OK])
    r = client.create(system="sys", messages=[{"role": "user", "content": "hi"}], tools=[{"name": "x"}])
    sent = client.session.posts[0]
    assert sent["headers"]["x-api-key"] == "k" and sent["headers"]["anthropic-version"]
    assert sent["json"]["model"] == "claude-test" and sent["json"]["tools"] == [{"name": "x"}]
    assert r.tool_calls[0]["name"] == "list_files"
    assert (r.usage.input_tokens, r.usage.output_tokens) == (12, 3)


def test_retries_on_rate_limit(monkeypatch):
    monkeypatch.setattr(llm_mod.time, "sleep", lambda s: None)
    client = AnthropicLLM(api_key="k")
    client.session = FakeSession([FakeResp(429, headers={"retry-after": "0"}), FakeResp(529), OK])
    assert client.create(system="s", messages=[]).stop_reason == "tool_use"
    assert len(client.session.posts) == 3


def test_client_error_is_raised(monkeypatch):
    client = AnthropicLLM(api_key="k")
    client.session = FakeSession([FakeResp(400, {"error": "bad"})])
    with pytest.raises(LLMError, match="400"):
        client.create(system="s", messages=[])


def test_missing_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError):
        AnthropicLLM()
