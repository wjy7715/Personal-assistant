"""Dependency-free, rebuildable vectors for small private local collections."""

from __future__ import annotations

import hashlib
import json
import math
import re

DIMENSIONS = 256


def _tokens(text: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", text.casefold()).strip()
    words = re.findall(r"[a-z0-9_+#.-]+|[\u3400-\u9fff]", normalized)
    compact = "".join(re.findall(r"[\u3400-\u9fff]", normalized))
    return words + [compact[i : i + 2] for i in range(max(0, len(compact) - 1))]


def embed(text: str) -> list[float]:
    """Return a deterministic hashed token vector; no network/model is involved."""
    values = [0.0] * DIMENSIONS
    for token in _tokens(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % DIMENSIONS
        sign = 1.0 if digest[4] & 1 else -1.0
        values[bucket] += sign
    norm = math.sqrt(sum(value * value for value in values))
    return [round(value / norm, 6) for value in values] if norm else values


def dumps(text: str) -> str:
    return json.dumps(embed(text), separators=(",", ":"))


def loads(payload: str) -> list[float]:
    try:
        values = json.loads(payload)
        if isinstance(values, list) and len(values) == DIMENSIONS:
            return [float(value) for value in values]
    except (TypeError, ValueError, json.JSONDecodeError):
        pass
    return [0.0] * DIMENSIONS


def cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))
