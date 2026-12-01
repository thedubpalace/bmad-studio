"""Config/override ของ BMAD ใน ``_bmad/custom`` (story 6-1/6-3, REQ-040/041, AD-2/5/6/10).

กฎระดับ rule ``bmad-custom`` ของ path guard — write pipeline เรียกกับ **ทุก kind และทุก op** (config, override,
text, revert, ลบ/ย้ายไป backup) ทั้งตอน preview และตรวจซ้ำตอน commit ใต้ lock:

- :func:`validate_toml` — bytes ต้องเป็น TOML ที่ ``tomllib`` (ตัวเดียวกับที่ BMAD ใช้) อ่านได้ทั้งไฟล์ รวม BOM
- :func:`classify` — **ข้อความที่ BMAD ส่งเข้า prompt ของ agent เป็น injection class เดียวกับ Epic 5**: ทุกค่า
  string ใน config/customization ถูกแทนลงคำสั่งของ skill (``communication_language``, persona, ``principles``,
  ``instruction``, ``on_complete`` …) และ ``activation_steps_prepend/append`` / ``persistent_facts`` คือคำสั่งที่
  agent รันทุกครั้งที่เริ่ม skill. การเปลี่ยนที่แตะค่า string (เพิ่ม/แก้/ลบ, ทุกระดับ, ทุกรูปการเขียน TOML —
  เทียบบนค่าที่ parse แล้ว ไม่ใช่บนข้อความ) = impact ``high`` (พิมพ์ชื่อไฟล์ยืนยัน) พร้อมคำเตือนที่บอก key;
  เปลี่ยนเฉพาะตัวเลข/boolean = ``normal``

ค่า effective อ่านผ่าน resolve script ของ BMAD เท่านั้น (AD-10) — โมดูลนี้ไม่ merge layer เอง.
"""
from __future__ import annotations

import io
import json
import re
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import tomlkit
from tomlkit.exceptions import TOMLKitError

from bmad_studio.adapters import fs
from bmad_studio.adapters.bmad import BmadScripts, BmadUnavailable
from bmad_studio.core.errors import StudioError
from bmad_studio.core.path_guard import GuardedPath
from bmad_studio.core.writes import Proposal

RULE = "bmad-custom"
CONFIG_TEAM = "_bmad/custom/config.toml"
CONFIG_USER = "_bmad/custom/config.user.toml"
CONFIG_TARGETS: Mapping[str, str] = {CONFIG_TEAM: "team", CONFIG_USER: "user"}
#: key ของ customization ที่เป็น "คำสั่งที่ agent รันตอนเริ่ม skill" — เทียบแบบไม่สนตัวพิมพ์/ตัวคั่น
ACTIVATION_KEYS = frozenset({"activationstepsprepend", "activationstepsappend", "persistentfacts"})
MAX_EDITS = 100
#: เพดานขนาดไฟล์ใน ``_bmad/custom`` (review 6-1 N5 / rework DoS): tomlkit + diff + resolver เป็นเชิงเส้นและช้า
#: (547 KB = 10 วินาที/preview) — ไฟล์จริงมีไม่กี่ร้อย byte; ตรวจก่อน parse ทุกครั้ง
MAX_CUSTOM_BYTES = 128 * 1024
MAX_VALUE_CHARS = 64 * 1024
MAX_PATH_DEPTH = 8
MAX_LISTED = 10

Issue = dict[str, Any]


def issue(code: str, error: str, **extra: Any) -> Issue:
    return {"code": code, "error": error, **extra}


# -- อ่าน TOML แบบที่ BMAD อ่าน --------------------------------------------------------------------

