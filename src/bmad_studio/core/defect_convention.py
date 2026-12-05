"""convention ของ defect (REQ-071, AD-15/AD-16 ส่วนที่เป็นสัญญา) — ดู ``docs/defect-tracking.md``.

defect = note ใน vault ของ agent-memory ที่ frontmatter ``type: lesson``, ``tags`` มี ``defect`` (เทียบแบบ
case-insensitive ตรงตัว) และ ``status`` ไม่ใช่ ``superseded``. ไม่มีฟิลด์ใหม่: fix/verification อยู่ในหัวข้อของ body
(``## Fix`` / ``## Verification``) หรือ tag ``fixed``.

module นี้ parse ข้อความของ note หนึ่งไฟล์เป็น :class:`LessonRecord` แบบ pure (ไม่อ่านไฟล์เอง ไม่เขียนอะไร) —
การอ่าน vault (adapter) และการคำนวณสถานะ (``core.defects.classify``) อยู่ใน story 9-2.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DEFECT_TAG = "defect"
FIXED_TAG = "fixed"
SUPERSEDED = "superseded"
#: หัวข้อมาตรฐานของ lesson (CONVENTIONS.md ของ agent-memory) + หัวข้อของ convention defect → ชื่อฟิลด์
SECTIONS: dict[str, str] = {
    "What happened": "what",
    "Root cause": "cause",
    "Rule next time": "rule",
    "Fix": "fix",
    "Verification": "verification",
}
#: commit SHA (AD-16, amendment ratified 2026-12-06): hex ตัวพิมพ์เล็ก 7–40 ตัว word-bounded และต้องมีตัวเลข
#: อย่างน้อยหนึ่งตัว — คำอังกฤษที่เป็น hex ล้วน (``effaced``, ``defaced``) ไม่นับ
SHA_RE = re.compile(r"\b(?=[0-9a-f]*[0-9])[0-9a-f]{7,40}\b")

_FRONTMATTER = re.compile(r"\A﻿?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*#*[ \t]*$", re.MULTILINE)


class LessonParseError(ValueError):
    """frontmatter ไม่มี/parse ไม่ได้/ไม่ใช่ mapping — ผู้อ่าน vault ข้ามไฟล์และนับใน ``unreadable``."""


@dataclass(frozen=True)
class LessonRecord:
    frontmatter: dict[str, Any]
    sections: dict[str, str] = field(default_factory=dict)  # ชื่อฟิลด์ใน SECTIONS → เนื้อหา (ตัดช่องว่างหัวท้าย)

    @property
    def tags(self) -> list[str]:
        raw = self.frontmatter.get("tags")
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            return []
        return [t for t in raw if isinstance(t, str)]

    @property
    def is_defect(self) -> bool:
        return (self.frontmatter.get("type") == "lesson"
                and any(t.casefold() == DEFECT_TAG for t in self.tags)
                and self.frontmatter.get("status") != SUPERSEDED)

    @property
    def is_fixed_tagged(self) -> bool:
        return any(t.casefold() == FIXED_TAG for t in self.tags)

    @property
    def fix_shas(self) -> list[str]:
        return list(dict.fromkeys(SHA_RE.findall(self.sections.get("fix", ""))))

    @property
    def verification(self) -> str:
        return self.sections.get("verification", "")


def _load_yaml(text: str) -> Any:
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        return YAML(typ="safe", pure=True).load(text)
    except YAMLError as exc:
        raise LessonParseError(f"invalid frontmatter: {exc.__class__.__name__}") from None


def parse_lesson(text: str) -> LessonRecord:
    """frontmatter (YAML safe loader) + หัวข้อระดับ 2 ที่รู้จักใน :data:`SECTIONS`; หัวข้ออื่นถูกข้าม."""
    match = _FRONTMATTER.match(text)
    if match is None:
        raise LessonParseError("missing frontmatter")
    data = _load_yaml(match.group(1))
    if not isinstance(data, dict):
        raise LessonParseError("frontmatter is not a mapping")
    body = text[match.end():]
    sections: dict[str, str] = {}
    heads = list(_HEADING.finditer(body))
    for index, head in enumerate(heads):
        name = SECTIONS.get(head.group(1).strip())
        if name is None or name in sections:
            continue
        end = heads[index + 1].start() if index + 1 < len(heads) else len(body)
        sections[name] = body[head.end():end].strip()
    return LessonRecord({str(k): v for k, v in data.items()}, sections)


__all__ = ["DEFECT_TAG", "FIXED_TAG", "SECTIONS", "SHA_RE", "LessonParseError", "LessonRecord", "parse_lesson"]
