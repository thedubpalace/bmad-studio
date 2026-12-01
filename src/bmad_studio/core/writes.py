"""Write pipeline สองขั้น — ทางเดียวที่เขียนไฟล์ภายนอก (AD-5, REQ-043, REQ-038).

**preview** (:meth:`WritePipeline.preview`)
    kind handler สร้าง proposed bytes จากไฟล์ปัจจุบัน → path guard → ตรวจ ``base_sha256`` →
    diff + errors/warnings → เก็บ preview ใน ``.runtime/previews/`` → ออก ``confirm_token``

**commit** (:meth:`WritePipeline.commit`)
    ตรวจ token (HMAC ผูก preview_id, path, base, proposed, session, expiry) → ผลเดิมถ้า commit แล้ว →
    errors ว่าง → typed confirmation (impact high) → ใต้ lock ของ path: guard ซ้ำ, sha ของไฟล์ปัจจุบัน
    ต้องเท่า base (ไม่งั้น 409) → validator ซ้ำ → ชุดโปรเจกต์ของคำเตือนที่ต้องยืนยันต้องไม่โตเกินที่แสดงใน preview
    (ไม่งั้น 409 ``ux_ack_stale``) → audit → backup bytes → temp + ``os.replace`` → changelog

ไม่ import FastAPI: API ส่ง ``session_fp`` และ callback ``audit`` เข้ามา.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from bmad_studio.adapters import fs
from bmad_studio.adapters.state import RuntimeState, valid_id
from bmad_studio.core.diff import unified
from bmad_studio.core.errors import StudioError
from bmad_studio.core.path_guard import FLOW_RULES, GuardedPath, PathGuard

#: validator ต่อ rule ของ path guard: bytes ที่จะเขียน → issues (ว่าง = ผ่าน)
FileValidator = Callable[[bytes], list[dict[str, str]]]
#: rule ที่ต้องมี validator — ไม่มี = ปฏิเสธการเขียน (fail closed, AD-8/AD-9); ลบไฟล์ของ rule เหล่านี้ต้องมี
#: delete validator (ไม่มี = ปฏิเสธ) — CLAUDE.md ลบผ่านแอปไม่ได้เลย
VALIDATED_RULES = FLOW_RULES | frozenset({"claude-md"})
#: rule ที่ตรวจด้วย change validator (bytes เดิม, bytes ใหม่|None) ตัวเดียวทุก kind/op รวมลบและ revert (AD-14) —
#: ไม่มี validator ลงทะเบียน = ปฏิเสธทั้งเขียนและลบ (fail closed). ``agent-backup`` ไม่มี validator โดยตั้งใจ:
#: ไม่มีทางเขียนไฟล์ archive นอกจากการย้ายไฟล์ของ kind ``agent-delete``
CHANGE_VALIDATED_RULES = frozenset({"agent", "agent-archive"})
#: สำเนาของ agent ที่ลบ (``.veda/agent-backups/*.md.bak``) — เขียนได้เฉพาะ archive ของ agent-delete (create-only)
#: และลบได้เฉพาะ revert ของรายการลบนั้น; kind ใดก็ตามที่เล็งไฟล์นี้ตรง ๆ = ปฏิเสธ (ไม่มี validator)
ARCHIVE_RULE = "agent-archive"
#: รายการเก่า (ก่อน 2026-11-28) ที่ย้ายไป .claude/agents/.backup — revert คืนไฟล์ได้ แต่ไม่แตะสำเนาเก่า (ไม่มีทางเขียนแล้ว)
LEGACY_ARCHIVE_PREFIX = ".claude/agents/.backup/"
#: change validator: (rel, bytes เดิม|None, bytes ใหม่|None = ลบ) → (errors, warnings)
ChangeValidator = Callable[[str, bytes | None, bytes | None], tuple[list[dict[str, Any]], list[dict[str, Any]]]]
#: rule ที่ลบได้โดยไม่ต้องมี delete validator (ลบ overlay = กลับไปใช้ default ที่ตรวจแล้ว)
DELETE_WITHOUT_VALIDATOR = frozenset({"flow-project"})

#: คำเตือน key นอกพื้นผิวของ override (story 6-3) — ทุก kind ต้องยืนยันด้วย ``payload.acknowledged``
ACK_OUTSIDE = "override_outside_surface"
ACK_OUTSIDE_UNCONFIRMED = "override_outside_surface_unconfirmed"
#: คำเตือนที่ต้องยืนยันด้วย ACK_OUTSIDE — รวมกรณีตรวจ surface ไม่สำเร็จ (fail closed, ไม่ข้ามการยืนยันเงียบ ๆ)
ACK_OUTSIDE_TRIGGERS = frozenset({ACK_OUTSIDE, "override_advisory_failed", "override_surface_unreadable"})
TOKEN_TTL_SECONDS = 10 * 60
HISTORY_LIMIT = 500
MAX_PREVIEWS = 200  # preview ที่ยังไม่หมดอายุทั้งระบบ (ผู้ใช้เดียว); เกิน = 429 ไม่ไล่ของเดิมทิ้ง
HIGH_IMPACT_RULES = frozenset({"agent", "agent-archive", "claude-md", "flow-default", "flow-project"})
_TOKEN_CONTEXT = b"bmad-studio confirm-token v1"


def utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class ChangeRequest:
    kind: str
    target: str
    payload: Mapping[str, Any]
    base_sha256: str | None


@dataclass
class Proposal:
    """``proposed`` = bytes ใหม่ทั้งไฟล์ หรือ ``None`` = ย้ายไฟล์ไป backup (ลบออกจากที่เดิม)."""

    proposed: bytes | None
    warnings: list[dict[str, str]] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)  # ต่อท้าย changelog (เช่น ``reverts``)
    #: ข้อมูลแสดงผลของ preview เท่านั้น (เช่น effective หลังบันทึกจาก resolve script) — ไม่เก็บ ไม่ลงนาม
    view: dict[str, Any] | None = None


class KindHandler(Protocol):
    name: str
    rules: frozenset[str]
    #: ตรวจ EOL/whitespace ทั้งไฟล์ (AD-6) — revert คืน bytes ตรง ๆ จึงปิด
    check_whitespace: bool

    def propose(self, target: GuardedPath, current: fs.TextDoc, payload: Mapping[str, Any]) -> Proposal: ...


class TextKind:
    """kind สำหรับ test/dev: แทนเนื้อหาทั้งไฟล์ด้วย ``payload.text``.

    ปิดเป็นค่าเริ่มต้น (``BMAD_STUDIO_ENABLE_TEXT_KIND``) และรับเฉพาะ agent/``_bmad/custom`` —
    ไม่รับ flow/CLAUDE.md เพื่อไม่ให้ข้าม validator ของ AD-8/AD-9.
    """

    name = "text"
    rules = frozenset({"agent", "bmad-custom"})
    check_whitespace = True

    def propose(self, target: GuardedPath, current: fs.TextDoc, payload: Mapping[str, Any]) -> Proposal:
        text = payload.get("text")
        if not isinstance(text, str):
            raise StudioError("invalid_request", "payload.text must be a string", 422)
        if len(text) > fs.MAX_BYTES or len(text.encode("utf-8", "surrogatepass")) > fs.MAX_BYTES:
            raise StudioError("file_too_large", "File is too large to edit in bmad-studio", 413)
        return Proposal(current.encode(text))


class RevertKind:
    """คืนไฟล์เป็น bytes ใน backup ของรายการ ``payload.change_id`` (REQ-043 b, AD-6).

    - เดิมมีไฟล์: proposed = ``original.bin`` ตรง ๆ (ไม่ผ่าน text) → byte-for-byte
    - เดิมไม่มีไฟล์ (รายการนั้นสร้างไฟล์): ย้ายไฟล์ปัจจุบันไป backup ของรายการใหม่
    - ไฟล์ถูกแก้ต่อหลังรายการนั้น: ``warnings[]`` (ยังคืนค่าได้)
    impact เท่ากับไฟล์เป้าหมาย (AD-5). bytes ที่จะคืนผ่าน validator ต่อ rule ของ :class:`WritePipeline`
    เหมือนทุก kind — ฉบับสำรองอาจเป็นฉบับที่ถูกแก้มือให้ข้าม gate.
    """

    name = "revert"
    #: diff ใหญ่เกินแสดงได้ยังคืนค่าได้ — ผลคือฉบับที่ระบบเคยเห็น/สำรองเอง และคืนกลับได้อีกจากประวัติ
    allow_truncated = True
    rules = frozenset({"agent", "claude-md", "bmad-custom", "flow-default", "flow-project"})
    check_whitespace = False

    def __init__(self, state: RuntimeState) -> None:
        self.state = state

    def propose(self, target: GuardedPath, current: fs.TextDoc, payload: Mapping[str, Any]) -> Proposal:
        change_id = payload.get("change_id")
        if not valid_id(change_id):
            raise StudioError("invalid_request", "A valid payload.change_id is required", 422)
        entry = next((item for item in self.state.read_changes() if item.get("change_id") == change_id), None)
        if entry is None:
            raise StudioError("change_not_found", "Change entry not found in history", 404)
        if entry.get("path") != target.rel:
            raise StudioError("revert_target_mismatch", "Change entry does not match the specified file", 422)
        backup = self.state.read_backup(change_id)
        if backup is None:
            raise StudioError("backup_missing", "Backup for this change was not found", 410)
        meta, original = backup
        existed = bool(meta.get("existed"))
        if meta.get("path") != target.rel or (existed and original is None):
            raise StudioError("backup_missing", "Backup for this change was not found", 410)
        if existed and _sha(original) != meta.get("sha256"):
            raise StudioError("backup_corrupt", "Backup file is corrupted — cannot revert", 422)
        # backup ต้องตรงกับ changelog (ทั้งมี/ไม่มีไฟล์เดิม และ hash ของฉบับเดิม) — กันการสลับโฟลเดอร์สำรอง
        if existed != (entry.get("base_sha256") is not None) or _sha(original) != entry.get("base_sha256"):
            raise StudioError("backup_corrupt", "Backup does not match changelog — cannot revert", 422)
        warnings: list[dict[str, str]] = []
        if current.sha256 != entry.get("new_sha256"):
            warnings.append({"code": "changed_since", "error": "File was modified after this change — reverting will overwrite those edits"})
        errors: list[dict[str, str]] = []
        extra: dict[str, Any] = {"reverts": change_id}
        archived = entry.get("archived_to") or entry.get("archive_to")  # archive_to = รูปแบบรายการก่อน rework
        if existed and entry.get("op") == "delete" and current.exists and target.rule == "agent":
            # คืน agent ที่ลบไปแล้วทับไฟล์ชื่อเดียวกันที่สร้างใหม่ = ไม่ทำ (AD-14: ปลายทางมีอยู่แล้ว = 409)
            raise StudioError("conflict", "A file with this name already exists — move it aside before reverting the deletion", 409,
                              {"current_sha256": current.sha256})
        if existed and isinstance(archived, str) and entry.get("op") == "delete":
            if archived.startswith(LEGACY_ARCHIVE_PREFIX):
                warnings.append({"code": "legacy_archive_left",
                                 "error": f"This change archived the file to {archived[:120]} (legacy format) — bmad-studio can restore from backup, "
                                          "but will not delete that old archive; remove it manually if unneeded"})
            else:
                # คืนไฟล์ + ลบสำเนาใน .veda/agent-backups ใน op เดียวกัน (AD-14) — ตรวจ path guard ตอน commit ใต้ lock
                extra["unarchive"] = archived
                warnings.append({"code": "archive_removed", "error": f"Archive at {archived[:120]} will be removed when restored"})
        if not existed:
            if not current.exists:
                errors.append({"code": "no_change", "error": "File no longer exists — nothing to revert"})
            return Proposal(None, warnings, errors, extra)
        if current.exists and current.raw == original:
            errors.append({"code": "no_change", "error": "File already matches the backup"})
        return Proposal(original, warnings, errors, extra)


def archive_path(rel: str, now: float) -> str:
    """ปลายทางสำเนาของ agent ที่ลบ (AD-14 amend 2026-11-28): นอก .claude/ และไม่ใช่ *.md."""
    stem = rel.rsplit("/", 1)[-1][:-3]
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    return f".veda/agent-backups/{stem}-{stamp}-{uuid.uuid4().hex[:6]}.md.bak"


def impact_for(rule: str) -> str:
    return "high" if rule in HIGH_IMPACT_RULES else "normal"


def confirm_phrase(guarded: GuardedPath) -> str:
    """สิ่งที่ผู้ใช้ต้องพิมพ์ยืนยันเมื่อ impact high: ชื่อ agent (ไม่มี .md) หรือชื่อไฟล์."""
    name = guarded.rel.rsplit("/", 1)[-1]
    if guarded.rule == "agent" and name.lower().endswith(".md"):
        return name[:-3]
    return name


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _sha(data: bytes | None) -> str | None:
    return None if data is None else hashlib.sha256(data).hexdigest()


def _dedupe(issues: list[dict[str, str]]) -> list[dict[str, str]]:
    """ตัด issue ที่ซ้ำทุก field (kind กับ file validator อาจตรวจกฎเดียวกันซ้ำ) — คงลำดับเดิม."""
    seen: set[str] = set()
    out = []
    for item in issues:
        key = json.dumps(item, sort_keys=True, ensure_ascii=True)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _whitespace_errors(current: fs.TextDoc, proposed: bytes) -> list[dict[str, str]]:
    """ปฏิเสธ proposed ที่ไม่เปลี่ยน, ต่างเฉพาะ EOL/BOM, หรือต่างเฉพาะ whitespace ทั้งไฟล์ (AD-6)."""
    if current.exists and proposed == current.raw:
        return [{"code": "no_change", "error": "No changes detected"}]
    try:
        new_doc = fs.decode(proposed)
    except StudioError:
        return [{"code": "unsupported_encoding", "error": "Result is not valid UTF-8 text"}]
    if not current.exists:
        return []
    if new_doc.text == current.text:
        return [{"code": "eol_only_change", "error": "This edit only changes line endings or BOM"}]
    old_lines, new_lines = current.text.split("\n"), new_doc.text.split("\n")
    squash = lambda line: "".join(line.split())  # noqa: E731
    if len(old_lines) == len(new_lines) and len(old_lines) > 2:
        changed = [(a, b) for a, b in zip(old_lines, new_lines) if a != b]
        if changed and all(squash(a) == squash(b) for a, b in changed) and len(changed) * 2 > len(old_lines):
            return [{"code": "whitespace_only_change", "error": "This edit only changes whitespace/indentation across most of the file"}]
    return []


class WritePipeline:
    def __init__(self, guard: PathGuard, state: RuntimeState, secret: str,
                 kinds: Mapping[str, KindHandler], *, clock: Callable[[], float] = time.time,
                 max_bytes: int = fs.MAX_BYTES, validators: Mapping[str, FileValidator] | None = None,
                 delete_validators: Mapping[str, Callable[[], list[dict[str, str]]]] | None = None,
                 advisories: Mapping[str, Callable[[str, bytes | None], list[dict[str, str]]]] | None = None,
                 impact_rules: Mapping[str, Callable[[str, bytes | None, bytes | None],
                                                     tuple[str, list[dict[str, Any]]]]] | None = None,
                 path_validators: Mapping[str, Callable[[str, bytes], list[dict[str, Any]]]] | None = None,
                 rule_max_bytes: Mapping[str, int] | None = None,
                 change_validators: Mapping[str, ChangeValidator] | None = None) -> None:
        if len(secret) < 32:
            raise ValueError("secret must be at least 32 characters")
        self.guard = guard
        self.state = state
        self.kinds = dict(kinds)
        self.validators = dict(validators or {})
        #: ตรวจการลบต่อ rule (เช่น ลบ flow เริ่มต้น = กลับไปใช้ packaged default ต้องตรวจทุกโปรเจกต์ — AD-7)
        self.delete_validators = dict(delete_validators or {})
        #: คำเตือนต่อ rule ที่ทุก kind ได้ (รวม revert/ลบ) — เช่น ปิดขั้นออกแบบ UI ของโปรเจกต์ที่มี frontend
        self.advisories = dict(advisories or {})
        #: impact ตามเนื้อหาต่อ rule (ทุก kind/op รวม revert/ลบ): (rel, bytes เดิม|None, bytes ใหม่|None) → (impact, คำเตือน)
        #: ยกระดับได้อย่างเดียว (normal → high) และตรวจซ้ำตอน commit ใต้ lock (เช่น ข้อความที่ BMAD ส่งเข้า prompt)
        self.impact_rules = dict(impact_rules or {})
        #: validator ที่ต้องรู้ path (rel, bytes) — รันหลัง validator ปกติผ่าน ทั้ง preview และ commit ใต้ lock
        self.path_validators = dict(path_validators or {})
        #: เพดานขนาดต่อ rule (ไฟล์เดิมและผลลัพธ์) ตรวจก่อน diff/validator ทุก kind — กัน DoS (rework review, _bmad/custom)
        self.rule_max_bytes = dict(rule_max_bytes or {})
        #: validator ที่เห็นทั้งฉบับเดิมและฉบับใหม่ (AD-14: ไฟล์ agent) — แทน validator/delete validator ของ rule นั้น
        self.change_validators = dict(change_validators or {})
        self.clock = clock
        self.max_bytes = max_bytes
        self._key = hmac.new(secret.encode(), _TOKEN_CONTEXT, hashlib.sha256).digest()
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -- token ---------------------------------------------------------------
    def _sign(self, meta: Mapping[str, Any], session_fp: str, expiry: int) -> str:
        """ลายเซ็นผูกทุกอย่างที่ commit ใช้ตัดสิน — แก้ไฟล์ preview บนดิสก์แล้ว token ใช้ไม่ได้."""
        issues = json.dumps([meta["errors"], meta["warnings"], meta.get("extra", {}), meta.get("ack_scope", [])],
                            sort_keys=True, ensure_ascii=True)
        message = "|".join([
            meta["preview_id"], meta["rel"], meta["base_sha256"] or "-", meta["proposed_sha256"] or "-", session_fp,
            str(expiry), meta["kind"], meta["op"], meta["impact"], meta["confirm_phrase"],
            hashlib.sha256(issues.encode()).hexdigest(),
        ])
        return hmac.new(self._key, message.encode("utf-8", "surrogateescape"), hashlib.sha256).hexdigest()

    def _token(self, meta: Mapping[str, Any], session_fp: str) -> str:
        expiry = int(meta["expiry"])
        return f"{expiry}.{self._sign(meta, session_fp, expiry)}"

    def _check_token(self, meta: Mapping[str, Any], token: object, session_fp: str) -> None:
        bad = StudioError("confirm_invalid", "Invalid confirmation token — open a new preview", 403)
        if not isinstance(token, str) or len(token) > 200:
            raise bad
        try:
            expiry_raw, supplied = token.split(".", 1)
            expiry = int(expiry_raw)
            expected = self._sign(meta, session_fp, expiry)
        except (ValueError, KeyError, TypeError):
            raise bad from None
        if expiry != int(meta.get("expiry", -1)):
            raise bad
        if not hmac.compare_digest(supplied.encode("utf-8", "surrogateescape"), expected.encode()):
            raise bad
        if expiry < self.clock():
            raise StudioError("confirm_expired", "Confirmation expired — open a new preview", 403)

    def _validate(self, rule: str, proposed: bytes, rel: str = "") -> list[dict[str, str]]:
        """validator ของ rule นี้ (ทุก kind รวม revert); rule ใน VALIDATED_RULES ที่ไม่มี validator = ปฏิเสธ.
        ``path_validators`` (ต้องรู้ว่าเป็นไฟล์ไหน เช่น รัน resolve script ของ BMAD กับไฟล์นั้น) รันต่อจาก validator ปกติ."""
        issues: list[dict[str, str]] = []
        by_path = self.path_validators.get(rule)
        validator = self.validators.get(rule)
        if validator is not None:
            issues = list(validator(proposed))
            if by_path is not None and not issues:
                issues = list(by_path(rel, proposed))
            return issues
        if rule in VALIDATED_RULES:
            return [{"code": "validator_missing", "error": "No validator registered for this file — cannot save"}]
        return []

    def _validate_change(self, rule: str, rel: str, current: bytes | None,
                         proposed: bytes | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """rule ใน :data:`CHANGE_VALIDATED_RULES`: validator ตัวเดียวทุก kind/op; ไม่มี = ปฏิเสธ (fail closed)."""
        check = self.change_validators.get(rule)
        if check is None:
            code = "delete_forbidden" if proposed is None else "validator_missing"
            return [{"code": code, "error": "No validator registered for this file — cannot save"}], []
        errors, warnings = check(rel, current, proposed)
        return list(errors), list(warnings)

    def _validate_delete(self, rule: str) -> list[dict[str, str]]:
        """การลบ (ย้ายไป backup) ของ rule นี้ — rule ที่ต้องตรวจแต่ไม่มี delete validator = ปฏิเสธ (fail closed)."""
        check = self.delete_validators.get(rule)
        if check is not None:
            return list(check())
        if rule in VALIDATED_RULES and rule not in DELETE_WITHOUT_VALIDATOR:
            return [{"code": "delete_forbidden", "error": "Deleting this file via bmad-studio is not allowed"}]
        return []

    @staticmethod
    def _ack_scope(advice: list[dict[str, Any]]) -> list[str]:
        """ชุดที่การยืนยันครอบคลุม: โปรเจกต์ที่ ux จะถูกปิด (A3) + key นอก surface ของ override (``outside:<key>``,
        review 6-3 N1/N2) — commit ใต้ lock ปฏิเสธถ้าชุดโตกว่าที่แสดงใน preview."""
        from bmad_studio.core.flow.ux_guard import ack_scope

        outside = sorted({f"outside:{k}" for w in advice if w.get("code") == ACK_OUTSIDE for k in (w.get("keys") or [])})
        return ack_scope(advice) + outside

    @staticmethod
    def _acknowledged(request: ChangeRequest) -> list[str]:
        value = request.payload.get("acknowledged") if isinstance(request.payload, Mapping) else None
        if value is None:
            return []
        if not isinstance(value, list) or not all(v == ACK_OUTSIDE for v in value):
            raise StudioError("invalid_request", f"payload.acknowledged only accepts [\"{ACK_OUTSIDE}\"]", 422)
        return value

    def _impact(self, guarded: GuardedPath, current: bytes | None,
                proposed: bytes | None) -> tuple[str, list[dict[str, Any]]]:
        impact = impact_for(guarded.rule)
        rule = self.impact_rules.get(guarded.rule)
        if rule is None:
            return impact, []
        level, warnings = rule(guarded.rel, current, proposed)
        return ("high" if "high" in (impact, level) else "normal"), list(warnings)

    def _lock(self, path: GuardedPath) -> threading.Lock:
        # ไฟล์ flow ทุกไฟล์ใช้ lock เดียว: overlay ถูกตรวจกับ default ปัจจุบัน — default ต้องไม่เปลี่ยนระหว่างตรวจกับเขียน
        key = "flow-files" if path.rule in FLOW_RULES else os.path.normcase(os.fspath(path.path))
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    # -- preview -------------------------------------------------------------
    def preview(self, request: ChangeRequest, session_fp: str, actor: str) -> dict[str, Any]:
        handler = self.kinds.get(request.kind)
        if handler is None:
            raise StudioError("unknown_kind", "Unknown edit kind", 422)
        guarded = self.guard.check_writable(request.target)
        if guarded.rule not in handler.rules:
            raise StudioError("path_forbidden", "Writing to this file is not allowed", 403, {"reason": "kind_rule"})
        check_target = getattr(handler, "check_target", None)
        if check_target is not None:  # kind ที่เขียนได้เฉพาะบางไฟล์ของ rule — ตรวจก่อนอ่านไฟล์/เทียบ base
            check_target(guarded)
        # ตรวจที่ถูกก่อนงานแพง (propose/diff): จำนวน preview ค้าง
        self.state.sweep_previews(TOKEN_TTL_SECONDS * 2, self.clock())
        if self.state.count_previews() >= MAX_PREVIEWS:
            raise StudioError("too_many_previews", "Too many pending previews — wait a moment and try again", 429)
        current = fs.read_doc(guarded.path, self.max_bytes)
        cap = self.rule_max_bytes.get(guarded.rule)
        too_large = StudioError("file_too_large_for_rule", "File exceeds size limit for this file type — edit manually", 413,
                                {"max_bytes": cap})
        if cap is not None and current.exists and len(current.raw) > cap:
            raise too_large
        duplicate = getattr(handler, "duplicate_code", None)
        if duplicate and request.base_sha256 is None and current.exists:
            # สร้างไฟล์ใหม่ทับชื่อที่มีอยู่ (เช่น agent ชื่อซ้ำ, REQ-042 b) — บอกเหตุผลตรง ๆ แทน conflict ทั่วไป
            raise StudioError(duplicate, "A file with this name already exists — choose another name", 409, {"current_sha256": current.sha256})
        if request.base_sha256 != current.sha256:
            raise StudioError("conflict", "File was modified externally while you were editing — reload first", 409,
                              {"current_sha256": current.sha256})
        proposal = handler.propose(guarded, current, request.payload)
        delete = proposal.proposed is None
        if not delete and cap is not None and len(proposal.proposed) > cap:
            raise too_large
        if not delete and len(proposal.proposed) > self.max_bytes:
            raise StudioError("file_too_large", "File is too large to edit in bmad-studio", 413)
        errors = list(proposal.errors)
        if delete and not current.exists and not errors:
            errors.append({"code": "no_change", "error": "No file to remove"})
        if not delete and not os.path.isdir(os.path.dirname(os.fspath(guarded.path))):
            errors.append({"code": "parent_missing", "error": "Target directory does not exist"})
        if not delete and getattr(handler, "check_whitespace", True):
            errors.extend(_whitespace_errors(current, proposal.proposed))
        change_warnings: list[dict[str, Any]] = []
        if guarded.rule in CHANGE_VALIDATED_RULES:
            change_errors, change_warnings = self._validate_change(
                guarded.rule, guarded.rel, current.raw if current.exists else None, proposal.proposed)
            errors.extend(change_errors)
        elif not delete:
            errors.extend(self._validate(guarded.rule, proposal.proposed, guarded.rel))
        else:
            errors.extend(self._validate_delete(guarded.rule))
        try:
            diff = unified(current.text, "" if delete else fs.decode(proposal.proposed).text)
        except StudioError:  # ผลลัพธ์ไม่ใช่ข้อความ — ไม่แสดง diff ที่ทำให้เข้าใจผิด
            diff = {"hunks": [], "added": 0, "removed": 0, "truncated": False,
                    "old_eof_newline": True, "new_eof_newline": True}
            if not errors:
                errors.append({"code": "unsupported_encoding", "error": "Result is not valid UTF-8 text"})
        advisory = self.advisories.get(guarded.rule)
        advice = list(advisory(guarded.rel, proposal.proposed)) if advisory is not None else []
        impact, impact_warnings = self._impact(guarded, current.raw if current.exists else None, proposal.proposed)
        extra = dict(proposal.extra)
        if delete and guarded.rule == "agent" and not extra.get("archive_to"):
            # ทุกการลบไฟล์ agent ทิ้งสำเนาไว้นอก .claude/ ไม่ว่า kind ใด (agent-delete, revert ของการสร้าง) — lens 3 #2
            extra["archive_to"] = archive_path(guarded.rel, self.clock())
        if any(w.get("code") in ACK_OUTSIDE_TRIGGERS for w in advice):
            # key นอก surface ต้องยืนยันทุก kind (override, text, revert) — ไม่ใช่แค่ kind ที่ตรวจเอง (review 6-3 N1)
            acknowledged = list(extra.get("acknowledged") or self._acknowledged(request))
            extra["acknowledged"] = acknowledged
            if ACK_OUTSIDE not in acknowledged:
                errors.append({"code": ACK_OUTSIDE_UNCONFIRMED,
                               "error": "Contains keys outside the customizable surface (customize.toml) — acknowledge the warning before saving"})
        errors = _dedupe(errors)
        warnings = _dedupe(list(proposal.warnings) + change_warnings + advice + impact_warnings)
        if diff.get("truncated"):
            if getattr(handler, "allow_truncated", False):
                warnings.append({"code": "diff_summary_only",
                                 "error": "Diff is too large to display line-by-line — this revert can be undone from history"})
            else:
                # ผู้ใช้ต้องเห็นสิ่งที่จะเขียน (AD-5) — diff ที่ใหญ่เกินแสดงไม่ได้จึงบันทึกไม่ได้
                errors.append({"code": "diff_too_large",
                               "error": "Change is too large to preview — split into smaller edits"})
        now = self.clock()
        preview_id = uuid.uuid4().hex
        expiry = int(now) + TOKEN_TTL_SECONDS
        meta: dict[str, Any] = {
            "preview_id": preview_id, "kind": request.kind, "rel": guarded.rel, "rule": guarded.rule,
            "op": "delete" if delete else "modify" if current.exists else "create",
            "base_sha256": current.sha256, "proposed_sha256": _sha(proposal.proposed),
            "extra": extra,
            "impact": impact, "confirm_phrase": confirm_phrase(guarded),
            "errors": errors, "warnings": warnings, "added": diff["added"], "removed": diff["removed"],
            # ชุดโปรเจกต์ที่คำเตือน ux ใน preview นี้แสดง — การยืนยันครอบคลุมเฉพาะชุดนี้ (retro epic-4 A3)
            "ack_scope": self._ack_scope(advice) if advisory is not None else [],
            "expiry": expiry, "actor": actor, "created_at": utc_iso(now),
        }
        if self.state.count_previews() >= MAX_PREVIEWS:  # ตรวจซ้ำหลังงานแพง (คำขอพร้อมกัน)
            raise StudioError("too_many_previews", "Too many pending previews — wait a moment and try again", 429)
        self.state.save_preview(preview_id, meta, b"" if delete else proposal.proposed)
        return {
            "preview_id": preview_id, "path": guarded.rel, "kind": request.kind, "op": meta["op"],
            "impact": meta["impact"], "confirm_phrase": meta["confirm_phrase"] if meta["impact"] == "high" else None,
            "base_sha256": current.sha256, "proposed_sha256": meta["proposed_sha256"],
            "diff": diff, "warnings": warnings, "errors": errors,
            "confirm_token": self._token(meta, session_fp), "expires_at": utc_iso(expiry),
            "view": proposal.view,
        }

    # -- commit --------------------------------------------------------------
    def commit(self, preview_id: str, confirm_token: object, session_fp: str, actor: str,
               typed_confirmation: str | None = None,
               audit: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        invalid = StudioError("confirm_invalid", "Invalid confirmation token — open a new preview", 403)
        if not valid_id(preview_id):
            raise invalid
        loaded = self.state.load_preview(preview_id)
        if loaded is None:
            raise invalid
        meta, proposed = loaded
        self._check_token(meta, confirm_token, session_fp)
        done = self.state.load_result(preview_id)
        if done is not None:
            return {**done, "replayed": True}
        if meta.get("errors"):
            raise StudioError("has_errors", "Resolve all reported errors before saving", 422, {"errors": meta["errors"]})
        if meta.get("impact") == "high":
            if not isinstance(typed_confirmation, str) or typed_confirmation.strip() != meta.get("confirm_phrase"):
                raise StudioError("confirmation_required", "Type the exact file/agent name to confirm", 400)
        delete = meta.get("op") == "delete"
        if delete:
            if proposed != b"" or meta.get("proposed_sha256") is not None:
                raise invalid
            if meta.get("rule") == "agent" and not (meta.get("extra") or {}).get("archive_to"):
                raise invalid  # ลบไฟล์ agent ต้องมีสำเนาเสมอ (preview เก่าก่อน rework ใช้ไม่ได้ — เปิดใหม่)
        elif _sha(proposed) != meta.get("proposed_sha256"):
            raise invalid  # ไฟล์ preview บนดิสก์ถูกแก้ — ไม่เขียนสิ่งที่ผู้ใช้ไม่ได้เห็น

        guarded = self.guard.check_writable(meta["rel"])
        with self._lock(guarded):
            done = self.state.load_result(preview_id)  # commit พร้อมกันด้วย preview เดียวกัน
            if done is not None:
                return {**done, "replayed": True}
            guarded = self.guard.check_writable(meta["rel"])  # TOCTOU: ตรวจซ้ำใต้ lock
            original = fs.read_bytes(guarded.path, self.max_bytes)
            if _sha(original) != meta.get("base_sha256"):
                raise StudioError("conflict", "File was modified externally while you were editing — reload first", 409,
                                  {"current_sha256": _sha(original)})
            if not os.path.isdir(os.path.dirname(os.fspath(guarded.path))):
                raise StudioError("parent_missing", "Target directory does not exist", 422)
            # ตรวจซ้ำใต้ lock: default/catalog/overlay ของโปรเจกต์อาจเปลี่ยนระหว่าง preview กับ commit (TTL 10 นาที).
            # การลบตรวจด้วย delete validator ของ rule (ลบ flow เริ่มต้น); ลบ overlay = กลับไปใช้ default ที่ตรวจแล้ว
            if guarded.rule in CHANGE_VALIDATED_RULES:
                late, late_warnings = self._validate_change(guarded.rule, guarded.rel, original,
                                                            None if delete else proposed)
                # เทียบทั้งเนื้อหา (code + guards/phrases/scope) ไม่ใช่แค่ code — คำเตือนรหัสเดียวกันแต่คนละ guard = ไม่ได้เห็น
                shown = {json.dumps(w, sort_keys=True, ensure_ascii=True) for w in meta.get("warnings") or []}
                grown = sorted({str(w.get("code")) for w in late_warnings
                                if json.dumps(w, sort_keys=True, ensure_ascii=True) not in shown})
                if not late and grown:
                    # คำเตือนที่ผู้ใช้ไม่ได้เห็นใน preview (เช่น guard ถูกผ่อนเพราะไฟล์/flow เปลี่ยน) — ไม่เขียน
                    raise StudioError("warnings_changed", "Validation warnings changed after preview — nothing was written; "
                                      "open a new preview", 409, {"warnings": grown})
            elif not delete:
                late = self._validate(guarded.rule, proposed, guarded.rel)
            else:
                late = self._validate_delete(guarded.rule)
            extra = meta.get("extra") or {}
            if not late and guarded.rule in self.advisories:
                # ทุก kind/op ของ rule ที่มีคำเตือน (flow, flow-default, revert, ลบ): default/overlay/registry อาจเปลี่ยน
                # หลัง preview จนปิด ux ของโปรเจกต์ที่ผู้ใช้ไม่ได้เห็น — ตรวจซ้ำใต้ lock เหมือน validator
                from bmad_studio.core.flow.ux_guard import ack_errors, scope_grew

                advice = self.advisories[guarded.rule](guarded.rel, None if delete else proposed)
                grown = scope_grew(list(meta.get("ack_scope") or []), self._ack_scope(advice))
                grown_keys = [g[len("outside:"):] for g in grown if g.startswith("outside:")]
                if grown_keys:
                    raise StudioError(
                        "ack_stale",
                        "Keys outside the customizable surface changed after preview (customize.toml was modified) — nothing was written; "
                        "open a new preview and confirm again", 409, {"keys": grown_keys})
                if grown:
                    raise StudioError(
                        "ux_ack_stale",
                        "The list of projects whose UX stage would be disabled changed after preview — nothing was written; "
                        "open a new preview and confirm again", 409, {"projects": grown})
                acknowledged = list(extra.get("acknowledged") or [])
                if "acknowledged" in extra:
                    late = ack_errors(advice, acknowledged)
                if any(w.get("code") in ACK_OUTSIDE_TRIGGERS for w in advice) and ACK_OUTSIDE not in acknowledged:
                    late = list(late) + [{"code": ACK_OUTSIDE_UNCONFIRMED,
                                          "error": "Contains keys outside the customizable surface (customize.toml changed after preview) — open a new preview"}]
            check_target = getattr(self.kinds.get(str(meta.get("kind"))), "check_target", None)
            if check_target is not None:
                check_target(guarded)  # เป้าของ kind ยังใช้ได้ (เช่น skill ยังมี customize.toml) — review 6-3 N3
            if not late and meta.get("impact") != "high" and self._impact(guarded, original, None if delete else proposed)[0] == "high":
                # impact ตามเนื้อหาต้องไม่สูงกว่าที่ผู้ใช้ยืนยันไว้ (กันข้าม typed confirmation)
                raise StudioError("impact_changed", "This change now requires typed confirmation — open a new preview", 409)
            if late:
                raise StudioError("has_errors", "File no longer passes validation (changed after preview) — open a new preview",
                                  422, {"errors": late})
            change_id = uuid.uuid4().hex
            now = self.clock()
            record = {
                "change_id": change_id, "preview_id": preview_id, "at": utc_iso(now), "actor": actor,
                "kind": meta["kind"], "op": meta["op"], "path": meta["rel"], "impact": meta["impact"],
                "base_sha256": meta["base_sha256"], "new_sha256": meta["proposed_sha256"],
                "added": meta.get("added", 0), "removed": meta.get("removed", 0),
                "backup": f".runtime/backups/{change_id}",
                "target": meta["rel"],
                **{key: value for key, value in (meta.get("extra") or {}).items() if key == "reverts"},
            }
            if audit is not None:
                try:
                    audit({"event": "write", "phase": "requested", **record})
                except OSError:
                    raise StudioError("audit_unavailable", "Audit log unavailable — no changes were made", 503) from None

            def outcome(phase: str, **extra: Any) -> None:
                if audit is None:
                    return
                try:
                    audit({"event": "write", "phase": phase, "change_id": change_id, "path": meta["rel"], **extra})
                except OSError:
                    pass  # ผลจริงอยู่ใน changelog/response; บันทึกผลเป็น best effort

            archived: GuardedPath | None = None
            if delete and extra.get("archive_to"):
                try:
                    archived = self._archive(str(extra["archive_to"]), original)
                    record["archived_to"] = archived.rel
                except StudioError:
                    outcome("failed", step="archive")  # ทุกความล้มเหลวมีบรรทัดผลใน audit (review blind-hunter)
                    raise
                except OSError:
                    outcome("failed", step="archive")
                    raise StudioError("write_failed", "Failed to archive file — no changes were made", 503,
                                      {"step": "archive"}) from None
            try:
                self.state.write_backup(change_id, original, {
                    "change_id": change_id, "path": meta["rel"], "existed": original is not None,
                    "sha256": _sha(original), "new_sha256": meta["proposed_sha256"], "at": record["at"],
                }, new=None if delete else proposed)
            except OSError:
                if archived is not None:
                    try:
                        fs.remove_file(archived.path)  # ไม่ทิ้งสำเนาที่ไม่มีรายการในประวัติ
                    except OSError:
                        pass
                outcome("failed", step="backup")
                raise StudioError("write_failed", "Failed to back up original file — no changes were made", 503,
                                  {"step": "backup"}) from None
            try:
                if delete:
                    fs.remove_file(guarded.path)  # ฉบับเดิมอยู่ใน backup ของรายการนี้แล้ว
                else:
                    fs.write_bytes_atomic(guarded.path, proposed)
            except OSError:
                if archived is not None:
                    try:
                        fs.remove_file(archived.path)  # ไฟล์เดิมยังอยู่ — ไม่ทิ้งสำเนาที่ไม่มีรายการในประวัติ
                    except OSError:
                        pass
                outcome("failed", step="write")
                raise StudioError("write_failed", "Failed to write file — no changes were made", 503, {"step": "write"}) from None
            left: str | None = None
            if not delete and extra.get("unarchive"):
                # ลบสำเนาก่อนเขียน changelog — ผลอยู่ในประวัติ (unarchived / archive_left) ไม่ใช่แค่ใน response
                left = self._unarchive(str(extra["unarchive"]), proposed)
                record["unarchived" if left is None else "archive_left"] = str(extra["unarchive"]) if left is None else left
            try:
                self.state.append_change(record)
            except OSError:
                if self._restore(guarded, original):
                    if archived is not None:
                        try:
                            fs.remove_file(archived.path)  # คืนไฟล์ได้แล้ว — ไม่ทิ้งสำเนาที่ไม่มีรายการในประวัติ
                        except OSError:
                            pass
                    outcome("rolled_back", step="changelog")
                    raise StudioError("write_failed", "Failed to write changelog — original file restored", 503,
                                      {"step": "changelog"}) from None
                outcome("restore_failed", step="changelog")
                # คืนไฟล์ไม่ได้ = เก็บสำเนาใน .veda/agent-backups ไว้ (lens 4 F2) และบอกที่อยู่
                raise StudioError("restore_failed",
                                  "Failed to write changelog and failed to restore original file — backup is stored under change_id", 500,
                                  {"change_id": change_id,
                                   **({"archived_to": archived.rel} if archived is not None else {})}) from None
            outcome("committed", sha256=meta["proposed_sha256"])
            result = {"change_id": change_id, "path": meta["rel"], "op": meta["op"],
                      "sha256": meta["proposed_sha256"], "backup": record["backup"], "at": record["at"]}
            if archived is not None:
                result["archived_to"] = archived.rel
            if left is not None:
                result["archive_left"] = left
                outcome("archive_left", reason=left)
            try:
                self.state.save_result(preview_id, result)
            except OSError:
                pass  # เขียนแล้วและอยู่ใน changelog; commit ซ้ำจะได้ 409 แทนผลเดิม (ไม่เขียนทับ)
            return {**result, "replayed": False}

    def _archive(self, rel: str, original: bytes | None) -> GuardedPath:
        """สำเนาไฟล์ที่กำลังลบไปที่ ``rel`` (story 7-3) — ต้องผ่าน path guard
        เป็น rule ``agent-archive`` (``.veda/agent-backups/*.md.bak``) และยังไม่มีไฟล์ (create-only); สร้างโฟลเดอร์เมื่อยังไม่มี."""
        if original is None:
            raise StudioError("no_change", "No file to archive", 422)
        target = self.guard.check_writable(rel)
        if target.rule != ARCHIVE_RULE:
            raise StudioError("path_forbidden", "Writing to this file is not allowed", 403, {"reason": "archive_rule"})
        parent = target.path.parent
        if not parent.is_dir():
            fs.make_dir(parent)
            target = self.guard.check_writable(rel)  # โฟลเดอร์ที่เพิ่งสร้างต้องไม่ใช่ link/junction
        try:
            fs.write_new_file(target.path, original)  # create-only (O_EXCL) — ไม่ทับไฟล์/ลิงก์ที่โผล่มาหลังตรวจ
        except FileExistsError:
            raise StudioError("conflict", "An archive file with this name already exists — open a new preview", 409) from None
        return target

    def _unarchive(self, rel: str, restored: bytes | None) -> str | None:
        """ลบสำเนาใน ``.veda/agent-backups`` หลังคืนไฟล์ (revert ของ agent-delete) — เฉพาะเมื่อผ่าน path guard เป็น rule
        archive และ bytes เท่าฉบับที่คืน (ถ้าคนแก้สำเนาไว้ ไม่ลบทิ้ง). คืนเหตุผลถ้าไม่ได้ลบ (None = ลบแล้ว)."""
        try:
            target = self.guard.check_writable(rel)
        except StudioError:
            return "path_forbidden"
        if target.rule != ARCHIVE_RULE:
            return "path_forbidden"
        try:
            current = fs.read_bytes(target.path, self.max_bytes)
        except (StudioError, OSError):
            return "unreadable"
        if current is None:
            return "missing"
        if _sha(current) != _sha(restored):
            return "changed"
        try:
            fs.remove_file(target.path)
        except OSError:
            return "remove_failed"
        return None

    def _restore(self, guarded: GuardedPath, original: bytes | None) -> bool:
        try:
            if original is None:
                fs.remove_file(guarded.path)
            else:
                fs.write_bytes_atomic(guarded.path, original)
        except OSError:
            return False
        return True

    # -- history (read-only) -------------------------------------------------
    def history(self, limit: int = HISTORY_LIMIT) -> list[dict[str, Any]]:
        """รายการใน changelog ล่าสุดก่อน (ไม่เกิน ``limit``) พร้อม sha ปัจจุบันของไฟล์ (base ของ revert)."""
        limit = max(1, min(int(limit), HISTORY_LIMIT))
        entries = list(reversed(self.state.read_changes()))[:limit]
        current: dict[str, str | None] = {}
        out: list[dict[str, Any]] = []
        for entry in entries:
            rel = entry.get("path")
            if not isinstance(rel, str) or not valid_id(entry.get("change_id")):
                continue
            if rel not in current:
                try:
                    guarded = self.guard.check_writable(rel)
                    current[rel] = _sha(fs.read_bytes(guarded.path, self.max_bytes))
                except (StudioError, OSError):
                    current[rel] = None
            out.append({
                "change_id": entry["change_id"], "at": entry.get("at", ""), "path": rel,
                "kind": str(entry.get("kind", "")),
                "op": entry.get("op") if entry.get("op") in {"create", "modify", "delete"} else "modify",
                "added": _count(entry.get("added")), "removed": _count(entry.get("removed")),
                "reverts": entry.get("reverts") if valid_id(entry.get("reverts")) else None,
                "impact": "high" if entry.get("impact") == "high" else "normal",
                "new_sha256": entry.get("new_sha256"), "current_sha256": current[rel],
                "changed_since": current[rel] != entry.get("new_sha256"),
            })
        return out

    def change_diff(self, change_id: str) -> dict[str, Any]:
        """diff ของรายการหนึ่ง (ฉบับก่อน → ฉบับที่เขียน) จาก backup สำหรับโหมดอ่าน."""
        if not valid_id(change_id):
            raise StudioError("change_not_found", "Change entry not found in history", 404)
        entry = next((e for e in self.state.read_changes() if e.get("change_id") == change_id), None)
        backup = self.state.read_backup(change_id)
        if entry is None or backup is None:
            raise StudioError("change_not_found", "Change entry not found in history", 404)
        meta, original = backup
        new = self.state.read_backup_new(change_id)
        op = entry.get("op", "modify")
        missing = StudioError("diff_unavailable", "Insufficient data to display diff for this change", 410)
        if meta.get("path") != entry.get("path"):
            raise missing
        if bool(meta.get("existed")) and (original is None or _sha(original) != meta.get("sha256")):
            raise missing
        if op != "delete" and (new is None or _sha(new) != entry.get("new_sha256")):
            raise missing  # รายการก่อน story 2-4 ไม่มี new.bin — ไม่แสดงเป็น "ลบทั้งไฟล์" ให้เข้าใจผิด
        try:
            old_text = fs.decode(original).text if original is not None else ""
            new_text = fs.decode(new).text if new is not None else ""
        except StudioError:
            raise StudioError("unsupported_encoding", "Cannot display diff for this change", 422) from None
        return {"change_id": change_id, "path": entry.get("path"), "op": entry.get("op", "modify"),
                "kind": entry.get("kind", ""), "at": entry.get("at", ""), "diff": unified(old_text, new_text)}
