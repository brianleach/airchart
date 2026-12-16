import filecmp

from airchart import config

# Pages publishes docs/ from the branch, so the site keeps a copy of each profile's export. This keeps them identical.
ARCHIVES = {
    "dial-mtv": "dial_mtv_charts.json",
    "top-20-video-countdown": "top_20_video_countdown_charts.json",
}


def test_published_chart_data_matches_the_export():
    for slug, name in ARCHIVES.items():
        exported = config.ROOT / "data" / slug / "out" / name
        site = config.ROOT / "docs" / "data" / slug / name
        assert exported.exists(), f"data/{slug}/out/{name} is missing; run AIRCHART_PROFILE={slug} airchart export"
        assert site.exists(), (
            f"docs/data/{slug}/{name} is missing; run `cp data/{slug}/out/{name} docs/data/{slug}/`"
        )
        assert filecmp.cmp(exported, site, shallow=False), (
            f"docs/data/{slug}/{name} is out of date; run `AIRCHART_PROFILE={slug} airchart export && "
            f"cp data/{slug}/out/{name} docs/data/{slug}/`"
        )
