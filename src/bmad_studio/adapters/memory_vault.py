"""อ่าน vault ของ agent-memory แบบอ่านอย่างเดียว (AD-15, REQ-073).

- อ่านไฟล์ ``.md`` ใต้ vault แบบ recursive แล้วคืน record ดิบ (:class:`~bmad_studio.core.defect_convention.LessonRecord`)
  ทุก note ที่ parse ได้ — การเลือกเฉพาะ defect และการคำนวณสถานะอยู่ใน :mod:`bmad_studio.core.defects`
- ข้ามชื่อที่ขึ้นต้นด้วย ``.`` (เหมือน agent-memory: ``.agent-memory/``, ``.obsidian/``) และ **ไม่ follow symlink/junction
  ใด ๆ เลย** (ทั้งไฟล์และโฟลเดอร์) — จึงออกนอก vault ทางลิงก์ไม่ได้และไม่วนลูป
- ไฟล์ > :data:`MAX_NOTE_BYTES`, ไม่ใช่ UTF-8, ไม่มี/frontmatter เสีย = ข้ามและนับใน ``unreadable``
- cache ต่อ (path, mtime_ns, size): ไฟล์ที่ไม่เปลี่ยนไม่ถูก parse ซ้ำ (REQ-052)
- vault ไม่ตั้ง/ไม่มี/อ่านไม่ได้ = snapshot ``unavailable`` พร้อม reason — ไม่ raise ออกไป

module นี้ไม่มีโค้ดเขียนไฟล์ (เปิดไฟล์แบบ ``"rb"`` เท่านั้น) และไม่เรียก ``cli.js``/HTTP ของ agent-memory.
"""
from __future__ import annotations

import os
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from bmad_studio.core.defect_convention import LessonParseError, LessonRecord, parse_lesson

MAX_NOTE_BYTES = 256 * 1024
NOT_CONFIGURED = "not_configured"
VAULT_NOT_FOUND = "vault_not_found"
VAULT_UNREADABLE = "vault_unreadable"

State = Literal["ok", "partial", "unavailable"]


@dataclass(frozen=True)
class VaultNote:
    path: str  # สัมพัทธ์กับ vault แบบ posix เช่น ``lessons/2026-12-05-x.md``
    record: LessonRecord


@dataclass(frozen=True)
class VaultSnapshot:
    state: State
    reason: str | None
    unreadable: int
    vault_path: str | None
    notes: tuple[VaultNote, ...] = ()

    @property
    def available(self) -> bool:
        return self.state != "unavailable"


def _is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)
    return bool(is_junction and is_junction())


def _read_note(path: str, expected_size: int) -> LessonRecord | None:
    """record ของไฟล์ หรือ ``None`` (อ่าน/parse ไม่ได้ — นับ unreadable)."""
    if expected_size > MAX_NOTE_BYTES:
        return None
    try:
        with open(path, "rb") as handle:  # อ่านอย่างเดียว; link ถูกกรองตั้งแต่ตอน scan แล้ว
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_NOTE_BYTES:
                return None
            raw = handle.read(MAX_NOTE_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_NOTE_BYTES:
        return None
    try:
        return parse_lesson(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, LessonParseError):
        return None
    except Exception:  # noqa: BLE001 — YAML ที่แปลก (recursion, constructor) ต้องไม่ทำให้ทั้ง vault ล้ม
        return None


class MemoryVault:
    """ตัวอ่าน vault ตัวเดียวของแอป (สร้างครั้งเดียวต่อ app, cache อยู่ในหน่วยความจำ)."""

    def __init__(self, vault: Path | None) -> None:
        self.vault = None if vault is None else Path(vault)
        self._cache: dict[str, tuple[tuple[int, int], LessonRecord | None]] = {}
        self._lock = threading.Lock()

    @property
    def vault_path(self) -> str | None:
        return None if self.vault is None else str(self.vault)

    def _unavailable(self, reason: str) -> VaultSnapshot:
        return VaultSnapshot("unavailable", reason, 0, self.vault_path)

    def read(self) -> VaultSnapshot:
        if self.vault is None:
            return self._unavailable(NOT_CONFIGURED)
        with self._lock:
            return self._scan()

    def _scan(self) -> VaultSnapshot:
        try:
            root = os.path.realpath(self.vault)
            if not os.path.exists(root):
                return self._unavailable(VAULT_NOT_FOUND)
            if not os.path.isdir(root):  # มีอยู่แต่ไม่ใช่โฟลเดอร์ (review 9-2 N3)
                return self._unavailable(VAULT_UNREADABLE)
            top = list(os.scandir(root))
        except OSError:
            return self._unavailable(VAULT_UNREADABLE)
        notes: list[VaultNote] = []
        unreadable = 0
        seen: set[str] = set()
        stack: list[tuple[list[os.DirEntry], tuple[str, ...]]] = [(top, ())]
        while stack:
            entries, rel = stack.pop()
            for entry in sorted(entries, key=lambda e: e.name):
                try:  # _is_link อยู่ใน try ด้วย (review 9-2 N4) — scan ต้องไม่ raise
                    if entry.name.startswith(".") or _is_link(entry):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((list(os.scandir(entry.path)), (*rel, entry.name)))
                        continue
                    if not entry.is_file(follow_symlinks=False) or not entry.name.lower().endswith(".md"):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    unreadable += 1
                    continue
                key = (info.st_mtime_ns, info.st_size)
                cached = self._cache.get(entry.path)
                if cached is not None and cached[0] == key:
                    record = cached[1]
                else:
                    record = _read_note(entry.path, info.st_size)
                    self._cache[entry.path] = (key, record)
                seen.add(entry.path)
                if record is None:
                    unreadable += 1
                else:
                    notes.append(VaultNote("/".join((*rel, entry.name)), record))
        for stale in set(self._cache) - seen:  # ไฟล์ที่ถูกลบ/ย้าย ไม่ค้างใน cache
            del self._cache[stale]
        notes.sort(key=lambda n: n.path)
        return VaultSnapshot("partial" if unreadable else "ok", None, unreadable, self.vault_path, tuple(notes))


__all__ = ["MAX_NOTE_BYTES", "NOT_CONFIGURED", "VAULT_NOT_FOUND", "VAULT_UNREADABLE", "MemoryVault", "VaultNote",
           "VaultSnapshot"]
