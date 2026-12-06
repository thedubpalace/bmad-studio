"""สถานะของ defect คำนวณที่นี่ที่เดียว (AD-16, REQ-073 d) — ทุก view รวมยอดผ่าน :func:`summarize` เท่านั้น.

- :func:`classify` เป็นฟังก์ชัน pure: ไม่อ่านไฟล์เอง — ข้อมูลภายนอก (หลักฐานมีอยู่ไหม, repo ของโปรเจกต์,
  โปรเจกต์อยู่ในทะเบียนโปรเจกต์ไหม) มาจาก ``ctx`` (:class:`DefectContext`)
- สถานะตามลำดับ: ``prevented`` (promoted หรือ ``## Verification`` ไม่ว่าง) > ``fixed`` (SHA ใน ``## Fix`` หรือ
  tag ``fixed``) > ``open``
- amendment N1 (review 9-1, 2026-12-05): เมื่อมี tag ``fixed`` ให้เก็บ SHA จาก ``## What happened`` เป็น ``fixRefs``
  ด้วย (เพราะ ``add lesson`` ของ CLI สร้างหัวข้อ ``## Fix`` ไม่ได้) — token ที่เป็นตัวเลขล้วน (วันที่/จำนวน) ไม่นับ;
  ลำดับสถานะไม่เปลี่ยน
- :func:`record_command` / :func:`promote_command` สร้างคำสั่ง copy จาก config ที่เดียว (AD-17) — แอปไม่ execute;
  ส่วนใดไม่ปลอดภัย (root ไม่ตั้ง, segment ของ note path นอก allowlist, ชื่อโปรเจกต์ไม่อยู่ในทะเบียน) = ``None``
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import PurePosixPath
from typing import Any, Iterable, Protocol

from bmad_studio.adapters.memory_vault import VaultNote
from bmad_studio.core import claude_md
from bmad_studio.core.defect_convention import SHA_RE, LessonRecord
from bmad_studio.core.flow.status import valid_project_name
from bmad_studio.core.paths import VedaPaths

#: ค่าคงที่เดียวกับ ``recurring.minSeen`` ของ agent-memory
RECURRING_MIN_SEEN = 2
TOP_RECURRING = 5
_MAX_TEXT = 64
_GITHUB_REPO = re.compile(r"https://github\.com/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}", re.ASCII)
#: ``reviews/<name>.md`` / ``retros/<name>.md`` ในข้อความของ lesson — ``<name>`` ตรวจซ้ำด้วย :data:`_EVIDENCE_NAME`
_EVIDENCE = re.compile(r"(?<![A-Za-z0-9_.-])(reviews|retros)/([A-Za-z0-9._-]+)\.md(?!\.?[A-Za-z0-9_-])", re.ASCII)
_EVIDENCE_NAME = re.compile(r"[A-Za-z0-9._-]+", re.ASCII)
_EVIDENCE_KIND = {"reviews": "review", "retros": "retro"}
#: segment ของ path note (สัมพัทธ์กับ vault) ที่ใส่ในคำสั่ง promote ได้ (AD-17)
_NOTE_SEGMENT = re.compile(r"[A-Za-z0-9._-]+", re.ASCII)
#: topic ค่าตั้งต้นของคำสั่ง promote (AD-17 [ASSUMPTION] — คนแก้ก่อนรันได้)
PROMOTE_TOPIC = "defect-tracking"


class DefectContext(Protocol):
    memory_url: str | None
    memory_root: str | None

    def evidence_exists(self, project: str, relpath: str) -> bool: ...

    def repo_url(self, project: str) -> str | None: ...

    def project_known(self, project: str) -> bool: ...


@dataclass
class ProjectContext:
    """ctx จริง: รายการโปรเจกต์ที่อ่านแล้ว (``read_*`` ของ core.flow.status) + ไฟล์ใต้ ``.veda/projects/<name>/`` — อ่านอย่างเดียว."""

    paths: VedaPaths
    entries: list[dict[str, Any]]
    memory_url: str | None = None
    memory_root: str | None = None
    _by_name: dict[str, dict[str, Any]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._by_name = {e["name"]: e for e in self.entries if isinstance(e.get("name"), str)}

    def project_known(self, project: str) -> bool:
        return project in self._by_name

    def repo_url(self, project: str) -> str | None:
        entry = self._by_name.get(project)
        return github_repo(entry.get("repo")) if entry else None

    def evidence_exists(self, project: str, relpath: str) -> bool:
        if not self.project_known(project) or not valid_project_name(project):
            return False
        try:
            base = os.path.realpath(self.paths.veda_state_dir / "projects" / project)
            target = os.path.realpath(os.path.join(base, *PurePosixPath(relpath).parts))
            # ``reviews/CON.md`` บน Windows resolve เป็น device (คนละ drive → ValueError) = ไม่มี
            return os.path.commonpath([base, target]) == base and target != base and os.path.isfile(target)
        except (OSError, ValueError):
            return False


def github_repo(value: object) -> str | None:
    """URL ของ repo GitHub (ไม่มี ``/`` หรือ ``.git`` ท้าย) หรือ ``None`` ถ้าไม่ใช่ ``https://github.com/<owner>/<repo>``."""
    if not isinstance(value, str):
        return None
    url = value.strip().rstrip("/")
    url = url[:-4] if url.endswith(".git") else url
    return url if _GITHUB_REPO.fullmatch(url) and not url.endswith(".") else None


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def iso(value: object) -> str | None:
    """เวลาเป็น ISO-8601: datetime → UTC ``Z`` (naive ถือเป็น UTC); date → ``YYYY-MM-DD``; สตริงคงไว้ (ตัดยาว).

    ปลายช่วง (``0001-01-01T00:00:00+05:00``, ``9999-12-31T23:59:59-05:00``) แปลงเป็น UTC ไม่ได้ (OverflowError)
    → คืนรูป ISO เดิมพร้อม offset แทน (review 9-2 B1) — ไม่ raise.
    """
    if isinstance(value, datetime):
        try:
            moment = value.astimezone(timezone.utc) if value.tzinfo else value
            return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (OverflowError, ValueError):
            try:
                return value.isoformat()[:_MAX_TEXT]
            except (OverflowError, ValueError):
                return None
    if isinstance(value, date):
        return value.isoformat()
    text = _text(value)
    return text[:_MAX_TEXT] if text else None


