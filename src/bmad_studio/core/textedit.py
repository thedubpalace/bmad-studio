"""แก้ YAML/TOML ทีละค่าแบบรักษารูปแบบเดิม (AD-6, REQ-043 c).

- YAML: ``ruamel.yaml`` round-trip (comment, ลำดับ key, quote, ระยะเยื้องเดิม) — ห้าม dump ใหม่ด้วย PyYAML
- TOML: ``tomlkit`` (comment, ช่องว่าง, ลำดับ key เดิม)

ทั้งสองรับ/คืน text แบบ LF (จาก :class:`bmad_studio.adapters.fs.TextDoc`) — BOM/EOL ใส่กลับตอน encode.
"""
from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Any

import tomlkit
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.util import load_yaml_guess_indent
from tomlkit.exceptions import TOMLKitError

from bmad_studio.core.errors import StudioError

Key = str | int
_LF = chr(10)


def _invalid(kind: str) -> StudioError:
    return StudioError(f"invalid_{kind}", f"Invalid {kind.upper()} file", 422)


def _missing_key() -> StudioError:
    return StudioError("key_not_found", "Key to edit was not found", 422)


def _invalid_value() -> StudioError:
    return StudioError("invalid_value", "Value cannot be serialized to this file format", 422)


def _not_preservable() -> StudioError:
    return StudioError(
        "format_not_preservable",
        "Cannot edit this file while preserving formatting (e.g. multiple documents, anchors, or special comments) — edit manually instead",
        422,
    )


def _step(node: Any, key: Key, *, last: bool, create: bool) -> Any:
    """ตรวจ key หนึ่งขั้น: mapping ต้องมี key (ยกเว้น create ที่ขั้นสุดท้ายกับ key แบบ str),
    sequence ต้องเป็น index int (ไม่ใช่ bool) ที่อยู่ในช่วง 0..len-1 — ไม่รับ index ติดลบ."""
    if isinstance(node, Mapping):
        if key in node and not isinstance(key, bool):
            return node
        if last and create and isinstance(key, str):
            return node
        raise _missing_key()
    if isinstance(node, list):
        if isinstance(key, int) and not isinstance(key, bool) and 0 <= key < len(node):
            return node
        raise _missing_key()
    raise _missing_key()


def _set_in(container: Any, path: Sequence[Key], value: Any, *, create: bool) -> None:
    if not path:
        raise _missing_key()
    node = container
    for index, key in enumerate(path):
        is_last = index == len(path) - 1
        _step(node, key, last=is_last, create=create)
        if is_last:
            try:
                node[key] = value
            except (TypeError, ValueError):  # tomlkit ConvertError เป็น TypeError/ValueError
                raise _invalid_value() from None
        else:
            node = node[key]


_INDENT_CANDIDATES: tuple[tuple[int, int, int], ...] = (
    (2, 2, 0), (2, 4, 2), (4, 4, 0), (4, 6, 2), (4, 4, 2), (3, 3, 0), (2, 3, 1),
)


def _yaml(mapping: int = 2, sequence: int = 2, offset: int = 0) -> YAML:
    yaml = YAML(typ="rt")
    yaml.preserve_quotes = True
    yaml.width = 4096  # ไม่ตัดบรรทัดยาวใหม่
    yaml.indent(mapping=mapping, sequence=sequence, offset=offset)
    return yaml


def yaml_load(text: str) -> Any:
    try:
        return _yaml().load(text)
    except YAMLError:
        raise _invalid("yaml") from None


def _has_anchor(node: Any, seen: set[int] | None = None) -> bool:
    """มี anchor (``&a``) หรือ alias ที่ชี้ container เดิมซ้ำในเอกสารไหม."""
    seen = set() if seen is None else seen
    anchor = getattr(node, "anchor", None)
    if anchor is not None and getattr(anchor, "value", None):
        return True
    if isinstance(node, (Mapping, list)):
        if id(node) in seen:  # alias ของ container
            return True
        seen.add(id(node))
        items = list(node.items()) if isinstance(node, Mapping) else [(None, item) for item in node]
        return any(_has_anchor(key, seen) or _has_anchor(value, seen) for key, value in items)
    return False


def _dump(yaml: YAML, data: Any, text: str) -> str:
    stream = io.StringIO()
    yaml.dump(data, stream)
    out = stream.getvalue()
    if not text.endswith(_LF) and out.endswith(_LF):
        out = out[:-1]
    return out