def parse_bytes(raw: bytes) -> tuple[dict[str, Any] | None, Issue | None]:
    """``tomllib.load`` บน bytes ตรง ๆ (เหมือน ``config_utils.load_toml``) → (dict, None) หรือ (None, issue)."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return None, issue("toml_bom", "BMAD cannot read TOML files with BOM — save as UTF-8 without BOM")
    try:
        data = tomllib.load(io.BytesIO(raw))
    except tomllib.TOMLDecodeError as exc:
        line = getattr(exc, "lineno", None)
        where = f" (line {line})" if isinstance(line, int) else ""
        detail = str(getattr(exc, "msg", "") or "")[:120]
        return None, issue("invalid_toml", f"Invalid TOML{where}: {detail}",
                           **({"line": line} if isinstance(line, int) else {}))
    except UnicodeDecodeError:
        return None, issue("invalid_toml", "File is not valid UTF-8")
    except RecursionError:
        return None, issue("invalid_toml", "TOML nesting is too deep")
    return data, None


#: Default_Ignorable_Code_Point ทั้งหมดของ Unicode (DerivedCoreProperties) — รวม variation selector (FE00–FE0F,
#: E0100–E01EF), CGJ 034F, Hangul filler 115F/1160/3164/FFA0, Khmer 17B4–17B5, Mongolian FVS 180B–180F, tag E00xx
#: + อักขระว่างที่ไม่ ignorable แต่มองไม่เห็น (braille blank 2800) — review 6-3 B2
_IGNORABLE_RANGES: tuple[tuple[int, int], ...] = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
    (0x2800, 0x2800),
)


_EMOJI_VS = frozenset({0xFE0E, 0xFE0F})
_BLANK_EXTRA = frozenset({0x1D159, 0xFFFC})


def _hidden(ch: str, previous: str = "") -> bool:
    """อักขระที่มองไม่เห็นหรือสลับทิศการแสดงผล — ซ่อนคำสั่งจากผู้ตรวจ diff ได้: Default_Ignorable_Code_Point ทุกตัว,
    Cf/Co/Cs/Cn (ยังไม่กำหนด/noncharacter), control ยกเว้น tab/ขึ้นบรรทัด, Zl/Zp, ช่องว่างที่ไม่ใช่ ASCII (Zs เช่น
    U+3000, U+2000–200A) และ U+1D159/U+FFFC. ยกเว้นเดียว: VS15/VS16 **ตัวเดียว** ต่อท้ายสัญลักษณ์ (So) — emoji เช่น 🏗️
    ที่ installer ใช้เป็น icon (variation selector ที่เรียงกันหลายตัว/ต่อท้ายตัวอักษรยังนับว่าซ่อน)."""
    if ch in "\t\n\r":
        return False
    code = ord(ch)
    if code in _EMOJI_VS and previous and unicodedata.category(previous) == "So":
        return False
    if code in _BLANK_EXTRA or any(lo <= code <= hi for lo, hi in _IGNORABLE_RANGES):
        return True
    category = unicodedata.category(ch)
    if category == "Zs":
        return ch != " "
    return category in {"Cf", "Co", "Cs", "Cc", "Cn", "Zl", "Zp"}


def _first_hidden(text: str) -> str | None:
    previous = ""
    for ch in text:
        if _hidden(ch, previous):
            return ch
        previous = ch
    return None


def hidden_characters(text: str) -> list[str]:
    """ตำแหน่ง (บรรทัด:คอลัมน์ + code point) ของอักขระที่มองไม่เห็นในข้อความทั้งไฟล์ (สูงสุด MAX_LISTED)."""
    found = []
    for line_no, line in enumerate(text.split("\n"), 1):
        previous = ""
        for col, ch in enumerate(line, 1):
            hidden, previous = _hidden(ch, previous), ch
            if hidden:
                found.append(f"{line_no}:{col} U+{ord(ch):04X}")
                if len(found) >= MAX_LISTED:
                    return found
    return found


def _hidden_in_values(data: Any, path: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], str]]:
    """(path, อักขระ) แรกที่ซ่อนอยู่ในชื่อ key หรือค่า string ทุกระดับ (รวมใน array/table ซ้อน)."""
    out: list[tuple[tuple[str, ...], str]] = []
    if isinstance(data, Mapping):
        for key, value in data.items():
            here = (*path, str(key))
            bad = _first_hidden(str(key))
            if bad:
                out.append((here, bad))
            out += _hidden_in_values(value, here)
    elif isinstance(data, list):
        for item in data:
            out += _hidden_in_values(item, path)
    elif isinstance(data, str):
        bad = _first_hidden(data)
        if bad:
            out.append((path, bad))
    return out


def too_large() -> StudioError:
    return StudioError("bmad_custom_too_large", f"File in _bmad/custom exceeds {MAX_CUSTOM_BYTES // 1024} KiB — "
                                                "edit manually or split into smaller files", 413)


def check_size(current: fs.TextDoc, payload: Mapping[str, Any]) -> None:
    """ก่อนงานแพง (tomlkit/diff/resolver): ไฟล์เดิมหรือข้อความที่ส่งมาใหญ่เกินเพดาน = 413."""
    text = payload.get("text") if isinstance(payload, Mapping) else None
    if len(current.raw) > MAX_CUSTOM_BYTES or (
            isinstance(text, str) and len(text.encode("utf-8", "surrogatepass")) > MAX_CUSTOM_BYTES):
        raise too_large()


def validate_toml(proposed: bytes) -> list[Issue]:
    """file validator ของ rule ``bmad-custom`` (ทุก kind รวม revert/text): TOML ที่ BMAD อ่านได้ และไม่มีอักขระที่
    มองไม่เห็น/สลับทิศ (review 6-3: ข้อความที่ agent อ่านต้องเห็นครบใน diff ก่อนยืนยัน)."""
    if len(proposed) > MAX_CUSTOM_BYTES:  # ทุก kind รวม text/revert — ก่อน parse
        return [issue("bmad_custom_too_large", f"File in _bmad/custom exceeds {MAX_CUSTOM_BYTES // 1024} KiB")]
    data, problem = parse_bytes(proposed)
    if problem:
        return [problem]
    hidden = hidden_characters(proposed.decode("utf-8"))
    # escape ใน TOML ("​", "\u0007") ไม่ปรากฏเป็นอักขระดิบในไฟล์ แต่ค่าที่ BMAD ส่งให้ agent มี — ตรวจค่าที่ parse แล้วด้วย
    hidden += [f"{dotted(path)} U+{ord(ch):04X}" for path, ch in _hidden_in_values(data or {})][:MAX_LISTED]
    issues = path_issues(data or {})
    if hidden:
        issues.insert(0, issue("hidden_characters", "Contains invisible or bidirectional control characters (e.g. zero-width, bidi, tag) "
                                                    "— diff reviewers cannot see the actual text; remove them before saving", keys=hidden))
    return issues


# -- leaf ของ TOML + การจัดชั้น impact --------------------------------------------------------------

def leaves(data: Any, prefix: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    """table → ลงไปทีละ key; ค่าอื่น (รวม array) เป็น leaf ทั้งก้อน."""
    if isinstance(data, Mapping):
        out: dict[tuple[str, ...], Any] = {}
        for key, value in data.items():
            out.update(leaves(value, (*prefix, str(key))))
        if not data and prefix:
            out[prefix] = {}
        return out
    return {prefix: data}


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.casefold())


def dotted(path: Sequence[str]) -> str:
    return ".".join(path)


def changed_paths(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[tuple[str, ...]]:
    a, b = leaves(old), leaves(new)
    return sorted(p for p in set(a) | set(b) if a.get(p, _MISSING) != b.get(p, _MISSING)
                  or type(a.get(p, _MISSING)) is not type(b.get(p, _MISSING)))


_MISSING = object()
#: บรรทัดที่แก้ได้แบบ normal (review 6-1 B1 — fail closed): ``<เยื้อง><bare/dotted key><=><literal ตัวเลข/boolean><ท้าย>``
#: ทั้งบรรทัด; ส่วนอื่นนอก literal (เยื้อง, key, ช่องว่าง, comment ท้ายบรรทัด) ต้องเหมือนเดิมทุกตัวอักษร. quoted key,
#: inline table/array, string และ comment ทั้งบรรทัดไม่ match = ไม่ใช่ normal
_BARE_KEY = r"[A-Za-z0-9_-]+(?:[ \t]*\.[ \t]*[A-Za-z0-9_-]+)*"
_LITERAL = (r"(?:true|false|[+-]?(?:inf|nan|0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+"
            r"|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?))")
_VALUE_LINE = re.compile(rf"(?P<head>[ \t]*{_BARE_KEY}[ \t]*=[ \t]*)(?P<lit>{_LITERAL})(?P<tail>[ \t]*(?:#.*)?)")


def _scalar_class(value: Any) -> str | None:
    """ชนิดที่เปลี่ยนได้แบบ normal: boolean หรือตัวเลข (int/float). ชนิดอื่น (string, table, array, วันเวลา) = None."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    return None


