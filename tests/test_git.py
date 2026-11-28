"""Epic 8 — Git awareness (8-1) และ confirmed commit โดยไม่ push (8-2) (REQ-044, AD-5, AD-11).

ทุก test สร้าง git repo + submodule จำลองใน tmp_path เท่านั้น — ห้ามแตะ veda จริง.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from bmad_studio.adapters.git import parse_porcelain_v2_z
from bmad_studio.core.settings import Settings

from .agentkit import agent_text, seed_agents
from .bmadkit import real_veda_hashes
from .flowkit import seed_catalog
from .test_changes_api import Studio

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "bmad_studio"
WEB_SRC = Path(__file__).resolve().parents[1] / "web" / "src"


@pytest.fixture(scope="module", autouse=True)
def _real_veda_untouched():
    before = real_veda_hashes()
    yield
    assert real_veda_hashes() == before


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Admin",
        "GIT_AUTHOR_EMAIL": "admin@example.test",
        "GIT_COMMITTER_NAME": "Test Admin",
        "GIT_COMMITTER_EMAIL": "admin@example.test",
        "GIT_TERMINAL_PROMPT": "0",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "protocol.file.allow=always", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        env=env,
    )
    return proc.stdout.strip()


def _init_git_veda(tmp_path: Path, veda_root: Path) -> tuple[Path, Path]:
    """สร้าง git repo จำลองของ veda + submodule .claude/agents + bare remote เพื่อทดสอบ ahead count."""
    seed_catalog(veda_root)
    seed_agents(veda_root)

    # 1) สร้าง bare remote สำหรับ submodule .claude/agents แล้ว clone/init
    agents_remote = tmp_path / "agents-remote.git"
    agents_remote.mkdir()
    _git(agents_remote, "init", "--bare", "-b", "main")

    agents_src = tmp_path / "agents-src"
    agents_src.mkdir()
    _git(agents_src, "init", "-b", "main")
    for src in (veda_root / ".claude" / "agents").iterdir():
        if src.is_file():
            (agents_src / src.name).write_bytes(src.read_bytes())
    _git(agents_src, "add", ".")
    _git(agents_src, "commit", "-m", "init agents")
    _git(agents_src, "remote", "add", "origin", str(agents_remote))
    _git(agents_src, "push", "-u", "origin", "main")

    # ลบ .claude/agents เดิมใน veda_root เพื่อใส่เป็น submodule จริง
    for child in list((veda_root / ".claude" / "agents").iterdir()):
        child.unlink()
    (veda_root / ".claude" / "agents").rmdir()

    # 2) สร้าง bare remote สำหรับ veda และ init veda repo
    veda_remote = tmp_path / "veda-remote.git"
    veda_remote.mkdir()
    _git(veda_remote, "init", "--bare", "-b", "main")

    _git(veda_root, "init", "-b", "main")
    _git(veda_root, "submodule", "add", str(agents_remote), ".claude/agents")
    _git(veda_root / ".claude" / "agents", "checkout", "main")
    _git(veda_root, "add", ".")
    _git(veda_root, "commit", "-m", "init veda")
    _git(veda_root, "remote", "add", "origin", str(veda_remote))
    _git(veda_root, "push", "-u", "origin", "main")
    return veda_remote, agents_remote


@pytest.fixture
def git_studio(tmp_path: Path, settings: Settings) -> Studio:
    _init_git_veda(tmp_path, settings.veda_root)
    return Studio(settings)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_agent(studio: Studio, name: str, *, create: bool = True, description: str = "ช่วยตรวจงาน") -> None:
    path = studio.settings.veda_root / ".claude" / "agents" / f"{name}.md"
    base = _sha(path.read_bytes()) if path.exists() else None
    payload: dict[str, Any] = {
        "fields": {
            "name": name,
            "description": description,
            "model": "sonnet",
            "tools": ["Read"],
            "body": f"คุณคือ **{name}** — {description}\n",
        }
    }
    if create:
        payload["create"] = True
    prev = studio.post("/api/changes/preview", {
        "kind": "agent",
        "target": f".claude/agents/{name}.md",
        "payload": payload,
        "base_sha256": base,
    })
    assert prev.status_code == 200, prev.text
    data = prev.json()["data"]
    assert data["errors"] == [], data["errors"]
    res = studio.commit(data, typed=name)
    assert res.status_code == 200, res.text


def _write_default_flow(studio: Studio) -> None:
    view = studio.client.get("/api/flow-default")
    assert view.status_code == 200, view.text
    info = view.json()["data"]
    draft = info["defaultFlow"]
    # ปรับ description/optional เล็กน้อยให้มี diff
    for st in draft["tracks"]["full"]["stages"]:
        if st["id"] == "devops":
            st["optional"] = not st.get("optional", False)
    prev = studio.post("/api/changes/preview", {
        "kind": "flow-default",
        "target": ".veda/flow.default.yaml",
        "payload": {"flow": draft},
        "base_sha256": info["base_sha256"],
    })
    assert prev.status_code == 200, prev.text
    data = prev.json()["data"]
    assert data["errors"] == [], data["errors"]
    res = studio.commit(data, typed="flow.default.yaml")
    assert res.status_code == 200, res.text


def _repo(status_data: dict[str, Any], repo_id: str) -> dict[str, Any]:
    return next(r for r in status_data["repos"] if r["id"] == repo_id)


# -- Story 8-1: Git status badge & panel ------------------------------------------------------------

def test_parse_porcelain_v2_z_handles_branch_ahead_entries_and_submodule() -> None:
    sample = (
        "# branch.oid 1234567\0"
        "# branch.head main\0"
        "# branch.upstream origin/main\0"
        "# branch.ab +3 -1\0"
        "1 .M SC.. 160000 160000 160000 aaa bbb .claude/agents\0"
        "1 M. N... 100644 100644 100644 aaa bbb .veda/flow.default.yaml\0"
        "2 R. N... 100644 100644 100644 aaa bbb R100 new name.md\0old name.md\0"
        "? _bmad/custom/config.toml\0"
    )
    branch, ahead, behind, entries = parse_porcelain_v2_z(sample)
    assert branch == "main" and ahead == 3 and behind == 1
    assert [(e.path, e.submodule, e.untracked) for e in entries] == [
        (".claude/agents", "SC..", False),
        (".veda/flow.default.yaml", "N...", False),
        ("new name.md", "N...", False),
        ("_bmad/custom/config.toml", "N...", True),
    ]


def test_clean_status_returns_two_repos_and_clean_badge(git_studio: Studio) -> None:
    resp = git_studio.client.get("/api/git/status")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["badgeState"] == "clean"
    assert data["studioDirtyCount"] == 0
    assert [r["id"] for r in data["repos"]] == ["veda", "agents"]
    assert _repo(data, "veda")["branch"] == "main"
    assert _repo(data, "veda")["ahead"] == 0
    assert _repo(data, "agents")["branch"] == "main"
    assert _repo(data, "agents")["ahead"] == 0


def test_write_pipeline_does_not_auto_commit_and_splits_studio_vs_other_files(git_studio: Studio) -> None:
    """REQ-044 (a): บันทึกไฟล์ผ่าน pipeline ไม่ทำให้เกิด commit และแยกไฟล์แอปกับไฟล์ dirty อื่น."""
    veda_root = git_studio.settings.veda_root
    agents_dir = veda_root / ".claude" / "agents"
    veda_head_before = _git(veda_root, "rev-parse", "HEAD")
    agents_head_before = _git(agents_dir, "rev-parse", "HEAD")

    # ไฟล์ dirty ที่ไม่ได้แก้ผ่านแอป
    (veda_root / ".veda" / "projects" / "registry.json").write_text('{"projects":[]}\n', encoding="utf-8")
    (agents_dir / "README.md").write_text("# modified by hand\n", encoding="utf-8")

    # แก้ผ่าน write pipeline
    _write_default_flow(git_studio)
    _write_agent(git_studio, "helper-git")

    # ไม่มี auto-commit ทั้งสอง repo
    assert _git(veda_root, "rev-parse", "HEAD") == veda_head_before
    assert _git(agents_dir, "rev-parse", "HEAD") == agents_head_before

    data = git_studio.client.get("/api/git/status").json()["data"]
    assert data["badgeState"] == "dirty"
    assert data["studioDirtyCount"] == 2

    veda = _repo(data, "veda")
    agents = _repo(data, "agents")
    assert [f["path"] for f in veda["studioFiles"]] == [".veda/flow.default.yaml"]
    assert any(f["path"] == ".veda/projects/registry.json" and not f["studio"] for f in veda["otherFiles"])
    assert [f["path"] for f in agents["studioFiles"]] == ["helper-git.md"]
    assert any(f["path"] == "README.md" and not f["studio"] for f in agents["otherFiles"])
    assert veda["canCommit"] is False
    assert veda["blockedReason"]


def test_non_git_folder_returns_error_badge_without_crashing(settings: Settings) -> None:
    seed_agents(settings.veda_root)
    studio = Studio(settings)
    resp = studio.client.get("/api/git/status")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["badgeState"] == "error"
    assert all(not r["available"] and r["error"] for r in data["repos"])


def test_tampered_changelog_cannot_make_denied_files_studio_committable(git_studio: Studio) -> None:
    veda_root = git_studio.settings.veda_root
    (veda_root / ".veda" / "projects" / "registry.json").write_text('{"tampered":true}\n', encoding="utf-8")
    git_studio.app.state.writes.state.append_change({
        "change_id": "a" * 32,
        "path": ".veda/projects/registry.json",
        "kind": "text",
        "op": "modify",
    })
    data = git_studio.client.get("/api/git/status").json()["data"]
    veda = _repo(data, "veda")
    assert all(f["path"] != ".veda/projects/registry.json" for f in veda["studioFiles"])
    assert any(f["path"] == ".veda/projects/registry.json" for f in veda["otherFiles"])


# -- Story 8-2: Confirmed commit without push -------------------------------------------------------

def test_confirmed_commit_only_commits_selected_studio_files_and_never_pushes(git_studio: Studio) -> None:
    """REQ-044: commit เฉพาะไฟล์ที่เลือกผ่าน preview+confirm ไม่รวมไฟล์ dirty หรือ staged อื่น และไม่ push."""
    veda_root = git_studio.settings.veda_root
    veda_remote = veda_root.parent / "veda-remote.git"
    remote_head_before = _git(veda_remote, "rev-parse", "main")

    # ไฟล์ dirty อื่น + ไฟล์ที่ user stage ค้างไว้ใน index (ห้ามถูกรวมเข้า commit!)
    reg = veda_root / ".veda" / "projects" / "registry.json"
    reg.write_text('{"projects": [], "user_staged": true}\n', encoding="utf-8")
    _git(veda_root, "add", ".veda/projects/registry.json")
    (veda_root / "notes-hand.txt").write_text("do not commit\n", encoding="utf-8")

    _write_default_flow(git_studio)

    prev = git_studio.post("/api/git/veda/preview", {
        "files": [".veda/flow.default.yaml"],
        "message": "flow: อัปเดต default flow",
    })
    assert prev.status_code == 200, prev.text
    pdata = prev.json()["data"]
    assert pdata["kind"] == "git-commit"
    assert pdata["noPush"] is True
    assert pdata["message"] == "flow: อัปเดต default flow"

    res = git_studio.post("/api/git/veda/commit", {
        "preview_id": pdata["preview_id"],
        "confirm_token": pdata["confirm_token"],
    })
    assert res.status_code == 200, res.text
    cdata = res.json()["data"]
    assert cdata["commit_sha"] and cdata["noPush"] is True

    # idempotent replay คืนผลเดิมไม่สร้าง commit ซ้ำ
    replay = git_studio.post("/api/git/veda/commit", {
        "preview_id": pdata["preview_id"],
        "confirm_token": pdata["confirm_token"],
    })
    assert replay.status_code == 200 and replay.json()["data"]["commit_sha"] == cdata["commit_sha"]

    # ตรวจว่า commit มีเฉพาะ .veda/flow.default.yaml (ไม่รวม registry.json หรือ notes-hand.txt)
    committed_files = _git(veda_root, "show", "--name-only", "--pretty=format:", "HEAD").splitlines()
    assert committed_files == [".veda/flow.default.yaml"]
    # remote ไม่เปลี่ยน (ไม่ push!) และ ahead == 1
    assert _git(veda_remote, "rev-parse", "main") == remote_head_before
    status_after = git_studio.client.get("/api/git/status").json()["data"]
    assert _repo(status_after, "veda")["ahead"] == 1
    assert any(f["path"] == ".veda/projects/registry.json" and f["staged"] for f in _repo(status_after, "veda")["otherFiles"])


def test_submodule_ordering_blocks_veda_then_notifies_pointer_change(git_studio: Studio) -> None:
    """REQ-044 (c): submodule มีไฟล์ของแอปค้าง → ห้าม commit veda; commit submodule แล้วแจ้ง pointer เปลี่ยนจนกว่าจะ clean."""
    _write_default_flow(git_studio)
    _write_agent(git_studio, "helper-sub")

    # 1) พยายาม preview/commit veda ขณะที่ submodule ยังมีไฟล์ของแอปค้าง → 409 git_submodule_dirty
    blocked = git_studio.post("/api/git/veda/preview", {
        "files": [".veda/flow.default.yaml"],
        "message": "flow: should be blocked",
    })
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "git_submodule_dirty"

    # 2) commit submodule .claude/agents สำเร็จ → แจ้ง submodulePointerChanged = True
    prev_sub = git_studio.post("/api/git/agents/preview", {
        "files": ["helper-sub.md"],
        "message": "agent: เพิ่ม helper-sub",
    })
    assert prev_sub.status_code == 200, prev_sub.text
    pd_sub = prev_sub.json()["data"]
    res_sub = git_studio.post("/api/git/agents/commit", {
        "preview_id": pd_sub["preview_id"],
        "confirm_token": pd_sub["confirm_token"],
    })
    assert res_sub.status_code == 200, res_sub.text
    assert res_sub.json()["data"]["submodulePointerChanged"] is True

    # 3) ตอนนี้ veda commit ได้แล้ว และเห็น .claude/agents pointer อยู่ใน studioFiles
    st = git_studio.client.get("/api/git/status").json()["data"]
    assert st["submodulePointerChanged"] is True
    veda = _repo(st, "veda")
    assert veda["canCommit"] is True
    assert {".veda/flow.default.yaml", ".claude/agents"} <= {f["path"] for f in veda["studioFiles"]}

    # commit เฉพาะ flow ก่อน → pointer ยังค้างอยู่ → badgeState == "submodule"
    prev_flow = git_studio.post("/api/git/veda/preview", {
        "files": [".veda/flow.default.yaml"],
        "message": "flow: update default",
    }).json()["data"]
    assert git_studio.post("/api/git/veda/commit", {
        "preview_id": prev_flow["preview_id"],
        "confirm_token": prev_flow["confirm_token"],
    }).status_code == 200
    st_mid = git_studio.client.get("/api/git/status").json()["data"]
    assert st_mid["badgeState"] == "submodule"
    assert st_mid["submodulePointerChanged"] is True

    # 4) commit pointer ของ .claude/agents ใน veda → pointer clean → badgeState == "clean"
    prev_ptr = git_studio.post("/api/git/veda/preview", {
        "files": [".claude/agents"],
        "message": "chore: update .claude/agents submodule pointer",
    }).json()["data"]
    res_ptr = git_studio.post("/api/git/veda/commit", {
        "preview_id": prev_ptr["preview_id"],
        "confirm_token": prev_ptr["confirm_token"],
    })
    assert res_ptr.status_code == 200, res_ptr.text
    assert res_ptr.json()["data"]["submodulePointerChanged"] is False
    assert git_studio.client.get("/api/git/status").json()["data"]["badgeState"] == "clean"


def test_non_studio_files_bad_paths_and_token_tampering_are_refused(git_studio: Studio) -> None:
    veda_root = git_studio.settings.veda_root
    (veda_root / "other.txt").write_text("outside studio\n", encoding="utf-8")
    _write_default_flow(git_studio)

    # ไฟล์นอกแอป
    r1 = git_studio.post("/api/git/veda/preview", {"files": ["other.txt"], "message": "nope"})
    assert r1.status_code == 422 and r1.json()["code"] == "git_file_not_allowed"

    # flag / traversal injection
    for bad in ("--all", "-m", "../secret", "a\\b", ".veda/../CLAUDE.md"):
        rb = git_studio.post("/api/git/veda/preview", {"files": [bad], "message": "nope"})
        assert rb.status_code == 422, (bad, rb.text)

    # ข้อความว่าง / control char
    assert git_studio.post("/api/git/veda/preview", {"files": [".veda/flow.default.yaml"], "message": "   \n"}).status_code == 422
    assert git_studio.post("/api/git/veda/preview", {"files": [".veda/flow.default.yaml"], "message": "ok\x00bad"}).status_code == 422

    # token ปลอม / ผิด repo
    pdata = git_studio.post("/api/git/veda/preview", {
        "files": [".veda/flow.default.yaml"],
        "message": "flow: ok",
    }).json()["data"]
    assert git_studio.post("/api/git/veda/commit", {
        "preview_id": pdata["preview_id"],
        "confirm_token": "0" * 64,
    }).status_code == 403
    assert git_studio.post("/api/git/agents/commit", {
        "preview_id": pdata["preview_id"],
        "confirm_token": pdata["confirm_token"],
    }).status_code == 403

    # TOCTOU: submodule ถูกแก้หลัง preview veda → commit veda ต้องได้ 409 git_submodule_dirty
    _write_agent(git_studio, "late-agent")
    toctou = git_studio.post("/api/git/veda/commit", {
        "preview_id": pdata["preview_id"],
        "confirm_token": pdata["confirm_token"],
    })
    assert toctou.status_code == 409 and toctou.json()["code"] == "git_submodule_dirty"


def test_no_git_push_code_exists_anywhere_in_app() -> None:
    """REQ-044 (b) / AD-11: ไม่มีโค้ดเรียก git push ในทั้ง src/ และ web/src/."""
    pattern = re.compile(r"""(?:git[\s"'`,-]+push|\bpush\b[\s"'`,-]+origin|["']push["']\s*,)""", re.IGNORECASE)
    offenders: list[str] = []
    for base in (SRC_ROOT, WEB_SRC):
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".ts", ".tsx"}:
                continue
            if path.name.endswith(".test.ts") or path.name.endswith(".test.tsx"):
                continue
            text = path.read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{path.relative_to(base.parent)}:{lineno}: {line.strip()}")
    assert offenders == [], offenders
