import copy
import json
import types

import pytest
from pydantic import BaseModel

from airchart import config, llm


class Row(BaseModel):
    rank: int
    artist: str


class Batch(BaseModel):
    rows: list[Row]


class FakeResponse:
    def __init__(self, status: int, body: dict | str):
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self) -> dict:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise llm.requests.HTTPError(f"{self.status_code}: {self.text}")


def reply(content: str, finish_reason: str = "stop") -> FakeResponse:
    return FakeResponse(200, {"choices": [{"finish_reason": finish_reason, "message": {"content": content}}]})


@pytest.fixture
def fireworks(monkeypatch):
    monkeypatch.setattr(config, "PROVIDER", "fireworks")
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw_test")


def capture(monkeypatch, responses):
    calls = []

    def post(url, json=None, headers=None, timeout=None):
        calls.append({"url": url, "payload": copy.deepcopy(json), "headers": headers, "timeout": timeout})
        return responses.pop(0)

    monkeypatch.setattr(llm.requests, "post", post)
    return calls


def test_fireworks_sends_the_schema_and_parses_the_reply(fireworks, monkeypatch):
    calls = capture(monkeypatch, [reply('{"rows": [{"rank": 1, "artist": "Poison"}]}')])
    out = llm.structured("auto", "system text", "user text", Batch)
    assert out.rows == [Row(rank=1, artist="Poison")]
    call = calls[0]
    assert call["url"] == "https://api.fireworks.ai/inference/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer fw_test"
    assert call["payload"]["messages"] == [{"role": "system", "content": "system text"},
                                          {"role": "user", "content": "user text"}]
    assert call["payload"]["reasoning_effort"] == "medium"
    schema = call["payload"]["response_format"]["json_schema"]
    assert schema["name"] == "Batch"
    assert schema["schema"]["properties"]["rows"]["items"]["$ref"] == "#/$defs/Row"


def test_fireworks_retries_a_truncated_reply_with_a_bigger_budget(fireworks, monkeypatch):
    calls = capture(monkeypatch, [reply('{"rows": [{"rank": 1,', "length"), reply('{"rows": []}')])
    assert llm.structured("auto", "s", "u", Batch).rows == []
    assert [c["payload"]["max_tokens"] for c in calls] == [16000, 32000]


def test_fireworks_gives_up_after_a_second_truncated_reply(fireworks, monkeypatch):
    capture(monkeypatch, [reply('{"rows": [', "length"), reply('{"rows": [', "length")])
    with pytest.raises(RuntimeError, match="max_tokens=32000"):
        llm.structured("auto", "s", "u", Batch)


def test_fireworks_rejects_json_that_does_not_fit_the_schema(fireworks, monkeypatch):
    capture(monkeypatch, [reply('{"rows": [{"rank": "one"}]}')])
    with pytest.raises(RuntimeError, match="does not fit Batch"):
        llm.structured("auto", "s", "u", Batch)


def test_rejected_call_surfaces_the_response_body(fireworks, monkeypatch):
    capture(monkeypatch, [FakeResponse(403, '{"error": {"message": "model is not included"}}')])
    with pytest.raises(RuntimeError, match="403.*not included"):
        llm.structured("accounts/fireworks/models/glm-5p3-flash", "s", "u", Batch)


def test_image_blocks_become_data_urls(fireworks, monkeypatch, tmp_path):
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"\xff\xd8\xff\xd9")
    calls = capture(monkeypatch, [reply('{"rows": []}')])
    llm.structured("auto", "s", [{"type": "text", "text": "Frame 0:"}, llm.image_block(image)], Batch)
    blocks = calls[0]["payload"]["messages"][1]["content"]
    assert blocks[0] == {"type": "text", "text": "Frame 0:"}
    assert blocks[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_key_falls_back_to_the_nexus_managed_opencode_config(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    nexus = tmp_path / "opencode.json"
    nexus.write_text(json.dumps({"provider": {"nexus-fireworks": {"options": {"apiKey": "fw_nexus"}}}}))
    monkeypatch.setattr(config, "NEXUS_CONFIG", nexus)
    assert llm.fireworks_api_key() == "fw_nexus"


def test_missing_key_names_both_places_to_look(monkeypatch, tmp_path):
    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    monkeypatch.setattr(config, "NEXUS_CONFIG", tmp_path / "absent.json")
    with pytest.raises(RuntimeError, match="FIREWORKS_API_KEY.*nexus opencode on"):
        llm.fireworks_api_key()


def test_anthropic_provider_keeps_its_own_wire_format(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PROVIDER", "anthropic")
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"\xff\xd8\xff\xd9")
    sent = {}

    class FakeMessages:
        def parse(self, **kwargs):
            sent.update(kwargs)
            return types.SimpleNamespace(stop_reason="end_turn", parsed_output=Batch(rows=[]), stop_details=None)

    monkeypatch.setattr(llm, "client", lambda: types.SimpleNamespace(messages=FakeMessages()))
    llm.structured("claude-3-7-sonnet-latest", "s", [llm.image_block(image)], Batch, effort="none")
    assert sent["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
    assert sent["output_config"] == {"effort": "low"}
    assert sent["output_format"] is Batch


def test_unknown_provider_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(config, "PROVIDER", "openai")
    with pytest.raises(ValueError, match="AIRCHART_PROVIDER"):
        llm.structured("auto", "s", "u", Batch)
