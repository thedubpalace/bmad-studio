"""Regression tests สำหรับรายการ hardening ค้างจาก retro (Epic 1 items 2–6, Epic 7 A1)."""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

from fastapi.testclient import TestClient

from bmad_studio.adapters.bmad import BmadScripts, BmadUnavailable
from bmad_studio.api.app import create_app
from bmad_studio.api.audit import AuditLog
from bmad_studio.api.auth import LoginRateLimiter
from bmad_studio.core import agents as ag
from bmad_studio.core.paths import VedaPaths
from bmad_studio.core.settings import Settings


def test_rate_limiter_never_evicts_blocked_keys_at_max_keys() -> None:
    """retro epic-1 item 3 (N5): เมื่อเต็ม max_keys ห้ามไล่ key ที่กำลังถูกบล็อกออก."""
    limiter = LoginRateLimiter(attempts=2, window_seconds=900, max_keys=3)
    now = 1000.0
    # บล็อก ("1.2.3.4", "admin")
    limiter.failed("1.2.3.4", "admin", now=now)
    limiter.failed("1.2.3.4", "admin", now=now + 1)
    assert limiter.retry_after("1.2.3.4", "admin", now=now + 2) is not None

    # ผู้โจมตี flood ด้วยชื่อสุ่มจำนวนมากเพื่อดัน key ที่ถูกบล็อกออก
    for i in range(20):
        limiter.failed("1.2.3.4", f"random-{i}", now=now + 3 + i)

    assert len(limiter) <= 3
    assert limiter.retry_after("1.2.3.4", "admin", now=now + 25) is not None


def test_rate_limiter_check_and_verify_is_atomic() -> None:
    """retro epic-1 item 4 (N2): ตรวจ + verify + record fail ใน lock เดียว ไม่มี race."""
    limiter = LoginRateLimiter(attempts=3, window_seconds=900)
    results: list[tuple[bool, int | None]] = []
    barrier = threading.Barrier(10)

    def worker() -> None:
        barrier.wait()
        results.append(limiter.check_and_verify("10.0.0.1", "admin", lambda: False, now=2000.0))

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # ต้องมี 3 ครั้งที่ลองผิด (wait is None) และ 7 ครั้งที่ถูกบล็อก (wait is not None)
    blocked = [r for r in results if r[1] is not None]
    failed = [r for r in results if not r[0] and r[1] is None]
    assert len(failed) == 3
    assert len(blocked) == 7


def test_audit_log_rotates_at_max_bytes(tmp_path: Path) -> None:
    """retro epic-1 item 5 (N3): audit.jsonl และ security.log หมุนไฟล์เมื่อเกินขนาดที่กำหนด."""
    log = AuditLog(tmp_path, max_bytes=1024, backups=2)
    for i in range(40):
        log.audit({"event": "test", "seq": i, "pad": "x" * 60})
        log.security({"event": "denied", "seq": i, "pad": "y" * 60})

    assert log.audit_path.is_file()
    assert (tmp_path / "audit.jsonl.1").is_file()
    assert log.security_path.is_file()
    assert (tmp_path / "security.log.1").is_file()
    # ไม่เกิน backups=2
    assert not (tmp_path / "audit.jsonl.3").exists()


def test_proxy_misconfiguration_logs_warning_once(settings: Settings) -> None:
    """retro epic-1 item 2: เห็น X-Forwarded-For / X-Forwarded-Proto: https โดยไม่ตั้ง TRUSTED_PROXIES/COOKIE_SECURE → เตือนครั้งเดียว."""
    app = create_app(settings.model_copy(update={"trusted_proxies": "", "cookie_secure": False}))
    client = TestClient(app)
    for _ in range(3):
        resp = client.get("/health", headers={"X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https"})
        assert resp.status_code == 200

    sec_lines = [
        json.loads(line)
        for line in (settings.runtime_dir / "security.log").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    warnings = [e for e in sec_lines if e.get("event") == "proxy_misconfigured"]
    assert len(warnings) == 1
    assert set(warnings[0]["missing"]) == {"BMAD_STUDIO_TRUSTED_PROXIES", "BMAD_STUDIO_COOKIE_SECURE=1"}


def test_bmad_timeout_kills_process_tree(tmp_path: Path) -> None:
    """retro epic-1 item 6: resolve script timeout ฆ่า process และ raise BmadUnavailable(timeout)."""
    scripts_dir = tmp_path / "_bmad" / "scripts"
    scripts_dir.mkdir(parents=True)
    sleeper = scripts_dir / "slow.py"
    sleeper.write_text("import time; time.sleep(30)\n", encoding="utf-8")

    # ใช้ python -c แทน uv เพื่อทดสอบกลไก Popen + timeout + kill โดยไม่ขึ้นกับเครือข่าย
    bmad = BmadScripts(VedaPaths(tmp_path), timeout_seconds=0.3, uv_path=sys.executable)
    # หลอก command: BmadScripts เรียก [uv, "run", ...] — เราเทสผ่าน monkeypatch ของ Popen command
    import subprocess

    orig_popen = subprocess.Popen

    def fake_popen(cmd, *args, **kwargs):
        return orig_popen([sys.executable, str(sleeper)], *args, **kwargs)

    subprocess.Popen = fake_popen  # type: ignore[assignment]
    try:
        try:
            bmad.run_json(sleeper)
            assert False, "expected BmadUnavailable timeout"
        except BmadUnavailable as exc:
            assert exc.reason == "timeout"
    finally:
        subprocess.Popen = orig_popen  # type: ignore[assignment]


def test_applied_notes_excludes_locked_and_non_design_lines() -> None:
    """retro epic-7 A1: _applied_notes ไม่รวมบรรทัดที่เป็น locked guard หรืออยู่นอก unit ของ designReady."""
    from bmad_studio.core import claude_md

    real_note = claude_md.guard_note("ux-design", "  ")
    text = (
        "---\n"
        "name: developer\n"
        "description: dev\n"
        "---\n"
        f"- `requirementsReady != true` → หยุด {real_note.strip()}\n"
        f"- ข้อทั่วไป {real_note.strip()}\n"
        "- `designReady != true` → หยุด\n"
        f"{real_note}\n"
    )
    doc = ag.parse(text.encode("utf-8"))
    locked, designs = ag._guard_line_sets(doc)
    notes = ag._applied_notes(doc.text_lines, locked, designs)
    # มีเฉพาะบรรทัดลูกของ designReady (index 7) เท่านั้น ไม่ใช่บรรทัด locked (4) หรือบรรทัดทั่วไป (5)
    assert notes == {7}