def seen_count(value: object) -> int:
    """``seen`` ของ lesson: จำนวนเต็ม ≥ 1 เท่านั้น — ไม่มี/ผิดรูป = 1."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else 1


def is_promoted(record: LessonRecord) -> bool:
    value = record.frontmatter.get("promoted_to")
    return isinstance(value, list) and any(item not in (None, "") for item in value)


def fix_shas(record: LessonRecord) -> list[str]:
    """SHA จาก ``## Fix`` (ต้องมีตัวเลข); ถ้ามี tag ``fixed`` เพิ่ม SHA จาก ``## What happened`` ที่ต้องมีทั้งตัวเลข
    และตัวอักษร a–f (ตัดวันที่/จำนวนที่เป็นตัวเลขล้วน) — AD-16 amendment ratified 2026-12-06."""
    shas = record.fix_shas
    if record.is_fixed_tagged:
        shas += [s for s in SHA_RE.findall(record.sections.get("what", "")) if not s.isdigit()]
    return list(dict.fromkeys(shas))


def evidence_refs(record: LessonRecord) -> list[tuple[str, str]]:
    """(kind, relpath) ของ ``reviews/<name>.md``/``retros/<name>.md`` ที่อ้างใน title/body — ชื่อที่มี ``..`` ถูกทิ้ง."""
    title = record.frontmatter.get("title")
    text = "\n".join([title if isinstance(title, str) else "", *record.sections.values()])
    refs: dict[str, str] = {}
    for folder, name in _EVIDENCE.findall(text):
        if _EVIDENCE_NAME.fullmatch(name) and ".." not in name and name.strip(".") and not name.startswith("-"):
            refs.setdefault(f"{folder}/{name}.md", _EVIDENCE_KIND[folder])
    return [(kind, path) for path, kind in refs.items()]


def classify(note: VaultNote, ctx: DefectContext) -> dict[str, Any]:
    """defect หนึ่งรายการในรูปที่ API ส่ง (AD-16/17) — ผู้เรียกกรอง ``note.record.is_defect`` มาแล้ว."""
    record = note.record
    fm = record.frontmatter
    project = _text(fm.get("project"))
    known = project is not None and ctx.project_known(project)
    promoted = is_promoted(record)
    verification = _text(record.verification)
    shas = fix_shas(record)
    if promoted or verification:
        status = "prevented"
    elif record.fix_shas or record.is_fixed_tagged:
        status = "fixed"
    else:
        status = "open"
    seen = seen_count(fm.get("seen"))
    recurring = seen >= RECURRING_MIN_SEEN
    repo = ctx.repo_url(project) if known and project else None
    needs_promote = recurring and not promoted
    created = iso(fm.get("created"))
    return {
        "id": note.path[:-3] if note.path.lower().endswith(".md") else note.path,
        "notePath": note.path,
        "title": _text(fm.get("title")) or PurePosixPath(note.path).stem,
        "project": project,
        "projectKnown": known,
        "agent": _text(fm.get("agent")),
        "tags": record.tags,
        "created": created,
        "lastSeen": iso(fm.get("last_seen")) or created,
        "seen": seen,
        "what": _text(record.sections.get("what")),
        "cause": _text(record.sections.get("cause")),
        "rule": _text(record.sections.get("rule")),
        "verification": verification,
        "status": status,
        "recurring": recurring,
        "promoted": promoted,
        "needsPromote": needs_promote,
        "fixRefs": [{"sha": sha, "url": f"{repo}/commit/{sha}" if repo else None} for sha in shas],
        "evidence": [{"kind": kind, "path": path,
                      "exists": bool(known and project and ctx.evidence_exists(project, path))}
                     for kind, path in evidence_refs(record)],
        "memoryUrl": ctx.memory_url,
        # คำสั่งมีเฉพาะ defect ที่ "Ready to promote" และโปรเจกต์อยู่ในทะเบียน (ชื่อจากทะเบียน, AD-17)
        "promoteCommand": promote_command(ctx.memory_root, note.path, project) if needs_promote and known else None,
    }


def _sorted(defects: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """seen มาก→น้อย แล้ว last seen ล่าสุดก่อน (ไม่มีค่าไปท้าย) แล้ว id — sort แบบ stable ทีละคีย์."""
    items = sorted(defects, key=lambda d: d["id"])
    items.sort(key=lambda d: d["lastSeen"] or "", reverse=True)
    items.sort(key=lambda d: d["seen"], reverse=True)
    return items


def collect(notes: Iterable[VaultNote], ctx: DefectContext,
            project: str | None = None) -> tuple[list[dict[str, Any]], int]:
    """(defect ที่เรียงแล้ว, จำนวน note ที่ classify ไม่ได้) — note เดียวพังต้องไม่ทำให้ทั้ง route ล้ม (review 9-2 B1):
    ข้ามและให้ผู้เรียกนับรวมใน ``unreadable``. เรียง seen มาก→น้อย แล้ว last seen ล่าสุดก่อน."""
    items: list[dict[str, Any]] = []
    failed = 0
    for n in notes:
        try:
            if not n.record.is_defect:
                continue
            item = classify(n, ctx)
        except Exception:  # noqa: BLE001 — ค่าที่แปลกใน frontmatter ของ note หนึ่งไฟล์
            failed += 1
            continue
        if project is None or item["project"] == project:
            items.append(item)
    return _sorted(items), failed


def defects_from(notes: Iterable[VaultNote], ctx: DefectContext, project: str | None = None) -> list[dict[str, Any]]:
    """defect ทั้งหมด (หรือเฉพาะ ``project`` ตรงตัว) — note ที่ classify ไม่ได้ถูกข้าม (ดู :func:`collect`)."""
    return collect(notes, ctx, project)[0]


def _empty_counts() -> dict[str, Any]:
    return {"total": 0, "open": 0, "fixed": 0, "prevented": 0, "recurring": 0, "needsPromote": 0, "lastSeen": None}


def _add(counts: dict[str, Any], defect: dict[str, Any]) -> None:
    counts["total"] += 1
    counts[defect["status"]] += 1
    counts["recurring"] += defect["recurring"]
    counts["needsPromote"] += defect["needsPromote"]
    if defect["lastSeen"] and (counts["lastSeen"] is None or defect["lastSeen"] > counts["lastSeen"]):
        counts["lastSeen"] = defect["lastSeen"]


def summarize(defects: list[dict[str, Any]], projects: Iterable[str]) -> dict[str, Any]:
    """ยอดรวม + ต่อโปรเจกต์ (ทุกชื่อใน ``projects`` แม้ไม่มี defect, ต่อด้วยชื่อที่ไม่อยู่ในทะเบียน) + top recurring ≤ 5."""
    totals = _empty_counts()
    rows: dict[str | None, dict[str, Any]] = {}
    for name in projects:
        rows.setdefault(name, {"project": name, "known": True, **_empty_counts()})
    for defect in defects:
        _add(totals, defect)
        name = defect["project"]
        row = rows.setdefault(name, {"project": name, "known": bool(defect["projectKnown"]), **_empty_counts()})
        _add(row, defect)
    top = _sorted(d for d in defects if d["recurring"])[:TOP_RECURRING]
    return {
        "totals": totals,
        "projects": list(rows.values()),
        "topRecurring": [{k: d[k] for k in ("id", "title", "project", "projectKnown", "seen", "status", "promoted",
                                            "needsPromote", "lastSeen")} for d in top],
        "needsPromoteCount": totals["needsPromote"],
    }


def record_command(memory_root: str | None, project: str | None = None) -> str | None:
    """คำสั่งบันทึก defect ให้ copy (AD-17) — ``None`` เมื่อไม่ได้ตั้ง root; project ต้องเป็นชื่อปลอดภัยจากทะเบียนโปรเจกต์."""
    if memory_root is None:
        return None
    if project is not None and not valid_project_name(project):
        return None
    try:
        return claude_md.record_command(memory_root, project or "<project>")
    except ValueError:
        return None


def safe_note_path(note_path: object) -> str | None:
    """path ของ note สัมพัทธ์กับ vault ที่ใส่ในคำสั่งได้ หรือ ``None``: ทุก segment ตรง ``^[A-Za-z0-9._-]+$``, ไม่มี
    ``.``/``..``/segment ว่าง (path absolute หรือ ``//``), segment ไม่ขึ้นต้นด้วย ``-`` (กลายเป็น option) และลงท้าย ``.md``."""
    if not isinstance(note_path, str) or not note_path.endswith(".md"):
        return None
    parts = note_path.split("/")
    ok = all(_NOTE_SEGMENT.fullmatch(seg) and seg not in (".", "..") and not seg.startswith("-") for seg in parts)
    return note_path if ok else None


def promote_command(memory_root: str | None, note_path: object, project: object) -> str | None:
    """คำสั่ง promote ให้ copy (REQ-072, AD-17): ``node "<root>/cli.js" promote <note> --topic defect-tracking
    --project <name>`` — ``None`` เมื่อไม่ได้ตั้ง root, root/note path/ชื่อโปรเจกต์ไม่ปลอดภัย (ผู้เรียกส่งเฉพาะชื่อที่อยู่ใน
    ทะเบียนโปรเจกต์). แอปไม่ execute คำสั่งนี้."""
    path = safe_note_path(note_path)
    if memory_root is None or path is None or not valid_project_name(project):
        return None
    try:
        cli = claude_md.memory_cli(memory_root)
    except ValueError:
        return None
    return f"{cli} promote {path} --topic {PROMOTE_TOPIC} --project {project}"


__all__ = ["PROMOTE_TOPIC", "promote_command", "safe_note_path", "RECURRING_MIN_SEEN", "TOP_RECURRING", "DefectContext", "ProjectContext", "classify", "defects_from",
           "collect", "evidence_refs", "fix_shas", "github_repo", "iso", "record_command", "seen_count", "summarize"]
