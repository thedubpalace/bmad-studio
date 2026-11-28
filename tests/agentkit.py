"""ตัวช่วยของ test Epic 7: copy agent จริงเข้า tmp veda (อ่านอย่างเดียวจาก veda จริง) + CLAUDE.md ปลอม."""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from .bmadkit import REAL_VEDA

REAL_AGENTS = REAL_VEDA / ".claude" / "agents"
CLAUDE_MD = (
    "# Veda\n\n## Subagent ที่มี\n| งาน | agent |\n|---|---|\n| skill | **skill-scout** |\n| req | **ba** |\n"
    "| dev | **developer** |\n| review | **reviewer** |\n| ux | **ux-designer** |\n| arch | **architect** |\n"
    "| docker | **devops** |\n| new | **project-bootstrapper** |\n"
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def seed_agents(root: Path, *, claude_md: bool = True) -> list[str]:
    """copy ``.claude/agents/*.md`` จริงทุกไฟล์ (bytes เดิม) เข้า tmp veda; คืนชื่อ agent (ไม่รวม README)."""
    target = root / ".claude" / "agents"
    target.mkdir(parents=True, exist_ok=True)
    names = []
    for path in sorted(REAL_AGENTS.glob("*.md")):
        shutil.copyfile(path, target / path.name)
        if path.stem != "README":
            names.append(path.stem)
    if claude_md:
        (root / "CLAUDE.md").write_text(CLAUDE_MD, encoding="utf-8", newline="\n")
    return names


def agent_text(name: str = "helper", description: str = "ช่วยงานทั่วไปของ Veda", *, model: str | None = "sonnet",
               tools: str | None = "Read, Bash", body: str = "คุณคือ helper\n\n## ขั้นตอน\n1. ทำงาน\n") -> str:
    lines = ["---", f"name: {name}", f"description: {description}"]
    if tools is not None:
        lines.append(f"tools: {tools}")
    if model is not None:
        lines.append(f"model: {model}")
    return "\n".join(lines) + "\n---\n\n" + body
