"""Story 7-3 — ลบ agent = ย้ายไป ``.veda/agent-backups/*.md.bak`` (นอก .claude/) + บล็อกเมื่อ flow อ้าง; ทุกทางเขียนอื่น (agent-delete, revert
คืนไฟล์ที่แก้/ที่ลบ, ลบที่ปลอมผ่าน revert ของการสร้าง) ผ่าน ``core.agents.validate_change`` ตัวเดียว (REQ-042/047, AD-14)."""
from __future__ import annotations

from pathlib import Path

import pytest

from bmad_studio.core import agents as ag
from bmad_studio.core.settings import Settings

from .agentkit import agent_text, seed_agents, sha
from .bmadkit import real_veda_hashes
from .test_agent_writes import REQ, current_fields, edit, fields, preview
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


ARCHIVE_SAMPLE = ".veda/agent-backups/x-20261128T095259Z-a1b2c3.md.bak"


def archive_dir(studio: Studio) -> Path:
    return studio.settings.veda_root / ".veda" / "agent-backups"


def tree(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*")}


def codes(items: list[dict]) -> set[str]:
    return {i["code"] for i in items}


def delete_preview(studio: Studio, name: str) -> dict:
    path = agent_path(studio, name)
    base = sha(path.read_bytes()) if path.exists() else None
    response = preview(studio, name, {}, base, kind="agent-delete")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def revert_preview(studio: Studio, name: str, change_id: str) -> dict:
    path = agent_path(studio, name)
    base = sha(path.read_bytes()) if path.exists() else None
    response = preview(studio, name, {"change_id": change_id}, base, kind="revert")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def overlay(studio: Studio, project: str, text: str) -> None:
    folder = studio.settings.veda_root / ".veda" / "projects" / project
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "flow.yaml").write_text(text, encoding="utf-8")


# -- blocked deletes ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["developer", "reviewer", "ba", "architect", "ux-designer", "devops", "project-bootstrapper"])
def test_agent_referenced_by_default_flow_cannot_be_deleted(studio: Studio, name: str) -> None:
    data = delete_preview(studio, name)
    assert "agent_referenced" in codes(data["errors"]) and data["op"] == "delete"
    refs = next(e for e in data["errors"] if e["code"] == "agent_referenced")["references"]
    assert any(r["kind"] == "default" for r in refs)
    assert studio.commit(data, typed=name).status_code == 422
    assert agent_path(studio, name).exists()


def test_agent_referenced_only_by_an_overlay_cannot_be_deleted(studio: Studio) -> None:
    overlay(studio, "demo", "extends: default\ntracks:\n  full:\n    stages:\n      devops: {agent: skill-scout, enabled: false}\n")
    data = delete_preview(studio, "skill-scout")
    refs = next(e for e in data["errors"] if e["code"] == "agent_referenced")["references"]
    assert refs == [{"flow": "demo", "kind": "project", "track": "full", "stage": "devops", "enabled": False}]


def test_unreadable_flow_blocks_delete(studio: Studio) -> None:
    overlay(studio, "broken", "tracks: [\n")
    assert "agent_references_unknown" in codes(delete_preview(studio, "skill-scout")["errors"])


def test_reference_added_after_preview_blocks_commit(studio: Studio) -> None:
    data = delete_preview(studio, "skill-scout")
    assert data["errors"] == [] and data["impact"] == "high"
    overlay(studio, "late", "extends: default\ntracks:\n  full:\n    stages:\n      devops: {agent: skill-scout}\n")
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code == 422 and "agent_referenced" in codes(response.json()["details"]["errors"])
    assert agent_path(studio, "skill-scout").exists()
    assert not archive_dir(studio).exists()


def test_unreferenced_agent_with_locked_guard_cannot_be_deleted(studio: Studio) -> None:
    agent_path(studio, "gatekeeper").write_text(agent_text("gatekeeper", body=f"## Gate\n{REQ}\n"), encoding="utf-8")
    assert "agent_locked_guard" in codes(delete_preview(studio, "gatekeeper")["errors"])


def test_design_guard_removed_by_delete_is_a_warning(studio: Studio) -> None:
    agent_path(studio, "designer2").write_text(
        agent_text("designer2", body="- `designReady != true` → หยุด\n"), encoding="utf-8")
    data = delete_preview(studio, "designer2")
    assert data["errors"] == [] and "agent_guard_relaxed" in codes(data["warnings"])


# -- move to backup + revert byte-for-byte --------------------------------------------------------------

