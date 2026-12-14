import os

from dial_mtv import dotenv


def test_load_reads_quotes_exports_and_comments(tmp_path, monkeypatch):
    for name in ("A", "B", "C", "D"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text('# comment\nA=plain\nexport B="with space"\nC=\'single\'\nD=value # trailing\n')
    dotenv.load(env)
    assert (os.environ["A"], os.environ["B"], os.environ["C"], os.environ["D"]) == ("plain", "with space", "single", "value")


def test_load_never_overrides_an_exported_variable(tmp_path, monkeypatch):
    monkeypatch.setenv("FIREWORKS_API_KEY", "from_shell")
    env = tmp_path / ".env"
    env.write_text("FIREWORKS_API_KEY=from_file\n")
    dotenv.load(env)
    assert os.environ["FIREWORKS_API_KEY"] == "from_shell"


def test_missing_file_and_junk_lines_are_ignored(tmp_path):
    dotenv.load(tmp_path / "absent.env")
    env = tmp_path / ".env"
    env.write_text("not a pair\n\n=novalue\n")
    dotenv.load(env)
    assert "not a pair" not in os.environ


def test_key_in_dotenv_reaches_the_fireworks_client(tmp_path, monkeypatch):
    from dial_mtv import llm

    monkeypatch.delenv("FIREWORKS_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text("FIREWORKS_API_KEY=fw_from_dotenv\n")
    dotenv.load(env)
    assert llm.fireworks_api_key() == "fw_from_dotenv"
