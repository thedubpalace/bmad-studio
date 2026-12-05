"""REQ-052 (amended 2026-11-30): the product is English (web UI, API errors, CLI output, ``lang="en"``).

AC (d) served HTML has ``lang="en"`` · (e) no Thai (U+0E00-U+0E7F) in user-facing strings of the UI and of the
server/CLI · (f) the i18n module is named after its language and nothing imports ``i18n/th``.

The web sources are scanned by ``web/src/language.test.ts`` (vitest, real parser for comments). This file covers
the server, the CLI (including ``openapi`` and ``flow schema`` output), package metadata, stylesheets, the
default flow template and the HTML entry page.

Thai stays allowed where it is data, not product text: content the app writes into veda (CLAUDE.md marker
blocks, the new-agent template; veda docs are Thai) and regex patterns that must recognise Thai wording. Those are
listed by name in ``PY_ALLOWED`` so a new Thai error message in the same module still fails. Comments and
docstrings may be in any language, except docstrings that reach users (OpenAPI is checked separately).
"""
from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

from ruamel.yaml import YAML

from bmad_studio.cli.main import _openapi
from bmad_studio.core.flow.schema import json_schema_text
from bmad_studio.core.settings import REPO_ROOT

THAI = re.compile("[฀-๿]")
WEB_SRC = REPO_ROOT / "web" / "src"
PY_SRC = REPO_ROOT / "src" / "bmad_studio"
REGEX_CALLS = {"re.compile", "re.search", "re.match", "re.fullmatch", "re.finditer", "re.findall", "re.sub",
               "re.split"}

# (module path relative to src/bmad_studio, enclosing def or assignment target) -> why Thai is allowed
PY_ALLOWED: dict[tuple[str, str], str] = {
    ("core/agents.py", "TEMPLATE_BODY"): "default body of a new agent file in veda (.claude/agents, Thai docs)",
    ("core/claude_md.py", "ANCHORS"): "headings of veda CLAUDE.md that marker blocks are inserted under",
    ("core/claude_md.py", "DISPATCH_HEADER"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "_SCOPED_NOTE"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "resolver_lines"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "dispatch_lines"): "text written into veda CLAUDE.md",
    ("core/claude_md.py", "defect_lines"): "text written into veda CLAUDE.md (defect-tracking block, story 9-1)",
    ("core/claude_md.py", "guard_note"): "text written into agent/CLAUDE.md guards (must match exactly, AD-14)",
}


def _is_regex_pattern(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """True only for the pattern argument of a ``re`` call (review 964f3d5 N2: not the subject string)."""
    call = parents.get(node)
    while isinstance(call, (ast.BinOp, ast.JoinedStr, ast.FormattedValue)):  # pattern built from pieces
        node, call = call, parents.get(call)
    if isinstance(call, ast.keyword):  # re.search(pattern=...)
        return call.arg == "pattern" and isinstance(parents.get(call), ast.Call) and \
            ast.unparse(parents[call].func) in REGEX_CALLS
    return isinstance(call, ast.Call) and ast.unparse(call.func) in REGEX_CALLS and \
        bool(call.args) and call.args[0] is node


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
        if _is_regex_pattern(node, parents):
            found.append((node.lineno, "<regex>"))
            continue
        context, parent = "<module>", parents.get(node)
        while parent is not None:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                context = parent.name
                break
            if isinstance(parent, (ast.Assign, ast.AnnAssign)):
                targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
                context = ",".join(ast.unparse(t) for t in targets)
                break
            parent = parents.get(parent)
        found.append((node.lineno, context))
    return sorted(found)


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
    probe.write_text(
        'MESSAGES = {"x": "ไม่พบไฟล์"}\n'
        'PAT = re.compile("ข้าม")\n'
        'def f():\n    return "ผิด"\n'
        'MSG = re.match(r"(.*)", "ไม่อนุญาต").group(1)\n'  # the subject of a regex call is not a pattern
        'P2 = re.compile("(?:" + "ส่ง" + ")")\n'
        'P3 = re.search(pattern="แทน", string=s)\n',
        encoding="utf-8")
    assert _py_thai_strings(probe) == [
        (1, "MESSAGES"), (2, "<regex>"), (4, "f"), (5, "MSG"), (6, "<regex>"), (7, "<regex>")]


def test_docstrings_are_never_used_as_messages() -> None:
    """Docstrings are exempt from the scan, so nothing may turn one into a message (review 964f3d5 N3)."""
    hits = [f"{p.relative_to(PY_SRC).as_posix()}" for p in sorted(PY_SRC.rglob("*.py"))
            if "__doc__" in p.read_text(encoding="utf-8") or "getdoc(" in p.read_text(encoding="utf-8")]
    assert hits == []


def test_openapi_output_is_english() -> None:
    """``bmad-studio openapi`` prints route docstrings as descriptions: CLI output (REQ-052 scope 3)."""
    text = json.dumps(_openapi(), ensure_ascii=False)
    assert THAI.findall(text) == []


def test_flow_json_schema_is_english() -> None:
    assert not THAI.search(json_schema_text())


def test_default_flow_template_values_are_english() -> None:
    """Comments in the template may be Thai (it is copied into veda); loaded values are shown in the UI."""
    data = YAML(typ="safe").load((PY_SRC / "defaults" / "flow.default.yaml").read_text(encoding="utf-8"))
    assert not THAI.search(json.dumps(data, ensure_ascii=False))


def test_package_metadata_is_english() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not THAI.search(project["description"])
    assert not THAI.search(ast.get_docstring(ast.parse((PY_SRC / "__init__.py").read_text(encoding="utf-8"))) or "")


def test_stylesheets_have_no_thai_outside_comments() -> None:
    """CSS ``content:`` is user-visible text."""
    hits = []
    for path in sorted((WEB_SRC / "styles").glob("*.css")):
        code = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
        hits += [path.name for line in code.splitlines() if THAI.search(line)]
    assert hits == []


def test_scripts_and_html_entry_are_english() -> None:
    for path in (REPO_ROOT / "start-service.ps1", REPO_ROOT / "web" / "index.html"):
        assert not THAI.search(path.read_text(encoding="utf-8")), path.name
    assert '<html lang="en">' in (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")


def test_i18n_module_is_named_after_its_language() -> None:
    names = sorted(p.name for p in (WEB_SRC / "i18n").iterdir() if p.is_file())
    assert names == ["en.ts"]
    importers = [p.relative_to(REPO_ROOT).as_posix() for p in sorted(WEB_SRC.rglob("*.ts*"))
                 if re.search(r"""i18n/th["']""", p.read_text(encoding="utf-8"))]
    assert importers == []
    assert (WEB_SRC / "language.test.ts").is_file()  # the web-source scan lives there
