"""Pick the municipality-name column from a layer whose schema we don't control."""
from __future__ import annotations

import re

_GREEK = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]")
_NAME_HINTS = ("name", "onoma", "dimos", "kall", "lektiko", "perigrafi")


def score_column(column: str, values: list[str | None]) -> float:
    vals = [v.strip() for v in values
            if isinstance(v, str) and v.strip() and v.strip().lower() not in ("null", "none")]
    if not vals:
        return -1.0
    greek = sum(1 for v in vals if _GREEK.search(v)) / len(vals)
    digits = sum(1 for v in vals if v.replace(".", "").isdigit()) / len(vals)
    distinct = len(set(vals)) / len(vals)
    avg_len = sum(len(v) for v in vals) / len(vals)
    coverage = len(vals) / len(values)   # share of rows that actually have a value
    score = 3 * greek + distinct - 3 * digits - 3 * (1 - coverage)
    if avg_len < 3:
        score -= 2
    if any(h in column.lower() for h in _NAME_HINTS):
        score += 1
    return score


def choose_name_column(samples: dict[str, list[str | None]], override: str | None = None) -> str:
    """samples: {column: [sample values]}. Returns the column most likely holding names."""
    if override:
        if override not in samples:
            raise ValueError(f"MUNICIPALITY_NAME_COLUMN={override!r} not found; columns: {sorted(samples)}")
        return override
    if not samples:
        raise ValueError("municipality layer has no text columns")
    return max(sorted(samples), key=lambda c: score_column(c, samples[c]))
