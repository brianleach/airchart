import json

import pytest

from airchart import config, forum
from airchart.state import State


@pytest.fixture
def state(tmp_path):
    return State(tmp_path / "state.sqlite", tmp_path / "cache")


def test_fetch_text_reads_a_local_file_and_collapses_spaces(tmp_path):
    thread = tmp_path / "thread.txt"
    thread.write_text("June 1, 1990\n1.  Poison   -  Unskinny Bop\n")
    assert forum.fetch_text(str(thread)) == "June 1, 1990\n1. Poison - Unskinny Bop\n"


def test_fetch_text_strips_html_and_scripts(tmp_path):
    page = tmp_path / "page.html"
    page.write_text("<html><head><script>var x = 1;</script><style>p{}</style></head>"
                    "<body><p>June 1, 1990</p><div>1. Poison - Unskinny Bop<br>2. Warrant - Cherry Pie</div></body></html>")
    text = forum.fetch_text(str(page))
    assert "var x" not in text and "p{}" not in text and "<" not in text
    assert "June 1, 1990" in text and "1. Poison - Unskinny Bop" in text and "2. Warrant - Cherry Pie" in text


def test_chunks_splits_on_paragraphs_when_over_the_limit(monkeypatch):
    monkeypatch.setattr(forum, "CHUNK_CHARS", 8)
    parts = forum.chunks("aaaa\nbbbb\ncccc")
    assert parts == ["aaaa\n", "bbbb\n", "cccc\n"]
    assert forum.chunks("   \n") == []


def test_ingest_turns_parsed_countdowns_into_records_and_filters_ranks(state, tmp_path, monkeypatch):
    thread = tmp_path / "thread.txt"
    thread.write_text("June 1, 1990: 1. Poison - Unskinny Bop")
    parsed = {
        "countdowns": [{
            "region": "unknown", "air_date": "1990-06-01", "date_text": "June 1, 1990", "vj": "Adam Curry",
            "entries": [{"rank": 1, "artist": "Poison", "song": "Unskinny Bop"},
                        {"rank": 99, "artist": "Junk", "song": "Rank"}],
            "notes": None,
        }],
    }
    monkeypatch.setattr(forum.llm, "structured", lambda *a, **k: forum.ForumParse.model_validate(parsed))
    records = forum.ingest(state, str(thread), None)
    assert len(records) == 1
    rec = records[0]
    assert rec["region"] == "US" and rec["air_date"] == "1990-06-01" and rec["date_confidence"] == "exact"
    assert rec["vj"] == "Adam Curry" and rec["source_type"] == "forum_transcript"
    assert [e["rank"] for e in rec["entries"]] == [1]
    assert rec["entries"][0]["confidence"] == 0.9 and rec["entries"][0]["extraction_method"] == "forum_text"
    written = json.loads(next((config.DATA / "records").glob("forum_*.json")).read_text())
    assert written == records


def test_ingest_uses_the_region_argument_and_the_profile_fallback(state, tmp_path, monkeypatch):
    thread = tmp_path / "thread.txt"
    thread.write_text("a chart")
    monkeypatch.setattr(forum.llm, "structured", lambda *a, **k: forum.ForumParse.model_validate({"countdowns": [{
        "region": "unknown", "air_date": "1993-04-29", "date_text": "April 29, 1993", "vj": None,
        "entries": [{"rank": 1, "artist": "A", "song": "B"}], "notes": "partial"},
    ]}))
    assert forum.ingest(state, str(thread), None)[0]["region"] == "EU"   # 1993 is past Dial MTV's 1992 cutoff
    assert forum.ingest(state, str(thread), "US")[0]["region"] == "US"   # an explicit argument wins
    assert forum.ingest(state, str(thread), None)[0]["notes"] == ["partial"]


def test_ingest_reuses_the_cached_parse_for_the_same_text(state, tmp_path, monkeypatch):
    thread = tmp_path / "thread.txt"
    thread.write_text("same text")
    calls = []
    monkeypatch.setattr(forum.llm, "structured", lambda *a, **k: calls.append(1) or forum.ForumParse.model_validate(
        {"countdowns": []}))
    forum.ingest(state, str(thread), None)
    forum.ingest(state, str(thread), None)
    assert len(calls) == 1
