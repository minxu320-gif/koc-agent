"""Utilities for extracting JSON payloads from LLM output."""

from __future__ import annotations

import json
import re
from typing import Any


def parse_llm_json(raw: str) -> dict[str, Any] | None:
    """Parse JSON from raw LLM text.

    Supports:
    - pure JSON text
    - markdown code fences
    - extra reasoning text before/after JSON object
    """
    text = (raw or "").strip()
    if not text:
        return None

    # Fast path: already valid JSON object.
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass

    # Try markdown code fences first.
    fenced_matches = re.findall(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    for chunk in fenced_matches:
        candidate = chunk.strip()
        if not candidate:
            continue
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue

    # Fallback: locate the first plausible JSON object.
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None

    candidate = text[start : end + 1]
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None