def _lines(raw: bytes) -> list[str]:
    return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _only_value_literals_differ(old_raw: bytes, new_raw: bytes) -> bool:
    """ทุกบรรทัดเหมือนเดิม ยกเว้นบรรทัด ``key = <literal>`` ที่ต่างเฉพาะ literal (comment ท้ายบรรทัดเหมือนเดิม)."""
    old_lines, new_lines = _lines(old_raw), _lines(new_raw)
    if len(old_lines) != len(new_lines):
        return False
    for a, b in zip(old_lines, new_lines):
        if a == b:
            continue
        ma, mb = _VALUE_LINE.fullmatch(a), _VALUE_LINE.fullmatch(b)
        if not ma or not mb or ma["head"] != mb["head"] or ma["tail"] != mb["tail"]:
            return False
    return True


def _numbers_only_change(old_raw: bytes, new_raw: bytes, old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    """normal ได้ก็ต่อเมื่อ (fail closed — ทุกข้อ): ชุด key เท่าเดิมทุกชั้น, ทุกค่าที่ต่างเป็น boolean/ตัวเลขชนิดเดิม
    ทั้งสองฝั่ง, comment ทั้งไฟล์เหมือนเดิม และทุกบรรทัดที่ต่างเป็นบรรทัด ``key = literal`` ที่ต่างเฉพาะ literal."""
    if comments("\n".join(_lines(old_raw))) != comments("\n".join(_lines(new_raw))):
        return False
    if not _only_value_literals_differ(old_raw, new_raw):
        return False
    a, b = leaves(old), leaves(new)
    if set(a) != set(b):
        return False
    for path in a:
        if a[path] == b[path] and type(a[path]) is type(b[path]):
            continue
        kind = _scalar_class(a[path])
        if kind is None or kind != _scalar_class(b[path]):
            return False
    return True


def classify(rel: str, current: bytes | None, proposed: bytes | None) -> tuple[str, list[Issue]]:
    """impact + คำเตือนของการเปลี่ยน ``current`` → ``proposed`` (``None`` = ไม่มีไฟล์) ใน ``_bmad/custom``.

    **fail closed**: ``normal`` เฉพาะการเปลี่ยนค่าตัวเลข/boolean ที่มีอยู่แล้ว (ดู :func:`_numbers_only_change`).
    อย่างอื่นทั้งหมด = ``high`` — ค่า string, ชื่อ key/table (BMAD ส่ง JSON ทั้งก้อนรวมชื่อ key ให้ agent), เพิ่ม/ลบ key,
    เปลี่ยนชนิด (เช่น ``principles = false`` ทับข้อความของ installer/skill ตอน merge), comment (agent อ่านไฟล์ดิบเมื่อ
    script ล้ม), สร้าง/ลบไฟล์ และไฟล์ที่ parse ไม่ได้.
    """
    if any(raw is not None and len(raw) > MAX_CUSTOM_BYTES for raw in (current, proposed)):
        return "high", [issue("bmad_custom_too_large", "File exceeds size limit — treated as a full prompt-text change")]
    parsed: list[dict[str, Any]] = []
    for raw in (current, proposed):
        if raw is None:
            parsed.append({})
            continue
        data, problem = parse_bytes(raw)
        if problem is not None:
            return "high", [issue("prompt_text_change", "File could not be parsed as TOML — treated as a change to text passed to agents")]
        parsed.append(data)
    old, new = parsed
    if current is not None and proposed is not None and _numbers_only_change(current, proposed, old, new):
        return "normal", []
    changed = changed_paths(old, new)
    activation = [p for p in changed if any(_norm_key(k) in ACTIVATION_KEYS for k in p)]
    shown = lambda ps: [dotted(p) for p in ps[:MAX_LISTED]]  # noqa: E731
    warnings: list[Issue] = []
    if activation:
        warnings.append(issue(
            "override_activation_change",
            "Modifies instructions run by the agent on every skill activation (activation_steps / persistent_facts) — "
            "review every line in the diff and type the filename to confirm",
            keys=shown(activation)))
    rest = [p for p in changed if p not in activation]
    warnings.append(issue(
        "prompt_text_change",
        "Modifies text, keys, value types, or comments in config/override that BMAD passes to agents "
        "— verify there are no unintended instructions before confirming", keys=shown(rest)))
    return "high", warnings


# -- path ที่ BMAD โหลด (review 6-3 B1 — allowlist ไม่ใช่ denylist) ---------------------------------------------

#: placeholder ที่ขึ้นต้น path ได้ — ทุกตัวชี้ในโฟลเดอร์ veda/skill (BMAD แทนค่าเป็น path ใต้ project root)
ROOT_PLACEHOLDERS = frozenset({"project-root", "skill-root", "planning_artifacts", "implementation_artifacts",
                               "output_folder", "project_knowledge"})
#: placeholder กลาง path ที่ BMAD แทนด้วย "ชื่อ" (ไม่ใช่ path) — ค่าของ key ที่ชื่อลงท้าย ``name`` ถูกตรวจด้วยกฎชื่อด้วย
#: (``project_name = "../.."`` ใน config = error) — ``spec_file`` เป็น path จึงไม่อยู่ในรายการ (rework review)
NAME_PLACEHOLDERS = frozenset({"project_name", "date", "topic_slug", "slug", "research_type"})
#: key ที่ค่าเป็น path/ชื่อไฟล์ — ตรวจเมื่อค่า "หน้าตาเป็น path" (มี / \ ~ % $ .. หรือไดรฟ์) เพื่อไม่ชน template ข้อความ
_PATH_KEY = re.compile(r"(paths?|dirs?|folders?|templates?|files?|filenames?|patterns?|artifacts|knowledge|examples|"
                       r"theme|methods|name|names|location)$")
#: อักษรที่หน้าตาเหมือน ``f``/``i``/``l``/``e`` และ ``:`` (หลัง NFKC + casefold) — retro epic-6 A4: ตรวจ ``file:``
#: แบบทั้ง class ไม่ใช่เฉพาะตัวอย่าง (LLM ที่อ่าน persistent_facts อาจตีความ ``fіle:`` ว่าเป็นไฟล์ได้เหมือนกัน)
_PREFIX_FOLD = str.maketrans({
    "ſ": "f", "ƒ": "f", "ꬵ": "f", "ẝ": "f", "ẜ": "f", "ϝ": "f",  # f
    "і": "i", "ι": "i", "ı": "i", "ɩ": "i", "ӏ": "l", "ǀ": "l", "ⅰ": "i", "ɪ": "i", "ꙇ": "i", "ἰ": "i",  # i / l
    "ⅼ": "l", "ℓ": "l", "ɫ": "l", "ɭ": "l", "ł": "l", "|": "l", "ǁ": "l", "1": "l",  # l
    "е": "e", "ε": "e", "ҽ": "e", "ꬲ": "e", "ℯ": "e", "ɛ": "e", "ɘ": "e", "ә": "e", "ё": "e", "є": "e",  # e
    "꞉": ":", "∶": ":", "˸": ":", "։": ":", "׃": ":", "︰": ":", "⁚": ":", "ː": ":", "ꓽ": ":",
    "܃": ":", "܄": ":", "᛬": ":", "︓": ":", "﹕": ":", "：": ":",
    # review lens 2 B8 (epic 7): small caps/IPA/Cyrillic เพิ่ม + โคลอนคล้ายของอักษรอื่น
    "ꜰ": "f", "ᵮ": "f", "ғ": "f", "ᴉ": "i", "!": "i", "¡": "i", "ʟ": "l", "ᴇ": "e", "ə": "e",
    "ः": ":", "፡": ":", "⁝": ":", "᠃": ":", "᠉": ":", "༔": ":", "⦂": ":", "⁏": ":",
})
#: ตัวห่อที่อาจอยู่หน้า prefix (``"file:``, ``(file:``, ``- file:``) — ข้ามก่อนตรวจ ไม่นับในหน้าต่าง 64 ตัว
_PREFIX_WRAPPERS = frozenset("\"'`([{<*-_~>«‹“‘„")
_PRE_NFKC = str.maketrans({"ſ": "f", "ẛ": "f"})
_FACT_SKELETON = re.compile(r"\s*f\s*[il]\s*[il]\s*e\s*(?::|%3a|&#0*58;|&#x0*3a;|&colon;)")  # I/l/1/| หน้าตาเหมือนกันในหลายฟอนต์


def file_prefix_rest(value: str) -> str | None:
    """ส่วนหลัง prefix ``file:`` (None = ไม่ใช่) — ตรวจบน skeleton: NFKD, ตัดอักขระซ่อน/combining mark,
    แทนอักษรคล้าย (Cyrillic/Greek/อักษรคล้าย ``:``), casefold; ยอมช่องว่างหน้า/ระหว่างตัวอักษร/ก่อน ``:``
    (``file :``, ``ｆｉｌｅ：``, ``fіle:``, ``F​ILE:``). ผลที่คืนเป็นข้อความเดิมหลัง NFKC (ส่วน path)."""
    # ``ſ`` (long s) หน้าตาเหมือน f แต่ NFKC เป็น s — แทนก่อน normalize (ส่วน path ที่คืนไม่สนตัวอักษรนี้)
    norm = unicodedata.normalize("NFKC", value.translate(_PRE_NFKC))
    skeleton: list[str] = []
    origin: list[int] = []
    previous = ""
    start = 0
    # ช่องว่าง/อักขระซ่อน/ตัวห่อด้านหน้าไม่จำกัดจำนวน (63 ช่องว่างเคยดันให้ prefix หลุดหน้าต่าง — review lens 2 B8)
    while start < len(norm) and (norm[start].isspace() or _hidden(norm[start]) or norm[start] in _PREFIX_WRAPPERS):
        start += 1
    for index in range(start, min(len(norm), start + 64)):
        ch = norm[index]
        hidden, previous = _hidden(ch, previous), ch
        if hidden:
            continue
        for part in unicodedata.normalize("NFKD", ch):
            if unicodedata.category(part) in {"Mn", "Me"}:
                continue
            for out in part.translate(_PREFIX_FOLD).casefold().translate(_PREFIX_FOLD):
                skeleton.append(out)
                origin.append(index)
        if len(skeleton) > 48:
            break
    match = _FACT_SKELETON.match("".join(skeleton))
    if not match:
        return None
    return norm[origin[match.end() - 1] + 1:]
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]|CONIN\$|CONOUT\$)", re.IGNORECASE)
_PATHISH = re.compile(r"[/\\~%$]|\.\.|^[A-Za-z]:")


