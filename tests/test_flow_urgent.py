"""Urgent track (user decision 2026-12-01, AD-8 amendment): urgent work skips the human requirements gate and code
review. The orchestrator may choose it on its own when work is urgent; no post-hoc review is required.

Locked like quick: its entry_condition is fixed in code (no requirementsReady, every registry status), it may never
produce requirementsReady or use the reserved ``human`` agent, and the full-track gate stays locked as before.
All tests use a tmp veda.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from bmad_studio.core.agents import RESERVED_NAMES
from bmad_studio.core.flow import policy
from bmad_studio.core.flow.validate import validate_data

from .flowkit import CATALOG, default_data
from .test_flow_policy import Mutator, check, locked
from .test_flow_resolve import nxt, registry, run


def test_default_flow_has_a_valid_urgent_track() -> None:
    data = default_data()
    urgent = data["tracks"]["urgent"]
    assert urgent["entry_condition"] == policy.URGENT_ENTRY_CONDITION
    assert [s["agent"] for s in urgent["stages"]] == ["developer"]  # no human gate, no reviewer
    assert validate_data(data, CATALOG)[1] == []


def test_urgent_track_is_optional() -> None:
    data = default_data()
    del data["tracks"]["urgent"]
    assert validate_data(data, CATALOG)[1] == []


URGENT_MUTATIONS: dict[str, Mutator] = {
    "entry_removed": lambda d: d["tracks"]["urgent"].pop("entry_condition"),
    "requires_gate": lambda d: d["tracks"]["urgent"]["entry_condition"].update(requirementsReady=True),
    "status_narrowed": lambda d: d["tracks"]["urgent"]["entry_condition"].update(status=["running"]),
    "status_widened": lambda d: d["tracks"]["urgent"]["entry_condition"]["status"].append("archived"),
    "produces_requirements_ready": lambda d: d["tracks"]["urgent"]["stages"][0].update(produces=["requirementsReady"]),
    "human_agent": lambda d: d["tracks"]["urgent"]["stages"].append(
        {"id": "ok", "agent": "human", "gate": "none", "after": ["develop"]}),
    # the urgent entry condition must not leak into other tracks: quick/new tracks keep the quick lock
    "quick_takes_urgent_entry": lambda d: d["tracks"]["quick"].update(
        entry_condition=dict(policy.URGENT_ENTRY_CONDITION, status=list(policy.URGENT_ENTRY_STATUSES))),
    "new_track_takes_urgent_entry": lambda d: d["tracks"].update(hotfix={
        "entry_condition": dict(policy.URGENT_ENTRY_CONDITION, status=list(policy.URGENT_ENTRY_STATUSES)),
        "stages": [{"id": "develop", "agent": "developer"}]}),
    "lookalike_track_name": lambda d: d["tracks"].update(**{"Urgent": d["tracks"]["urgent"]}),
}


@pytest.mark.parametrize("name", sorted(URGENT_MUTATIONS))
def test_urgent_track_is_locked(name: str) -> None:
    issues = check(URGENT_MUTATIONS[name])
    assert locked(issues) or {i["code"] for i in issues} == {"schema_invalid"}, (name, issues)


def test_full_gate_still_locked_with_urgent_present() -> None:
    def mutate(d: dict[str, Any]) -> None:
        d["tracks"]["full"]["stages"] = [s for s in d["tracks"]["full"]["stages"] if s["id"] != "requirements-review"]
    assert locked(check(mutate))


def test_urgent_is_a_reserved_agent_name() -> None:
    assert "urgent" in policy.RESERVED_AGENT_NAMES and "urgent" in RESERVED_NAMES


def test_urgent_resolves_to_developer_without_requirements_ready(veda_root: Path, capsys) -> None:
    from .flowkit import seed_catalog
    seed_catalog(veda_root)
    registry(veda_root, {"name": "fresh", "status": "bootstrapped", "requirementsReady": False})
    code, data = run(veda_root, capsys, "fresh", "--track", "urgent")
    assert code == 0 and data["entry"]["ok"] is True and data["entry"]["requirementsReady"] is False
    assert data["next"]["stage"] == "develop" and data["next"]["agent"] == "developer"
    assert all(s["agent"] not in {"human", "reviewer"} for s in data["stages"])
    assert data["locked"] == [{"field": "entry_condition", "reason": policy.LOCK_REASON_URGENT_ENTRY}]
    # the full track for the same project still stops at the human gate
    assert nxt(veda_root, capsys, "fresh") == "requirements"


def test_urgent_entry_needs_a_registry_status(veda_root: Path, capsys) -> None:
    from .flowkit import seed_catalog
    seed_catalog(veda_root)
    registry(veda_root, {"name": "odd", "status": "archived"})
    code, data = run(veda_root, capsys, "odd", "--track", "urgent")
    assert code == 0 and data["next"] is None and data["entry"]["ok"] is False
    assert "requirementsReady" not in data["entry"]["reason"] and "archived" in data["entry"]["reason"]


def test_quick_still_requires_requirements_ready(veda_root: Path, capsys) -> None:
    from .flowkit import seed_catalog
    seed_catalog(veda_root)
    registry(veda_root, {"name": "old", "status": "running", "requirementsReady": False})
    data = run(veda_root, capsys, "old", "--track", "quick")[1]
    assert data["entry"]["ok"] is False and "requirementsReady" in data["entry"]["reason"]
