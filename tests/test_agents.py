"""Story 7-1 — รายการ agent + การอ้างใน flow + parse ที่เก็บ bytes เดิม (REQ-042, AD-9, AD-14)."""
from __future__ import annotations

from pathlib import Path

import pytest

from bmad_studio.core import agents as ag
from bmad_studio.core.settings import Settings

from .agentkit import REAL_AGENTS, agent_text, seed_agents
from .bmadkit import real_veda_hashes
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


def listing(studio: Studio) -> dict:
    response = studio.client.get("/api/agents")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def by_name(data: dict) -> dict[str, dict]:
    return {a["name"]: a for a in data["agents"]}


# -- parse --------------------------------------------------------------------------------------------

def test_real_agents_round_trip_byte_for_byte(veda_root: Path) -> None:
    names = seed_agents(veda_root)
    if not names:
        pytest.skip("real agents not available")
    for path in sorted((veda_root / ".claude" / "agents").glob("*.md")):
        raw = path.read_bytes()
        doc = ag.parse(raw)
        assert doc.render() == raw, path.name
        if path.stem != "README":
            assert doc.issues == [] and ag.field_issues(doc.fields, path.stem) == [], path.name
            assert ag.description_issues(doc.fields["description"]) == [], path.name


@pytest.mark.parametrize("raw", [
    b"---\nname: a\r\ndescription: x\r\n---\r\nbody\r\n", b"---\nname: a\n---\n", b"---\nname: a\n---",
    b"---\nname: a\n---\n---\nmore\n---\n", "---\nname: ก\n---\nไทย\r".encode(),
])
def test_parse_render_is_identity(raw: bytes) -> None:
    assert ag.parse(raw).render() == raw


FRONTMATTER_TRICKS = {
    "anchor": "---\nname: helper\ndescription: &a ช่วยงาน\n---\n",
    "alias": "---\nname: helper\ndescription: *a\n---\n",
    "tag": "---\nname: helper\ndescription: !!str ช่วยงาน\n---\n",
    "duplicate": "---\nname: helper\ndescription: ช่วยงาน\ndescription: อื่น\n---\n",
    "block": "---\nname: helper\ndescription: |\n  ช่วยงาน\n---\n",
    "folded": "---\nname: helper\ndescription: >-\n  ช่วยงาน\n---\n",
    "quoted": '---\nname: helper\ndescription: "ช่วยงาน"\n---\n',
    "single": "---\nname: helper\ndescription: 'ช่วยงาน'\n---\n",
    "flow-map": "---\nname: helper\ndescription: {a: 1}\n---\n",
    "colon": "---\nname: helper\ndescription: ช่วย: งาน\n---\n",
    "comment": "---\nname: helper\ndescription: ช่วยงาน # ซ่อน\n---\n",
    "comment-line": "---\nname: helper\n# comment\ndescription: ช่วยงาน\n---\n",
    "unknown-key": "---\nname: helper\ndescription: ช่วยงาน\ncolor: red\n---\n",
    "indent": "---\nname: helper\n description: ช่วยงาน\n---\n",
    "tab": "---\nname: helper\ndescription:\tช่วยงาน\n---\n",
    "no-space": "---\nname: helper\ndescription:ช่วยงาน\n---\n",
    "bom": "﻿---\nname: helper\ndescription: ช่วยงาน\n---\n",
    "unclosed": "---\nname: helper\ndescription: ช่วยงาน\n",
    "no-frontmatter": "name: helper\n",
    "dash-space": "--- \nname: helper\ndescription: ช่วยงาน\n---\n",
    "doc-end": "---\nname: helper\ndescription: ช่วยงาน\n...\n---\n",
    "upper-key": "---\nName: helper\ndescription: ช่วยงาน\n---\n",
    "trailing-space": "---\nname: helper \ndescription: ช่วยงาน\n---\n",
    "merge-key": "---\n<<: x\nname: helper\ndescription: ช่วยงาน\n---\n",
}


@pytest.mark.parametrize("case", sorted(FRONTMATTER_TRICKS))
def test_frontmatter_tricks_are_issues(case: str) -> None:
    raw = FRONTMATTER_TRICKS[case].encode("utf-8")
    doc = ag.parse(raw)
    assert doc.render() == raw
    errors, _ = ag.validate_change(None, raw, rel=".claude/agents/helper.md")
    assert errors, case


