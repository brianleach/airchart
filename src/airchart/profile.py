"""Show profiles: everything specific to one countdown show, so the pipeline runs unchanged on another.

A profile is a TOML file in profiles/. It names the show, the years and regions it aired in, how many ranks a
countdown holds, how to find uploads, and the show-specific opening of each model prompt.
"""

import os
import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

PROFILES = Path(__file__).resolve().parents[2] / "profiles"
DEFAULT = "dial-mtv"


@dataclass(frozen=True)
class Profile:
    slug: str
    name: str
    prompts: dict[str, str]
    first_year: int
    last_year: int
    regions: dict[str, str]
    region_hints: dict[str, re.Pattern]
    hints_in_title_only: bool
    default_region: str
    late_region: tuple[int, str] | None
    expected_ranks: int
    max_ranks: int
    hosts: tuple[str, ...]
    youtube_queries: tuple[str, ...]
    internet_archive_query: str
    keyword: re.Pattern
    musicbrainz_max_year: int
    user_agent: str

    def region_from_text(self, text: str) -> str | None:
        """The region an uploader's own wording names, which outranks the model's guess."""
        for region, pattern in self.region_hints.items():
            if pattern.search(text):
                return region
        return None


def load(slug: str) -> Profile:
    path = PROFILES / f"{slug}.toml"
    if not path.exists():
        known = ", ".join(sorted(p.stem for p in PROFILES.glob("*.toml"))) or "none"
        raise ValueError(f"unknown profile {slug!r}; profiles in {PROFILES}: {known}")
    raw = tomllib.loads(path.read_text())
    late = raw["regions"].get("from_year")
    return Profile(
        slug=slug,
        name=raw["name"],
        prompts=dict(raw["prompts"]),
        first_year=raw["years"][0],
        last_year=raw["years"][1],
        regions=dict(raw["regions"]["names"]),
        region_hints={r: re.compile(p, re.I) for r, p in raw["regions"].get("hints", {}).items()},
        hints_in_title_only=raw["regions"].get("hints_scope") == "title",
        default_region=raw["regions"]["default"],
        late_region=(late["year"], late["region"]) if late else None,
        expected_ranks=raw["ranks"]["expected"],
        max_ranks=raw["ranks"]["max"],
        hosts=tuple(raw.get("hosts", [])),
        youtube_queries=tuple(raw["search"]["youtube"]),
        internet_archive_query=raw["search"]["internet_archive"],
        keyword=re.compile(raw["search"]["keyword"], re.I),
        musicbrainz_max_year=raw["musicbrainz"]["max_year"],
        user_agent=raw["user_agent"],
    )


@cache
def active() -> Profile:
    return load(os.environ.get("AIRCHART_PROFILE", DEFAULT))
