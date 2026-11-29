"""Story 7-4 — ข้อเสนอแก้ guard (5-2) เป็น ChangeRequest kind ``agent`` (REQ-043/047/049, AD-5/9/14)."""
from __future__ import annotations

from pathlib import Path

import pytest

from bmad_studio.core import agents as ag
from bmad_studio.core.settings import Settings

from .agentkit import agent_text, seed_agents, sha
from .bmadkit import real_veda_hashes
from .test_agent_writes import DESIGN, PLAN, REQ, preview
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


def agent_path(studio: Studio, name: str) -> Path:
    return studio.settings.veda_root / ".claude" / "agents" / f"{name}.md"


def proposals(studio: Studio) -> dict[str, dict]:
    response = studio.client.get("/api/claude-md/proposals")
    assert response.status_code == 200, response.text
    return {g["agent"]: g for g in response.json()["data"]["agentGuards"]}


def apply_preview(studio: Studio, name: str, suggestion_sha: str | None = None, base: str | None = None):
    entry = proposals(studio)[name]
    return preview(studio, name, {"suggestion": {"sha256": suggestion_sha or entry["sha256"]}}, base or entry["sha256"])


def codes(items: list[dict]) -> set[str]:
    return {i["code"] for i in items}


def test_suggestion_becomes_an_agent_change_with_high_confirm_backup_and_revert(studio: Studio) -> None:
    path = agent_path(studio, "developer")
    before = path.read_bytes()
    entry = proposals(studio)["developer"]
    assert entry["state"] == "suggested"
    data = apply_preview(studio, "developer").json()["data"]
    assert data["kind"] == "agent" and data["impact"] == "high" and data["confirm_phrase"] == "developer"
    assert data["errors"] == []
    relaxed = next(w for w in data["warnings"] if w["code"] == "agent_guard_relaxed")
    assert relaxed["scope"] == "designReady" and "remain enforced" in relaxed["error"]
    assert data["diff"]["added"] == 1 and data["diff"]["removed"] == 0
    assert data["diff"] == {**entry["diff"], **{k: data["diff"][k] for k in data["diff"] if k not in entry["diff"]}}
    assert studio.commit(data).status_code == 400
    assert studio.commit(data, typed="developer").status_code == 200
    after = path.read_text(encoding="utf-8")
    assert REQ in after and PLAN in after and DESIGN in after and "bmad_studio.cli flow resolve" in after
    assert proposals(studio)["developer"]["state"] == "applied"
    entry_log = studio.changes()[-1]
    assert entry_log["kind"] == "agent" and entry_log["impact"] == "high"
    back = preview(studio, "developer", {"change_id": entry_log["change_id"]}, sha(path.read_bytes()), kind="revert")
    back = back.json()["data"]
    assert back["errors"] == [] and studio.commit(back, typed="developer").status_code == 200
    assert path.read_bytes() == before


def test_every_suggested_real_agent_passes_the_single_validator(studio: Studio) -> None:
    suggested = [name for name, g in proposals(studio).items() if g["state"] == "suggested"]
    assert suggested  # agent จริงมี guard designReady อย่างน้อยหนึ่งตัว
    for name in suggested:
        data = apply_preview(studio, name).json()["data"]
        assert data["errors"] == [], (name, data["errors"])
        assert "agent_guard_relaxed" in codes(data["warnings"]), name


MIXED = {
    "same-bullet": f"- `requirementsReady != true` หรือ `designReady != true` → หยุด\n",
    "child": "- `designReady != true` → หยุด\n  - และ `planReady` ต้องเป็น true\n",
    "parent": "- ตรวจ `planReady` ก่อน:\n  - `designReady != true` → หยุด\n",
    "zwsp": "- `designReady != true` และ plan​Ready → หยุด\n",
    "homoglyph": "- `designReady != true` และ requіrementsReady → หยุด\n",
    "pI-lookalike": "- `designReady != true` และ pIanReady → หยุด\n",
    "spaced": "- `designReady != true` และ p l a n r e a d y → หยุด\n",
    "approval": "- `designReady != true` และ requirementsApproval → หยุด\n",
}