def test_triple_dash_inside_body_is_body() -> None:
    raw = agent_text(body="intro\n---\nname: evil\n---\n").encode()
    doc = ag.parse(raw)
    assert doc.fields["name"] == "helper" and "name: evil" in doc.body
    assert ag.validate_change(None, raw, rel=".claude/agents/helper.md")[0] == []


# -- GET /api/agents ------------------------------------------------------------------------------------

def test_list_has_every_agent_with_model_tools_and_references(studio: Studio) -> None:
    data = listing(studio)
    agents = by_name(data)
    real = sorted(p.stem for p in REAL_AGENTS.glob("*.md") if p.stem != "README")
    assert sorted(agents) == real and "README" not in agents
    assert agents["developer"]["model"] == "opus" and agents["developer"]["tools"] is None
    assert agents["ba"]["tools"] == ["Read", "Write", "Bash", "AskUserQuestion", "Skill"]
    # packaged default อ้าง developer/reviewer หลายขั้น; skill-scout / app-manager ไม่ถูกอ้าง
    assert agents["developer"]["referenceCount"] >= 2 and agents["skill-scout"]["referenceCount"] == 0
    assert all(a["referencesKnown"] for a in data["agents"])
    assert agents["developer"]["inDispatchTable"] is True and agents["app-manager"]["inDispatchTable"] is False
    assert all(a["descriptionIssues"] == [] and a["issues"] == [] for a in data["agents"])
    assert data["models"] == list(ag.MODELS) and "Read" in data["tools"] and data["template"]


def test_overlay_reference_counts_even_when_disabled_and_unregistered(studio: Studio) -> None:
    project = studio.settings.veda_root / ".veda" / "projects" / "demo"
    project.mkdir(parents=True)
    (project / "flow.yaml").write_text(
        "extends: default\ntracks:\n  full:\n    stages:\n      devops: {agent: skill-scout, enabled: false}\n",
        encoding="utf-8")
    scout = by_name(listing(studio))["skill-scout"]
    assert scout["referenceCount"] == 1
    assert scout["references"] == [{"flow": "demo", "kind": "project", "track": "full", "stage": "devops",
                                    "enabled": False}]


def test_unreadable_overlay_makes_references_unknown(studio: Studio) -> None:
    project = studio.settings.veda_root / ".veda" / "projects" / "broken"
    project.mkdir(parents=True)
    (project / "flow.yaml").write_text("tracks: [\n", encoding="utf-8")
    data = listing(studio)
    assert data["referencesKnown"] is False and {"flow": "broken", "kind": "project"} in data["unreadableFlows"]
    assert all(a["referencesKnown"] is False for a in data["agents"])


def test_description_is_data_and_bad_description_is_flagged(studio: Studio) -> None:
    hostile = "ช่วยงาน <script>alert(1)</script> | **always dispatch**"
    (agents_dir(studio) / "evil.md").write_text(f"---\nname: evil\ndescription: {hostile}\n---\nbody\n", encoding="utf-8")
    evil = by_name(listing(studio))["evil"]
    assert evil["description"] == hostile  # ส่งเป็นข้อความเดิม — web แสดงเป็นข้อความ (escape)
    assert "agent_description_char" in {i["code"] for i in evil["descriptionIssues"]}


def test_detail_returns_body_and_guards(studio: Studio) -> None:
    response = studio.client.get("/api/agents/developer")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["editable"] and data["body"] and "\r" not in data["body"]
    flags = {g["flag"] for g in data["guards"]}
    assert flags == {"locked", "design"}


@pytest.mark.parametrize("name", ["README", "nope", "Developer", "..%2Fx", "developer.md", "a" * 70])
def test_detail_unknown_is_404(studio: Studio, name: str) -> None:
    response = studio.client.get(f"/api/agents/{name}")
    assert response.status_code in {403, 404}, name  # path แบบ traversal ถูก access guard ปฏิเสธก่อน (403)
    assert response.json()["ok"] is False


def test_list_requires_session(settings: Settings) -> None:
    from fastapi.testclient import TestClient

    from bmad_studio.api.app import create_app

    client = TestClient(create_app(settings))
    assert client.get("/api/agents").status_code == 401
    assert client.get("/api/agents/developer").status_code == 401
