import pytest

from airchart import profile

TOP_OF_THE_POPS = """
name = "Top of the Pops"
years = [1964, 2006]
hosts = ["Jimmy Savile", "Tony Blackburn"]
user_agent = "AirchartTest/0.1"

[regions]
names = { UK = "BBC One" }
default = "UK"

[ranks]
expected = 40
max = 40

[search]
youtube = ['"Top of the Pops" chart rundown']
internet_archive = '"top of the pops" AND mediatype:movies'
keyword = 'top\\s+of\\s+the\\s+pops'

[musicbrainz]
max_year = 2006

[prompts]
triage = "You triage archival video uploads for a dataset of the BBC's Top of the Pops chart show."
vision = "You read on-screen text from captures of Top of the Pops."
announcements = "You read Whisper transcripts of presenter talk from Top of the Pops."
forum = "You extract Top of the Pops charts from fan forum posts or"
"""


@pytest.fixture
def second_show(tmp_path, monkeypatch):
    (tmp_path / "top-of-the-pops.toml").write_text(TOP_OF_THE_POPS)
    (tmp_path / "dial-mtv.toml").write_text((profile.PROFILES / "dial-mtv.toml").read_text())
    monkeypatch.setattr(profile, "PROFILES", tmp_path)
    profile.active.cache_clear()
    yield
    profile.active.cache_clear()


def test_the_shipped_profile_loads():
    show = profile.load("dial-mtv")
    assert (show.name, show.first_year, show.last_year) == ("Dial MTV", 1986, 1996)
    assert (show.expected_ranks, show.max_ranks) == (10, 12)
    assert show.regions == {"US": "MTV US", "EU": "MTV Europe"}
    assert set(show.prompts) == {"triage", "vision", "announcements", "forum"}


def test_region_hint_reads_the_uploaders_wording():
    show = profile.load("dial-mtv")
    assert show.region_from_text("MTV Europe - Dial MTV (July 21, 1992)") == "EU"
    assert show.region_from_text("Dial MTV with Adam Curry") is None


def test_unknown_profile_names_the_ones_that_exist():
    with pytest.raises(ValueError, match="unknown profile 'nope'.*dial-mtv"):
        profile.load("nope")


def test_a_second_show_needs_only_a_profile(second_show, monkeypatch):
    from airchart import dates, discover, pipeline

    monkeypatch.setenv("AIRCHART_PROFILE", "top-of-the-pops")
    profile.active.cache_clear()
    # Dates outside Dial MTV's range are valid for this show, and its keyword gates discovery.
    assert dates.parse_date("Top of the Pops, 2 January 1964") == "1964-01-02"
    assert discover.classify("Top of the Pops 1979", "", 1800) == (True, "title match")
    assert discover.classify("Dial MTV 1989", "", 1800)[0] is False
    assert pipeline.infer_region({"region": "unknown"}, "1979-01-04", "") == ("UK", True)


def test_dial_mtv_rejects_dates_outside_its_run():
    from airchart import dates
    assert dates.parse_date("Dial MTV, 2 January 1964") is None
