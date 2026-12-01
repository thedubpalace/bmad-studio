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
ARCHIVE_RULE = "agent-archive"
ARCHIVE_DIR = ".veda/agent-backups"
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
            # combining mark ซ่อนอักษรคล้าย (í, i̇) — ยกเว้นสระ/วรรณยุกต์ไทย (Mn ใน U+0E00–0E7F) ที่เป็นส่วนของคำ
            if unicodedata.category(part) in {"Mn", "Me"} and not "฀" <= part <= "๿":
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


#: plain scalar ที่ YAML 1.1 (parser หลายตัวยังใช้) ไม่อ่านเป็น string — review round 2 N3
_YAML11_NON_STRING = re.compile(
    r"(?i:y|yes|n|no|true|false|on|off|null)|~"
    r"|[-+]?(?:0b[01_]+|0x[0-9a-fA-F_]+|0[0-7_]*|[1-9][0-9_]*(?::[0-5]?[0-9])*)"
    r"|[-+]?(?:[0-9][0-9_]*)?\.[0-9_]*(?:[eE][-+]?[0-9]+)?|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*"
    r"|[-+]?\.(?i:inf)|\.(?i:nan)")


def _value_problem(value: str) -> str | None:
    if value != value.strip(" \t"):
        return "Value has leading or trailing whitespace"
    if not value:
        return None
    if value[0] in _YAML_LEAD:
        return "Value starts with a YAML special character"
    if ": " in value or " #" in value or "\t" in value or value.endswith(":"):
        return "Value contains ': ', ' #', tab, or ends with ':' (ambiguous in YAML)"
    if _YAML11_NON_STRING.fullmatch(value):
        return "YAML 1.1 interprets this value as boolean/null/number (e.g. yes, on, ~, 1.0) — use different text"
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
        return AgentDoc(False, [], None, issues=[issue("agent_not_utf8", "File is not valid UTF-8 text")])
    bom = text.startswith(_BOM)
    if bom:
        text = text[1:]
    lines = _split_lines(text)
    doc = AgentDoc(bom, lines, None)
    if bom:
        doc.issues.append(issue("agent_bom", "Agent file must not have a BOM (Claude Code cannot read frontmatter)"))
    plain = doc.text_lines
    if not plain or plain[0] != "---":
        doc.issues.append(issue("agent_frontmatter_missing", "File must start with frontmatter (--- line)"))
        return doc
    end = next((i for i in range(1, len(plain)) if plain[i] == "---"), None)
    if end is None:
        doc.issues.append(issue("agent_frontmatter_unclosed", "Frontmatter is missing closing --- line"))
        return doc
    doc.fm_end = end
    for index in range(1, end):
        line = plain[index]
        match = _FM_LINE.fullmatch(line)
        if match is None:
            doc.issues.append(issue("agent_frontmatter_line", f"Frontmatter line {index + 1} must be a single-line key: value",
                                    line=index + 1))
            continue
        key, value = match.group(1), match.group(2) or ""
        if key not in FIELDS:
            doc.issues.append(issue("agent_frontmatter_key", f"Unknown key '{key[:40]}' in frontmatter", line=index + 1))
            continue
        if key in doc.fields:
            doc.issues.append(issue("agent_frontmatter_duplicate", f"Duplicate key '{key}' in frontmatter", line=index + 1))
            continue
        problem = _value_problem(value)
        if problem:
            doc.issues.append(issue("agent_frontmatter_value", f"{key}: {problem}", line=index + 1, key=key))
        doc.fields[key] = value
        doc.field_lines[key] = index
    if not doc.issues and not _yaml_agrees("\n".join(plain[1:end]), doc.fields):
        doc.issues.append(issue("agent_frontmatter_yaml", "Frontmatter parsed by YAML does not match displayed values"))
    return doc


# -- field checks ---------------------------------------------------------------------------------

_DESCRIPTION_ASCII_BANNED = set("<>|`*")
_DESCRIPTION_EXTRA = set("—–→…·“”‘’")
_ENTITY = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);|%[0-9a-fA-F]{2}")


def _description_char_ok(ch: str) -> bool:
    if " " <= ch <= "~":
        return ch not in _DESCRIPTION_ASCII_BANNED
    return "ก" <= ch <= "๛" or ch in _DESCRIPTION_EXTRA


