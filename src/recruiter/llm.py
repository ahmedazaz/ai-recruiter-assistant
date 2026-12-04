"""Minimal Ollama chat client (stdlib only) with JSON-schema constrained output.

Settings: OLLAMA_BASE_URL and LLM_MODEL from the environment or .env. The .env value is written for
containers (http://host.docker.internal:11434); when this code runs on the host instead, that name
is swapped for 127.0.0.1.

Calls are deterministic as far as Ollama allows: temperature 0 and a fixed seed. Thinking is
switched off (`think: false`) for models that support it, as CLAUDE.md requires for extraction.
Output is capped at MAX_OUTPUT_TOKENS so a model that starts repeating itself cannot run until the
context is full; a capped answer is reported as `truncated` and is normally invalid JSON.
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from recruiter import db

DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:4b-instruct"
DEFAULT_EMBED_MODEL = "bge-m3"
SEED = 42
TIMEOUT_S = 300
MAX_OUTPUT_TOKENS = 2048

log = logging.getLogger("recruiter.llm")


class LLMError(RuntimeError):
    """Ollama is unreachable or returned something unusable. Never carries CV text."""


@dataclass(frozen=True)
class ChatResult:
    content: str
    seconds: float
    prompt_tokens: int | None
    output_tokens: int | None
    truncated: bool = False  # stopped at MAX_OUTPUT_TOKENS


def base_url() -> str:
    db.load_env_file()
    url = os.environ.get("OLLAMA_BASE_URL", DEFAULT_URL)
    if urlparse(url).hostname == "host.docker.internal" and not Path("/.dockerenv").exists():
        url = url.replace("host.docker.internal", "127.0.0.1")
    return url.rstrip("/")


def model_name() -> str:
    db.load_env_file()
    return os.environ.get("LLM_MODEL", DEFAULT_MODEL)


def embed_model_name() -> str:
    db.load_env_file()
    return os.environ.get("EMBED_MODEL", DEFAULT_EMBED_MODEL)


def embed(texts: list[str], model: str | None = None) -> list[list[float]]:
    """Embeddings for `texts`, in order, from Ollama's /api/embed."""
    if not texts:
        return []
    body = {"model": model or embed_model_name(), "input": texts}
    req = urllib.request.Request(f"{base_url()}/api/embed", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        raise LLMError(f"Ollama returned HTTP {e.code}: {e.read(300).decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise LLMError(f"Ollama not reachable at {base_url()} ({e})") from None
    except json.JSONDecodeError:
        raise LLMError("Ollama returned a non-JSON response") from None
    vectors = data.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise LLMError("Ollama returned the wrong number of embeddings")
    return vectors


def chat(messages: list[dict[str, str]], schema: dict[str, Any], model: str | None = None,
         num_ctx: int = 8192) -> ChatResult:
    """One non-streaming chat call whose output is constrained to `schema`."""
    body = {
        "model": model or model_name(),
        "messages": messages,
        "format": schema,
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "seed": SEED, "num_ctx": num_ctx, "num_predict": MAX_OUTPUT_TOKENS},
    }
    req = urllib.request.Request(f"{base_url()}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read(300).decode(errors="replace")
        if "think" in detail and "not support" in detail:  # older or non-thinking models reject the flag
            body.pop("think")
            req = urllib.request.Request(req.full_url, data=json.dumps(body).encode(), headers=req.headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                data = json.load(resp)
        else:
            raise LLMError(f"Ollama returned HTTP {e.code}: {detail[:200]}") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise LLMError(f"Ollama not reachable at {base_url()} ({e})") from None
    except json.JSONDecodeError:
        raise LLMError("Ollama returned a non-JSON response") from None

    content = (data.get("message") or {}).get("content")
    if not isinstance(content, str):
        raise LLMError("Ollama response has no message content")
    return ChatResult(content, time.monotonic() - start, data.get("prompt_eval_count"), data.get("eval_count"),
                      truncated=data.get("done_reason") == "length")
