"""Thin wrapper for structured-output calls to Claude."""

import base64
from pathlib import Path
from typing import TypeVar

import anthropic
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

_client: anthropic.Anthropic | None = None

# Server-side fallback reroutes a safety-classifier refusal to another model instead of failing the item.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}


class RefusedError(RuntimeError):
    pass


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def image_block(path: Path) -> dict:
    data = base64.standard_b64encode(path.read_bytes()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def structured(model: str, system: str, content: list[dict] | str, schema: type[T], effort: str = "medium") -> T:
    kwargs = dict(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_format=schema,
        output_config={"effort": effort},
    )
    if model in FALLBACK_MODELS:
        response = client().beta.messages.parse(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
        )
    else:
        response = client().messages.parse(**kwargs)
    if response.stop_reason == "refusal":
        raise RefusedError(f"{model} refused: {response.stop_details}")
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise RuntimeError(f"{model} returned no parsable output (stop_reason={response.stop_reason})")
    return response.parsed_output
