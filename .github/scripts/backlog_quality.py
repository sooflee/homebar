#!/usr/bin/env python3
"""Shared backlog capacity + finding-quality helpers for backlog generators.

Generators call these helpers before filing issues so they:
  * respect a human-review backlog cap (``backlog_max_pending`` in
    ``docs/kb/concurrency.json``, overridable with ``BACKLOG_MAX_PENDING``),
  * validate the evidence/quality fields every generated finding must carry, and
  * stop filing once the cap is reached instead of flooding the backlog.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

DEFAULT_BACKLOG_MAX_PENDING = 15
ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "docs" / "kb" / "concurrency.json"


def labels_of(item: Mapping[str, Any]) -> set[str]:
    names: set[str] = set()
    for label in item.get("labels") or []:
        name = label.get("name") if isinstance(label, Mapping) else label
        if name:
            names.add(str(name))
    return names


def is_open(item: Mapping[str, Any]) -> bool:
    state = str(item.get("state") or "OPEN").strip().upper()
    return state in {"OPEN", "OPENED"}


def is_pending_backlog(item: Mapping[str, Any]) -> bool:
    """True for an open issue waiting on a human backlog decision."""
    if not is_open(item):
        return False
    labels = labels_of(item)
    if "idea:declined" in labels or "spec:approved" in labels:
        return False
    return "spec:ready-for-review" in labels or "idea" in labels


def backlog_limit(env: Mapping[str, str] | None = None, config_path: Path | None = None) -> int:
    source = os.environ if env is None else env
    raw = str(source.get("BACKLOG_MAX_PENDING", "")).strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return value
    path = config_path or CONFIG_PATH
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        value = int(data.get("backlog_max_pending", DEFAULT_BACKLOG_MAX_PENDING))
        if value > 0:
            return value
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    return DEFAULT_BACKLOG_MAX_PENDING


def backlog_snapshot(
    issues: Iterable[Mapping[str, Any]],
    *,
    env: Mapping[str, str] | None = None,
    config_path: Path | None = None,
) -> dict[str, Any]:
    """Count pending human-review items and the remaining filing capacity."""
    items = [item for item in issues if isinstance(item, Mapping)]
    open_items = [item for item in items if is_open(item)]
    pending = [item for item in open_items if is_pending_backlog(item)]
    raw_ideas = [
        item
        for item in pending
        if "idea" in labels_of(item) and "spec:ready-for-review" not in labels_of(item)
    ]
    specs_waiting = [
        item for item in pending if "spec:ready-for-review" in labels_of(item)
    ]
    limit = backlog_limit(env, config_path)
    return {
        "limit": limit,
        "pending": len(pending),
        "raw_ideas": len(raw_ideas),
        "specs_waiting": len(specs_waiting),
        "remaining": max(0, limit - len(pending)),
        "full": len(pending) >= limit,
    }
