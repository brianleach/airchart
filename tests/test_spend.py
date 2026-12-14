import pytest
from pydantic import BaseModel

from dial_mtv import cli, config, llm, spend


class Out(BaseModel):
    ok: bool


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, body: dict):
        self._body = body

    def json(self) -> dict:
        return self._body

    def raise_for_status(self) -> None:
        pass


def reply(finish_reason: str = "stop", content: str = '{"ok": true}') -> FakeResponse:
    return FakeResponse({"model": "glm-5p3-flash", "usage": {"prompt_tokens": 300, "completion_tokens": 100},
                         "choices": [{"finish_reason": finish_reason, "message": {"content": content}}]})


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "PROVIDER", "fireworks")
    monkeypatch.setattr(config, "TOKEN_BUDGET", 1000)
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw_test")


def stub_post(monkeypatch, responses):
    posts = []

    def post(url, json=None, headers=None, timeout=None):
        posts.append(json)
        return responses.pop(0)

    monkeypatch.setattr(llm.requests, "post", post)
    return posts


def test_every_call_is_recorded_with_the_served_model(ledger, monkeypatch):
    stub_post(monkeypatch, [reply()])
    llm.structured("auto", "s", "u", Out)
    assert spend.summary()["used"] == 400
    assert spend.summary()["by_purpose"]["Out"] == {"calls": 1, "prompt_tokens": 300, "completion_tokens": 100}


def test_truncated_reply_is_billed_too(ledger, monkeypatch):
    stub_post(monkeypatch, [reply("length", '{"ok":'), reply()])
    llm.structured("auto", "s", "u", Out)
    assert spend.summary()["by_purpose"]["Out"]["calls"] == 2


def test_call_is_refused_before_sending_once_the_budget_is_reached(ledger, monkeypatch):
    spend.record("fireworks", "auto", "glm-5p3-flash", "Out", {"prompt_tokens": 1000, "completion_tokens": 0})
    posts = stub_post(monkeypatch, [reply()])
    with pytest.raises(spend.BudgetExceeded, match="1,000 of 1,000"):
        llm.structured("auto", "s", "u", Out)
    assert posts == []


def test_retry_is_refused_when_the_first_attempt_used_up_the_budget(ledger, monkeypatch):
    monkeypatch.setattr(config, "TOKEN_BUDGET", 400)
    posts = stub_post(monkeypatch, [reply("length", '{"ok":'), reply()])
    with pytest.raises(spend.BudgetExceeded):
        llm.structured("auto", "s", "u", Out)
    assert len(posts) == 1


def test_ledger_survives_a_restart(ledger):
    spend.record("fireworks", "auto", None, "Out", {"prompt_tokens": 10, "completion_tokens": 5})
    assert spend.used() == 15
    assert spend.used() == 15


def test_batch_stops_at_the_first_budget_refusal(ledger, monkeypatch):
    seen = []

    def process(state, cand, use_llm):
        seen.append(cand["source_id"])
        raise spend.BudgetExceeded("over")

    monkeypatch.setattr(cli.discover, "load_candidates",
                        lambda: {"a": {"source_id": "a", "keep": True}, "b": {"source_id": "b", "keep": True}})
    monkeypatch.setattr(cli.pipeline, "process", process)
    with pytest.raises(spend.BudgetExceeded):
        cli.run_candidates(None, None, use_llm=True)
    assert seen == ["a"]