def test_delete_moves_to_backup_and_revert_restores_byte_for_byte(studio: Studio) -> None:
    path = agent_path(studio, "skill-scout")
    before = path.read_bytes()
    data = delete_preview(studio, "skill-scout")
    assert data["errors"] == [] and data["confirm_phrase"] == "skill-scout"
    assert studio.commit(data).status_code == 400
    result = studio.commit(data, typed="skill-scout").json()["data"]
    assert not path.exists()
    archived = studio.settings.veda_root / result["archived_to"]
    assert result["archived_to"].startswith(".veda/agent-backups/skill-scout-") and result["archived_to"].endswith(".md.bak")
    assert archived.read_bytes() == before
    entry = studio.changes()[-1]
    assert entry["op"] == "delete" and entry["kind"] == "agent-delete" and entry["archived_to"] == result["archived_to"]
    assert entry["target"] == ".claude/agents/skill-scout.md"
    assert "skill-scout" not in ag.agent_files(ag.VedaPaths(studio.settings.veda_root))
    restore = revert_preview(studio, "skill-scout", entry["change_id"])
    assert restore["errors"] == [] and restore["op"] == "create"
    assert "archive_removed" in codes(restore["warnings"])
    done = studio.commit(restore, typed="skill-scout").json()["data"]
    assert path.read_bytes() == before and not archived.exists() and done.get("archive_left") is None


def test_two_deletes_in_the_same_second_do_not_collide(studio: Studio) -> None:
    for _ in range(2):
        agent_path(studio, "temp-agent").write_text(agent_text("temp-agent"), encoding="utf-8")
        data = delete_preview(studio, "temp-agent")
        assert studio.commit(data, typed="temp-agent").status_code == 200
    assert len(list(archive_dir(studio).glob("temp-agent-*.md.bak"))) == 2


def test_backup_folder_that_is_a_file_fails_without_change(studio: Studio) -> None:
    archive_dir(studio).write_text("not a dir", encoding="utf-8")
    data = delete_preview(studio, "skill-scout")
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code in {403, 503}
    assert agent_path(studio, "skill-scout").exists()


def test_backup_files_are_not_writable_by_any_kind(settings: Settings) -> None:
    seed_agents(settings.veda_root)
    studio = Studio(settings.model_copy(update={"enable_text_kind": True}))
    for kind in ("text", "agent", "agent-delete", "revert", "override"):
        response = studio.post("/api/changes/preview", {"kind": kind, "target": ARCHIVE_SAMPLE,
                                                        "payload": {"text": "x"}, "base_sha256": None})
        assert response.status_code in {403, 404, 422}, kind
    pipeline = studio.app.state.writes
    assert pipeline._validate_change("agent-archive", ARCHIVE_SAMPLE, None, b"x")[0][0]["code"] == \
        "validator_missing"


def test_delete_without_validator_fails_closed(studio: Studio) -> None:
    studio.app.state.writes.change_validators.clear()
    assert "delete_forbidden" in codes(delete_preview(studio, "skill-scout")["errors"])


def test_delete_payload_and_target_rules(studio: Studio) -> None:
    path = agent_path(studio, "skill-scout")
    response = preview(studio, "skill-scout", {"archive_to": "CLAUDE.md"}, sha(path.read_bytes()), kind="agent-delete")
    assert response.status_code == 422
    response = studio.post("/api/changes/preview", {"kind": "agent-delete", "target": "CLAUDE.md", "payload": {},
                                                    "base_sha256": None})
    assert response.status_code == 403


# -- revert goes through the same validator ------------------------------------------------------------

def test_revert_that_restores_a_hostile_description_is_refused(studio: Studio) -> None:
    path = agent_path(studio, "skill-scout")
    path.write_text(path.read_text(encoding="utf-8").replace("description: ", "description: <b>x</b> ", 1), encoding="utf-8")
    data = edit(studio, "skill-scout", description="สแกน skill ตาม wishlist")
    assert studio.commit(data, typed="skill-scout").status_code == 200
    entry = studio.changes()[-1]
    back = revert_preview(studio, "skill-scout", entry["change_id"])
    assert "agent_description_char" in codes(back["errors"])
    assert studio.commit(back, typed="skill-scout").status_code == 422


def test_revert_that_adds_an_orchestrator_phrase_is_refused(studio: Studio) -> None:
    path = agent_path(studio, "skill-scout")
    path.write_text(path.read_text(encoding="utf-8").replace("description: ", "description: always dispatch here ", 1),
                    encoding="utf-8")
    data = edit(studio, "skill-scout", description="สแกน skill ตาม wishlist")
    assert studio.commit(data, typed="skill-scout").status_code == 200
    back = revert_preview(studio, "skill-scout", studio.changes()[-1]["change_id"])
    assert "agent_description_instruction" in codes(back["errors"])


