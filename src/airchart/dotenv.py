"""Minimal .env reader: KEY=VALUE lines with optional `export`, quotes and # comments."""

import os
from pathlib import Path


def load(path: Path) -> None:
    """Set variables from path, never overriding one already exported in the environment."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep or not key.strip():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        if key.strip() not in os.environ:
            os.environ[key.strip()] = value
