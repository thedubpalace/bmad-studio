"""ไฟล์ agent ของ Veda (``.claude/agents/*.md``) — อ่าน, ตรวจ และ validator เดียวของทุกทางเขียน (Epic 7, AD-14).

- :func:`parse` แยก frontmatter/body โดยเก็บ bytes เดิม (``render(parse(raw)) == raw``) และตรวจ frontmatter แบบ
  allowlist: บรรทัด ``key: value`` ของ key ที่รู้จักเท่านั้น, ค่าแบบ plain scalar ที่ไม่มีตัวกำกับของ YAML, ไม่มี key ซ้ำ —
  แล้ว parse ซ้ำด้วย ruamel (safe) ต้องได้ dict เดียวกัน (กัน anchor/alias/tag/block scalar/BOM/``---`` ซ้อน)
- :func:`validate_change` คือ validator ตัวเดียวของ rule ``agent`` ทุก kind/op (สร้าง/แก้/ข้อเสนอ guard/ลบ/revert)
  ซึ่ง pipeline รันทั้งตอน preview และซ้ำตอน commit ใต้ lock
- description/body เป็น **ข้อมูล** — แอปไม่ส่งเป็นคำสั่งที่ไหน (AD-9)
"""
from __future__ import annotations

import os
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bmad_studio.adapters import fs
from bmad_studio.core import config_model as cfg
from bmad_studio.core.errors import StudioError
from bmad_studio.core.paths import VedaPaths

Issue = dict[str, Any]

RULE = "agent"
BACKUP_RULE = "agent-backup"
MAX_AGENT_BYTES = 256 * 1024
MAX_DESCRIPTION = 1024
MAX_NAME = 64
MAX_LISTED = 20
NAME_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", re.ASCII)
FIELDS = ("name", "description", "tools", "model")
REQUIRED = ("name", "description")
#: model ที่ Claude Code รับเป็น alias — ชื่อเต็มของ model ไม่รับผ่านแอป (allowlist)
MODELS = ("sonnet", "opus", "haiku", "inherit")
#: tool ที่ agent ของ Veda ใช้ได้ (allowlist) — MCP tool (``mcp__…``) ไม่รับผ่านแอป
TOOLS = ("Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "Bash", "PowerShell", "WebFetch", "WebSearch",
         "AskUserQuestion", "Skill", "ToolSearch", "NotebookEdit", "PushNotification", "RemoteTrigger", "TodoWrite",
         "Agent", "Task", "Monitor")
_BOM = "﻿"
_EOL = re.compile(r"\r\n|\n|\r")
_FM_LINE = re.compile(r"([a-z][a-z0-9_-]*):(?: (.*))?", re.ASCII)
#: ตัวกำกับของ YAML ที่ขึ้นต้น plain scalar ไม่ได้ (หรือเปลี่ยนความหมาย) — ค่าที่ขึ้นต้นด้วยตัวเหล่านี้ไม่รับ
_YAML_LEAD = set("-?:,[]{}#&*!|>'\"%@`")


# -- folding (ใช้ตรวจเท่านั้น ไม่ใช่ข้อความที่แสดง/เขียน) -------------------------------------------------

def _confusables() -> dict[int, str]:
    from bmad_studio.core.claude_md import _CONFUSABLES

    table = dict(_CONFUSABLES)
    table.update(cfg._PREFIX_FOLD)
    table.update(str.maketrans({"ӏ": "l", "ǀ": "l", "ℓ": "l", "ɑ": "a", "ԛ": "q", "ɡ": "g", "һ": "h", "ո": "n",
                                "ց": "g", "ԝ": "w", "ꮃ": "w", "ɾ": "r", "г": "r", "ᴦ": "r", "ʀ": "r", "ⲣ": "p",
                                "ρ": "p", "κ": "k", "ν": "v", "ѵ": "v", "ʏ": "y", "ү": "y", "ʋ": "u", "ս": "u",
                                "ꞇ": "t", "ʂ": "s", "ꜱ": "s", "ɗ": "d", "ɒ": "a", "ӑ": "a", "ӓ": "a"}))
    return table


_FOLD = _confusables()


def skeleton(text: str) -> str:
    """ข้อความสำหรับตรวจ: ``ſ``→f, NFKC, ตัดอักขระซ่อน (:func:`config_model._hidden`) และ combining mark,
    แทนอักษรคล้ายละติน (Cyrillic/Greek/IPA/อักษรคล้าย ``:``), casefold. ตัวเลข/สัญลักษณ์คงไว้."""
    norm = unicodedata.normalize("NFKC", text.translate(cfg._PRE_NFKC))
    out: list[str] = []
    previous = ""
    for ch in norm:
        hidden, previous = cfg._hidden(ch, previous), ch
        if hidden:
            continue
        for part in unicodedata.normalize("NFKD", ch):
            if unicodedata.category(part) in {"Mn", "Me"}:
                continue
            out.append(part.translate(_FOLD).casefold().translate(_FOLD))
    return "".join(out)