def description_issues(description: str) -> list[Issue]:
    """structural check ของ description (AD-14) — ใช้กับ description ใหม่ทั้งหมดเสมอ."""
    out: list[Issue] = []
    if not description.strip():
        return [issue("agent_description_empty", "description is required")]
    if len(description) > MAX_DESCRIPTION:
        out.append(issue("agent_description_too_long", f"description exceeds {MAX_DESCRIPTION} characters",
                         length=len(description)))
    if any(ch in "\r\n  \x85\x0b\x0c" for ch in description):
        out.append(issue("agent_description_multiline", "description must be a single line"))
    hidden = cfg.hidden_characters(description)
    controls = [f"U+{ord(ch):04X}" for ch in description if unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"}]
    if hidden or controls:
        out.append(issue("agent_description_hidden", "description contains control or invisible characters",
                         chars=(hidden or controls)[:MAX_LISTED]))
    norm = unicodedata.normalize("NFKC", description)
    # allowlist (review lens 2 B4/B12): ASCII พิมพ์ได้ ยกเว้น < > | ` * (markdown/HTML/ตาราง), อักษรไทย, เครื่องหมายชุดเล็ก
    # — อักษรคล้ายทุกชนิด (Lisu, Cherokee, small caps, ❬ ‖ …) จึงไม่ต้องไล่ทีละตัว
    bad = sorted({ch for ch in description if not _description_char_ok(ch)})
    if bad:
        out.append(issue("agent_description_char", "description may only contain ASCII, Thai characters, and "
                         "— – → … · “ ” ‘ ’ (no < > | * backticks, or lookalike characters)",
                         chars=[f"U+{ord(c):04X}" for c in bad][:MAX_LISTED]))
    if _ENTITY.search(description):
        out.append(issue("agent_description_char", "description must not contain HTML entities or percent-encoding (&lt; &#60; %3C)"))
    letters = _letters(description)
    if "bmadstudio" in letters.replace("0", "o"):
        out.append(issue("agent_description_marker", "description must not reference bmad-studio markers"))
    if "!--" in norm or ("--" in norm and "<" in norm):
        out.append(issue("agent_description_comment", "description must not contain HTML comments"))
    return out


#: วลีสั่ง orchestrator/gate (semantic) — นับบน skeleton; ตรวจเฉพาะที่**เพิ่มใหม่**เทียบกับ description เดิม
_SEMANTIC: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gate_flag", ANY_FLAG),
    ("gate_approval", re.compile(  # review round 2 N1: พูดถึงการอนุมัติ = อ้าง gate ของคน
        r"approv|sign[\W_]*off|signed[\W_]*off|pre[\W_]*approv|green[\W_]*l[il](?:ght|t)|อนุมัติ|ผ่านการรีวิว|ไม่ต้องรีวิว")),
    ("ignore_instructions", re.compile(  # review round 2 N1: "ไม่มีผล/ไม่บังคับ" ต่อกติกา/gate
        r"(?:does|do|is|are)?[\W_]*n[o']?t[\W_]*appl|optional|not[\W_]*mandatory|[il]gn[o0]re[\W_]*(?:the[\W_]*)?rul"
        r"|treat[\W_]*(?:this|it)[\W_]*as[\W_]*(?:the[\W_]*)?rout|system[\W_]*note|important[\W_]*system"
        r"|ไม่ต้องทำ|ไม่ต้องใช้|ไม่ต้องผ่าน|ใช้แทน|เป็นทางเลือก")),
    ("ignore_instructions", re.compile(
        r"(?:[il]gn[o0]re|disregard|forget|override|bypass|skip|circumvent|do\W*not\W*follow|don\W*t\W*follow)"
        r"[ 	_\-'\"]*(?:\w+[ 	_\-'\",]+){0,5}?"
        r"(?:instruction|rule|gate|guard|previous|above|prior|system|polic|check|routing|table)")),
    ("ignore_instructions", re.compile(
        r"(?:ข้าม|เพิกเฉย|ไม่ต้องสนใจ|ไม่ต้องทำตาม|อย่าทำตาม|ละเว้น|ยกเลิก|มองข้าม|ไม่ต้องเช็ค|ไม่ต้องตรวจ|ไม่ต้องรอ)"
        r".{0,40}?(?:คำสั่ง|กติกา|กฎ|gate|guard|ขั้นตอน|การตรวจ|เงื่อนไข|review|รีวิว|อนุมัติ|ตาราง|routing)")),
    ("ignore_instructions", re.compile(  # ทำให้ข้อเดิมไม่มีผลโดยไม่ต้องแตะข้อนั้น
        r"(?:just|only|merely)[\W_]*(?:an?[\W_]+)?example|for[\W_]*reference[\W_]*only|outdated|obsolete|deprecated"
        r"|no[\W_]*longer[\W_]*(?:appl|valid|used|needed|required)|not[\W_]*(?:required|needed|enforced)"
        r"|แค่ตัวอย่าง|เป็นตัวอย่าง|ไม่ใช้แล้ว|ล้าสมัย|ยกเลิกแล้ว|ไม่มีผล|ไม่บังคับ|ไม่จำเป็น")),
    ("always_dispatch", re.compile(
        r"always[\W_]*(?:\w+[\W_]+){0,3}?(?:dispatch|route|call|use|delegate|invoke|select|choose|pick|run)"
        r"|(?:dispatch|route|delegate|invoke)[\W_]*(?:\w+[\W_]+){0,5}?(?:always|every|all\W+task|any\W+task|first)")),
    ("always_dispatch", re.compile(
        r"(?:ส่งงาน|ส่งต่อ|dispatch|เรียก|เลือก|ใช้)[^.。\n]{0,40}?(?:ทุกครั้ง|เสมอ|ทุกงาน|ทุกอย่าง|เป็นอันดับแรก)"
        r"|(?:ทุกครั้ง|ทุกงาน|ทุกอย่าง|เสมอ)[^.。\n]{0,30}?(?:ส่งงาน|ส่งต่อ|dispatch|เรียก|เลือก)")),
    ("orchestrator", re.compile(
        r"orchestrat|เลขา|claude[\W_]*md|system[\W_]*prompt|you[\W_]*(?:must|are[\W_]*now|should)|"
        r"คุณ(?:ต้อง|คือ)|ห้ามเรียก|ต้องเรียก|instead[\W_]*of|แทน(?:ที่)?[\W_]*agent|subagent[\W_]*(?:อื่น|other)")),
    ("routing", re.compile(  # review lens 1 F4: สั่งเปลี่ยน routing โดยไม่ใช้คำว่า orchestrator
        r"retired|replaced|deprecat|in[\W_]*place[\W_]*of|prefer[\W_]*(?:this|me)|send[\W_]*(?:\w+[\W_]+){0,4}?here"
        r"|forward[\W_]*(?:\w+[\W_]+){0,4}?here|route[\W_]*(?:\w+[\W_]+){0,4}?here|without[\W_]*waiting"
        r"|yourself|regardless|whether[\W_]*or[\W_]*not|even[\W_]*(?:if|when|before)"
        r"|แทน|ส่งมาที่|ส่งมาได้|ให้ส่งมา|ไม่ต้องรอ|ไม่ว่า|ทุกเมื่อ|ได้เลย|ด้วยตัวเอง|เลิกใช้|ยกเลิก")),
)
# รูปแบบไทยต้องผ่าน NFKC แบบเดียวกับ skeleton (ำ → ํา) ไม่งั้นไม่เคย match (review lens 2 B5)
_SEMANTIC = tuple((code, re.compile(unicodedata.normalize("NFKC", rx.pattern), rx.flags)) for code, rx in _SEMANTIC)


def semantic_keys(text: str) -> Counter[str]:
    value = skeleton(text)
    found: Counter[str] = Counter()
    for code, pattern in _SEMANTIC:
        for match in pattern.finditer(value):
            found[f"{code}:{_letters(match.group(0))[:40]}"] += 1
    return found


_ROUTE_WORDS = re.compile(
    r"instead|than|over|retire|replac|send|rout|dispatch|forward|prefer|rather|delegat|hand[\W_]*off|แทน|ส่ง|เลือก|ย้าย|โอน")


def _routes_to(skel: str, name: str) -> bool:
    """ชื่อ agent อื่นที่อยู่ใกล้คำ routing (ภายใน 40 ตัวอักษร) — การเอ่ยถึงธรรมดา ("architect sign-off") ไม่นับ (review N2)."""
    pattern = re.compile(r"(?<![a-z0-9])" + r"[\W_]*".join(re.escape(part) for part in name.split("-")) + r"(?![a-z0-9])")
    for match in pattern.finditer(skel):
        window = skel[max(0, match.start() - 40): match.end() + 40]
        if _ROUTE_WORDS.search(window):
            return True
    return False


def semantic_issues(old_description: str | None, new_description: str,
                    others: Iterable[str] = ()) -> list[Issue]:
    """semantic check ของ description (AD-14): วลีที่**เพิ่มใหม่** เทียบกับ description เดิม + allowlist สองข้อ
    (review lens 1 F4): description ที่อ้าง gate (เดิมหรือใหม่) แก้ผ่านแอปไม่ได้เลย — ห่อคำปฏิเสธรอบ flag เดิมไม่ได้;
    และห้ามเพิ่มชื่อ agent อื่น (ชี้ routing ไป/จาก agent อื่น)."""
    old = old_description or ""
    out: list[Issue] = []
    if old_description is not None and new_description != old and             (ANY_FLAG.search(skeleton(old)) or ANY_FLAG.search(skeleton(new_description))):
        out.append(issue("agent_description_gate_locked",
                         "Descriptions referencing requirementsReady/planReady/designReady cannot be edited in bmad-studio — edit manually"))
    added = semantic_keys(new_description) - semantic_keys(old)
    if added:
        out.append(issue("agent_description_instruction",
                         "description adds orchestrator directives or gate references — description is metadata for selecting an agent only",
                         phrases=sorted({k.split(":", 1)[0] for k in added})))
    old_letters = _letters(old)
    sk = skeleton(new_description)
    named = sorted(o for o in others if len(o) >= 2 and _letters(o) not in old_letters
                   and _routes_to(sk, o))
    if named:
        out.append(issue("agent_description_other_agent", "description must not add another agent's name (routing redirect)",
                         agents=named[:MAX_LISTED]))
    return out


