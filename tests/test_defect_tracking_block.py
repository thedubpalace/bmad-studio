"""Story 9-1 — convention ของ defect + block ``defect-tracking`` ใน CLAUDE.md (REQ-071, AD-9, AD-15, AD-16).

ทุก test ใช้ tmp veda (fixture ``settings``) และ fixture lesson ใน ``tests/fixtures/defects`` —
ไม่อ่าน/เขียน CLAUDE.md จริงหรือ vault จริงของ agent-memory.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from bmad_studio.core import claude_md as cm
from bmad_studio.core import defect_convention as dc
from bmad_studio.core.path_guard import PathGuard
from bmad_studio.core.settings import Settings, check_startup

from .flowkit import seed_catalog
from .test_changes_api import Studio
from .test_claude_md import VARIANTS

FIXTURES = Path(__file__).parent / "fixtures" / "defects"
DOC = Path(__file__).resolve().parents[1] / "docs" / "defect-tracking.md"
MEMORY = "C:/Users/thedu/code/agent-memory"
B = cm.DEFECT_BLOCK


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bullets(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith("- ")]


# -- เอกสาร convention (REQ-071 a, c) -----------------------------------------------------------------

def test_convention_doc_covers_every_rule() -> None:
    text = DOC.read_text(encoding="utf-8")
    for needle in ("tag `defect`", "`deploy`", "`frontend`", "`verification`", "add lesson", "--tags defect,",
                   "exit code 3", "--bump", "`## Fix`", "`## Verification`", "tag `fixed`", "reviewer",
                   "orchestrator", "ก่อนปิดงาน", "นอกจาก `--bump`", "agent-memory UI", "prevented", "fixed", "open",
                   "promoted_to", "seen >= 2"):
        assert needle in text, needle
    # สถานะตาม AD-16: prevented ก่อน fixed ก่อน open
    assert text.index("**prevented**") < text.index("**fixed**") < text.index("**open**")


# -- block ที่ generate จากโค้ด (AD-9 amend 2026-12-05) -------------------------------------------------

def test_block_is_registered_with_anchor() -> None:
    assert B == "defect-tracking" and B in cm.BLOCKS and B in cm.ANCHORS


def test_block_content_with_configured_root() -> None:
    lines = cm.defect_lines(MEMORY)
    assert 5 <= len(bullets(lines)) <= 8
    text = "\n".join(lines)
    assert f'node "{MEMORY}/cli.js" add lesson' in text and "--tags defect,defect-tracking,<kind>" in text
    assert "--bump <path>" in text and "C:/Users/thedu/code/bmad-studio/docs/defect-tracking.md" in text
    assert cm.MEMORY_ROOT_PLACEHOLDER not in text


def test_block_uses_clear_placeholder_when_root_unset() -> None:
    lines = cm.defect_lines(None)
    assert 5 <= len(bullets(lines)) <= 8
    text = "\n".join(lines)
    assert 'node "<AGENT_MEMORY_ROOT>/cli.js" add lesson' in text and "BMAD_STUDIO_AGENT_MEMORY_ROOT" in text


def test_block_text_follows_resolver_project_for_doc_link() -> None:
    assert "`D:/other checkout/bmad-studio/docs/defect-tracking.md`" in "\n".join(
        cm.defect_lines(MEMORY, "D:/other checkout/bmad-studio"))


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_first_insert_adds_only_the_new_marker(name: str) -> None:
    raw = VARIANTS[name]
    out = cm.apply_block(raw, B, cm.defect_lines(MEMORY))
    parsed = cm.parse(out)
    assert parsed.issues == [] and set(parsed.blocks) == {B}
    assert cm.outside(parsed) == raw and cm.validate_change(raw, out) == []
    assert cm.block_state(out, B, cm.defect_lines(MEMORY)) == "applied"
    assert cm.block_state(out, B, cm.defect_lines(None)) == "stale"  # ตั้ง root ทีหลัง = ข้อเสนอล้าสมัย


def test_insert_lands_in_dispatch_rules_section_alongside_resolver() -> None:
    raw = VARIANTS["lf"]
    both = cm.apply_block(cm.apply_block(raw, cm.RESOLVER_BLOCK, cm.resolver_lines()), B, cm.defect_lines(MEMORY))
    text = both.decode()
    assert cm.outside(cm.parse(both)) == raw
    assert text.index("## กติกาการ dispatch") < text.index(f"<!-- bmad-studio:{B}:start -->") < text.index("## State")


@pytest.mark.parametrize("bad", [
    "", " ", "-C:/x", "C:/x\ty", "C:/x\u2028y", "C:/x\u200by", "C:/x\ufeffy", 'C:/x"y', "C:/x`y", "C:/$HOME",
    "C:/a(calc)", "C:/a;b", "C:/a&b", "C:/a|b", "C:/%APPDATA%", "C:/x\ny", "x" * 261,
])
def test_memory_root_allowlist_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        cm.memory_cli(bad)
    if bad:  # ค่าว่างใน .env = ไม่ตั้ง (ไม่ใช่ error)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, agent_memory_root=bad)


# -- settings (AD-15) ------------------------------------------------------------------------------------

def test_settings_defaults_and_startup_without_memory(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BMAD_STUDIO_AGENT_MEMORY_ROOT", "BMAD_STUDIO_AGENT_MEMORY_VAULT", "BMAD_STUDIO_AGENT_MEMORY_URL"):
        monkeypatch.delenv(name, raising=False)
    plain = Settings(_env_file=None)
    assert plain.agent_memory_root is None and plain.agent_memory_vault is None
    assert plain.agent_memory_url == "http://127.0.0.1:5022" and plain.memory_vault_path() is None
    assert settings.agent_memory_root is None
    check_startup(settings)  # ไม่ตั้ง agent-memory = start ได้ปกติ
    assert Settings(_env_file=None, agent_memory_root="", agent_memory_vault="").agent_memory_root is None


def test_settings_vault_defaults_under_root() -> None:
    s = Settings(_env_file=None, agent_memory_root="C:\\Users\\x\\agent-memory")
    assert s.agent_memory_root == "C:/Users/x/agent-memory"
    assert s.memory_vault_path() == Path("C:/Users/x/agent-memory/vault")
    other = Settings(_env_file=None, agent_memory_root=MEMORY, agent_memory_vault="D:/vault")
    assert other.memory_vault_path() == Path("D:/vault")


@pytest.mark.parametrize("bad", ["ftp://x", "javascript:alert(1)", "http://a b", "http://a\tb", 'http://a"b',
                                 "http://a<b", "http://\u0430.com", "http://a\u2028b", ""])
def test_memory_url_is_validated(bad: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, agent_memory_url=bad)


def test_env_example_lists_memory_settings() -> None:
    text = (Path(__file__).resolve().parents[1] / ".env.example").read_text(encoding="utf-8")
    for name in ("BMAD_STUDIO_AGENT_MEMORY_ROOT", "BMAD_STUDIO_AGENT_MEMORY_VAULT", "BMAD_STUDIO_AGENT_MEMORY_URL"):
        assert name in text


def test_vault_is_not_writable(settings: Settings, tmp_path: Path) -> None:
    from bmad_studio.core.errors import StudioError

    guard = PathGuard(settings.veda_root)
    vault = tmp_path / "agent-memory" / "vault"
    vault.mkdir(parents=True)
    with pytest.raises(StudioError):
        guard.check_writable(vault / "lessons" / "x.md")


# -- proposal ผ่าน pipeline เดิม (REQ-043/049) ------------------------------------------------------------

@pytest.fixture
def studio(settings: Settings) -> Studio:
    seed_catalog(settings.veda_root)
    (settings.veda_root / "CLAUDE.md").write_bytes(VARIANTS["crlf"])
    return Studio(settings.model_copy(update={"agent_memory_root": MEMORY}))


def test_proposal_preview_confirm_only_adds_marker(studio: Studio) -> None:
    target = studio.settings.veda_root / "CLAUDE.md"
    before = target.read_bytes()
    data = studio.client.get("/api/claude-md/proposals").json()["data"]
    assert {b["block"]: b["state"] for b in data["blocks"]}[B] == "missing" and data["memoryRootConfigured"] is True
    response = studio.post("/api/changes/preview", {"kind": "claude-md", "target": "CLAUDE.md",
                                                    "payload": {"block": B}, "base_sha256": sha(before)})
    assert response.status_code == 200, response.text
    preview = response.json()["data"]
    assert preview["errors"] == [] and preview["impact"] == "high" and preview["diff"]["removed"] == 0
    added = "\n".join(line["text"] for h in preview["diff"]["hunks"] for line in h["lines"] if line["type"] == "add")
    assert f'node "{MEMORY}/cli.js" add lesson' in added and f"<!-- bmad-studio:{B}:start -->" in added
    assert target.read_bytes() == before  # preview ไม่เขียน
    assert studio.commit(preview).status_code == 400 and target.read_bytes() == before  # ต้องพิมพ์ยืนยัน
    assert studio.commit(preview, typed="CLAUDE.md").status_code == 200
    after = target.read_bytes()
    assert cm.outside(cm.parse(after)) == before and set(cm.parse(after).blocks) == {B}
    data = studio.client.get("/api/claude-md/proposals").json()["data"]
    assert {b["block"]: b["state"] for b in data["blocks"]}[B] == "applied"


def test_payload_cannot_carry_free_text(studio: Studio) -> None:
    before = (studio.settings.veda_root / "CLAUDE.md").read_bytes()
    response = studio.post("/api/changes/preview", {"kind": "claude-md", "target": "CLAUDE.md",
                                                    "payload": {"block": B, "text": "evil"}, "base_sha256": sha(before)})
    assert response.status_code == 422


def test_proposals_without_memory_root_report_placeholder(settings: Settings) -> None:
    seed_catalog(settings.veda_root)
    (settings.veda_root / "CLAUDE.md").write_bytes(VARIANTS["lf"])
    studio = Studio(settings)
    data = studio.client.get("/api/claude-md/proposals").json()["data"]
    assert data["memoryRootConfigured"] is False
    preview = studio.post("/api/changes/preview", {"kind": "claude-md", "target": "CLAUDE.md", "payload": {"block": B},
                                                   "base_sha256": sha(VARIANTS["lf"])}).json()["data"]
    added = "\n".join(line["text"] for h in preview["diff"]["hunks"] for line in h["lines"] if line["type"] == "add")
    assert "<AGENT_MEMORY_ROOT>" in added


# -- parser ของ convention + fixture จาก lesson จริง (REQ-071 b) --------------------------------------------

def test_web_dist_fixture_parses_as_defect() -> None:
    record = dc.parse_lesson((FIXTURES / "web-dist-not-rebuilt.md").read_text(encoding="utf-8"))
    assert record.is_defect and {"defect", "deploy", "frontend", "verification"} <= set(record.tags)
    assert record.frontmatter["project"] == "bmad-studio" and record.frontmatter["agent"] == "orchestrator"
    assert record.sections["what"].startswith("Changed hideDone default")
    assert "web/dist" in record.sections["cause"] and "npm --prefix web run build" in record.sections["rule"]
    assert record.fix_shas == [] and record.verification == "" and not record.is_fixed_tagged


LESSON = "---\ntype: lesson\ntitle: t\ntags: [{tags}]\nstatus: {status}\n---\n\n## What happened\n\nw\n{extra}"


@pytest.mark.parametrize(("tags", "status", "expected"), [
    ("defect", "active", True), ("Defect, deploy", "active", True), ("DEFECT", "active", True),
    ("deploy", "active", False), ("defects", "active", False), ("defect", "superseded", False),
])
def test_is_defect_rule(tags: str, status: str, expected: bool) -> None:
    assert dc.parse_lesson(LESSON.format(tags=tags, status=status, extra="")).is_defect is expected


def test_non_lesson_note_is_not_defect() -> None:
    text = LESSON.format(tags="defect", status="active", extra="").replace("type: lesson", "type: note")
    assert dc.parse_lesson(text).is_defect is False


def test_fix_and_verification_sections() -> None:
    extra = "\n## Fix\n\ncommit 3aba737e69 and ABCDEF1234 (upper ignored)\n\n## Verification\n\nnpm --prefix web run build\n"
    record = dc.parse_lesson(LESSON.format(tags="defect, fixed", status="active", extra=extra))
    assert record.fix_shas == ["3aba737e69"] and record.verification == "npm --prefix web run build"
    assert record.is_fixed_tagged


@pytest.mark.parametrize("text", ["no frontmatter\n", "---\n: [\n---\n", "---\n- a\n- b\n---\n", "---\ntype: lesson\n"])
def test_unparseable_notes_raise(text: str) -> None:
    with pytest.raises(dc.LessonParseError):
        dc.parse_lesson(text)


# -- story 9-5: dispatch topic + ตัวอย่าง verification ที่ทำซ้ำได้ (REQ-072) -----------------------------------------

@pytest.mark.parametrize("root", [MEMORY, None])
def test_block_and_doc_tell_orchestrator_to_dispatch_with_defect_tracking_topic(root: str | None) -> None:
    for text in ("\n".join(cm.defect_lines(root)), DOC.read_text(encoding="utf-8")):
        assert "topic `defect-tracking`" in text and "developer/reviewer" in text
        assert "build web แล้วเช็ค bundle hash ที่ served ก่อนรายงาน done" in text
        assert "`promote`" in text or " promote " in text
        assert "--tags defect,defect-tracking,<kind>" in text or "--tags defect,defect-tracking," in text


# -- story 9-6: ขั้น defect check ใน block (REQ-075 b, c) -------------------------------------------------------

@pytest.mark.parametrize("root", [MEMORY, None])
def test_block_and_doc_include_defect_check_step(root: str | None) -> None:
    lines = cm.defect_lines(root)
    assert 5 <= len(bullets(lines)) <= 8
    check = [line for line in bullets(lines) if line.startswith("- defect check")]
    assert len(check) == 1
    for text in (check[0], DOC.read_text(encoding="utf-8")):
        for needle in ("reviewer", "orchestrator", "tag `defect`", "fix ref", "`bmad-retrospective`", "epic",
                       "`done`", "ไม่ใช่ gate"):
            assert needle in text, needle


def test_defect_check_makes_installed_block_stale_until_confirmed() -> None:
    raw = VARIANTS["lf"]
    old = [line for line in cm.defect_lines(MEMORY) if not line.startswith("- defect check")]
    installed = cm.apply_block(raw, B, old)
    assert cm.block_state(installed, B, cm.defect_lines(MEMORY)) == "stale"  # ต้องผ่าน proposal รอบใหม่
    updated = cm.apply_block(installed, B, cm.defect_lines(MEMORY))
    assert cm.outside(cm.parse(updated)) == raw and cm.validate_change(installed, updated) == []
    assert cm.block_state(updated, B, cm.defect_lines(MEMORY)) == "applied"
