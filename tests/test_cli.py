import json

import pytest

from airchart import cli, config, spend


TRIAGE = {"contains_dial_mtv": True, "segment_kind": "full_countdown", "worth_media_extraction": True,
          "air_date": "1990-06-01", "date_source": "title", "region": "US", "vj": "Adam Curry",
          "countdown_start_seconds": 60.0, "countdown_end_seconds": 900.0,
          "preliminary_entries": [{"rank": 1, "artist": "a", "song": "b", "evidence_seconds": None}]}


@pytest.fixture
def two_candidates(monkeypatch):
    monkeypatch.setattr(cli.discover, "load_candidates", lambda: {
        "yt:a": {"source_id": "yt:a", "url": "u-a", "title": "A", "duration": 600, "keep": True},
        "yt:b": {"source_id": "yt:b", "url": "u-b", "title": "B", "duration": 300, "keep": True},
        "yt:skipped": {"source_id": "yt:skipped", "url": "u-s", "title": "S", "keep": False},
    })


def test_triage_only_summarises_kept_candidates_and_writes_the_file(two_candidates, monkeypatch, tmp_path):
    monkeypatch.setattr(cli.triage, "triage_one", lambda state, cand: dict(TRIAGE))
    rows = cli.triage_candidates(None, None)
    assert [r["source_id"] for r in rows] == ["yt:a", "yt:b"]
    assert rows[0]["air_date"] == "1990-06-01" and rows[0]["preliminary_entries"] == 1
    assert json.loads((config.DATA / "triage_summary.json").read_text()) == rows


def test_triage_only_never_starts_media_extraction(two_candidates, monkeypatch):
    monkeypatch.setattr(cli.triage, "triage_one", lambda state, cand: dict(TRIAGE))

    def boom(*a, **k):
        raise AssertionError("triage-only must not process media")

    monkeypatch.setattr(cli.pipeline, "process", boom)
    cli.triage_candidates(None, None)


def test_triage_only_records_an_unreachable_upload_and_keeps_going(two_candidates, monkeypatch):
    def flaky(state, cand):
        if cand["source_id"] == "yt:a":
            raise RuntimeError("video unavailable")
        return dict(TRIAGE)

    monkeypatch.setattr(cli.triage, "triage_one", flaky)
    rows = cli.triage_candidates(None, None)
    assert rows[0]["error"] == "video unavailable" and "contains_dial_mtv" not in rows[0]
    assert rows[1]["contains_dial_mtv"] is True


def test_triage_only_stops_the_survey_when_the_budget_runs_out(two_candidates, monkeypatch):
    seen = []

    def spendy(state, cand):
        seen.append(cand["source_id"])
        raise spend.BudgetExceeded("over")

    monkeypatch.setattr(cli.triage, "triage_one", spendy)
    with pytest.raises(spend.BudgetExceeded):
        cli.triage_candidates(None, None)
    assert seen == ["yt:a"]