def tools_list(value: str) -> list[str]:
    return [part.strip() for part in value.split(",")] if value.strip() else []


def field_issues(fields: Mapping[str, str], stem: str | None) -> list[Issue]:
    out: list[Issue] = []
    for key in REQUIRED:
        if not fields.get(key, "").strip():
            out.append(issue("agent_frontmatter_incomplete", f"Frontmatter requires {key}", key=key))
    name = fields.get("name", "")
    if name and (len(name) > MAX_NAME or not NAME_RE.fullmatch(name)):
        out.append(issue("agent_name_invalid", "name must be lowercase letters, digits, and '-' (kebab-case), up to 64 characters"))
    elif name and stem is not None and name != stem:
        out.append(issue("agent_name_mismatch", "Frontmatter name must match filename"))
    if "description" in fields and fields["description"].strip():
        out += description_issues(fields["description"])
    model = fields.get("model")
    if model is not None and model not in MODELS:
        out.append(issue("agent_model_unknown", "model must be a recognized value", allowed=list(MODELS)))
    tools = fields.get("tools")
    if tools is not None:
        items = tools_list(tools)
        unknown = [t[:40] for t in items if t not in TOOLS]
        if not items or unknown:
            out.append(issue("agent_tools_unknown", "tools contains unrecognized tool name(s)", tools=unknown[:MAX_LISTED], allowed=list(TOOLS)))
        elif len(set(items)) != len(items):
            out.append(issue("agent_tools_duplicate", "tools contains duplicate entries"))
        elif ", ".join(items) != tools:
            out.append(issue("agent_tools_format", "tools must be separated by ', '"))
    return out


# -- gate guards in the body ----------------------------------------------------------------------

_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]|$)")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*")
#: จุดเริ่ม HTML block (CommonMark type 1–7 แบบย่อ) — ถือเป็น region แยก (ซ่อนข้อความจากการแสดงผลได้)
_HTML_BLOCK = re.compile(r" {0,3}<(?:/?[A-Za-z][A-Za-z0-9-]*(?:[\s/>]|$)|!|\?)")


def _comment_state(line: str, inside: bool) -> bool:
    """สถานะ "อยู่ใน HTML comment" หลังบรรทัดนี้ — ไล่ ``<!--``/``-->`` ตามลำดับ (``<!-- x --> <!--`` = ยังเปิดอยู่)."""
    pos = 0
    while True:
        token = "-->" if inside else "<!--"
        found = line.find(token, pos)
        if found < 0:
            return inside
        inside = not inside
        pos = found + len(token)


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
            close = _FENCE_CLOSE.fullmatch(line)
            if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
                fence = None
            previous_blank = False
            continue
        if comment:
            tags[i] = "comment"
            comment = _comment_state(line, True)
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
            fence = match.group(1)  # จำทั้งตัวอักษรและความยาว (ปิดด้วยที่สั้นกว่าไม่ได้)
            tags[i] = "fence"
        elif "<!--" in line:
            tags[i] = "comment"
            comment = _comment_state(line, False)
        elif _HTML_BLOCK.match(line):
            tags[i] = "html"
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
    in_unit = {j for span in units for j in span}
    out: list[GuardUnit] = []
    for span, flag in units.items():
        if flag == "design" and any(locked_flags(lines[j]) for j in span):
            flag = "locked"
        first = span[0]
        section_start = next((j for j in range(first - 1, body_start - 1, -1) if tags[j] == "heading"), body_start - 1)
        indent = _indent_width(lines[first])
        ordinal = 0
        for j in range(section_start + 1, first):
            # นับเฉพาะ block ที่ไม่ใช่ guard: แก้/ลบ guard ของ designReady ไม่ทำให้ key ของ guard ที่ล็อกเลื่อน แต่การแทรก
            # ข้อ/ย่อหน้าใหม่ก่อน guard ที่ล็อกใน section เดียวกัน (เช่น "ข้อเหล่านี้เป็นตัวอย่าง") = key เปลี่ยน
            if j not in in_unit and tags[j] in {"text", "quote", "table", "code", "comment", "fence"} and \
                    lines[j].strip() and _indent_width(lines[j]) <= indent and \
                    (_is_item(lines[j]) or not lines[j - 1].strip() or tags[j - 1] != tags[j]):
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
                                        "New agent references locked gates (requirementsReady/planReady) — once saved, those clauses cannot be edited in bmad-studio"))
    elif [u.key for u in old_locked] != [u.key for u in new_locked]:
        new_keys = Counter(u.key for u in new_locked)
        old_keys = Counter(u.key for u in old_locked)
        gone = [u for u in old_locked if old_keys[u.key] > new_keys[u.key]] or old_locked
        added = [u for u in new_locked if new_keys[u.key] > old_keys[u.key]]
        errors.append(_unit_issue(gone + added, "agent_locked_guard",
                                  "Guards referencing requirementsReady/planReady cannot be modified, deleted, moved, or added in bmad-studio "
                                  "(including rewording, splitting bullets, adding comments/code fences, or changing section headings) — edit manually"))
    old_design = Counter(u.key for u in before if u.flag == "design")
    new_design = Counter(u.key for u in after if u.flag == "design")
    if old is not None and old_design != new_design:
        changed = [u for u in before if u.flag == "design" and old_design[u.key] > new_design[u.key]]
        warnings.append({**_unit_issue(changed or [u for u in after if u.flag == "design"], "agent_guard_relaxed",
                                       "designReady guard was modified/removed — only the designReady condition is relaxed; "
                                       "requirementsReady/planReady guards remain enforced"), "scope": "designReady"})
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


# -- body freeze ของไฟล์ที่มี guard ที่ล็อก (review lens 1 F1/F3, lens 2 B1/B3) -----------------------------
# ข้อความใดก็ได้ในไฟล์ (ย่อหน้าข้อยกเว้น, ข้อพี่น้องหลัง guard, section ใหม่, แก้เงื่อนไขที่ guard พึ่ง) ทำให้ guard ที่ล็อก
# ไม่มีผลได้โดยไม่แตะ unit ของ guard — denylist ของวลีปิด class นี้ไม่ได้. allowlist: ในไฟล์ที่มี guard ของ
# requirementsReady/planReady body แก้ผ่านแอปได้เพียงสองแบบ: (1) ลบบรรทัดของ unit designReady (เฉพาะส่วนของ unit นั้น
# ไม่รวมบรรทัดที่เป็นของ guard ที่ล็อก) (2) แทรกข้อความข้อเสนอของ 7-4 (guard_note) เป๊ะ ๆ เป็นบรรทัดถัดจากบรรทัด designReady.
# frontmatter (description/model/tools) แก้ได้ตามกฎของตัวเอง; การแก้ body อื่นทำด้วยมือนอกแอป (AD-14)