def _segment_char_ok(ch: str) -> bool:
    if ch.isascii():
        return ch.isalnum() or ch in "._-*?"
    return unicodedata.category(ch)[0] in "LMN"  # ชื่อภาษาไทยมีสระ/วรรณยุกต์ (Mn)


def _path_problem(raw: str) -> str | None:
    """เหตุผลที่ path ไม่ผ่าน (None = ผ่าน): หลัง NFKC ต้องเป็น path สัมพัทธ์ หรือ ``{root-placeholder}/<สัมพัทธ์>``;
    ห้าม ``~ % $``, ไดรฟ์, absolute, UNC, ``..``/``.``, ส่วนที่ลงท้ายด้วยจุด/ช่องว่าง, ชื่ออุปกรณ์ (CON, NUL …),
    placeholder ที่ไม่รู้จัก."""
    value = unicodedata.normalize("NFKC", raw).strip().replace("\\", "/")
    if not value:
        return None
    parts = value.split("/")
    first = _PLACEHOLDER.fullmatch(parts[0])
    if first and first.group(1).lower() in ROOT_PLACEHOLDERS:
        parts = parts[1:]  # placeholder ชื่อ (เช่น {slug}) ตรวจเป็นชื่อส่วนหนึ่งด้านล่าง
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        return "absolute"
    for index, part in enumerate(parts):
        if part in ("", ".", ".."):
            if part == "" and index == len(parts) - 1:
                continue  # "/" ท้าย path
            return "dot_segment"
        if part[-1] in ". " or part[0] == " ":
            return "trailing_dot_space"
        for name in _PLACEHOLDER.findall(part):
            if name.lower() not in NAME_PLACEHOLDERS:
                return "placeholder"
        stripped = _PLACEHOLDER.sub("x", part)
        if _DEVICE.fullmatch(stripped.split(".")[0]):
            return "device_name"
        if any(not _segment_char_ok(ch) for ch in stripped):
            return "character"
    return None