def test_revert_that_changes_a_locked_guard_is_refused(studio: Studio) -> None:
    path = agent_path(studio, "developer")
    data = edit(studio, "developer", model="sonnet")
    assert studio.commit(data, typed="developer").status_code == 200
    entry = studio.changes()[-1]
    # คนแก้ guard นอกแอปหลังรายการนั้น → การคืนค่าจะเปลี่ยน guard กลับ = เปลี่ยน guard ผ่านแอป
    path.write_bytes(path.read_bytes().replace(REQ.encode(), REQ.replace("หยุด", "หยุดเฉพาะงานใหญ่").encode()))
    back = revert_preview(studio, "developer", entry["change_id"])
    assert "agent_locked_guard" in codes(back["errors"])


def test_revert_of_create_is_a_delete_with_the_same_checks(studio: Studio) -> None:
    data = preview(studio, "helper", {"fields": fields(), "create": True}, None).json()["data"]
    assert studio.commit(data, typed="helper").status_code == 200
    entry = studio.changes()[-1]
    overlay(studio, "uses-helper", "extends: default\ntracks:\n  full:\n    stages:\n      devops: {agent: helper}\n")
    back = revert_preview(studio, "helper", entry["change_id"])
    assert back["op"] == "delete" and "agent_referenced" in codes(back["errors"])
    (studio.settings.veda_root / ".veda/projects/uses-helper/flow.yaml").unlink()
    back = revert_preview(studio, "helper", entry["change_id"])
    assert back["errors"] == []
    assert studio.commit(back, typed="helper").status_code == 200 and not agent_path(studio, "helper").exists()


def test_validator_sees_every_kind_and_op(studio: Studio) -> None:
    """kind × op ที่เขียนไฟล์ agent ได้ทั้งหมด เรียก validator ตัวเดียวทั้ง preview และ commit."""
    seen: list[tuple[str, bool, bool]] = []
    real = studio.app.state.writes.change_validators["agent"]

    def spy(rel, old, new):
        seen.append((rel.rsplit("/", 1)[-1], old is not None, new is not None))
        return real(rel, old, new)

    studio.app.state.writes.change_validators["agent"] = spy
    created = preview(studio, "helper", {"fields": fields(), "create": True}, None).json()["data"]
    studio.commit(created, typed="helper")
    edited = edit(studio, "helper", description="ช่วยงานอื่น")
    studio.commit(edited, typed="helper")
    deleted = delete_preview(studio, "helper")
    studio.commit(deleted, typed="helper")
    restored = revert_preview(studio, "helper", studio.changes()[-1]["change_id"])
    studio.commit(restored, typed="helper")
    assert seen == [("helper.md", False, True)] * 2 + [("helper.md", True, True)] * 2 + \
        [("helper.md", True, False)] * 2 + [("helper.md", False, True)] * 2


