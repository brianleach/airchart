import filecmp

from airchart import config

# Pages publishes docs/ from the branch, so the site needs its own copy of the export. This keeps the two identical.
SITE_DATA = config.ROOT / "docs" / "data" / "dial-mtv" / "dial_mtv_charts.json"


def test_published_chart_data_matches_the_export():
    exported = config.OUT / "dial_mtv_charts.json"
    if not exported.exists():
        return  # a checkout with no data/out yet has nothing to compare
    assert SITE_DATA.exists(), (
        "docs/data/dial-mtv/dial_mtv_charts.json is missing; run "
        "`cp data/out/dial_mtv_charts.json docs/data/dial-mtv/` so the site has the archive"
    )
    assert filecmp.cmp(exported, SITE_DATA, shallow=False), (
        "docs/data/dial-mtv/dial_mtv_charts.json is out of date; run "
        "`airchart export && cp data/out/dial_mtv_charts.json docs/data/dial-mtv/`"
    )