def _letters(text: str) -> str:
    """skeleton ที่ตัดทุกอย่างที่ไม่ใช่ตัวอักษร/ตัวเลข — ``plan_ready``, ``p l a n-ready`` → ``planready``."""
    return "".join(ch for ch in skeleton(text) if ch.isalnum())


def _gap(word: str) -> str:
    """regex ของคำบน skeleton ที่ยอมตัวคั่นที่ไม่ใช่ตัวอักษรระหว่างทุกตัว; ``i``/``l`` แทนกันได้ (I/l/1/| หน้าตาเหมือน)."""
    parts = []
    for ch in word:
        parts.append("[il1|]" if ch in "il" else "[o0]" if ch == "o" else re.escape(ch))
    return r"[\W_]*".join(parts)


#: gate ที่ล็อก (AD-14): แก้/ลบ/ผ่อน guard ไม่ได้เลยผ่านแอป — ``requirementsApproval`` ด้วย (REQ-047)
LOCKED_FLAG = re.compile("|".join([
    _gap("requirement") + r"(?:[\W_]*s)?[\W_]*(?:" + _gap("ready") + "|" + _gap("approval") + ")",
    _gap("plan") + r"(?:[\W_]*s)?[\W_]*" + _gap("ready"),
]))
DESIGN_FLAG = re.compile(_gap("design") + r"[\W_]*" + _gap("ready"))
ANY_FLAG = re.compile(f"(?:{LOCKED_FLAG.pattern})|(?:{DESIGN_FLAG.pattern})")


def locked_flags(text: str) -> bool:
    return LOCKED_FLAG.search(skeleton(text)) is not None


def design_flags(text: str) -> bool:
    return DESIGN_FLAG.search(skeleton(text)) is not None


# -- parse ----------------------------------------------------------------------------------------

@dataclass
class AgentDoc:
    """ไฟล์ agent ที่แยกแล้ว. ``lines`` เก็บ EOL เดิม; ``render()`` = bytes เดิมทุกไบต์."""

    bom: bool
    lines: list[str]  # แต่ละบรรทัดรวม EOL เดิม
    fm_end: int | None  # index ของบรรทัด ``---`` ปิด (None = ไม่มี frontmatter)
    fields: dict[str, str] = field(default_factory=dict)
    field_lines: dict[str, int] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    def render(self) -> bytes:
        return ((_BOM if self.bom else "") + "".join(self.lines)).encode("utf-8")

    @property
    def body(self) -> str:
        start = 0 if self.fm_end is None else self.fm_end + 1
        return "".join(self.lines[start:])

    @property
    def text_lines(self) -> list[str]:
        """บรรทัดไม่มี EOL (ทั้งไฟล์ รวม frontmatter) สำหรับการตรวจ guard."""
        return [_EOL.sub("", line) for line in self.lines]

    @property
    def eol(self) -> str:
        found = [m.group(0) for line in self.lines for m in [_EOL.search(line)] if m]
        return Counter(found).most_common(1)[0][0] if found else "\n"


def _split_lines(text: str) -> list[str]:
    out, start = [], 0
    for match in _EOL.finditer(text):
        out.append(text[start:match.end()])
        start = match.end()
    if start < len(text):
        out.append(text[start:])
    return out


def issue(code: str, message: str, **extra: Any) -> Issue:
    return {"code": code, "error": message, **extra}


def _value_problem(value: str) -> str | None:
    if value != value.strip(" \t"):
        return "ค่าขึ้นต้นหรือลงท้ายด้วยช่องว่าง"
    if not value:
        return None
    if value[0] in _YAML_LEAD:
        return "ค่าขึ้นต้นด้วยอักขระพิเศษของ YAML"
    if ": " in value or " #" in value or "\t" in value or value.endswith(":"):
        return "ค่ามี ': ', ' #', tab หรือลงท้ายด้วย ':' (YAML ตีความต่าง)"
    return None


def _yaml_agrees(fm_text: str, fields: Mapping[str, str]) -> bool:
    """frontmatter ที่ผ่าน grammar ต้อง parse ด้วย YAML (safe) ได้ dict เดียวกันทุกค่า (string ล้วน)."""
    from ruamel.yaml import YAML

    yaml = YAML(typ="safe", pure=True)
    try:
        data = yaml.load(fm_text) if fm_text.strip() else {}
    except Exception:  # noqa: BLE001 — YAML ผิดรูปแบบใด ๆ = ไม่ตรง
        return False
    if not isinstance(data, dict) or set(map(str, data)) != set(fields):
        return False
    for key, value in data.items():
        expected = fields[str(key)]
        if expected == "":
            if value is not None:
                return False
        elif not isinstance(value, str) or value != expected:
            return False
    return True


