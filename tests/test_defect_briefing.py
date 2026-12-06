"""Story 9-5 — rule ของ defect อยู่ใน briefing ของ developer/reviewer จริง (REQ-072 a) — integration test กับ ``cli.js``.

- skip เมื่อไม่มี ``node`` หรือไม่ได้ตั้ง ``BMAD_STUDIO_AGENT_MEMORY_ROOT`` (env หรือ ``.env`` ของ bmad-studio)
- ใช้ vault ชั่วคราวใน ``tmp_path`` เสมอ: ทุกคำสั่งได้ ``--vault <tmp>`` + ``VAULT_DIR=<tmp>`` + cwd = tmp — **ไม่อ่าน/เขียน
  vault จริง**; ``cli.js`` ใช้ได้เฉพาะใน test นี้ (AD-15) — แอปไม่ execute คำสั่งใด
- บันทึก defect ด้วยคำสั่งที่ block ``defect-tracking`` ให้ agent ใช้ (``record_command``) และ promote ด้วย
  ``promoteCommand`` ที่ backend สร้าง — ยืนยันว่าคำสั่งทั้งสองรันได้จริงกับ CLI ปัจจุบัน
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values

from bmad_studio.adapters.memory_vault import MemoryVault
from bmad_studio.core import claude_md, defects
from bmad_studio.core.settings import ENV_FILE

from .vaultkit import lesson, make_vault, write_note

PROJECT = "alpha"
TOPIC = "defect-tracking"
RULE = "Build web then check the served bundle hash before reporting done (rule-mark-95)"


def _memory_root() -> str | None:
    # อ่านตอน import: fixture ``_isolate_env`` ของ conftest ลบ BMAD_STUDIO_* ออกจาก env ระหว่าง test
    value = os.environ.get("BMAD_STUDIO_AGENT_MEMORY_ROOT")
    if value is None and ENV_FILE.is_file():
        value = dotenv_values(ENV_FILE).get("BMAD_STUDIO_AGENT_MEMORY_ROOT")
    try:
        return claude_md.check_memory_root(value) if value else None
    except ValueError:
        return None


ROOT = _memory_root()
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(
    NODE is None or ROOT is None or not (Path(ROOT) / "cli.js").is_file(),
    reason="needs node and BMAD_STUDIO_AGENT_MEMORY_ROOT (agent-memory checkout with cli.js)",
)


class Ctx:
    memory_url = None
    memory_root = ROOT

    def project_known(self, project: str) -> bool:
        return project == PROJECT

    def repo_url(self, project: str) -> str | None:
        return None

    def evidence_exists(self, project: str, relpath: str) -> bool:
        return False


def _argv(command: str, vault: Path) -> list[str]:
    """คำสั่ง ``node "<root>/cli.js" …`` → argv (ไม่ผ่าน shell) + ``--vault <tmp>`` ต่อท้ายเสมอ."""
    argv = shlex.split(command, posix=True)
    assert argv[0] == "node" and argv[1] == f"{ROOT}/cli.js"
    return [NODE, *argv[1:], "--vault", str(vault)]


def _run(argv: list[str], vault: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "VAULT_DIR": str(vault)}
    return subprocess.run(argv, cwd=vault.parent, env=env, capture_output=True, text=True, encoding="utf-8",
                          timeout=60, check=False)


def _briefing(vault: Path, agent: str) -> dict:
    result = _run(_argv(f'node "{ROOT}/cli.js" briefing --agent {agent} --project {PROJECT} --topic {TOPIC} --json',
                        vault), vault)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _defect(vault: Path) -> dict:
    snapshot = MemoryVault(vault).read()
    assert snapshot.available
    items, failed = defects.collect(snapshot.notes, Ctx(), PROJECT)
    assert failed == 0 and len(items) == 1
    return items[0]


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    return make_vault(tmp_path / "agent-memory")


def _record(vault: Path) -> str:
    """บันทึกด้วยคำสั่งจาก block (แทนค่าใน ``<…>``) — คืน path ของ lesson ที่ CLI สร้าง."""
    command = defects.record_command(ROOT, PROJECT)
    for placeholder, value in {"<agent>": "developer", "<short>": "Reported done without rebuilding web",
                               "<what happened>": "Served bundle was stale", "<root cause>": "web was not rebuilt",
                               "<rule next time>": RULE, "<kind>": "verification"}.items():
        command = command.replace(placeholder, value)
    assert "<" not in command
    result = _run(_argv(command, vault), vault)
    assert result.returncode == 0, result.stdout + result.stderr
    created = sorted(p.relative_to(vault).as_posix() for p in (vault / "lessons").glob("*.md"))
    assert len(created) == 1 and created[0] in result.stdout
    return created[0]


@pytest.mark.parametrize("agent", ["developer", "reviewer"])
def test_recorded_defect_rule_is_in_briefing(vault: Path, agent: str) -> None:
    path = _record(vault)
    brief = _briefing(vault, agent)
    assert RULE in brief["markdown"]
    assert any(item["path"] == path for item in brief["items"])


def test_ready_to_promote_command_runs_and_rule_stays_in_both_briefings(vault: Path) -> None:
    path = _record(vault)
    assert _defect(vault)["promoteCommand"] is None  # seen 1 — ยังไม่ซ้ำ
    bumped = _run(_argv(f'node "{ROOT}/cli.js" bump {path}', vault), vault)
    assert bumped.returncode == 0, bumped.stderr

    ready = _defect(vault)
    assert ready["needsPromote"] is True and ready["notePath"] == path
    assert ready["promoteCommand"] == (
        f'node "{ROOT}/cli.js" promote {path} --topic {TOPIC} --project {PROJECT}')
    promoted = _run(_argv(ready["promoteCommand"], vault), vault)
    assert promoted.returncode == 0, promoted.stdout + promoted.stderr

    after = _defect(vault)
    assert after["promoted"] is True and after["status"] == "prevented" and after["promoteCommand"] is None
    for agent in ("developer", "reviewer"):
        assert RULE in _briefing(vault, agent)["markdown"], agent


def test_defect_tag_alone_misses_briefing_of_other_agents(vault: Path) -> None:
    """เหตุที่ ``record_command`` เติม tag ``defect-tracking``: lesson ที่มีแค่ ``defect`` และ ``agent: developer`` ไม่อยู่ใน
    briefing ``--topic defect-tracking`` ของ reviewer (agent ไม่ตรง และ tag ไม่ตรง topic) — lesson ที่บันทึกก่อน 9-5
    ต้องให้เจ้าของ vault เติม tag เอง."""
    write_note(vault, "lessons/old.md", lesson("Old defect", tags="[defect, verification]", project=PROJECT,
                                               agent="developer", rule=RULE))
    assert RULE in _briefing(vault, "developer")["markdown"]
    assert RULE not in _briefing(vault, "reviewer")["markdown"]
