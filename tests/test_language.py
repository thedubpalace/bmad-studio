"""REQ-052 (amended 2026-11-30): the product is English (web UI, API errors, CLI output, ``lang="en"``).

AC (d) served HTML has ``lang="en"`` · (e) no Thai (U+0E00-U+0E7F) in user-facing strings of the UI and of the
server/CLI · (f) the i18n module is named after its language and nothing imports ``i18n/th``.

Thai stays allowed where it is data, not product text: content the app writes into veda (CLAUDE.md marker
blocks, the new-agent template; veda docs are Thai) and detectors that must recognise Thai wording. Those are
listed by name in ``PY_ALLOWED`` so a new Thai error message in the same module still fails.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from bmad_studio.core.flow.schema import json_schema_text
from bmad_studio.core.settings import REPO_ROOT

THAI = re.compile("[฀-๿]")
WEB_SRC = REPO_ROOT / "web" / "src"
PY_SRC = REPO_ROOT / "src" / "bmad_studio"

# (module path relative to src/bmad_studio, enclosing def or assignment target) -> why Thai is allowed
PY_ALLOWED: dict[tuple[str, str], str] = {
    ("core/agents.py", "TEMPLATE_BODY"): "default body of a new agent file in veda (.claude/agents, Thai docs)",
    ("core/claude_md.py", "ANCHORS"): "headings of veda CLAUDE.md that marker blocks are inserted under",
    ("core/claude_md.py", "DISPATCH_HEADER"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "_SCOPED_NOTE"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "resolver_lines"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "dispatch_lines"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "guard_note"): "text written into agent/CLAUDE.md guards (must match exactly, AD-14)",
}


def _strip_ts_comments(source: str) -> str:
    """Blank out // and /* */ comments; keep string, template and JSX text (comments may be in any language)."""
    out: list[str] = []
    i, n, quote = 0, len(source), None
    while i < n:
        ch = source[i]
        if quote is None:
            if source.startswith("//", i):
                end = source.find("\n", i)
                end = n if end < 0 else end
                out.append(" " * (end - i))
                i = end
                continue
            if source.startswith("/*", i):
                end = source.find("*/", i + 2)
                end = n if end < 0 else end + 2
                out.append(re.sub(r"[^\n]", " ", source[i:end]))
                i = end
                continue
            if ch in "\"'`":
                quote = ch
            out.append(ch)
            i += 1
        else:
            if ch == "\\":
                out.append(source[i:i + 2])
                i += 2
                continue
            if ch == quote or (ch == "\n" and quote != "`"):
                quote = None
            out.append(ch)
            i += 1
    return "".join(out)


def _ts_sources() -> list[Path]:
    return [p for p in sorted(WEB_SRC.rglob("*.ts*")) if ".test." not in p.name and p.suffix in {".ts", ".tsx"}]


def test_ts_comment_stripper_keeps_strings_and_drops_comments() -> None:
    stripped = _strip_ts_comments('const a = "ก"; // ข\n/* ค */ const b = `ง ${x}`; const c = "http://x";\n<p>จ</p>')
    assert "ก" in stripped and "ง" in stripped and "จ" in stripped and "http://x" in stripped
    assert "ข" not in stripped and "ค" not in stripped


def test_web_ui_sources_have_no_thai_outside_comments() -> None:
    files = _ts_sources()
    assert any(p.name == "en.ts" for p in files)
    hits = [f"{p.relative_to(REPO_ROOT)}:{k}"
            for p in files
            for k, line in enumerate(_strip_ts_comments(p.read_text(encoding="utf-8")).splitlines(), 1)
            if THAI.search(line)]
    assert hits == []


def _py_thai_strings(path: Path) -> list[tuple[int, str]]:
    """Thai string constants that are not docstrings, as (line, context). Context = enclosing def/assignment."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    docstrings = {
        id(node.body[0].value) for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)
    }
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and THAI.search(node.value)):
            continue
        if id(node) in docstrings or len(node.value) == 1:  # single characters = Unicode range bounds
            continue
        context, parent = "<module>", parents.get(node)
        while parent is not None:
            if isinstance(parent, ast.Call) and ast.unparse(parent.func) in {"re.compile", "re.search", "re.match"}:
                context = "<regex>"  # detectors that must recognise Thai wording
                break
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                context = parent.name
                break
            if isinstance(parent, (ast.Assign, ast.AnnAssign)):
                targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
                context = ",".join(ast.unparse(t) for t in targets)
                break
            parent = parents.get(parent)
        found.append((node.lineno, context))
    return found


def test_server_and_cli_strings_have_no_thai_except_veda_content_and_detectors() -> None:
    hits = []
    for path in sorted(PY_SRC.rglob("*.py")):
        module = path.relative_to(PY_SRC).as_posix()
        for line, context in _py_thai_strings(path):
            if context == "<regex>" or (module, context) in PY_ALLOWED:
                continue
            hits.append(f"{module}:{line} ({context})")
    assert hits == []


def test_python_scan_catches_a_new_thai_message(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text('MESSAGES = {"x": "ไม่พบไฟล์"}\nPAT = re.compile("ข้าม")\ndef f():\n    return "ผิด"\n',
                     encoding="utf-8")
    assert _py_thai_strings(probe) == [(1, "MESSAGES"), (2, "<regex>"), (4, "f")]


def test_flow_json_schema_is_english() -> None:
    assert not THAI.search(json_schema_text())


@pytest.mark.parametrize("page", [REPO_ROOT / "web" / "index.html"])
def test_html_sources_declare_english(page: Path) -> None:
    text = page.read_text(encoding="utf-8")
    assert '<html lang="en">' in text and not THAI.search(text)


def test_i18n_module_is_named_after_its_language() -> None:
    names = sorted(p.name for p in (WEB_SRC / "i18n").iterdir() if p.is_file())
    assert names == ["en.ts"]
    importers = [p.relative_to(REPO_ROOT).as_posix() for p in sorted(WEB_SRC.rglob("*.ts*"))
                 if re.search(r"""i18n/th["']""", p.read_text(encoding="utf-8"))]
    assert importers == []