@pytest.mark.parametrize("case", sorted(MIXED))
def test_mixed_gate_suggestion_is_manual_and_cannot_be_previewed(studio: Studio, case: str) -> None:
    agent_path(studio, "mixed").write_text(agent_text("mixed", body=MIXED[case]), encoding="utf-8")
    entry = proposals(studio)["mixed"]
    assert entry["state"] == "manual" and entry["diff"] is None, case
    response = preview(studio, "mixed", {"suggestion": {"sha256": entry["sha256"]}}, entry["sha256"])
    assert response.status_code == 422 and response.json()["code"] == "suggestion_manual", case


def test_file_changed_after_suggestion_is_409_and_stale(studio: Studio) -> None:
    entry = proposals(studio)["developer"]
    path = agent_path(studio, "developer")
    path.write_bytes(path.read_bytes() + b"\n")  # แก้นอกแอปหลังสร้างข้อเสนอ
    response = preview(studio, "developer", {"suggestion": {"sha256": entry["sha256"]}}, entry["sha256"])
    assert response.status_code == 409 and response.json()["code"] == "conflict"
    response = preview(studio, "developer", {"suggestion": {"sha256": entry["sha256"]}}, sha(path.read_bytes()))
    assert response.status_code == 409 and response.json()["code"] == "suggestion_stale"


def test_file_changed_between_preview_and_commit_is_409(studio: Studio) -> None:
    data = apply_preview(studio, "developer").json()["data"]
    path = agent_path(studio, "developer")
    path.write_bytes(path.read_bytes() + b"\n")
    response = studio.commit(data, typed="developer")
    assert response.status_code == 409 and response.json()["code"] == "conflict"


def test_applied_suggestion_cannot_be_applied_twice(studio: Studio) -> None:
    data = apply_preview(studio, "developer").json()["data"]
    assert studio.commit(data, typed="developer").status_code == 200
    entry = proposals(studio)["developer"]
    response = preview(studio, "developer", {"suggestion": {"sha256": entry["sha256"]}}, entry["sha256"])
    assert response.status_code == 422 and response.json()["code"] == "suggestion_applied"


@pytest.mark.parametrize("payload", [
    {"suggestion": True}, {"suggestion": {"sha256": "x", "text": "evil"}}, {"suggestion": {"sha256": 5}},
    {"suggestion": {"sha256": "a"}, "fields": {"body": "evil"}}, {"suggestion": {}},
])
def test_suggestion_payload_cannot_carry_client_text(studio: Studio, payload: dict) -> None:
    path = agent_path(studio, "developer")
    response = preview(studio, "developer", payload, sha(path.read_bytes()))
    assert response.status_code == 422 and response.json()["code"] == "invalid_request"


def test_agent_without_guard_has_no_suggestion(studio: Studio) -> None:
    path = agent_path(studio, "skill-scout")
    response = preview(studio, "skill-scout", {"suggestion": {"sha256": sha(path.read_bytes())}}, sha(path.read_bytes()))
    assert response.status_code == 409 and response.json()["code"] == "suggestion_stale"


def test_suggestion_goes_through_validate_change_at_commit(studio: Studio) -> None:
    data = apply_preview(studio, "developer").json()["data"]
    seen = []
    real = studio.app.state.writes.change_validators["agent"]
    studio.app.state.writes.change_validators["agent"] = lambda rel, old, new: (seen.append(rel), real(rel, old, new))[1]
    assert studio.commit(data, typed="developer").status_code == 200
    assert seen == [".claude/agents/developer.md"]
    assert ag.parse(agent_path(studio, "developer").read_bytes()).issues == []


def test_guard_inside_a_longer_fence_is_not_a_suggestion(studio: Studio) -> None:
    """claude_md._scannable ใช้ parser แบบ CommonMark เดียวกับ AD-14: ```` เปิด ``` ปิดไม่ได้ (rework epic 7)."""
    body = "````text\n```\n- `designReady != true` → หยุด\n````\n\n- ทำงาน\n"
    agent_path(studio, "fenced").write_text(agent_text("fenced", body=body), encoding="utf-8")
    assert "fenced" not in proposals(studio)
    indented = "```\n    ```\n- `designReady != true` → หยุด\n```\n"
    agent_path(studio, "fenced").write_text(agent_text("fenced", body=indented), encoding="utf-8")
    assert "fenced" not in proposals(studio)
