import pytest

from airchart import config


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Keep every test out of the real data/ dir, so no test can write to the spend ledger or state DB."""
    monkeypatch.setattr(config, "DATA", tmp_path / "data" / "dial-mtv")
    monkeypatch.setattr(config, "SPEND", tmp_path / "data" / "spend.sqlite")
