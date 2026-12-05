"""Story 9-2 — ``adapters.memory_vault`` อ่าน vault แบบอ่านอย่างเดียว (REQ-073 a/b/c, AD-15)."""
from __future__ import annotations

import ast
import os
import sys
from pathlib import Path

import pytest

from bmad_studio.adapters import memory_vault
from bmad_studio.adapters.memory_vault import MAX_NOTE_BYTES, MemoryVault
from bmad_studio.core.errors import StudioError
from bmad_studio.core.path_guard import PathGuard

from .vaultkit import lesson, make_vault, write_note

SRC = Path(__file__).resolve().parents[1] / "src" / "bmad_studio"


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    v = make_vault(tmp_path)
    write_note(v, "lessons/a-defect.md", lesson("Defect A", tags="[Defect, deploy]"))
    write_note(v, "lessons/b-plain.md", lesson("Plain lesson", tags="[git]"))
    write_note(v, "lessons/c-superseded.md", lesson("Old one", status="superseded"))
    write_note(v, "strategies/s.md", "---\ntype: strategy\ntitle: S\ntags: [defect]\ntopic: x\n---\n\nbody\n")
    write_note(v, "sessions/x.md", "---\ntype: session\ntitle: Sess\ntags: [defect]\n---\n\nbody\n")
    write_note(v, "lessons/big.md", lesson("Big") + "x" * (MAX_NOTE_BYTES + 1))
    write_note(v, "lessons/broken.md", "---\ntype: lesson\ntags: [defect\ntitle: : :\n---\n\nbody\n")
    write_note(v, "lessons/nofm.md", "# no frontmatter\n")
    write_note(v, "lessons/latin1.md", lesson("Caf\xe9").encode("latin-1"))
    write_note(v, ".agent-memory/locks/hidden.md", "not a note")
    write_note(v, "lessons/readme.txt", "not markdown")
    return v


def _defect_titles(snapshot) -> list[str]:
    return [n.record.frontmatter["title"] for n in snapshot.notes if n.record.is_defect]


def test_reads_only_tagged_lessons_and_counts_unreadable(vault: Path) -> None:
    snap = MemoryVault(vault).read()
    assert snap.state == "partial" and snap.reason is None
    assert snap.unreadable == 4  # big, broken, nofm, latin1 — hidden/.txt ไม่นับ
    assert _defect_titles(snap) == ["Defect A"]
    paths = {n.path for n in snap.notes}
    assert {"CONVENTIONS.md", "lessons/b-plain.md", "lessons/c-superseded.md", "sessions/x.md"} <= paths
    assert not any(p.startswith(".") or p.endswith(".txt") for p in paths)
    assert snap.vault_path == str(vault)


def test_ok_state_when_everything_parses(tmp_path: Path) -> None:
    v = make_vault(tmp_path)
    write_note(v, "lessons/a.md", lesson())
    snap = MemoryVault(v).read()
    assert (snap.state, snap.unreadable, len(snap.notes)) == ("ok", 0, 2)


@pytest.mark.parametrize("setup, reason", [
    ("unset", "not_configured"), ("missing", "vault_not_found"), ("file", "vault_unreadable")])
def test_unavailable_reasons(tmp_path: Path, setup: str, reason: str) -> None:
    target = None if setup == "unset" else tmp_path / "nope"
    if setup == "file":
        target.write_text("x", encoding="utf-8")
    snap = MemoryVault(target).read()
    assert snap.state == "unavailable" and snap.reason == reason and not snap.available
    assert snap.unreadable == 0 and snap.notes == ()


def test_unreadable_vault_does_not_raise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    v = make_vault(tmp_path)

    def boom(_path):
        raise PermissionError("denied")

    monkeypatch.setattr(memory_vault.os, "scandir", boom)
    snap = MemoryVault(v).read()
    assert (snap.state, snap.reason) == ("unavailable", "vault_unreadable")


def test_cache_by_path_mtime_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    v = make_vault(tmp_path)
    note = write_note(v, "lessons/a.md", lesson("First"))
    reader = MemoryVault(v)
    calls: list[str] = []
    real = memory_vault._read_note
    monkeypatch.setattr(memory_vault, "_read_note", lambda p, s: calls.append(p) or real(p, s))
    reader.read()
    assert len(calls) == 2
    calls.clear()
    reader.read()
    assert calls == []  # ไม่เปลี่ยน = ไม่ parse ซ้ำ
    note.write_text(lesson("Second title"), encoding="utf-8")
    stat = note.stat()
    os.utime(note, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
    snap = reader.read()
    assert calls == [str(note)]
    assert "Second title" in _defect_titles(snap)
    note.unlink()
    assert all(n.path != "lessons/a.md" for n in reader.read().notes)
    assert str(note) not in reader._cache


def _link_dir(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
        return
    pytest.skip("cannot create directory links here")


def test_does_not_follow_links_out_of_vault(tmp_path: Path) -> None:
    v = make_vault(tmp_path / "in")
    outside = tmp_path / "outside"
    write_note(outside, "lessons/leak.md", lesson("Leaked secret"))
    _link_dir(v / "lessons" / "escape", outside)
    try:
        os.symlink(outside / "lessons" / "leak.md", v / "lessons" / "leak-link.md")
    except (OSError, NotImplementedError):
        pass
    write_note(v, "lessons/real.md", lesson("Real"))
    snap = MemoryVault(v).read()
    assert _defect_titles(snap) == ["Real"]
    assert snap.unreadable == 0


def test_check_writable_rejects_vault_inside_veda_root(tmp_path: Path) -> None:
    # vault อยู่ "ใน" veda root ก็ยังเขียนไม่ได้: ไม่อยู่ใน write allowlist ของ AD-2 (review 9-1 N5)
    root = tmp_path / "veda"
    (root / ".veda").mkdir(parents=True)
    v = make_vault(root / "agent-memory")
    note = write_note(v, "lessons/a.md", lesson())
    guard = PathGuard(root)
    for target in (note, v / "lessons" / "new.md", v / "CONVENTIONS.md"):
        with pytest.raises(StudioError) as exc:
            guard.check_writable(target)
        assert exc.value.code == "path_forbidden"


WRITE_CALLS = {"write", "write_text", "write_bytes", "replace", "rename", "unlink", "remove", "mkdir", "makedirs",
               "rmdir", "rmtree", "touch", "truncate", "chmod", "utime", "symlink", "link"}


@pytest.mark.parametrize("module", ["adapters/memory_vault.py", "core/defects.py", "api/routes/defects.py"])
def test_no_write_code(module: str) -> None:
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in WRITE_CALLS:
            hits.append((node.attr, node.lineno))
        if isinstance(node, ast.Name) and node.id in {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"}:
            hits.append((node.id, node.lineno))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in {"w", "wb", "a", "ab",
                                                                                          "r+", "w+", "x"}:
            hits.append((node.value, node.lineno))
    assert hits == []
