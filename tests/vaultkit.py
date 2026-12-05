"""tmp vault ของ agent-memory สำหรับ test (story 9-2) — ห้ามอ่าน/เขียน vault จริง."""
from __future__ import annotations

from pathlib import Path


def lesson(title: str = "Broke the build", *, tags: str = "[defect, deploy]", project: str | None = "alpha",
           agent: str = "reviewer", seen: object = 1, status: str = "active", extra: str = "",
           what: str = "Something happened", cause: str = "Root", rule: str = "Do X next time",
           sections: str = "", created: str = "2026-12-01T10:00:00+07:00") -> str:
    fm = [
        "---", "type: lesson", f"title: {title}", f"tags: {tags}",
        *([f"project: {project}"] if project is not None else []),
        f"agent: {agent}", f"created: {created}", f"updated: {created}", f"status: {status}", f"seen: {seen}",
        *([extra] if extra else []), "---", "",
    ]
    body = [f"## What happened\n\n{what}\n", f"## Root cause\n\n{cause}\n", f"## Rule next time\n\n{rule}\n"]
    return "\n".join(fm) + "\n".join(body) + (f"\n{sections}\n" if sections else "")


def write_note(vault: Path, rel: str, text: str | bytes) -> Path:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")
    return path


def make_vault(root: Path) -> Path:
    vault = root / "vault"
    (vault / "lessons").mkdir(parents=True)
    (vault / "sessions").mkdir()
    (vault / "strategies").mkdir()
    write_note(vault, "CONVENTIONS.md", "---\ntype: note\ntitle: Vault conventions\ntags: [conventions]\n---\n\nx\n")
    return vault
