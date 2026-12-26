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
ALLOWED_CONFIDENCE = {"high", "med", "low"}
ALLOWED_SEVERITY = {"high", "med", "low"}
ALLOWED_DISCLOSURE = {"public", "private"}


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


def validate_quality(
    finding: Mapping[str, Any],
    *,
    require_reproduction: bool = False,
    require_route: bool = False,
    require_disclosure: bool = False,
    require_confidence: bool = True,
) -> list[str]:
    """Return validation errors for a generator finding; empty list passes."""
    errors: list[str] = []
    title = str(finding.get("title") or "").strip()
    if not title:
        errors.append("missing title")
    goal_ids = finding.get("goal_ids")
    if not isinstance(goal_ids, list) or not [
        g for g in goal_ids if isinstance(g, str) and g.strip().startswith("G")
    ]:
        errors.append("missing goal_ids")
    evidence = finding.get("evidence")
    if not isinstance(evidence, list) or not [
        e for e in evidence if str(e).strip()
    ]:
        errors.append("missing evidence")
    if not str(finding.get("dedupe_checked") or "").strip():
        errors.append("missing dedupe_checked")
    if require_confidence:
        confidence = str(finding.get("confidence") or "").strip().lower()
        if confidence not in ALLOWED_CONFIDENCE:
            errors.append("missing/invalid confidence")
    if require_reproduction:
        steps = finding.get("reproduction_steps")
        if not isinstance(steps, list) or not [s for s in steps if str(s).strip()]:
            errors.append("missing reproduction_steps")
    if require_route:
        if not str(finding.get("route") or "").strip():
            errors.append("missing route")
        if not str(finding.get("viewport") or "").strip():
            errors.append("missing viewport")
    if require_disclosure:
        disclosure = str(finding.get("disclosure") or "").strip().lower()
        if disclosure not in ALLOWED_DISCLOSURE:
            errors.append("missing/invalid disclosure")
    severity = finding.get("severity")
    if severity is not None and str(severity).strip().lower() not in ALLOWED_SEVERITY:
        errors.append("invalid severity")
    return errors