def _preserving_dumper(text: str) -> tuple[Any, YAML]:
    """โหลด ``text`` แบบ round-trip และหาชุดตั้งค่าที่ dump เอกสาร **ที่ยังไม่แก้** ออกมาตรงกับ text เดิมทุกตัวอักษร.

    ruamel ไม่จำระยะเยื้อง/``---`` ต่อไฟล์ จึงลองหลายชุด — ไม่มีชุดใดรักษารูปแบบได้ (หลายเอกสาร, anchor,
    comment ก่อน ``---`` ฯลฯ) = ``format_not_preservable`` แทนการคืน diff ที่แตะบรรทัดอื่น (REQ-043 c).
    """
    try:
        _data, guess_seq, guess_offset = load_yaml_guess_indent(text)
        data = _yaml().load(text)
    except YAMLError:
        raise _invalid("yaml") from None
    candidates = list(_INDENT_CANDIDATES)
    if guess_seq:
        offset = guess_offset or 0
        candidates.insert(0, (max(2, guess_seq - offset) if offset else guess_seq, guess_seq, offset))
    chosen: YAML | None = None
    for mapping, sequence, offset in candidates:
        if sequence < offset + 2:
            continue
        for explicit_start in (False, True):
            yaml = _yaml(mapping, sequence, offset)
            yaml.explicit_start = explicit_start
            try:
                if _dump(yaml, data, text) == text:
                    chosen = yaml
                    break
            except YAMLError:
                continue
        if chosen is not None:
            break
    if chosen is None or _has_anchor(data):
        # anchor/alias: แก้ค่าที่ถูกอ้างแล้ว ruamel ย้าย anchor ไปที่ alias ตัวถัดไป = diff หลายบรรทัด
        raise _not_preservable()
    return data, chosen


def yaml_set(text: str, path: Sequence[Key], value: Any, *, create: bool = False) -> str:
    """คืน YAML ที่ค่าที่ ``path`` เปลี่ยนเป็น ``value``; ส่วนอื่นคงเดิม (ดู :func:`_preserving_dumper`)."""
    data, chosen = _preserving_dumper(text)
    _set_in(data, path, value, create=create)
    try:
        return _dump(chosen, data, text)
    except YAMLError:  # RepresenterError: ชนิดค่าที่ YAML แสดงไม่ได้
        raise _invalid_value() from None


def _same(a: Any, b: Any) -> bool:
    """เท่ากันตามค่า YAML (``True`` ไม่เท่า ``1``; CommentedSeq เท่า list)."""
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return set(a.keys()) == set(b.keys()) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, (Mapping, list)) or isinstance(b, (Mapping, list)):
        return False
    return isinstance(a, bool) == isinstance(b, bool) and a == b and (a is None) == (b is None)


def _same_ids(node: Any, target: Any) -> bool:
    if not (isinstance(node, list) and isinstance(target, list)) or len(node) != len(target) or not node:
        return False
    def ids(items: list) -> list:
        return [item.get("id") if isinstance(item, Mapping) else _NO_ID for item in items]
    left, right = ids(node), ids(target)
    return _NO_ID not in left and left == right


_NO_ID = object()


def _sync(node: Any, target: Any) -> Any:
    """ทำให้ ``node`` (round-trip) มีค่าเท่า ``target`` โดยแตะเฉพาะส่วนที่ต่าง — คืน node ใหม่ถ้าต้องแทนทั้งก้อน."""
    if isinstance(node, Mapping) and isinstance(target, Mapping):
        for key in [k for k in node if k not in target]:
            del node[key]
        for key, value in target.items():
            node[key] = _sync(node[key], value) if key in node else value
        return node
    if _same_ids(node, target) and not _same(node, target):
        # รายการ mapping ที่ id ตรงกันทีละตำแหน่ง (เช่น stages ของ flow): แก้ทีละรายการ — comment ของรายการอื่นคงอยู่.
        # id ไม่ตรง (สลับ/เพิ่ม/ลบ) = แทนทั้งรายการ: comment ไม่ไปติดผิดรายการ (ผู้เรียกเตือนเมื่อ comment หาย)
        for index, value in enumerate(target):
            node[index] = _sync(node[index], value)
        return node
    return node if _same(node, target) else target


def yaml_sync(text: str, data: Mapping[str, Any]) -> str:
    """คืน YAML ที่มีค่าเท่า ``data`` ทั้งเอกสาร โดยคง comment/รูปแบบของส่วนที่ค่าไม่เปลี่ยน.

    raise ``format_not_preservable``/``invalid_yaml`` ถ้ารักษารูปแบบไม่ได้ — ผู้เรียกเลือกเขียนใหม่ทั้งไฟล์เอง.
    """
    doc, chosen = _preserving_dumper(text)
    if not isinstance(doc, Mapping):
        raise _not_preservable()
    _sync(doc, data)
    try:
        return _dump(chosen, doc, text)
    except YAMLError:
        raise _invalid_value() from None


def toml_load(text: str) -> tomlkit.TOMLDocument:
    try:
        return tomlkit.parse(text)
    except TOMLKitError:
        raise _invalid("toml") from None


def toml_set(text: str, path: Sequence[str], value: Any, *, create: bool = False) -> str:
    """คืน TOML ที่ค่าที่ ``path`` เปลี่ยนเป็น ``value``; ส่วนอื่นคงเดิม."""
    doc = toml_load(text)
    if tomlkit.dumps(doc) != text:
        raise _not_preservable()
    _set_in(doc, path, value, create=create)
    try:
        return tomlkit.dumps(doc)
    except (TypeError, ValueError, TOMLKitError):
        raise _invalid_value() from None