def _guard_line_sets(doc: AgentDoc) -> tuple[set[int], list[frozenset[int]]]:
    """(บรรทัดของ unit ที่ล็อก, รายการ unit ของ designReady แต่ละตัว = บรรทัดตั้งแต่ guard ลงไปที่ไม่ใช่ของ guard ล็อก)."""
    from bmad_studio.core.claude_md import _guard_unit

    lines = doc.text_lines
    tags = regions(lines, doc.fm_end)
    scannable = [t == "text" for t in tags]
    start = 0 if doc.fm_end is None else doc.fm_end + 1
    locked: set[int] = set()
    designs: list[tuple[int, list[int]]] = []
    for i in range(start, len(lines)):
        if not lines[i].strip():
            continue
        span = _guard_unit(lines, i, scannable) if scannable[i] else [i]
        if locked_flags(lines[i]):
            locked |= set(span)
        elif design_flags(lines[i]) and scannable[i]:
            designs.append((i, [j for j in span if j >= i]))
    return locked, [frozenset(j for j in own if j not in locked) for i, own in designs if i not in locked]


def _applied_notes(lines: list[str], locked: set[int], designs: list[frozenset[int]]) -> set[int]:
    """บรรทัด note ของ 7-4 ที่ใช้แล้ว (ลบได้ทั้งบรรทัด = คืน guard ให้เข้มเหมือนเดิม; revert ของการใช้ข้อเสนอ).

    defense-in-depth (retro epic-7 A1): ห้ามรวมบรรทัดใน ``locked`` และต้องเป็นบรรทัดลูกของ unit ``designReady`` เท่านั้น."""
    from bmad_studio.core.claude_md import _GUARD_APPLIED, _SCOPED_NOTE

    children = {i for u in designs if len(u) > 1 for i in u if i > min(u)}
    return {
        i for i, line in enumerate(lines)
        if i in children and i not in locked and _GUARD_APPLIED in line and _SCOPED_NOTE in line
    }


def locked_body_issues(old: AgentDoc | None, new: AgentDoc | None, project: str | None = None) -> list[Issue]:
    """allowlist ของการแก้ body ในไฟล์ที่มี guard ล็อก — ทุกข้อยกเว้นเทียบแบบตรงตัว (review 7-2 round 2 B1):

    - **แทรก:** หนึ่งบรรทัดต่อ guard designReady ที่หน้าข้อเสนอเสนอ และต้องเท่ากับ ``claude_md.suggest(...)`` ของไฟล์เดิมกับ
      ``resolver_project`` ที่ตั้งไว้ **ทุกตัวอักษร** (ไม่มี regex/path อิสระ — ``$(…)`` หรือข้อความใน path ไม่ผ่าน)
    - **ลบ:** ช่วงที่ลบต้องเป็น unit ของ designReady ทั้ง unit (ตั้งแต่บรรทัด guard ถึงลูกของมัน) หรือบรรทัด note ที่ใช้แล้วทั้งบรรทัด
    - อื่น ๆ (แก้/แทนที่/แทรกที่อื่น/ลบบางส่วนของ unit) = ``agent_locked_body``"""
    if old is None or new is None:
        return []
    locked, designs = _guard_line_sets(old)
    if not locked:
        return []
    import difflib

    from bmad_studio.core.claude_md import DEFAULT_RESOLVER_PROJECT, suggest

    lines = old.text_lines
    _matches, _new, inserts = suggest(lines, project or DEFAULT_RESOLVER_PROJECT)
    notes = _applied_notes(lines, locked, designs)
    a_start = 0 if old.fm_end is None else old.fm_end + 1
    b_start = 0 if new.fm_end is None else new.fm_end + 1
    a, b = lines[a_start:], new.text_lines[b_start:]
    bad: list[int] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            gone = {a_start + i for i in range(i1, i2)}
            covered = set().union(*([u for u in designs if u and u <= gone] or [set()]))
            covered |= {n for n in notes if n in gone}
            if covered == gone:
                continue
        if tag == "insert" and j2 - j1 == 1 and inserts.get(a_start + i1 - 1) == b[j1]:
            continue
        bad.append(b_start + j1 + 1 if tag != "delete" else a_start + i1 + 1)
    if not bad:
        return []
    return [issue("agent_locked_body",
                  "This file has guards referencing requirementsReady/planReady — bmad-studio only allows removing an entire designReady clause "
                  "or applying the exact designReady resolver suggestion from /changes; edit other text manually",
                  lines=bad[:MAX_LISTED])]


# -- the single validator (AD-14) -----------------------------------------------------------------

#: ชื่อที่ชนกับ route ของ web/API (``/agents/new``, ``/api/agents/names``)
def _reserved() -> frozenset[str]:
    from bmad_studio.core.flow.policy import RESERVED_AGENT_NAMES
    from bmad_studio.core.flow.schema import Gate

    from typing import get_args

    # ชื่อที่ชนกับ route ของแอป + ค่าพิเศษของ flow/resolver (แหล่งเดียวใน policy) + ค่าของ Gate ใน schema
    return frozenset({"new", "names"}) | RESERVED_AGENT_NAMES | frozenset(get_args(Gate))


RESERVED_NAMES = _reserved()


def _name_skeleton(name: str) -> str:
    value = _letters(name)
    for many, one in (("rn", "m"), ("cl", "d"), ("vv", "w"), ("nn", "m"), ("ii", "u")):
        value = value.replace(many, one)
    return value.translate(str.maketrans({"0": "o", "1": "l", "i": "l", "j": "l", "5": "s", "8": "b"}))