def test_failed_remove_cleans_the_archive_copy(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    from bmad_studio.adapters import fs

    data = delete_preview(studio, "skill-scout")
    real = fs.remove_file

    def broken(path):
        if str(path).endswith("skill-scout.md"):
            raise PermissionError("locked")
        return real(path)

    monkeypatch.setattr(fs, "remove_file", broken)
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code == 503 and response.json()["details"]["step"] == "write"
    assert agent_path(studio, "skill-scout").exists()
    assert not list(archive_dir(studio).glob("skill-scout-*"))


def test_failed_changelog_cleans_the_archive_copy(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    data = delete_preview(studio, "skill-scout")
    before = agent_path(studio, "skill-scout").read_bytes()

    def broken(_record):
        raise OSError("disk full")

    monkeypatch.setattr(studio.app.state.writes.state, "append_change", broken)
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code == 503 and response.json()["details"]["step"] == "changelog"
    assert agent_path(studio, "skill-scout").read_bytes() == before
    assert not list(archive_dir(studio).glob("skill-scout-*"))


def test_unreadable_projects_folder_blocks_delete(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    real = os.scandir

    def scandir(path="."):
        if str(path).replace("\\", "/").endswith(".veda/projects"):
            raise PermissionError("denied")
        return real(path)

    monkeypatch.setattr(ag.os, "scandir", scandir)
    assert "agent_references_unknown" in codes(delete_preview(studio, "skill-scout")["errors"])


# -- rework round 1 (2026-11-28): archive outside .claude/ ---------------------------------------------

def test_archive_is_outside_claude_and_invisible_to_the_agent_list(studio: Studio) -> None:
    claude = studio.settings.veda_root / ".claude"
    before = tree(claude)
    data = delete_preview(studio, "skill-scout")
    assert studio.commit(data, typed="skill-scout").status_code == 200
    assert tree(claude) == before - {"agents/skill-scout.md"}  # ไม่มีไฟล์ใหม่ใต้ .claude/
    names = {a["name"] for a in studio.client.get("/api/agents").json()["data"]["agents"]}
    assert "skill-scout" not in names and not any("bak" in n for n in names)
    assert studio.client.get("/api/agents/skill-scout").status_code == 404
    from bmad_studio.core.flow.validate import Catalog

    assert "skill-scout" not in Catalog.scan(ag.VedaPaths(studio.settings.veda_root)).agents


def test_archive_name_clash_is_409_and_nothing_changes(studio: Studio, monkeypatch: pytest.MonkeyPatch) -> None:
    import uuid

    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID("a1b2c3" + "0" * 26))
    data = delete_preview(studio, "skill-scout")
    archive_dir(studio).mkdir(parents=True)
    existing = studio.settings.veda_root / data_archive(studio, data)
    existing.write_bytes(b"someone else's file")
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code == 409
    assert existing.read_bytes() == b"someone else's file" and agent_path(studio, "skill-scout").exists()


def data_archive(studio: Studio, data: dict) -> str:
    meta = studio.app.state.writes.state.load_preview(data["preview_id"])[0]
    return meta["extra"]["archive_to"]


def test_archive_folder_junction_is_refused(studio: Studio, tmp_path: Path) -> None:
    import sys

    outside = tmp_path / "outside"
    outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(archive_dir(studio)))
    else:
        archive_dir(studio).symlink_to(outside, target_is_directory=True)
    data = delete_preview(studio, "skill-scout")
    response = studio.commit(data, typed="skill-scout")
    assert response.status_code == 403
    assert list(outside.iterdir()) == [] and agent_path(studio, "skill-scout").exists()


@pytest.mark.parametrize("target", [".claude/agents/../agents/skill-scout.md", ".claude/agents/skill-scout/../x.md",
                                    ".claude/agents/Skill-Scout.md", ".claude/agents/skill_scout.md",
                                    ".veda/agent-backups/skill-scout-20261128T095259Z-a1b2c3.md.bak"])
def test_delete_targets_cannot_steer_the_archive_path(studio: Studio, target: str) -> None:
    response = studio.post("/api/changes/preview", {"kind": "agent-delete", "target": target, "payload": {},
                                                    "base_sha256": None})
    assert response.status_code == 403, target


def test_revert_when_target_exists_is_409_and_archive_kept(studio: Studio) -> None:
    data = delete_preview(studio, "skill-scout")
    result = studio.commit(data, typed="skill-scout").json()["data"]
    agent_path(studio, "skill-scout").write_text(agent_text("skill-scout"), encoding="utf-8")
    path = agent_path(studio, "skill-scout")
    response = preview(studio, "skill-scout", {"change_id": studio.changes()[-1]["change_id"]}, sha(path.read_bytes()),
                       kind="revert")
    assert response.status_code == 409
    assert (studio.settings.veda_root / result["archived_to"]).exists()


def test_revert_leaves_an_edited_archive_copy(studio: Studio) -> None:
    data = delete_preview(studio, "skill-scout")
    result = studio.commit(data, typed="skill-scout").json()["data"]
    copy = studio.settings.veda_root / result["archived_to"]
    copy.write_bytes(copy.read_bytes() + b"\nhand note\n")
    back = revert_preview(studio, "skill-scout", studio.changes()[-1]["change_id"])
    done = studio.commit(back, typed="skill-scout").json()["data"]
    assert done["archive_left"] == "changed" and copy.exists() and agent_path(studio, "skill-scout").exists()


def test_revert_of_a_legacy_backup_entry_restores_and_leaves_the_old_copy(studio: Studio) -> None:
    """รายการก่อน rework (archive_to ใต้ .claude/agents/.backup): คืนไฟล์จาก .runtime ได้ byte-for-byte, ไม่แตะสำเนาเก่า
    (ไม่มีทางเขียน path นั้นแล้ว) และเตือน legacy_archive_left."""
    import json

    path = agent_path(studio, "skill-scout")
    before = path.read_bytes()
    data = delete_preview(studio, "skill-scout")
    studio.commit(data, typed="skill-scout")
    legacy = path.parent / ".backup" / "skill-scout-20261127T000000Z-abcdef.md"
    legacy.parent.mkdir()
    legacy.write_bytes(before)
    changes = studio.settings.runtime_dir / "changes.jsonl"
    entries = [json.loads(line) for line in changes.read_text(encoding="utf-8").splitlines()]
    current = studio.settings.veda_root / entries[-1].pop("archived_to")
    current.unlink()
    entries[-1].pop("target", None)
    entries[-1]["archive_to"] = legacy.relative_to(studio.settings.veda_root).as_posix()
    changes.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8")
    back = revert_preview(studio, "skill-scout", entries[-1]["change_id"])
    assert "legacy_archive_left" in codes(back["warnings"]) and back["errors"] == []
    assert studio.commit(back, typed="skill-scout").status_code == 200
    assert path.read_bytes() == before and legacy.read_bytes() == before


def test_archive_and_revert_race_on_the_same_lock(studio: Studio) -> None:
    """ลบ (archive) กับ revert ของการลบก่อนหน้าใช้ lock ของไฟล์ agent เดียวกัน — ผลสุดท้ายสอดคล้องเสมอ."""
    import threading

    first = delete_preview(studio, "skill-scout")
    assert studio.commit(first, typed="skill-scout").status_code == 200
    back = revert_preview(studio, "skill-scout", studio.changes()[-1]["change_id"])
    results: list[int] = []

    def go(preview: dict, typed: str) -> None:
        results.append(studio.commit(preview, typed=typed).status_code)

    threads = [threading.Thread(target=go, args=(back, "skill-scout")) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(200) == 4  # ครั้งแรกเขียน ที่เหลือได้ผลเดิม (idempotent)
    assert agent_path(studio, "skill-scout").exists()
    assert not list(archive_dir(studio).glob("skill-scout-*"))
    entries = [e for e in studio.changes() if e.get("reverts")]
    assert len(entries) == 1


# -- rework round 1, review lenses (2026-11-28) ----------------------------------------------------------

def test_revert_of_a_create_also_archives(studio: Studio) -> None:
    """lens 3 #2: ทุกการลบไฟล์ agent (รวม revert ของการสร้าง / revert ของ revert-of-delete) ทิ้งสำเนานอก .claude/."""
    data = preview(studio, "helper", {"fields": fields(), "create": True}, None).json()["data"]
    assert studio.commit(data, typed="helper").status_code == 200
    before = agent_path(studio, "helper").read_bytes()
    back = revert_preview(studio, "helper", studio.changes()[-1]["change_id"])
    done = studio.commit(back, typed="helper").json()["data"]
    assert done["archived_to"].startswith(".veda/agent-backups/helper-")
    assert (studio.settings.veda_root / done["archived_to"]).read_bytes() == before


def test_file_created_between_revert_preview_and_commit_is_409(studio: Studio) -> None:
    data = delete_preview(studio, "skill-scout")
    studio.commit(data, typed="skill-scout")
    back = revert_preview(studio, "skill-scout", studio.changes()[-1]["change_id"])
    agent_path(studio, "skill-scout").write_text(agent_text("skill-scout"), encoding="utf-8")
    response = studio.commit(back, typed="skill-scout")
    assert response.status_code == 409


def test_revert_of_a_non_agent_delete_keeps_the_old_behaviour(studio: Studio) -> None:
    """409 ของ revert-of-delete ใช้เฉพาะไฟล์ agent — flow overlay ที่ถูกลบแล้วสร้างใหม่ยังคืนได้พร้อม changed_since."""
    from bmad_studio.core.writes import RevertKind

    assert "agent-archive" not in RevertKind.rules


def test_unarchive_outcome_is_in_the_changelog(studio: Studio) -> None:
    data = delete_preview(studio, "skill-scout")
    archived = studio.commit(data, typed="skill-scout").json()["data"]["archived_to"]
    back = revert_preview(studio, "skill-scout", studio.changes()[-1]["change_id"])
    studio.commit(back, typed="skill-scout")
    assert studio.changes()[-1]["unarchived"] == archived


def test_archive_failure_leaves_no_runtime_backup(studio: Studio, tmp_path: Path) -> None:
    """lens 3 #4: archive ล้ม (junction) = ไม่มี .runtime/backups ค้างที่ไม่มีรายการ changelog."""
    import sys

    outside = tmp_path / "outside2"
    outside.mkdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(archive_dir(studio)))
    else:
        archive_dir(studio).symlink_to(outside, target_is_directory=True)
    backups = studio.settings.runtime_dir / "backups"
    count = len(list(backups.iterdir())) if backups.exists() else 0
    data = delete_preview(studio, "skill-scout")
    assert studio.commit(data, typed="skill-scout").status_code == 403
    assert (len(list(backups.iterdir())) if backups.exists() else 0) == count