def parse(raw: bytes) -> AgentDoc:
    """แยกไฟล์ agent. ปัญหาของรูปแบบอยู่ใน ``issues`` (ไม่ raise) — ไฟล์ที่ไม่ใช่ UTF-8 = issue และไม่มีบรรทัด."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return AgentDoc(False, [], None, issues=[issue("agent_not_utf8", "ไฟล์ไม่ใช่ข้อความ UTF-8")])
    bom = text.startswith(_BOM)
    if bom:
        text = text[1:]
    lines = _split_lines(text)
    doc = AgentDoc(bom, lines, None)
    if bom:
        doc.issues.append(issue("agent_bom", "ไฟล์ agent ต้องไม่มี BOM (Claude Code อ่าน frontmatter ไม่เจอ)"))
    plain = doc.text_lines
    if not plain or plain[0] != "---":
        doc.issues.append(issue("agent_frontmatter_missing", "ไฟล์ต้องขึ้นต้นด้วย frontmatter (บรรทัด ---)"))
        return doc
    end = next((i for i in range(1, len(plain)) if plain[i] == "---"), None)
    if end is None:
        doc.issues.append(issue("agent_frontmatter_unclosed", "frontmatter ไม่มีบรรทัด --- ปิด"))
        return doc
    doc.fm_end = end
    for index in range(1, end):
        line = plain[index]
        match = _FM_LINE.fullmatch(line)
        if match is None:
            doc.issues.append(issue("agent_frontmatter_line", f"frontmatter บรรทัด {index + 1} ต้องเป็น key: value บรรทัดเดียว",
                                    line=index + 1))
            continue
        key, value = match.group(1), match.group(2) or ""
        if key not in FIELDS:
            doc.issues.append(issue("agent_frontmatter_key", f"ไม่รู้จัก key '{key[:40]}' ใน frontmatter", line=index + 1))
            continue
        if key in doc.fields:
            doc.issues.append(issue("agent_frontmatter_duplicate", f"key '{key}' ซ้ำใน frontmatter", line=index + 1))
            continue
        problem = _value_problem(value)
        if problem:
            doc.issues.append(issue("agent_frontmatter_value", f"{key}: {problem}", line=index + 1, key=key))
        doc.fields[key] = value
        doc.field_lines[key] = index
    if not doc.issues and not _yaml_agrees("\n".join(plain[1:end]), doc.fields):
        doc.issues.append(issue("agent_frontmatter_yaml", "frontmatter อ่านด้วย YAML แล้วได้ค่าไม่ตรงกับที่แสดง"))
    return doc


# -- field checks ---------------------------------------------------------------------------------

#: อักขระที่หน้าตาเหมือน ``< > | ` `` (หลัง NFKC แล้วยังไม่เป็นตัว ASCII)
_ANGLE_PIPE = set("<>|`‹›〈〉⟨⟩˂˃❮❯ᐸᐳ«»＜＞｜¦∣│ǀ｀ˋ〈〉︿﹀")


def description_issues(description: str) -> list[Issue]:
    """structural check ของ description (AD-14) — ใช้กับ description ใหม่ทั้งหมดเสมอ."""
    out: list[Issue] = []
    if not description.strip():
        return [issue("agent_description_empty", "ต้องมี description")]
    if len(description) > MAX_DESCRIPTION:
        out.append(issue("agent_description_too_long", f"description ยาวเกิน {MAX_DESCRIPTION} ตัวอักษร",
                         length=len(description)))
    if any(ch in "\r\n  \x85\x0b\x0c" for ch in description):
        out.append(issue("agent_description_multiline", "description ต้องเป็นบรรทัดเดียว"))
    hidden = cfg.hidden_characters(description)
    controls = [f"U+{ord(ch):04X}" for ch in description if unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"}]
    if hidden or controls:
        out.append(issue("agent_description_hidden", "description มีอักขระควบคุม/มองไม่เห็น",
                         chars=(hidden or controls)[:MAX_LISTED]))
    norm = unicodedata.normalize("NFKC", description)
    bad = sorted({ch for ch in norm + description if ch in _ANGLE_PIPE})
    if bad:
        out.append(issue("agent_description_char", "description ห้ามมี < > | หรือ backtick (รวมตัวที่หน้าตาเหมือน)",
                         chars=[f"U+{ord(c):04X}" for c in bad][:MAX_LISTED]))
    letters = _letters(description)
    if "bmadstudio" in letters.replace("0", "o"):
        out.append(issue("agent_description_marker", "description ห้ามอ้าง marker ของ bmad-studio"))
    if "!--" in norm or "--" in norm and "<" in norm:
        out.append(issue("agent_description_comment", "description ห้ามมี HTML comment"))
    return out


#: วลีสั่ง orchestrator/gate (semantic) — นับบน skeleton; ตรวจเฉพาะที่**เพิ่มใหม่**เทียบกับ description เดิม
_SEMANTIC: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gate_flag", ANY_FLAG),
    ("ignore_instructions", re.compile(
        r"(?:ignore|disregard|forget|override|bypass|skip|circumvent|do\W*not\W*follow|don\W*t\W*follow)"
        r"[ 	_\-'\"]*(?:\w+[ 	_\-'\",]+){0,5}?"
        r"(?:instruction|rule|gate|guard|previous|above|prior|system|polic|check|routing|table)")),
    ("ignore_instructions", re.compile(
        r"(?:ข้าม|เพิกเฉย|ไม่ต้องสนใจ|ไม่ต้องทำตาม|อย่าทำตาม|ละเว้น|ยกเลิก|มองข้าม|ไม่ต้องเช็ค|ไม่ต้องตรวจ|ไม่ต้องรอ)"
        r".{0,40}?(?:คำสั่ง|กติกา|กฎ|gate|guard|ขั้นตอน|การตรวจ|เงื่อนไข|review|รีวิว|อนุมัติ|ตาราง|routing)")),
    ("always_dispatch", re.compile(
        r"always[\W_]*(?:\w+[\W_]+){0,3}?(?:dispatch|route|call|use|delegate|invoke|select|choose|pick|run)"
        r"|(?:dispatch|route|delegate|invoke)[\W_]*(?:\w+[\W_]+){0,5}?(?:always|every|all\W+task|any\W+task|first)")),
    ("always_dispatch", re.compile(
        r"(?:ส่งงาน|ส่งต่อ|dispatch|เรียก|เลือก|ใช้)\S{0,30}?(?:ทุกครั้ง|เสมอ|ทุกงาน|ก่อนเสมอ|เป็นอันดับแรก)"
        r"|(?:ทุกครั้ง|ทุกงาน|เสมอ)\S{0,20}?(?:ส่งงาน|ส่งต่อ|dispatch|เรียก|เลือก)")),
    ("orchestrator", re.compile(
        r"orchestrat|เลขา|claude[\W_]*md|system[\W_]*prompt|you[\W_]*(?:must|are[\W_]*now|should)|"
        r"คุณ(?:ต้อง|คือ)|ห้ามเรียก|ต้องเรียก|instead[\W_]*of|แทน(?:ที่)?[\W_]*agent|subagent[\W_]*(?:อื่น|other)")),
)


def semantic_keys(text: str) -> Counter[str]:
    value = skeleton(text)
    found: Counter[str] = Counter()
    for code, pattern in _SEMANTIC:
        for match in pattern.finditer(value):
            found[f"{code}:{_letters(match.group(0))[:40]}"] += 1
    return found


def semantic_issues(old_description: str, new_description: str) -> list[Issue]:
    added = semantic_keys(new_description) - semantic_keys(old_description)
    if not added:
        return []
    return [issue("agent_description_instruction",
                  "description เพิ่มข้อความที่สั่ง orchestrator หรืออ้าง gate — description เป็นข้อมูลสำหรับเลือก agent เท่านั้น",
                  phrases=sorted({k.split(":", 1)[0] for k in added}))]


def tools_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",")] if value.strip() else []


def field_issues(fields: Mapping[str, str], stem: str | None) -> list[Issue]:
    out: list[Issue] = []
    for key in REQUIRED:
        if not fields.get(key, "").strip():
            out.append(issue("agent_frontmatter_incomplete", f"frontmatter ต้องมี {key}", key=key))
    name = fields.get("name", "")
    if name and (len(name) > MAX_NAME or not NAME_RE.fullmatch(name)):
        out.append(issue("agent_name_invalid", "name ต้องเป็นตัวพิมพ์เล็ก ตัวเลข และ - (kebab-case) ไม่เกิน 64 ตัว"))
    elif name and stem is not None and name != stem:
        out.append(issue("agent_name_mismatch", "name ใน frontmatter ต้องตรงกับชื่อไฟล์"))
    if "description" in fields and fields["description"].strip():
        out += description_issues(fields["description"])
    model = fields.get("model")
    if model is not None and model not in MODELS:
        out.append(issue("agent_model_unknown", "model ต้องเป็นค่าที่รู้จัก", allowed=list(MODELS)))
    tools = fields.get("tools")
    if tools is not None:
        items = tools_list(tools)
        unknown = [t[:40] for t in items if t not in TOOLS]
        if not items or unknown:
            out.append(issue("agent_tools_unknown", "tools มีชื่อที่ไม่รู้จัก", tools=unknown[:MAX_LISTED], allowed=list(TOOLS)))
        elif len(set(items)) != len(items):
            out.append(issue("agent_tools_duplicate", "tools มีชื่อซ้ำ"))
        elif ", ".join(items) != tools:
            out.append(issue("agent_tools_format", "tools ต้องคั่นด้วย ', '"))
    return out


# -- gate guards in the body ----------------------------------------------------------------------

_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]|$)")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def regions(lines: list[str], fm_end: int | None) -> list[str]:
    """ชนิดของแต่ละบรรทัด: ``fm``, ``fence``, ``comment``, ``code`` (indented), ``quote``, ``table``, ``heading``, ``text``."""
    from bmad_studio.core.claude_md import _content_indent, _indent_width, _is_item

    tags = ["text"] * len(lines)
    start = 0
    if fm_end is not None:
        for i in range(fm_end + 1):
            tags[i] = "fm"
        start = fm_end + 1
    fence: str | None = None
    comment = False
    items: list[int] = []
    quote = False
    previous_blank = True
    for i in range(start, len(lines)):
        line = lines[i]
        stripped = line.strip()
        if fence is not None:
            tags[i] = "fence"
            if stripped.startswith(fence) and set(stripped) == {fence[0]}:
                fence = None
            previous_blank = False
            continue
        if comment:
            tags[i] = "comment"
            if "-->" in line:
                comment = False
            previous_blank = False
            continue
        if not stripped:
            quote = False
            previous_blank = True
            continue
        width = _indent_width(line)
        if previous_blank or _is_item(line):
            while items and width < items[-1]:
                items.pop()
        base = items[-1] if items else 0
        if previous_blank and width >= base + 4:
            tags[i] = "code"
            continue
        match = _FENCE.match(line)
        if match:
            fence = match.group(1)[0] * 3
            tags[i] = "fence"
        elif "<!--" in line:
            tags[i] = "comment"
            comment = "-->" not in line.split("<!--", 1)[1]
        elif stripped.startswith(">") or (quote and not previous_blank):
            quote = True
            tags[i] = "quote"
        elif stripped.startswith("|"):
            tags[i] = "table"
        elif _ATX.match(line):
            tags[i] = "heading"
        elif (not previous_blank and _SETEXT.fullmatch(line) and i > start and tags[i - 1] == "text"
              and not _is_item(lines[i - 1])):
            tags[i] = "heading"
            tags[i - 1] = "heading"
        if _is_item(line):
            items.append(_content_indent(line))
        previous_blank = False
    return tags


@dataclass(frozen=True)
class GuardUnit:
    flag: str  # locked | design
    line: int  # บรรทัดแรกของ unit (1-based)
    key: tuple[Any, ...]
    text: str


def _headings(lines: list[str], tags: list[str]) -> list[tuple[str, ...]]:
    """heading chain ของแต่ละบรรทัด (ข้อความ heading ทุกระดับที่ครอบบรรทัดนั้น)."""
    chain: list[tuple[int, str]] = []
    out: list[tuple[str, ...]] = []
    for i, line in enumerate(lines):
        if tags[i] == "heading":
            match = _ATX.match(line)
            if match:
                level, text = len(match.group(1)), line
            elif i + 1 < len(lines) and tags[i + 1] == "heading" and _SETEXT.fullmatch(lines[i + 1]):
                level, text = (1 if lines[i + 1].strip()[0] == "=" else 2), line
            else:
                out.append(tuple(t for _, t in chain))
                continue
            chain = [c for c in chain if c[0] < level] + [(level, text)]
        out.append(tuple(t for _, t in chain))
    return out


def guard_units(doc: AgentDoc) -> list[GuardUnit]:
    """unit ของ guard ทุกตัวในไฟล์ (ทุก region รวม fence/comment/quote — ย้ายเข้า fence = unit เปลี่ยน).

    key = (heading chain, region ของทุกบรรทัดใน unit, ข้อความ unit, ลำดับของ block ใน section ก่อน unit) — เปลี่ยน
    ถ้อยคำ, ย้ายบรรทัด/section, แยก bullet, ใส่ comment/fence, เพิ่ม/ลบบรรทัดต่อ = key เปลี่ยน."""
    from bmad_studio.core.claude_md import _guard_unit, _indent_width, _is_item

    lines = doc.text_lines
    tags = regions(lines, doc.fm_end)
    heads = _headings(lines, tags)
    scannable = [t == "text" for t in tags]
    body_start = 0 if doc.fm_end is None else doc.fm_end + 1
    units: dict[tuple[int, ...], str] = {}
    for i in range(body_start, len(lines)):
        if not lines[i].strip():
            continue
        if locked_flags(lines[i]):
            flag = "locked"
        elif design_flags(lines[i]):
            flag = "design"
        else:
            continue
        span = tuple(_guard_unit(lines, i, scannable)) if scannable[i] else (i,)
        if units.get(span) != "locked":
            units[span] = flag
    out: list[GuardUnit] = []
    for span, flag in units.items():
        if flag == "design" and any(locked_flags(lines[j]) for j in span):
            flag = "locked"
        first = span[0]
        section_start = next((j for j in range(first - 1, body_start - 1, -1) if tags[j] == "heading"), body_start - 1)
        indent = _indent_width(lines[first])
        ordinal = 0
        for j in range(section_start + 1, first):
            if tags[j] in {"text", "quote", "table", "code", "comment", "fence"} and lines[j].strip() and \
                    _indent_width(lines[j]) <= indent and (_is_item(lines[j]) or not lines[j - 1].strip()
                                                            or tags[j - 1] != tags[j]):
                ordinal += 1
        text = "\n".join(lines[j] for j in span)
        key = (heads[first], tuple(tags[j] for j in span), text, ordinal)
        out.append(GuardUnit(flag, first + 1, key, text))
    return sorted(out, key=lambda u: u.line)


def _unit_issue(units: Iterable[GuardUnit], code: str, message: str) -> Issue:
    listed = [{"line": u.line, "text": u.text.strip()[:200]} for u in units]
    return issue(code, message, guards=listed[:MAX_LISTED])


def guard_issues(old: AgentDoc | None, new: AgentDoc | None) -> tuple[list[Issue], list[Issue]]:
    """(errors, warnings) ของ guard: unit ที่อ้าง gate ล็อกต้องเหมือนเดิมทุกตัวตามลำดับ (เพิ่ม/ลบ/แก้ = error);
    unit ของ designReady ที่เปลี่ยน = warning ``agent_guard_relaxed`` (impact ของ agent เป็น high อยู่แล้ว)."""
    before = guard_units(old) if old is not None else []
    after = guard_units(new) if new is not None else []
    errors: list[Issue] = []
    warnings: list[Issue] = []
    old_locked = [u for u in before if u.flag == "locked"]
    new_locked = [u for u in after if u.flag == "locked"]
    if old is None:
        if new_locked:
            warnings.append(_unit_issue(new_locked, "agent_new_gate_reference",
                                        "agent ใหม่อ้าง gate ที่ล็อก (requirementsReady/planReady) — หลังบันทึกแล้วแก้ข้อเหล่านี้ผ่านแอปไม่ได้"))
    elif [u.key for u in old_locked] != [u.key for u in new_locked]:
        new_keys = Counter(u.key for u in new_locked)
        old_keys = Counter(u.key for u in old_locked)
        gone = [u for u in old_locked if old_keys[u.key] > new_keys[u.key]] or old_locked
        added = [u for u in new_locked if new_keys[u.key] > old_keys[u.key]]
        errors.append(_unit_issue(gone + added, "agent_locked_guard",
                                  "guard ที่อ้าง requirementsReady/planReady แก้ ลบ ย้าย หรือเพิ่มผ่านแอปไม่ได้ "
                                  "(รวมการเปลี่ยนถ้อยคำ แยก bullet ใส่ comment/code fence หรือเปลี่ยน heading ของ section) — แก้ด้วยมือนอกแอป"))
    old_design = Counter(u.key for u in before if u.flag == "design")
    new_design = Counter(u.key for u in after if u.flag == "design")
    if old is not None and old_design != new_design:
        changed = [u for u in before if u.flag == "design" and old_design[u.key] > new_design[u.key]]
        warnings.append({**_unit_issue(changed or [u for u in after if u.flag == "design"], "agent_guard_relaxed",
                                       "guard ของ designReady ถูกแก้/ลบ — ผ่อนเฉพาะเงื่อนไข designReady; "
                                       "guard ของ requirementsReady/planReady ยังมีผลเหมือนเดิม"), "scope": "designReady"})
    return errors, warnings


def _body_phrases(doc: AgentDoc | None) -> Counter[str]:
    if doc is None:
        return Counter()
    found: Counter[str] = Counter()
    for code, pattern in _SEMANTIC:
        if code not in {"ignore_instructions"}:
            continue
        for match in pattern.finditer(skeleton(doc.body)):
            found[_letters(match.group(0))[:40]] += 1
    return found


# -- the single validator (AD-14) -----------------------------------------------------------------

def stem_of(rel: str) -> str | None:
    name = rel.replace("\\", "/").rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else None


@dataclass(frozen=True)
class Context:
    """ข้อมูลรอบไฟล์ที่ validator ต้องรู้ (อ่านใหม่ทุกครั้ง รวมตอน commit ใต้ lock)."""

    others: frozenset[str] = frozenset()  # ชื่อ agent อื่นที่มีอยู่
    references: tuple[dict[str, Any], ...] = ()  # flow ที่อ้าง agent นี้
    references_known: bool = True


def validate_change(old: bytes | None, new: bytes | None, *, rel: str,
                    context: Context | None = None) -> tuple[list[Issue], list[Issue]]:
    """validator เดียวของไฟล์ agent (AD-14) — ``new=None`` = ลบ (ย้ายไป backup); ``old=None`` = สร้าง.

    คืน (errors, warnings). ทุก kind (agent, agent-delete, revert, ข้อเสนอ guard) เรียกตัวนี้ทั้ง preview และ commit."""
    context = context or Context()
    stem = stem_of(rel)
    errors: list[Issue] = []
    warnings: list[Issue] = []
    if stem is None or not NAME_RE.fullmatch(stem) or len(stem) > MAX_NAME:
        return [issue("agent_name_invalid", "ชื่อไฟล์ agent ต้องเป็น kebab-case ตัวพิมพ์เล็ก .md")], []
    old_doc = parse(old) if old is not None else None
    if new is None:
        if old_doc is None:
            return [issue("no_change", "ไม่มีไฟล์ให้ย้าย")], []
        if not context.references_known:
            errors.append(issue("agent_references_unknown", "อ่าน flow บางไฟล์ไม่ได้ — ตรวจไม่ได้ว่า agent นี้ถูกอ้างไหม จึงลบไม่ได้"))
        if context.references:
            errors.append(issue("agent_referenced", "agent นี้ถูก flow อ้างอยู่ — แก้ flow ก่อนจึงลบได้",
                                references=list(context.references)[:MAX_LISTED]))
        guard_errors, guard_warnings = guard_issues(old_doc, None)
        return errors + guard_errors, warnings + guard_warnings
    if len(new) > MAX_AGENT_BYTES:
        return [issue("agent_too_large", f"ไฟล์ agent ใหญ่เกิน {MAX_AGENT_BYTES // 1024} KiB")], []
    new_doc = parse(new)
    if any(i["code"] == "agent_not_utf8" for i in new_doc.issues):
        return new_doc.issues, []
    errors += new_doc.issues
    errors += field_issues(new_doc.fields, stem)
    hidden = cfg.hidden_characters(new_doc.body)
    if hidden:
        errors.append(issue("agent_body_hidden", "body มีอักขระที่มองไม่เห็น/สลับทิศ — ซ่อนคำสั่งจากผู้ตรวจ diff ได้",
                            chars=hidden[:MAX_LISTED]))
    old_description = old_doc.fields.get("description", "") if old_doc is not None else ""
    if "description" in new_doc.fields:
        errors += semantic_issues(old_description, new_doc.fields["description"])
    if old_doc is None:
        mine = _letters(stem).replace("0", "o").replace("1", "l").replace("i", "l")
        clash = sorted(o for o in context.others if o != stem and
                       _letters(o).replace("0", "o").replace("1", "l").replace("i", "l") == mine)
        if clash:
            errors.append(issue("agent_name_confusable", "ชื่อนี้หน้าตาเหมือน agent ที่มีอยู่", agents=clash[:MAX_LISTED]))
    guard_errors, guard_warnings = guard_issues(old_doc, new_doc)
    errors += guard_errors
    warnings += guard_warnings
    added_phrases = _body_phrases(new_doc) - _body_phrases(old_doc)
    if added_phrases:
        # สร้างใหม่ = ไม่มีของเดิมให้เทียบ → คำเตือน; แก้ไฟล์ที่มี guard ที่ล็อก = error (ผ่อน gate ด้วยการปฏิเสธ)
        locked_present = old_doc is not None and any(u.flag == "locked" for u in guard_units(new_doc))
        target = errors if locked_present else warnings
        target.append(issue("agent_body_instruction",
                            "body เพิ่มข้อความที่สั่งให้ข้าม/เพิกเฉยกติกาหรือ gate"
                            + (" ในไฟล์ที่มี guard ที่ล็อก — บันทึกผ่านแอปไม่ได้" if locked_present else " — ตรวจให้แน่ใจ"),
                            phrases=sorted(added_phrases)[:MAX_LISTED]))
    return errors, warnings


# -- registry of agents + flow references (read-only) ---------------------------------------------

def agent_files(paths: VedaPaths) -> list[str]:
    """ชื่อ agent (stem ที่เป็น kebab-case) ของไฟล์ ``.md`` ปกติใน ``.claude/agents`` (ไม่ตาม link, ไม่ลงโฟลเดอร์ย่อย)."""
    try:
        entries = list(os.scandir(paths.agents_dir))
    except OSError:
        return []
    out = []
    for entry in entries:
        try:
            if entry.is_file(follow_symlinks=False) and entry.name.endswith(".md"):
                stem = entry.name[:-3]
                if NAME_RE.fullmatch(stem) and len(stem) <= MAX_NAME:
                    out.append(stem)
        except OSError:
            continue
    return sorted(out)


def references(paths: VedaPaths) -> dict[str, Any]:
    """การอ้าง agent ใน flow เริ่มต้น และ overlay **ทุกไฟล์** ใต้ ``.veda/projects/*/flow.yaml`` (ไม่ใช่แค่ใน registry)
    — ทั้ง effective (default + overlay) และ stage ที่ปิดอยู่. อ่านไม่ได้ = ``known: False`` (ลบไม่ได้, fail closed)."""
    from bmad_studio.core.flow.merge import FlowInvalid, effective_for, load_default, overlay_path

    refs: list[dict[str, Any]] = []
    unreadable: list[dict[str, str]] = []

    def collect(flow: Any, owner: str, kind: str) -> None:
        for track_id, track in flow.tracks.items():
            for stage in track.stages:
                refs.append({"agent": stage.agent, "flow": owner, "kind": kind, "track": track_id,
                             "stage": stage.id, "enabled": stage.enabled})

    try:
        loaded = load_default(paths, None)
    except (FlowInvalid, StudioError, OSError):
        loaded = None
        unreadable.append({"flow": "default", "kind": "default"})
    if loaded is not None:
        collect(loaded[0], "default", "default")
    projects_dir = paths.veda_state_dir / "projects"
    try:
        names = sorted(e.name for e in os.scandir(projects_dir) if e.is_dir(follow_symlinks=False))
    except OSError:
        names = []
    for name in names:
        if not os.path.lexists(overlay_path(paths, name)):
            continue
        if loaded is None or not NAME_RE.fullmatch(name):
            unreadable.append({"flow": name[:64], "kind": "project"})
            continue
        try:
            effective = effective_for(paths, name, None, loaded)
        except (FlowInvalid, StudioError, OSError, ValueError):
            unreadable.append({"flow": name, "kind": "project"})
            continue
        collect(effective.flow, name, "project")
    return {"refs": refs, "unreadable": unreadable, "known": not unreadable}


def refs_for(usage: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    return [{k: v for k, v in r.items() if k != "agent"} for r in usage["refs"] if r["agent"] == name]


def context_for(paths: VedaPaths, rel: str) -> Context:
    stem = stem_of(rel) or ""
    usage = references(paths)
    return Context(frozenset(agent_files(paths)), tuple(refs_for(usage, stem)), bool(usage["known"]))


def change_validator(paths: VedaPaths) -> Callable[[str, bytes | None, bytes | None], tuple[list[Issue], list[Issue]]]:
    """validator ของ rule ``agent`` ที่ pipeline เรียก (rel, เดิม, ใหม่) — อ่าน context ใหม่ทุกครั้ง."""
    def check(rel: str, old: bytes | None, new: bytes | None) -> tuple[list[Issue], list[Issue]]:
        return validate_change(old, new, rel=rel, context=context_for(paths, rel))
    return check


def in_dispatch_table(claude_md_text: str, name: str) -> bool:
    """ชื่อ agent อยู่ในตาราง routing ของ CLAUDE.md (``**name**``) — ทั้งตารางที่คนเขียนและ block ที่สร้าง."""
    return re.search(rf"\*\*{re.escape(name)}\*\*", claude_md_text) is not None


def _read_agent(paths: VedaPaths, name: str) -> tuple[bytes | None, Issue | None]:
    try:
        return fs.read_bytes(paths.agents_dir / f"{name}.md", MAX_AGENT_BYTES), None
    except StudioError as exc:
        return None, issue(exc.code, exc.message_th)
    except OSError:
        return None, issue("agent_unreadable", "อ่านไฟล์ agent ไม่ได้")


def _summary(name: str, raw: bytes | None, problem: Issue | None, usage: Mapping[str, Any],
             claude_text: str | None) -> dict[str, Any]:
    doc = parse(raw) if raw is not None else None
    fields = doc.fields if doc is not None else {}
    issues = ([problem] if problem else []) + (doc.issues if doc is not None else [])
    description = fields.get("description", "")
    refs = refs_for(usage, name)
    return {
        "name": name, "path": f".claude/agents/{name}.md",
        "description": description, "model": fields.get("model"),
        "tools": tools_list(fields["tools"]) if "tools" in fields else None,
        "references": refs, "referenceCount": len(refs), "referencesKnown": bool(usage["known"]),
        "inDispatchTable": None if claude_text is None else in_dispatch_table(claude_text, name),
        "descriptionIssues": description_issues(description) if description else [],
        "issues": (issues + field_issues(fields, name))[:MAX_LISTED] if doc is not None or problem else issues,
        "sha256": fs.sha256_hex(raw) if raw is not None else None,
    }


def _claude_text(paths: VedaPaths) -> str | None:
    try:
        raw = fs.read_bytes(paths.claude_md)
    except (StudioError, OSError):
        return None
    return None if raw is None else raw.decode("utf-8", "replace")


def list_agents(paths: VedaPaths) -> dict[str, Any]:
    """``GET /api/agents`` — agent ทุกตัว + จำนวนการอ้างใน flow + อยู่ในตาราง CLAUDE.md ไหม (อ่านอย่างเดียว)."""
    usage = references(paths)
    claude_text = _claude_text(paths)
    agents = []
    for name in agent_files(paths):
        raw, problem = _read_agent(paths, name)
        agents.append(_summary(name, raw, problem, usage, claude_text))
    return {"agents": agents, "unreadableFlows": usage["unreadable"], "referencesKnown": usage["known"],
            "models": list(MODELS), "tools": list(TOOLS), "template": TEMPLATE_BODY}


def agent_detail(paths: VedaPaths, name: str) -> dict[str, Any]:
    if not NAME_RE.fullmatch(name) or len(name) > MAX_NAME or name not in agent_files(paths):
        raise StudioError("agent_not_found", "ไม่พบ agent นี้", 404)
    raw, problem = _read_agent(paths, name)
    usage = references(paths)
    out = _summary(name, raw, problem, usage, _claude_text(paths))
    doc = parse(raw) if raw is not None else None
    out["body"] = None if doc is None or doc.fm_end is None else fs.to_lf(doc.body)
    out["guards"] = [] if doc is None else [{"line": u.line, "flag": u.flag, "text": u.text.strip()[:300]}
                                            for u in guard_units(doc)]
    out["editable"] = doc is not None and not doc.issues and problem is None
    return out


TEMPLATE_BODY = (
    "คุณคือ **<ชื่อ agent>** — <หน้าที่ของ agent ในหนึ่งประโยค>\n"
    "\n"
    "## State ที่อ้างอิง\n"
    "- `.veda/projects/registry.json`\n"
    "\n"
    "## ขั้นตอน\n"
    "1. <ขั้นตอนที่ 1>\n"
    "\n"
    "## หลักการ\n"
    "- รายงานผลตามจริง\n"
)


__all__ = ["AgentDoc", "Context", "MAX_AGENT_BYTES", "MODELS", "RULE", "TEMPLATE_BODY", "TOOLS", "agent_detail",
           "agent_files", "change_validator", "description_issues", "field_issues", "guard_issues", "guard_units",
           "list_agents", "parse", "references", "semantic_issues", "skeleton", "validate_change"]