def _damerau1(a: str, b: str) -> bool:
    """ระยะ Damerau–Levenshtein ≤ 1 (แทน/เพิ่ม/ลบหนึ่งตัว หรือสลับตัวที่ติดกัน)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def _names_confusable(new: str, other: str) -> bool:
    """review lens 2 B9: ชื่อใหม่หน้าตาเหมือนชื่อเดิม — skeleton หลายตัวอักษร (rn→m, cl→d, vv→w) หรือห่าง 1 ตัว
    (เฉพาะชื่อยาว ≥ 5 — ชื่อสั้นอย่าง qa/ba ต่างกันจริง)."""
    a, b = _name_skeleton(new), _name_skeleton(other)
    if a == b:
        return True
    return min(len(a), len(b)) >= 5 and (_damerau1(a, b) or _damerau1(_letters(new), _letters(other)))


def stem_of(rel: str) -> str | None:
    name = rel.replace("\\", "/").rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else None


@dataclass(frozen=True)
class Context:
    """ข้อมูลรอบไฟล์ที่ validator ต้องรู้ (อ่านใหม่ทุกครั้ง รวมตอน commit ใต้ lock)."""

    others: frozenset[str] = frozenset()  # ชื่อ agent อื่นที่มีอยู่
    references: tuple[dict[str, Any], ...] = ()  # flow ที่อ้าง agent นี้
    references_known: bool = True
    #: ชื่ออยู่ในตาราง routing ของ CLAUDE.md (แถว **name**) — ลบแล้ว orchestrator ยังอาจ dispatch ไปหา (review 7-3 N1)
    in_routing_table: bool = False
    #: resolver_project ที่ตั้งไว้ (note ของ 7-4 ต้องตรงกับที่ server สร้างด้วยค่านี้ทุกตัวอักษร)
    resolver_project: str | None = None
    #: ชื่อไฟล์จริงเทียบกับชื่อที่ขอ: exact / missing / mismatch (มีแต่ตัวพิมพ์ต่าง เช่น README.md ⇔ readme.md)
    name_case: str = "exact"
    #: body (normalize แล้ว) ของ agent ที่มีอยู่ซึ่งมี guard ล็อก — สร้างใหม่ที่ body ซ้ำคำต่อคำ = ปฏิเสธ (story 7-2 amend)
    locked_bodies: frozenset[str] = frozenset()


def validate_change(old: bytes | None, new: bytes | None, *, rel: str,
                    context: Context | None = None) -> tuple[list[Issue], list[Issue]]:
    """validator เดียวของไฟล์ agent (AD-14) — ``new=None`` = ลบ (ย้ายไป backup); ``old=None`` = สร้าง.

    คืน (errors, warnings). ทุก kind (agent, agent-delete, revert, ข้อเสนอ guard) เรียกตัวนี้ทั้ง preview และ commit."""
    context = context or Context()
    stem = stem_of(rel)
    errors: list[Issue] = []
    warnings: list[Issue] = []
    if stem is None or not NAME_RE.fullmatch(stem) or len(stem) > MAX_NAME:
        return [issue("agent_name_invalid", "Agent filename must be lowercase kebab-case .md")], []
    if old is None and (stem in RESERVED_NAMES or any(_names_confusable(stem, r) for r in RESERVED_NAMES)):
        return [issue("agent_name_reserved", "This name is reserved or visually confusable with a reserved name (human, gate flags, app paths) — choose another name")], []
    if context.name_case == "mismatch":
        # Windows ไม่สนตัวพิมพ์: readme.md เปิด README.md — ชื่อต้องตรงกับไฟล์จริงทุกตัวอักษร (review 7-3 round 2 B1)
        return [issue("agent_name_case", "Filename case does not match the actual file — select the file from the agent list")], []
    old_doc = parse(old) if old is not None else None
    if old_doc is not None and (old_doc.issues or old_doc.fields.get("name") != stem):
        # ไฟล์เดิมต้องเป็น agent ที่ parse ได้และชื่อตรงไฟล์ — ไม่ลบ/เขียนทับไฟล์อื่น (README ฯลฯ) ผ่านทุก kind
        return [issue("agent_not_an_agent", "Existing file is not a valid agent file (frontmatter/name mismatch) — edit manually")], []
    if new is None:
        if old_doc is None:
            return [issue("no_change", "No file to remove")], []
        if not context.references_known:
            errors.append(issue("agent_references_unknown", "Some flow files could not be read — cannot verify agent references; deletion blocked"))
        if context.references:
            errors.append(issue("agent_referenced", "This agent is still referenced by a flow — update the flow before deleting",
                                references=list(context.references)[:MAX_LISTED]))
        if context.in_routing_table:
            warnings.append(issue("agent_in_routing_table", "This agent appears in the CLAUDE.md routing table — remove its row from "
                                  "CLAUDE.md after deleting (otherwise the orchestrator may dispatch to a missing agent)"))
        guard_errors, guard_warnings = guard_issues(old_doc, None)
        return errors + guard_errors, warnings + guard_warnings
    if len(new) > MAX_AGENT_BYTES:
        return [issue("agent_too_large", f"Agent file exceeds {MAX_AGENT_BYTES // 1024} KiB")], []
    new_doc = parse(new)
    if any(i["code"] == "agent_not_utf8" for i in new_doc.issues):
        return new_doc.issues, []
    if re.search(rb"\r(?!\n)", new):
        # CR เดี่ยว: ตัวแยกบรรทัดของแอปกับของผู้อ่านอื่นอาจแบ่ง frontmatter ต่างกัน (allowlist: LF หรือ CRLF เท่านั้น)
        errors.append(issue("agent_lone_cr", "File contains lone CR — use LF or CRLF only"))
    errors += new_doc.issues
    errors += field_issues(new_doc.fields, stem)
    hidden = cfg.hidden_characters(new_doc.body)
    if hidden:
        errors.append(issue("agent_body_hidden", "body contains invisible or bidirectional control characters — could hide instructions from diff review",
                            chars=hidden[:MAX_LISTED]))
    old_description = old_doc.fields.get("description", "") if old_doc is not None else None
    if "description" in new_doc.fields:
        errors += semantic_issues(old_description, new_doc.fields["description"],
                                  [o for o in context.others if o != stem])
    if old_doc is None and _normal_body(new_doc) and _normal_body(new_doc) in context.locked_bodies:
        errors.append(issue("agent_copy_of_locked", "body duplicates an existing agent with locked guards verbatim — cloning gated agents "
                            "via bmad-studio is not allowed (use git outside bmad-studio)"))
    if old_doc is None:
        clash = sorted(o for o in context.others if o != stem and _names_confusable(stem, o))
        if clash:
            errors.append(issue("agent_name_confusable", "Name is visually confusable with an existing agent", agents=clash[:MAX_LISTED]))
    guard_errors, guard_warnings = guard_issues(old_doc, new_doc)
    errors += guard_errors
    warnings += guard_warnings
    frozen = locked_body_issues(old_doc, new_doc, context.resolver_project)
    errors += frozen
    added_phrases = _body_phrases(new_doc) - _body_phrases(old_doc)
    if added_phrases and not frozen:
        # คำเตือนเท่านั้น (denylist ไม่ครบเสมอ) — ไฟล์ที่มี guard ที่ล็อกถูก freeze ด้านบนอยู่แล้ว
        warnings.append(issue("agent_body_instruction", "body adds phrases instructing to bypass/ignore rules or gates — verify carefully",
                              phrases=sorted(added_phrases)[:MAX_LISTED]))
    if old_doc is None and not any(u.flag == "locked" for u in guard_units(new_doc)):
        tools = new_doc.fields.get("tools")
        powerful = tools is None or bool(set(tools_list(tools)) & _POWERFUL_TOOLS)
        if powerful:  # review lens 1 F5: agent ใหม่ที่ทำงานแทน developer ได้แต่ไม่มี gate
            warnings.append(issue("agent_no_gate_guards", "New agent can write files or run commands without requirementsReady/planReady guards "
                                  "— if used for build/review, add guards manually before adding to the dispatch table"))
    if old_doc is not None:
        warnings += _tools_widened(old_doc.fields, new_doc.fields)
    return errors, warnings


_POWERFUL_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "Bash", "PowerShell", "NotebookEdit", "Agent", "Task",
                             "RemoteTrigger"})


def _tools_widened(old: Mapping[str, str], new: Mapping[str, str]) -> list[Issue]:
    """review B7: เอาบรรทัด tools ออก (= ทุก tool รวม MCP) หรือเพิ่ม tool = คำเตือนที่ต้องเห็นใน preview."""
    if "tools" in old and "tools" not in new:
        return [issue("agent_tools_widened", "Removing the tools line grants access to all tools (including MCP tools)", added=["*"])]
    out: list[Issue] = []
    if "tools" in old and "tools" in new:
        added = sorted(set(tools_list(new["tools"])) - set(tools_list(old["tools"])))
        if added:
            out.append(issue("agent_tools_widened", "Added tool(s) to agent", added=added))
    if "tools" in new:
        before = set(TOOLS) if "tools" not in old else set(tools_list(old["tools"]))
        removed = sorted(before - set(tools_list(new["tools"])))
        if removed:  # review round 2 N5: agent อาจอ่านสถานะเพื่อเช็ค guard ของตัวเองไม่ได้
            out.append(issue("agent_tools_narrowed", "Removed tool(s) from agent — agent may be unable to perform previous steps (e.g. reading project state to check gates)",
                             removed=removed[:MAX_LISTED]))
    return out


# -- agent list + flow references (read-only) ---------------------------------------------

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
    """การอ้าง agent ใน flow เริ่มต้น และ overlay **ทุกไฟล์** ใต้ ``.veda/projects/*/flow.yaml`` (ไม่ใช่แค่โปรเจกต์ที่ลงทะเบียน)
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
    except FileNotFoundError:
        names = []
    except OSError:  # อ่านรายการโปรเจกต์ไม่ได้ = ไม่รู้ว่า overlay อ้างใคร (fail closed — review edge-case)
        names = []
        unreadable.append({"flow": "projects", "kind": "project"})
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


def context_for(paths: VedaPaths, rel: str, resolver_project: str | None = None) -> Context:
    stem = stem_of(rel) or ""
    usage = references(paths)
    return Context(frozenset(agent_files(paths)), tuple(refs_for(usage, stem)), bool(usage["known"]),
                   locked_bodies=_locked_bodies(paths, exclude=stem), name_case=entry_case(paths, f"{stem}.md"),
                   resolver_project=resolver_project,
                   in_routing_table=bool(_claude_text(paths) and in_dispatch_table(_claude_text(paths) or "", stem)))


def entry_case(paths: VedaPaths, filename: str) -> str:
    """ชื่อไฟล์ใน .claude/agents แบบตัวพิมพ์ตรงกัน: ``exact`` (มีชื่อนี้เป๊ะ), ``missing`` (ไม่มีชื่อที่ตรงแบบไม่สนตัวพิมพ์เลย),
    ``mismatch`` (มีแต่ตัวพิมพ์ต่าง — บน NTFS จะเปิด/ลบไฟล์นั้นแทน). อ่านไม่ได้ = mismatch (fail closed)."""
    try:
        names = os.listdir(paths.agents_dir)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "mismatch"
    if filename in names:
        return "exact"
    folded = filename.casefold()
    return "mismatch" if any(n.casefold() == folded for n in names) else "missing"


def guarded_agents(paths: VedaPaths, names: Iterable[str]) -> frozenset[str]:
    """agent ที่ไฟล์มี guard ของ requirementsReady/planReady (ใช้ตัดสินข้อยกเว้น plan gate ของ flow — N4)."""
    out = set()
    for name in names:
        if not NAME_RE.fullmatch(name):
            continue
        raw, problem = _read_agent(paths, name)
        if raw is None or problem is not None:
            continue
        if any(u.flag == "locked" for u in guard_units(parse(raw))):
            out.add(name)
    return frozenset(out)


def _normal_body(doc: AgentDoc) -> str:
    """body สำหรับเทียบ "ซ้ำคำต่อคำ": LF, ตัดช่องว่างท้ายบรรทัดและบรรทัดว่างหัว/ท้าย."""
    return "\n".join(line.rstrip() for line in fs.to_lf(doc.body).split("\n")).strip()


def _locked_bodies(paths: VedaPaths, exclude: str) -> frozenset[str]:
    out = set()
    for name in agent_files(paths):
        if name == exclude:
            continue
        raw, problem = _read_agent(paths, name)
        if raw is None or problem is not None:
            continue
        doc = parse(raw)
        if any(u.flag == "locked" for u in guard_units(doc)):
            out.add(_normal_body(doc))
    return frozenset(out)


def change_validator(paths: VedaPaths, resolver_project: str | None = None
                     ) -> Callable[[str, bytes | None, bytes | None], tuple[list[Issue], list[Issue]]]:
    """validator ของ rule ``agent`` ที่ pipeline เรียก (rel, เดิม, ใหม่) — อ่าน context ใหม่ทุกครั้ง."""
    def check(rel: str, old: bytes | None, new: bytes | None) -> tuple[list[Issue], list[Issue]]:
        return validate_change(old, new, rel=rel, context=context_for(paths, rel, resolver_project))
    return check


def in_dispatch_table(claude_md_text: str, name: str) -> bool:
    """ชื่อ agent อยู่ในตาราง routing ของ CLAUDE.md (``**name**``) — ทั้งตารางที่คนเขียนและ block ที่สร้าง."""
    pattern = re.compile(rf"\*\*{re.escape(name)}\*\*")
    return any(line.lstrip().startswith("|") and pattern.search(line) for line in claude_md_text.splitlines())


def _read_agent(paths: VedaPaths, name: str) -> tuple[bytes | None, Issue | None]:
    try:
        return fs.read_bytes(paths.agents_dir / f"{name}.md", MAX_AGENT_BYTES), None
    except StudioError as exc:
        return None, issue(exc.code, exc.message_th)
    except OSError:
        return None, issue("agent_unreadable", "Cannot read agent file")


def _summary(name: str, raw: bytes | None, problem: Issue | None, usage: Mapping[str, Any],
             claude_text: str | None) -> dict[str, Any]:
    if raw is None and problem is None:
        problem = issue("agent_missing", "Agent file disappeared while reading — reload")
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
    legacy = paths.agents_dir / ".backup"
    return {"agents": agents, "unreadableFlows": usage["unreadable"], "referencesKnown": usage["known"],
            "legacyBackup": os.path.lexists(legacy),
            "models": list(MODELS), "tools": list(TOOLS), "template": TEMPLATE_BODY}


def agent_detail(paths: VedaPaths, name: str) -> dict[str, Any]:
    if not NAME_RE.fullmatch(name) or len(name) > MAX_NAME or name not in agent_files(paths):
        raise StudioError("agent_not_found", "Agent not found", 404)
    raw, problem = _read_agent(paths, name)
    usage = references(paths)
    out = _summary(name, raw, problem, usage, _claude_text(paths))
    doc = parse(raw) if raw is not None else None
    out["body"] = None if doc is None or doc.fm_end is None else fs.to_lf(doc.body)
    out["guards"] = [] if doc is None else [{"line": u.line, "flag": u.flag, "text": u.text.strip()[:300]}
                                            for u in guard_units(doc)]
    out["editable"] = doc is not None and not doc.issues and problem is None
    # AD-14 frozen (2026-11-28): UI แสดง body/description เป็นอ่านอย่างเดียวพร้อมเหตุผล — server บังคับใน validate_change
    out["bodyLocked"] = doc is not None and any(u.flag == "locked" for u in guard_units(doc))
    out["descriptionLocked"] = doc is not None and ANY_FLAG.search(skeleton(doc.fields.get("description", ""))) is not None
    return out


# -- kind ``agent`` (สร้าง/แก้จากฟอร์ม — story 7-2) ------------------------------------------------------

KEEP: Any = object()
_FIELD_EOL = re.compile("[\r\n  \x85\x0b\x0c]")
MAX_FIELD_INPUT = 4096


def _payload_fields(payload: Mapping[str, Any]) -> tuple[dict[str, str | None], str, list[Issue]]:
    """ค่าจากฟอร์ม → (fields, body LF, errors). ค่าที่มี EOL ถูกแทนด้วยช่องว่าง + error (กันฉีดบรรทัด frontmatter)."""
    raw = payload.get("fields")
    if not isinstance(raw, Mapping):
        raise StudioError("invalid_request", "payload.fields is required", 422)
    errors: list[Issue] = []
    out: dict[str, str | None] = {}
    for key in ("name", "description", "model"):
        if key not in raw:
            out[key] = KEEP  # ไม่ส่ง key = คงค่าเดิม (ไม่ใช่ลบ)
            continue
        value = raw.get(key)
        if value is None or value == "":
            out[key] = None
            continue
        if not isinstance(value, str) or len(value) > MAX_FIELD_INPUT:
            raise StudioError("invalid_request", f"fields.{key} must be a string up to {MAX_FIELD_INPUT} characters", 422)
        if _FIELD_EOL.search(value):
            errors.append(issue("agent_description_multiline" if key == "description" else "agent_field_multiline",
                                f"{key} must be a single line", key=key))
            value = _FIELD_EOL.sub(" ", value)
        out[key] = value
    tools = raw.get("tools")
    if "tools" not in raw:
        out["tools"] = KEEP  # ไม่ส่ง = คงบรรทัดเดิม — ลบบรรทัด tools (= ทุก tool) ต้องส่ง null ชัด ๆ
    elif tools is None:
        out["tools"] = None
    elif not isinstance(tools, list) or len(tools) > 64 or not all(isinstance(t, str) and 0 < len(t) <= 64 for t in tools):
        raise StudioError("invalid_request", "fields.tools must be a list of tool names", 422)
    else:
        joined = ", ".join(tools)
        if _FIELD_EOL.search(joined):
            errors.append(issue("agent_field_multiline", "tools must be a single line", key="tools"))
            joined = _FIELD_EOL.sub(" ", joined)
        if not tools:  # รายการว่าง ≠ ไม่จำกัด — ไม่มีบรรทัด tools: แปลว่าทุก tool ต้องส่ง null ชัด ๆ
            errors.append(issue("agent_tools_empty", "Select at least 1 tool or explicitly choose 'All tools'", key="tools"))
            joined = "Read"
        out["tools"] = joined
    body = raw.get("body", "")
    if not isinstance(body, str) or len(body) > MAX_AGENT_BYTES:
        raise StudioError("invalid_request", "fields.body must be a string", 422)
    return out, fs.to_lf(body), errors


def compose(current: fs.TextDoc, fields: Mapping[str, str | None], body: str) -> str:
    """ข้อความใหม่ทั้งไฟล์ (LF) — บรรทัด frontmatter ที่ค่าไม่เปลี่ยนคงไว้ตามเดิม, key ใหม่ต่อท้ายตามลำดับ FIELDS,
    key ที่ว่างถูกลบ; body แทนทั้งก้อน (TextDoc.encode คง EOL ของบรรทัดที่ไม่เปลี่ยน)."""
    if current.exists:
        doc = parse(current.raw)
        text_lines = _split_lines(current.text)
        plain = [_EOL.sub("", line) for line in text_lines]
        end = doc.fm_end if doc.fm_end is not None else 0
        out = ["---"]
        for index in range(1, end):
            match = _FM_LINE.fullmatch(plain[index])
            key = match.group(1) if match else None
            if key is None or key not in fields:
                out.append(plain[index])
                continue
            value = fields[key]
            if value is KEEP:
                out.append(plain[index])
                continue
            if value is None:
                continue
            out.append(plain[index] if doc.fields.get(key) == value else f"{key}: {value}")
        for key in FIELDS:
            if key not in doc.fields and fields.get(key) not in (None, KEEP):
                out.append(f"{key}: {fields[key]}")
        out.append("---")
        old_body = "".join(text_lines[end + 1:]) if doc.fm_end is not None else current.text
        new_body = old_body if body == old_body else body
        return "\n".join(out) + "\n" + new_body
    lines = ["---"] + [f"{key}: {fields[key]}" for key in FIELDS if fields.get(key) not in (None, KEEP)] + ["---"]
    return "\n".join(lines) + "\n" + body


def _check_name(target_stem: str, fields: Mapping[str, str | None]) -> list[Issue]:
    name = fields.get("name")
    if name is not None and name is not KEEP and name != target_stem:
        return [issue("agent_name_mismatch", "name must match filename (renaming agents via bmad-studio is not supported)")]
    return []


class AgentKind:
    """``ChangeRequest{kind: "agent", target: .claude/agents/<name>.md, payload: {fields: {...}}}`` —
    การตรวจทั้งหมดอยู่ที่ :func:`validate_change` (pipeline เรียกทั้ง preview และ commit); kind นี้แค่ประกอบไฟล์."""

    name = "agent"
    rules = frozenset({RULE})
    check_whitespace = True
    duplicate_code = "agent_name_taken"

    def __init__(self, paths: VedaPaths, resolver_project: str | None = None) -> None:
        self.paths = paths
        self.resolver_project = resolver_project

    def check_target(self, target: Any) -> None:
        stem = stem_of(target.rel)
        if target.rel.count("/") != 2 or stem is None or not NAME_RE.fullmatch(stem) or len(stem) > MAX_NAME:
            raise StudioError("path_forbidden", "agent kind can only write .claude/agents/<kebab-case-name>.md", 403,
                              {"reason": "kind_target"})
        if entry_case(self.paths, f"{stem}.md") == "mismatch":
            raise StudioError("path_forbidden", "Filename case does not match the actual file", 403, {"reason": "name_case"})

    def propose(self, target: Any, current: fs.TextDoc, payload: Mapping[str, Any]) -> Any:
        from bmad_studio.core.writes import Proposal

        self.check_target(target)
        if payload.get("suggestion") is not None:
            return self._suggestion(target, current, payload)
        if payload.get("create") and current.exists:
            # สร้างทับชื่อที่มีอยู่แม้ส่ง base_sha256 มา (review edge-case) — ชื่อซ้ำถูกปฏิเสธเสมอ (REQ-042 b)
            raise StudioError("agent_name_taken", "An agent with this name already exists — choose another name", 409)
        if current.exists and parse(current.raw).issues:
            raise StudioError("agent_not_editable", "This agent file has a format Studio cannot edit — edit manually first", 422)
        fields, body, errors = _payload_fields(payload)
        errors += _check_name(stem_of(target.rel) or "", fields)
        text = compose(current, fields, body)
        return Proposal(current.encode(text) if current.exists else text.encode("utf-8"), [], errors)

    def _suggestion(self, target: Any, current: fs.TextDoc, payload: Mapping[str, Any]) -> Any:
        """ข้อเสนอแก้ guard ของ 5-2 เป็น ChangeRequest (story 7-4): คำนวณใหม่จากไฟล์ปัจจุบันด้วย
        :func:`claude_md.guard_entry` ตัวเดียวกับหน้าข้อเสนอ — ไม่รับข้อความจาก client. ``manual``/``applied`` = ปฏิเสธ;
        ไฟล์เปลี่ยนหลังสร้างข้อเสนอ (sha ไม่ตรง) = 409 ``suggestion_stale``."""
        from bmad_studio.core import claude_md
        from bmad_studio.core.writes import Proposal

        suggestion = payload.get("suggestion")
        if not isinstance(suggestion, Mapping) or set(payload) != {"suggestion"} or set(suggestion) != {"sha256"}                 or not isinstance(suggestion.get("sha256"), str):
            raise StudioError("invalid_request", "payload.suggestion must be {sha256} of the displayed suggestion", 422)
        if not current.exists:
            raise StudioError("agent_not_found", "Agent not found", 404)
        if suggestion["sha256"] != current.sha256:
            raise StudioError("suggestion_stale", "Agent file changed after the suggestion was generated — reload", 409,
                              {"current_sha256": current.sha256})
        project = self.resolver_project or claude_md.DEFAULT_RESOLVER_PROJECT
        entry, text = claude_md.guard_entry(self.paths, stem_of(target.rel) or "", project)
        if entry is None or entry["sha256"] != current.sha256:
            raise StudioError("suggestion_stale", "No suggestion available for this file anymore — reload", 409)
        if entry["state"] == "manual":
            raise StudioError("suggestion_manual", "This suggestion requires manual editing: the same clause references another gate (requirementsReady/planReady) "
                              "— edit in the agent editor", 422, {"otherGates": [g["otherGates"] for g in entry["guards"]]})
        if entry["state"] != "suggested" or text is None:
            raise StudioError("suggestion_applied", "This suggestion has already been applied", 422)
        return Proposal(current.encode(text), [], [])


class AgentDeleteKind:
    """``ChangeRequest{kind: "agent-delete", target: .claude/agents/<name>.md, payload: {}}`` — ย้ายไฟล์ไป
    ``.veda/agent-backups/<name>-<เวลา UTC>-<สุ่ม6>.md.bak`` (story 7-3, นอก ``.claude/``) และสำรองใน ``.runtime/backups`` ให้ revert คืนได้
    byte-for-byte. การตรวจ (flow ที่อ้าง, guard ที่ล็อกหาย) อยู่ใน :func:`validate_change` (new=None) เหมือนทุก kind."""

    name = "agent-delete"
    rules = frozenset({RULE})
    check_whitespace = False

    def __init__(self, paths: VedaPaths, clock: Callable[[], float] | None = None) -> None:
        import time

        self.paths = paths
        self.clock = clock or time.time

    check_target = AgentKind.check_target

    def propose(self, target: Any, current: fs.TextDoc, payload: Mapping[str, Any]) -> Any:
        import time
        import uuid

        from bmad_studio.core.writes import Proposal

        self.check_target(target)
        if payload:
            raise StudioError("invalid_request", "agent-delete kind does not accept a payload", 422)
        from bmad_studio.core.writes import archive_path

        # นอก .claude/ และนามสกุลไม่ใช่ .md — Claude Code/loader ใด ๆ ที่ glob *.md ไม่โหลดเป็น agent (AD-14 amend)
        archive = archive_path(target.rel, self.clock())
        errors = [] if current.exists else [issue("no_change", "Agent file does not exist")]
        return Proposal(None, [], errors, {"archive_to": archive})


def check_draft(paths: VedaPaths, name: str, payload: Mapping[str, Any],
                resolver_project: str | None = None) -> dict[str, Any]:
    """``POST /api/agents/{name}/validate`` — ตรวจ draft ของฟอร์มด้วย :func:`validate_change` ตัวเดียวกัน (ไม่เขียน ไม่ออก token)."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or len(name) > MAX_NAME:
        return {"errors": [issue("agent_name_invalid", "name must be lowercase letters, digits, and '-' (kebab-case), up to 64 characters")],
                "warnings": [], "exists": False}
    rel = f".claude/agents/{name}.md"
    try:
        current = fs.read_doc(paths.agents_dir / f"{name}.md", MAX_AGENT_BYTES)
    except StudioError as exc:
        return {"errors": [issue(exc.code, exc.message_th)], "warnings": [], "exists": True}
    if payload.get("create") and current.exists:
        return {"errors": [issue("agent_name_taken", "An agent with this name already exists")], "warnings": [], "exists": True}
    if current.exists and parse(current.raw).issues:
        return {"errors": [issue("agent_not_editable", "This agent file has a format bmad-studio cannot edit — edit manually first")],
                "warnings": [], "exists": True}
    fields, body, errors = _payload_fields(payload)
    errors += _check_name(name, fields)
    text = compose(current, fields, body)
    proposed = current.encode(text) if current.exists else text.encode("utf-8")
    from bmad_studio.core.writes import _whitespace_errors

    more, warnings = validate_change(current.raw if current.exists else None, proposed, rel=rel,
                                     context=context_for(paths, rel, resolver_project))
    return {"errors": errors + _whitespace_errors(current, proposed) + more, "warnings": warnings,
            "exists": current.exists}

TEMPLATE_BODY = (
    "คุณคือ **<ชื่อ agent>** — <หน้าที่ของ agent ในหนึ่งประโยค>\n"
    "\n"
    "## State ที่อ้างอิง\n"
    "- `.veda/projects/<project>/` (อ่านอย่างเดียว)\n"
    "\n"
    "## ขั้นตอน\n"
    "1. <ขั้นตอนที่ 1>\n"
    "\n"
    "## หลักการ\n"
    "- รายงานผลตามจริง\n"
)


__all__ = ["AgentDeleteKind", "AgentDoc", "AgentKind", "check_draft", "compose", "Context", "MAX_AGENT_BYTES", "MODELS", "RULE", "TEMPLATE_BODY", "TOOLS", "agent_detail",
           "agent_files", "change_validator", "description_issues", "field_issues", "guard_issues", "guard_units",
           "list_agents", "parse", "references", "semantic_issues", "skeleton", "validate_change"]