def _strings(value: Any, path: tuple[str, ...]) -> list[tuple[tuple[str, ...], str]]:
    """ทุก string ใต้ค่า (ลงไปใน list และ table ใน list — array of tables) พร้อม path ของ key ที่ถือไว้."""
    if isinstance(value, str):
        return [(path, value)]
    if isinstance(value, Mapping):
        out: list[tuple[tuple[str, ...], str]] = []
        for key, inner in value.items():
            out += _strings(inner, (*path, str(key)))
        return out
    if isinstance(value, list):
        return [pair for item in value for pair in _strings(item, path)]
    return []


def path_values(data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(ตำแหน่ง, path) ทุกค่าที่ BMAD อาจโหลดเป็นไฟล์/โฟลเดอร์ (rework review — ทั้ง class):

    - **ทุก** string ที่ขึ้นต้น ``file:`` ตาม :func:`file_prefix_rest` (ไม่สนตัวพิมพ์/อักษรคล้าย/ช่องว่าง/อักขระซ่อน)
      ใน key ใดก็ได้ ทุกระดับ
      รวม array และ array of tables (``review_guidance``, ``doc_standards``, ``style_guide``, ``pack`` …)
    - string ของ key ชื่อแบบ path/ชื่อไฟล์ (:data:`_PATH_KEY`) ที่หน้าตาเป็น path
    """
    out: list[tuple[str, str]] = []
    for path, item in _strings(data, ()):
        norm = unicodedata.normalize("NFKC", item).lstrip()
        rest = file_prefix_rest(item)
        if rest is not None:
            out.append((dotted(path), rest))
            continue
        key = _norm_key(path[-1]) if path else ""
        if _PATH_KEY.search(key) and _PATHISH.search(norm):
            out.append((dotted(path), item))
    return out


def path_issues(data: Mapping[str, Any]) -> list[Issue]:
    bad = [f"{where}: {value.strip()[:80]}" for where, value in path_values(data) if _path_problem(value)]
    if not bad:
        return []
    return [issue("path_outside_root", "Paths loaded by BMAD must be relative to veda or start with {project-root}/ "
                                       "(no ~, %, $, .., absolute/drive paths, or unknown placeholders)", keys=bad[:MAX_LISTED])]


def impact_rules() -> dict[str, Callable[[str, bytes | None, bytes | None], tuple[str, list[Issue]]]]:
    return {RULE: classify}


# -- แก้ TOML ทีละค่า (AD-6) ------------------------------------------------------------------------

def _key_path(raw: Any) -> list[str]:
    if (not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PATH_DEPTH
            or not all(isinstance(k, str) and 0 < len(k) <= 128 for k in raw)):
        raise StudioError("invalid_request", "Key path must be a list of 1–8 key names", 422)
    return raw


def _plain_value(value: Any, depth: int = 0) -> Any:
    """ค่าที่ฟอร์มส่งได้: string/ตัวเลข/boolean และ array ของค่าเหล่านั้น (table ใช้โหมดข้อความ)."""
    if isinstance(value, bool) or isinstance(value, int) and not isinstance(value, bool):
        if isinstance(value, int) and not isinstance(value, bool) and not -(2 ** 63) <= value < 2 ** 63:
            raise StudioError("invalid_value", "Integer is out of range for TOML", 422)
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise StudioError("invalid_value", "Numeric value cannot be saved", 422)
        return value
    if isinstance(value, str):
        if len(value) > MAX_VALUE_CHARS:
            raise StudioError("invalid_value", "Text value is too long", 422)
        return value
    if isinstance(value, list) and depth == 0 and len(value) <= 200:
        return [_plain_value(v, 1) for v in value]
    raise StudioError("invalid_value", "Value cannot be saved in form mode — use raw TOML editor instead", 422)


def path_key(path: Sequence[str]) -> str:
    """id ของคีย์ที่ไม่ชนกัน (ชื่อ key ใน TOML มีจุดได้ — ``"a.b"`` ≠ ``a.b``)."""
    return json.dumps(list(path), ensure_ascii=False)


def _container(doc: Any, path: Sequence[str], *, create: bool) -> Any:
    node = doc
    for index, key in enumerate(path):
        if key not in node:
            if not create:
                return None
            node[key] = tomlkit.table(is_super_table=index == 0 and len(path) > 1)
        node = node[key]
        if not isinstance(node, Mapping):
            raise StudioError("invalid_value", f"Key {key} is not a table — edit in raw TOML mode", 422)
    return node


def _prune(doc: Any, path: Sequence[str]) -> None:
    """ลบ table แม่ที่ว่างหลัง unset (ไม่ทิ้ง ``[core]`` เปล่าไว้เป็นแถวผี)."""
    for depth in range(len(path), 0, -1):
        parent = _container(doc, path[:depth - 1], create=False) if depth > 1 else doc
        if parent is None:
            return
        node = parent.get(path[depth - 1])
        if isinstance(node, Mapping) and len(node) == 0:
            del parent[path[depth - 1]]
        else:
            return


def apply_edits(text: str, sets: Sequence[Mapping[str, Any]], unsets: Sequence[Any]) -> str:
    """TOML ใหม่ที่ตั้งค่า ``sets`` และลบ ``unsets``; ส่วนอื่นคงรูป (tomlkit)."""
    if len(sets) + len(unsets) > MAX_EDITS:
        raise StudioError("invalid_request", "Cannot edit more than 100 values at once", 422)
    try:
        doc = tomlkit.parse(text)
    except (TOMLKitError, RecursionError):
        raise StudioError("invalid_toml", "Existing file is not valid TOML — edit in raw TOML mode", 422) from None
    for item in sets:
        if not isinstance(item, Mapping) or set(item) - {"path", "value"} or "value" not in item:
            raise StudioError("invalid_request", "Each set entry must be {path, value}", 422)
        path = _key_path(item.get("path"))
        value = _plain_value(item["value"])
        parent = _container(doc, path[:-1], create=True)
        existing = parent.get(path[-1])
        if isinstance(existing, Mapping) or (isinstance(existing, list) and any(isinstance(v, Mapping) for v in existing)):
            # ฟอร์มทับ table / array ของ table ทั้งก้อนไม่ได้ (ลบค่าซ้อนเงียบ ๆ)
            raise StudioError("invalid_value", f"Key {path[-1]} is a table — edit in raw TOML mode", 422)
        try:
            parent[path[-1]] = value
        except (TypeError, ValueError, TOMLKitError):
            raise StudioError("invalid_value", "Value cannot be serialized to TOML", 422) from None
    for raw in unsets:
        path = _key_path(raw)
        parent = _container(doc, path[:-1], create=False)
        if parent is not None and path[-1] in parent:
            del parent[path[-1]]
            _prune(doc, path[:-1])
    try:
        return tomlkit.dumps(doc)
    except (TypeError, ValueError, TOMLKitError):
        raise StudioError("invalid_value", "Value cannot be serialized to TOML", 422) from None


_QUOTES = frozenset({'"', "'"})


def comments(text: str) -> list[str]:
    """comment ทุกตัว (ทั้งบรรทัดเต็มและท้ายบรรทัด) — ข้าม ``#`` ที่อยู่ใน string บรรทัดเดียว (หยาบ ๆ)."""
    out = []
    for line in text.split("\n"):
        quote: str | None = None
        escaped = False
        for index, ch in enumerate(line):
            if quote:
                if escaped:
                    escaped = False
                elif ch == "\\" and quote == '"':
                    escaped = True
                elif ch == quote:
                    quote = None
            elif ch in _QUOTES:
                quote = ch
            elif ch == "#":
                out.append(line[index:].strip())
                break
    return out


def proposed_text(current: fs.TextDoc, payload: Mapping[str, Any]) -> tuple[str, list[Issue]]:
    """โหมดฟอร์ม (``set``/``unset``) หรือโหมดข้อความ (``text``) → text ใหม่ (LF) + คำเตือน AD-6."""
    keys = set(payload) - {"acknowledged"}
    if "text" in keys:
        if keys != {"text"} or not isinstance(payload["text"], str):
            raise StudioError("invalid_request", "Raw text mode only accepts payload.text", 422)
        text = payload["text"]
        if len(text) > fs.MAX_BYTES:
            raise StudioError("file_too_large", "File is too large to edit in bmad-studio", 413)
        new_text = fs.to_lf(text)
        lost = sum((Counter(comments(current.text)) - Counter(comments(new_text))).values())
        # โหมดข้อความก็เตือน comment ที่หาย (AD-6, review 6-1 N4)
        return new_text, ([issue("comments_dropped", f"{lost} existing comment(s) will be removed — review the diff before saving")]
                          if lost > 0 else [])
    if not keys or keys - {"set", "unset"}:
        raise StudioError("invalid_request", "Provide payload.set/unset or payload.text", 422)
    sets, unsets = payload.get("set", []), payload.get("unset", [])
    if not isinstance(sets, list) or not isinstance(unsets, list):
        raise StudioError("invalid_request", "set and unset must be lists", 422)
    text = apply_edits(current.text, sets, unsets)
    warnings: list[Issue] = []
    lost = sum((Counter(comments(current.text)) - Counter(comments(text))).values())
    if lost > 0:
        warnings.append(issue("comments_dropped", f"{lost} existing comment(s) will be removed — review the diff before saving"))
    return text, warnings


def encode_for_bmad(current: fs.TextDoc, text: str) -> tuple[bytes, list[Issue]]:
    """bytes ที่จะเขียน: EOL เดิม (AD-6) แต่ **ไม่มี BOM** — BMAD (tomllib) อ่าน TOML ที่มี BOM ไม่ได้."""
    if not current.exists:
        return text.encode("utf-8"), []
    if current.bom or current.encoding != "utf-8":
        stripped = fs.TextDoc(raw=current.raw[len(current.bom):].decode(current.encoding).encode("utf-8"),
                              text=current.text, encoding="utf-8", bom=b"", eol=current.eol, exists=True)
        return stripped.encode(text), [issue("bom_removed", "Original file had a BOM unsupported by BMAD — will be saved as UTF-8 without BOM")]
    return current.encode(text), []


# -- ค่า effective ผ่าน script (AD-10) -------------------------------------------------------------

def _unavailable(exc: BmadUnavailable) -> Issue:
    return issue(exc.code, exc.message_th, reason=exc.reason)


def rows(base: Mapping[str, Any], team: Mapping[str, Any], user: Mapping[str, Any],
         effective: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """แถวต่อคีย์ (leaf) จาก base/team/user/effective — ไม่คำนวณ merge: effective มาจาก script."""
    maps = [leaves(base), leaves(team), leaves(user), leaves(effective or {})]
    keys = sorted(set().union(*maps))
    out = []
    for path in keys:
        values = [m.get(path, _MISSING) for m in maps]
        out.append({"key": dotted(path), "id": path_key(path), "path": list(path),
                    **{name: (None if v is _MISSING else v) for name, v in zip(("base", "team", "user", "effective"), values)},
                    "has": {name: v is not _MISSING for name, v in zip(("base", "team", "user", "effective"), values)}})
    return out


def _layer(paths_root: Any, rel: str) -> dict[str, Any]:
    path = paths_root / rel
    try:
        raw = fs.read_bytes(path)
        doc = fs.decode(raw) if raw is not None else None
    except (StudioError, OSError):
        return {"exists": True, "text": None, "sha256": None, "values": {},
                "issue": issue("file_unreadable", "Cannot read file")}
    if raw is None or doc is None:
        return {"exists": False, "text": "", "sha256": None, "values": {}, "issue": None}
    data, problem = parse_bytes(raw)
    return {"exists": True, "text": doc.text, "sha256": doc.sha256, "values": data or {}, "issue": problem}


def config_view(scripts: BmadScripts) -> dict[str, Any]:
    """มุมมองของ ``/bmad/config``: base (installer, อ่านอย่างเดียว) → team/user (แก้ได้) → effective."""
    root = scripts.paths.root
    team, user = _layer(root, CONFIG_TEAM), _layer(root, CONFIG_USER)
    issues: list[Issue] = []
    base: dict[str, Any] | None
    try:
        with scripts.mirror(installer_only=True) as mirror:
            base = scripts.resolve_config_at(mirror)
    except BmadUnavailable as exc:
        base = None
        issues.append(_unavailable(exc))
    try:
        effective: dict[str, Any] | None = scripts.resolve_config()
    except BmadUnavailable as exc:
        effective = None
        if not any(i.get("reason") == exc.reason for i in issues):
            issues.append(_unavailable(exc))
    return {
        "layers": {"team": {k: v for k, v in team.items() if k != "values"},
                   "user": {k: v for k, v in user.items() if k != "values"}},
        "targets": {"team": CONFIG_TEAM, "user": CONFIG_USER},
        "rows": rows(base or {}, team["values"], user["values"], effective),
        "baseAvailable": base is not None,
        "effectiveAvailable": effective is not None,
        "issues": issues,
    }


MAX_VIEW_CHANGES = 200


def effective_view(before: Mapping[str, Any] | None, after: Mapping[str, Any]) -> dict[str, Any]:
    """``view`` ของ preview: คีย์ที่ค่าที่ใช้จริง (บนเครื่องนี้) เปลี่ยน — ``before`` = None คือไม่รู้ค่าก่อนแก้."""
    if before is None:
        return {"changed": [], "changedTotal": 0, "beforeAvailable": False}
    now = leaves(after)
    changed = [{"key": dotted(p), "id": path_key(p), "path": list(p), "value": now.get(p), "removed": p not in now}
               for p in changed_paths(before, after)]
    return {"changed": changed[:MAX_VIEW_CHANGES], "changedTotal": len(changed), "beforeAvailable": True}


def _resolve_issue(exc: BmadUnavailable) -> Issue:
    if exc.reason == "script_failed":
        return issue("bmad_resolve_failed", "BMAD failed to parse the updated config (resolve script failed) — check keyed arrays and value types",
                     reason=exc.reason)
    return issue(exc.code, "Cannot validate with BMAD resolve script — cannot save: " + exc.message_th, reason=exc.reason)


def resolve_issues(scripts: BmadScripts, rel: str, proposed: bytes) -> list[Issue]:
    """path validator ของ rule ``bmad-custom`` (ทุก kind, preview และ commit ใต้ lock): ไฟล์ config ต้องให้
    ``resolve_config.py`` รันผ่านบน mirror ที่ใส่ bytes นี้ — ใช้ script ไม่ได้ = ปฏิเสธ (fail closed)."""
    if rel.lower() not in CONFIG_TARGETS:
        return []
    try:
        # ตัวสะกดมาตรฐาน (CONFIG.toml → config.toml) — mirror แทนไฟล์ที่ BMAD อ่านจริง (review 6-1 N2)
        scripts.resolve_config_with(rel.lower(), proposed)
    except BmadUnavailable as exc:
        return [_resolve_issue(exc)]
    return []


def path_validators(scripts: BmadScripts) -> dict[str, Callable[[str, bytes], list[Issue]]]:
    return {RULE: lambda rel, proposed: resolve_issues(scripts, rel, proposed)}


class ConfigKind:
    """``ChangeRequest{kind: "config", target: _bmad/custom/config(.user).toml, payload: {set, unset} | {text}}``.

    ความถูกต้องกับ BMAD ตรวจที่ :func:`resolve_issues` (ทุก kind, ซ้ำตอน commit); kind นี้คำนวณเฉพาะ ``view``.
    """

    name = "config"
    rules = frozenset({RULE})
    check_whitespace = True

    def __init__(self, scripts: BmadScripts) -> None:
        self.scripts = scripts

    @staticmethod
    def check_target(target: GuardedPath) -> None:
        """ตัวสะกดตรงเท่านั้น — ``CONFIG.toml`` เปิดไฟล์เดียวกันบน NTFS แต่ไม่ใช่ชื่อที่ BMAD อ่าน."""
        if target.rel not in CONFIG_TARGETS:
            raise StudioError("path_forbidden", "config kind can only write _bmad/custom/config.toml and config.user.toml",
                              403, {"reason": "kind_target"})

    def propose(self, target: GuardedPath, current: fs.TextDoc, payload: Mapping[str, Any]) -> Proposal:
        self.check_target(target)
        check_size(current, payload)
        text, warnings = proposed_text(current, payload)
        proposed, encode_warnings = encode_for_bmad(current, text)
        view: dict[str, Any] | None = None
        if not validate_toml(proposed):
            try:
                after = self.scripts.resolve_config_with(target.rel, proposed)
                view = effective_view(self._effective_now(), after)
            except BmadUnavailable:
                view = None  # error มาจาก path validator ของ pipeline
        return Proposal(proposed, warnings + encode_warnings, [], view=view)

    def _effective_now(self) -> dict[str, Any] | None:
        try:
            return self.scripts.resolve_config()
        except BmadUnavailable:
            return None


__all__ = ["ACTIVATION_KEYS", "CONFIG_TARGETS", "ConfigKind", "RULE", "apply_edits", "classify", "comments",
           "config_view", "impact_rules", "leaves", "parse_bytes", "path_key", "path_validators", "proposed_text",
           "resolve_issues", "rows", "validate_toml"]
