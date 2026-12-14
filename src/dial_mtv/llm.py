"""Structured-output calls to a chat model, through Fireworks (default) or Anthropic."""

import base64
import json
import os
from pathlib import Path
from typing import TypeVar

import anthropic
import requests
from pydantic import BaseModel, ValidationError

from . import config, spend

T = TypeVar("T", bound=BaseModel)

# Anthropic server-side fallback reroutes a safety-classifier refusal to another model instead of failing the item.
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}

# Anthropic's effort dial has no "none": the cheapest setting is still a little deliberation.
ANTHROPIC_EFFORTS = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high"}

FIREWORKS_MAX_TOKENS = 16000
FIREWORKS_TIMEOUT_S = 300


class RefusedError(RuntimeError):
    pass


def image_block(path: Path) -> dict:
    """Provider-neutral image block; each provider branch turns it into its own wire shape."""
    return {"type": "image", "media_type": "image/jpeg",
            "data": base64.standard_b64encode(path.read_bytes()).decode()}


def fireworks_api_key() -> str:
    """FIREWORKS_API_KEY wins; otherwise reuse the key `nexus opencode on` wrote into the opencode config."""
    key = os.environ.get("FIREWORKS_API_KEY")
    if key:
        return key
    try:
        key = json.loads(config.NEXUS_CONFIG.read_text())["provider"]["nexus-fireworks"]["options"]["apiKey"]
    except (OSError, KeyError, TypeError, ValueError):
        key = None
    if not key:
        raise RuntimeError(
            f"no Fireworks API key: set FIREWORKS_API_KEY, or run `nexus opencode on` so {config.NEXUS_CONFIG} "
            "holds one (nexus keys expire after about a week; rerun the command to mint a fresh one)"
        )
    return key


def structured(model: str, system: str, content: list[dict] | str, schema: type[T], effort: str = "medium") -> T:
    if config.PROVIDER == "anthropic":
        return _anthropic(model, system, content, schema, effort)
    if config.PROVIDER != "fireworks":
        raise ValueError(f"unknown DIAL_MTV_PROVIDER {config.PROVIDER!r}: use 'fireworks' or 'anthropic'")
    return _fireworks(model, system, content, schema, effort)


def _fireworks_content(content: list[dict] | str) -> list[dict] | str:
    if isinstance(content, str):
        return content
    blocks = []
    for block in content:
        if block["type"] == "text":
            blocks.append({"type": "text", "text": block["text"]})
        else:
            blocks.append({"type": "image_url",
                           "image_url": {"url": f"data:{block['media_type']};base64,{block['data']}"}})
    return blocks


def _fireworks(model: str, system: str, content: list[dict] | str, schema: type[T], effort: str) -> T:
    payload = {
        "model": model,
        "max_tokens": FIREWORKS_MAX_TOKENS,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": _fireworks_content(content)}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()}},
        "reasoning_effort": effort,
    }
    headers = {"Authorization": f"Bearer {fireworks_api_key()}", "Content-Type": "application/json"}
    url = f"{config.FIREWORKS_BASE_URL.rstrip('/')}/chat/completions"
    for attempt in (1, 2):
        spend.check(schema.__name__)
        resp = requests.post(url, json=payload, headers=headers, timeout=FIREWORKS_TIMEOUT_S)
        if resp.status_code in (401, 403):
            raise RuntimeError(f"Fireworks refused the call ({resp.status_code}): {resp.text[:400]}")
        resp.raise_for_status()
        body = resp.json()
        # A truncated reply is billed in full, so every response is recorded, not only the one that is used.
        spend.record("fireworks", model, body.get("model"), schema.__name__, body.get("usage") or {})
        choice = body["choices"][0]
        # Reasoning tokens are billed inside max_tokens, so a thinking model can run out mid-JSON.
        if choice.get("finish_reason") == "length" and attempt == 1:
            payload["max_tokens"] *= 2
            continue
        break
    if choice.get("finish_reason") == "length":
        raise RuntimeError(f"{model} hit max_tokens={payload['max_tokens']} before finishing its JSON")
    text = choice["message"].get("content")
    if not text:
        raise RuntimeError(f"Fireworks returned no content (finish_reason={choice.get('finish_reason')})")
    try:
        return schema.model_validate_json(text)
    except ValidationError as exc:
        raise RuntimeError(f"Fireworks returned JSON that does not fit {schema.__name__}: {text[:400]}") from exc


_client: anthropic.Anthropic | None = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def _anthropic_content(content: list[dict] | str) -> list[dict] | str:
    if isinstance(content, str):
        return content
    blocks = []
    for block in content:
        if block["type"] == "text":
            blocks.append(block)
        else:
            blocks.append({"type": "image",
                           "source": {"type": "base64", "media_type": block["media_type"], "data": block["data"]}})
    return blocks


def _anthropic(model: str, system: str, content: list[dict] | str, schema: type[T], effort: str) -> T:
    kwargs = dict(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": _anthropic_content(content)}],
        output_format=schema,
        output_config={"effort": ANTHROPIC_EFFORTS.get(effort, effort)},
    )
    spend.check(schema.__name__)
    if model in FALLBACK_MODELS:
        response = client().beta.messages.parse(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
        )
    else:
        response = client().messages.parse(**kwargs)
    usage = getattr(response, "usage", None)
    spend.record("anthropic", model, getattr(response, "model", None), schema.__name__,
                 {"prompt_tokens": getattr(usage, "input_tokens", 0),
                  "completion_tokens": getattr(usage, "output_tokens", 0)})
    if response.stop_reason == "refusal":
        raise RefusedError(f"{model} refused: {response.stop_details}")
    if response.stop_reason == "max_tokens" or response.parsed_output is None:
        raise RuntimeError(f"{model} returned no parsable output (stop_reason={response.stop_reason})")
    return response.parsed_output
