"""Epic 7 rework round 2 — regression จาก probe ของ reviewer (reviews/7-2, 7-3 round 2) + variant ที่ developer โจมตีเอง."""
from __future__ import annotations

from pathlib import Path

import pytest

from bmad_studio.core import agents as ag
from bmad_studio.core import claude_md
from bmad_studio.core.settings import Settings

from .agentkit import agent_text, seed_agents, sha
from .bmadkit import real_veda_hashes
from .test_agent_writes import current_fields, edit, edit_text, fields, preview
from .test_changes_api import Studio


@pytest.fixture(scope="module", autouse=True)
def _real_veda_untouched():
    before = real_veda_hashes()
    yield
    assert real_veda_hashes() == before


@pytest.fixture
def studio(settings: Settings) -> Studio:
    seed_agents(settings.veda_root)
    return Studio(settings)


def agents_dir(studio: Studio) -> Path:
    return studio.settings.veda_root / ".claude" / "agents"


def codes(items: list[dict]) -> set[str]:
    return {i["code"] for i in items}


# -- B3 (7-3): case-insensitive alias of a non-agent file -------------------------------------------------

def test_readme_alias_cannot_be_deleted(studio: Studio) -> None:
    """reviewer probe test_readme_alias: delete .claude/agents/readme.md ย้าย README.md ออกจาก submodule."""
    readme = agents_dir(studio) / "README.md"
    before = readme.read_bytes()
    response = studio.post("/api/changes/preview", {"kind": "agent-delete", "target": ".claude/agents/readme.md",
                                                    "payload": {}, "base_sha256": sha(before)})
    assert response.status_code == 403 and response.json()["details"]["reason"] == "name_case"
    assert readme.read_bytes() == before


@pytest.mark.parametrize("kind", ["agent", "agent-delete", "revert"])
def test_case_variant_of_a_real_agent_is_refused_for_every_kind(studio: Studio, kind: str) -> None:
    path = agents_dir(studio) / "skill-scout.md"
    path.rename(agents_dir(studio) / "Skill-Scout.md")  # มีเฉพาะชื่อที่ไม่ใช่ kebab
    real = agents_dir(studio) / "Skill-Scout.md"
    payload = {"fields": fields(name="skill-scout")} if kind == "agent" else {"change_id": "a" * 32} if kind == "revert" else {}
    response = studio.post("/api/changes/preview", {"kind": kind, "target": ".claude/agents/skill-scout.md",
                                                    "payload": payload, "base_sha256": sha(real.read_bytes())})
    assert response.status_code in {403, 404, 422}, (kind, response.text)
    if response.status_code == 200:
        assert "agent_name_case" in codes(response.json()["data"]["errors"])


def test_validator_refuses_case_mismatch_for_text_and_revert(settings: Settings) -> None:
    seed_agents(settings.veda_root)
    studio = Studio(settings.model_copy(update={"enable_text_kind": True}))
    readme = agents_dir(studio) / "README.md"
    response = studio.preview(".claude/agents/readme.md", agent_text("readme"), sha(readme.read_bytes()))
    assert response.status_code == 200 and "agent_name_case" in codes(response.json()["data"]["errors"])


def test_old_file_that_is_not_an_agent_is_refused() -> None:
    raw = b"# notes\n\nnot an agent\n"
    errors, _ = ag.validate_change(raw, None, rel=".claude/agents/notes.md")
    assert codes(errors) == {"agent_not_an_agent"}
    mismatched = agent_text("other").encode()
    assert codes(ag.validate_change(mismatched, None, rel=".claude/agents/notes.md")[0]) == {"agent_not_an_agent"}


# -- B2 (7-2): reserved names --------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["human", "none", "agent-confirm", "requirements-review", "default", "full", "quick",
                                  "hurnan", "humans", "hunan", "requirements-reviews", "agent-confirn"])
def test_reserved_and_lookalike_names_are_refused(studio: Studio, name: str) -> None:
    """reviewer probe test_create_human: agent ชื่อ human ทำให้ orchestrator dispatch subagent 'human' ที่ gate."""
    data = preview(studio, name, {"fields": fields(name=name), "create": True}, None).json()["data"]
    assert "agent_name_reserved" in codes(data["errors"]), name
    assert studio.commit(data, typed=name).status_code == 422


def test_reserved_names_come_from_the_flow_policy() -> None:
    from typing import get_args

    from bmad_studio.core.flow import policy
    from bmad_studio.core.flow.schema import Gate

    assert policy.HUMAN_AGENT in ag.RESERVED_NAMES and policy.GATE_STAGE_ID in ag.RESERVED_NAMES
    assert set(get_args(Gate)) <= ag.RESERVED_NAMES and policy.RESERVED_AGENT_NAMES <= ag.RESERVED_NAMES
