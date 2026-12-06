"""Story 9-2 — ``core.defects.classify/summarize/record_command`` (REQ-073 d, AD-16, amendment N1)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import pytest

from bmad_studio.adapters.memory_vault import VaultNote
from bmad_studio.core import defects
from bmad_studio.core.defect_convention import parse_lesson
from bmad_studio.core.paths import VedaPaths

from .vaultkit import lesson

SHA = "c375cc3e6c4c9a1e7c6909ca60b370b226154451"
SHORT = "3aba737"


@dataclass
class Ctx:
    known: set[str] = field(default_factory=lambda: {"alpha", "beta"})
    repos: dict[str, str] = field(default_factory=lambda: {"alpha": "https://github.com/o/alpha"})
    files: set[tuple[str, str]] = field(default_factory=set)
    memory_url: str | None = "http://127.0.0.1:5022"
    memory_root: str | None = "C:/tools/agent-memory"

    def project_known(self, project: str) -> bool:
        return project in self.known

    def repo_url(self, project: str) -> str | None:
        return self.repos.get(project)

    def evidence_exists(self, project: str, relpath: str) -> bool:
        return (project, relpath) in self.files


def note(text: str, path: str = "lessons/x.md") -> VaultNote:
    return VaultNote(path, parse_lesson(text))


def run(text: str, ctx: Ctx | None = None) -> dict:
    return defects.classify(note(text), ctx or Ctx())


# -- status: prevented > fixed > open ---------------------------------------------------------------------------

@pytest.mark.parametrize("kwargs, status", [
    ({}, "open"),
    ({"tags": "[defect, fixed]"}, "fixed"),
    ({"sections": f"## Fix\n\nfixed in {SHORT}"}, "fixed"),
    ({"sections": "## Fix\n\nno sha here, just words"}, "open"),
    ({"sections": "## Fix\n\nFIXED IN ABCDEF1"}, "open"),  # SHA ต้องเป็นตัวพิมพ์เล็ก
    ({"sections": "## Verification\n\nnpm --prefix web run build"}, "prevented"),
    ({"sections": "## Verification\n\n   "}, "open"),
    ({"extra": "promoted_to: ['[[strategies/x]]']"}, "prevented"),
    ({"extra": "promoted_to: []"}, "open"),
    ({"extra": "promoted_to: ['[[s]]']", "tags": "[defect, fixed]", "sections": f"## Fix\n\n{SHORT}"}, "prevented"),
    ({"tags": "[defect, fixed]", "sections": "## Verification\n\npytest -q"}, "prevented"),
])
def test_status_order(kwargs: dict, status: str) -> None:
    assert run(lesson(**kwargs))["status"] == status


@pytest.mark.parametrize("seen, expected, recurring", [
    (1, 1, False), (2, 2, True), (5, 5, True), ("two", 1, False), ('"2"', 1, False), (0, 1, False), (-3, 1, False),
    ("true", 1, False), ("[2]", 1, False), ("2.5", 1, False)])
def test_seen_and_recurring(seen: object, expected: int, recurring: bool) -> None:
    d = run(lesson(seen=seen))
    assert d["seen"] == expected and d["recurring"] is recurring
    assert d["needsPromote"] is recurring and d["promoted"] is False


def test_recurring_promoted_does_not_need_promote() -> None:
    d = run(lesson(seen=3, extra="promoted_to: ['[[strategies/x]]']"))
    assert (d["recurring"], d["promoted"], d["needsPromote"], d["status"]) == (True, True, False, "prevented")


def test_last_seen_and_dates() -> None:
    d = run(lesson(created="2026-12-01T10:00:00+07:00"))
    assert d["created"] == "2026-12-01T03:00:00Z" and d["lastSeen"] == d["created"]
    d = run(lesson(extra="last_seen: 2026-12-04T09:30:00+07:00"))
    assert d["lastSeen"] == "2026-12-04T02:30:00Z"
    d = run(lesson(created="2026-12-01"))
    assert d["created"] == "2026-12-01"


# -- fixRefs: ## Fix + (N1) ## What happened when tagged fixed ------------------------------------------------------

def test_fix_refs_from_fix_section_with_github_url() -> None:
    d = run(lesson(sections=f"## Fix\n\ncommit {SHORT} then {SHA} and {SHORT} again"))
    assert d["fixRefs"] == [{"sha": SHORT, "url": f"https://github.com/o/alpha/commit/{SHORT}"},
                            {"sha": SHA, "url": f"https://github.com/o/alpha/commit/{SHA}"}]


def test_fix_refs_from_what_happened_when_tagged_fixed() -> None:
    d = run(lesson(tags="[defect, fixed]", what=f"Shipped broken bundle; fixed in {SHORT} (see {SHA})"))
    assert [r["sha"] for r in d["fixRefs"]] == [SHORT, SHA] and d["status"] == "fixed"


@pytest.mark.parametrize("fix, expected", [
    ("effaced and defaced, deadbeef", []),          # ไม่มีตัวเลข = ไม่ใช่ SHA (AD-16 ratified 2026-12-06)
    ("commit 1234567", ["1234567"]),                # ## Fix: ตัวเลขล้วนนับ (ต้องมีตัวเลขอย่างเดียว)
    ("a1b2c3d and effaced", ["a1b2c3d"]),
])
def test_fix_section_digit_rule(fix: str, expected: list[str]) -> None:
    d = run(lesson(sections=f"## Fix\n\n{fix}"))
    assert [r["sha"] for r in d["fixRefs"]] == expected
    assert d["status"] == ("fixed" if expected else "open")


def test_what_happened_needs_digit_and_letter() -> None:
    d = run(lesson(tags="[defect, fixed]", what="1234567 effaced a1b2c3d"))
    assert [r["sha"] for r in d["fixRefs"]] == ["a1b2c3d"]


@pytest.mark.parametrize("field", ["created", "last_seen"])
@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00"])
def test_datetime_range_edges_do_not_raise(field: str, value: str) -> None:
    text = lesson(extra=f"last_seen: {value}") if field == "last_seen" else lesson(created=value)
    d = run(text)
    assert d["lastSeen"] and d["lastSeen"].startswith(value[:4])
    assert defects.iso(datetime.fromisoformat(value)) is not None


WEIRD_VALUES = ["", "~", "[]", "{}", "[1, 2]", "{a: 1}", "0", "-1", "true", "1.5", "!!binary aGk=",
                "0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00", "0001-01-01", "9999-12-31",
                "'x' ", "[[nested]]", ".nan", ".inf"]


@pytest.mark.parametrize("key", ["title", "project", "agent", "created", "last_seen", "seen", "promoted_to", "status"])
def test_classify_never_raises_on_odd_frontmatter(key: str) -> None:
    for value in WEIRD_VALUES:
        text = f"---\ntype: lesson\ntags: [defect]\n{key}: {value}\n---\n\n## What happened\n\nx reviews/a.md\n"
        try:
            record = parse_lesson(text)
        except Exception:  # noqa: BLE001 — reader นับเป็น unreadable อยู่แล้ว
            continue
        defects.classify(VaultNote("lessons/x.md", record), Ctx())


def test_collect_skips_and_counts_failing_note(monkeypatch: pytest.MonkeyPatch) -> None:
    real = defects.classify
    monkeypatch.setattr(defects, "classify",
                        lambda n, c: (_ for _ in ()).throw(OverflowError("x")) if n.path == "lessons/bad.md" else real(n, c))
    items, failed = defects.collect([note(lesson("ok")), note(lesson("bad"), "lessons/bad.md")], Ctx())
    assert [d["title"] for d in items] == ["ok"] and failed == 1


def test_fix_refs_both_sources_dedup() -> None:
    d = run(lesson(tags="[defect, fixed]", what=f"fixed in {SHORT}", sections=f"## Fix\n\n{SHA}\n{SHORT}"))
    assert [r["sha"] for r in d["fixRefs"]] == [SHA, SHORT]


@pytest.mark.parametrize("what", [
    f"Mentioned {SHORT} while investigating",      # ไม่มี tag fixed → ไม่เก็บจาก What happened
    "hash deadbeefcafe in a log line",
])
def test_no_fix_refs_from_what_happened_without_fixed_tag(what: str) -> None:
    d = run(lesson(what=what))
    assert d["fixRefs"] == [] and d["status"] == "open"


@pytest.mark.parametrize("what", [
    "Ran on 20261205 with 1867 passed and 1234567 items",  # ตัวเลขล้วน
    "the cache was effaced then defaced, see facade and deadbeef",  # คำ hex ล้วนไม่มีตัวเลข
    "Bundle index-BMZq4M_t.js and ABCDEF12 uppercase",     # ไม่ใช่ lowercase hex / ติดตัวอักษรอื่น
    f"sha256 {'a' * 64}",                                  # ยาวเกิน 40
    "xdeadbeefx and deadbee_1",                            # ไม่ word-bounded
])
def test_no_false_positive_shas_even_when_fixed(what: str) -> None:
    d = run(lesson(tags="[defect, fixed]", what=what))
    assert d["fixRefs"] == [] and d["status"] == "fixed"


@pytest.mark.parametrize("repo", [None, "https://gitlab.com/o/alpha", "http://github.com/o/alpha",
                                  "https://github.com/o", "https://github.com/o/a/b", "https://github.com.evil/o/a",
                                  "javascript:alert(1)"])
def test_fix_url_only_for_github_repo(repo: str | None) -> None:
    ctx = Ctx(repos={} if repo is None else {"alpha": repo})
    if repo is not None:
        ctx.repos = {}
        assert defects.github_repo(repo) is None
    d = run(lesson(sections=f"## Fix\n\n{SHORT}"), ctx)
    assert d["fixRefs"] == [{"sha": SHORT, "url": None}]


@pytest.mark.parametrize("repo, expected", [
    ("https://github.com/thedubpalace/bmad-studio", "https://github.com/thedubpalace/bmad-studio"),
    ("https://github.com/o/r.git", "https://github.com/o/r"), ("https://github.com/o/r/", "https://github.com/o/r")])
def test_github_repo_normalised(repo: str, expected: str) -> None:
    assert defects.github_repo(repo) == expected


# -- evidence + project ----------------------------------------------------------------------------------------

def test_evidence_exists_and_missing_and_traversal() -> None:
    ctx = Ctx(files={("alpha", "reviews/9-1-x.md")})
    text = lesson(what="Sent back in reviews/9-1-x.md; see retros/epic-9.md. Also reviews/../secret.md, "
                       "reviews/a/b.md, reviews/..md and reviews/9-1-x.md again.",
                  rule="Check .veda/projects/alpha/reviews/9-1-x.md.bak too")
    d = run(text, ctx)
    assert d["evidence"] == [{"kind": "review", "path": "reviews/9-1-x.md", "exists": True},
                             {"kind": "retro", "path": "retros/epic-9.md", "exists": False}]


def test_unknown_project_is_text_and_has_no_links() -> None:
    ctx = Ctx(files={("ghost", "reviews/r.md")}, repos={"ghost": "https://github.com/o/ghost"})
    d = run(lesson(project="ghost", what="see reviews/r.md", sections=f"## Fix\n\n{SHORT}"), ctx)
    assert d["projectKnown"] is False and d["project"] == "ghost"
    assert d["evidence"] == [{"kind": "review", "path": "reviews/r.md", "exists": False}]
    assert d["fixRefs"] == [{"sha": SHORT, "url": None}]
    d = run(lesson(project=None))
    assert d["project"] is None and d["projectKnown"] is False
    d = run(lesson(project="Alpha"))  # ต้องตรงตัวพิมพ์
    assert d["projectKnown"] is False


def test_fields_shape() -> None:
    d = defects.classify(note(lesson("Shape", sections="## Verification\n\npytest -q"), "lessons/2026-x.md"), Ctx())
    assert d["id"] == "lessons/2026-x" and d["notePath"] == "lessons/2026-x.md"
    assert (d["title"], d["agent"], d["tags"]) == ("Shape", "reviewer", ["defect", "deploy"])
    assert (d["what"], d["cause"], d["rule"], d["verification"]) == (
        "Something happened", "Root", "Do X next time", "pytest -q")
    assert d["memoryUrl"] == "http://127.0.0.1:5022"


def test_project_context_evidence(tmp_path: Path) -> None:
    root = tmp_path / "veda"
    (root / ".veda" / "projects" / "alpha" / "reviews").mkdir(parents=True)
    (root / ".veda" / "projects" / "alpha" / "reviews" / "r.md").write_text("x", encoding="utf-8")
    (root / ".veda" / "secret.md").write_text("x", encoding="utf-8")
    ctx = defects.ProjectContext(VedaPaths(root), [{"name": "alpha", "repo": "https://github.com/o/alpha"}])
    assert ctx.evidence_exists("alpha", "reviews/r.md") is True
    assert ctx.evidence_exists("alpha", "reviews/none.md") is False
    assert ctx.evidence_exists("alpha", "../secret.md") is False
    assert ctx.evidence_exists("beta", "reviews/r.md") is False
    assert ctx.repo_url("alpha") == "https://github.com/o/alpha" and ctx.repo_url("beta") is None


# -- summarize + defects_from --------------------------------------------------------------------------------------

def _set() -> list[VaultNote]:
    return [
        note(lesson("A open", project="alpha", seen=3, extra="last_seen: 2026-12-04T00:00:00Z"), "lessons/a.md"),
        note(lesson("B fixed", project="alpha", tags="[defect, fixed]"), "lessons/b.md"),
        note(lesson("C prevented", project="beta", seen=2, extra="promoted_to: ['[[s]]']"), "lessons/c.md"),
        note(lesson("D ghost", project="ghost", seen=2), "lessons/d.md"),
        note(lesson("E plain", tags="[git]"), "lessons/e.md"),
        note(lesson("F old", status="superseded", seen=9), "lessons/f.md"),
        *[note(lesson(f"R{i}", project="alpha", seen=2, created=f"2026-11-0{i}T00:00:00Z"), f"lessons/r{i}.md")
          for i in range(1, 6)],
    ]


def test_defects_from_filters_and_sorts() -> None:
    items = defects.defects_from(_set(), Ctx())
    titles = [d["title"] for d in items]
    assert "E plain" not in titles and "F old" not in titles
    assert titles[0] == "A open"  # seen 3
    assert titles[-1] == "B fixed"  # seen 1
    assert [d["title"] for d in defects.defects_from(_set(), Ctx(), "beta")] == ["C prevented"]


def test_summarize_counts_and_top_recurring() -> None:
    items = defects.defects_from(_set(), Ctx())
    s = defects.summarize(items, ["alpha", "beta", "gamma"])
    assert s["totals"] == {"total": 9, "open": 7, "fixed": 1, "prevented": 1, "recurring": 8, "needsPromote": 7,
                           "lastSeen": "2026-12-04T00:00:00Z"}
    rows = {r["project"]: r for r in s["projects"]}
    assert list(rows) == ["alpha", "beta", "gamma", "ghost"]
    assert rows["alpha"]["open"] == 6 and rows["alpha"]["fixed"] == 1 and rows["alpha"]["recurring"] == 6
    assert rows["gamma"]["total"] == 0 and rows["gamma"]["known"] is True and rows["gamma"]["lastSeen"] is None
    assert rows["ghost"]["known"] is False and rows["ghost"]["needsPromote"] == 1
    assert rows["beta"]["prevented"] == 1 and rows["beta"]["needsPromote"] == 0
    assert len(s["topRecurring"]) == 5 and s["topRecurring"][0]["title"] == "A open"
    assert all(t["seen"] >= 2 for t in s["topRecurring"])
    assert s["needsPromoteCount"] == 7


def test_summarize_empty() -> None:
    s = defects.summarize([], ["alpha"])
    assert s["totals"]["total"] == 0 and s["topRecurring"] == [] and s["projects"][0]["project"] == "alpha"


def test_record_command() -> None:
    assert defects.record_command(None) is None
    cmd = defects.record_command("C:/tools/agent-memory", "alpha")
    assert cmd.startswith('node "C:/tools/agent-memory/cli.js" add lesson') and "--project alpha " in cmd
    assert "--tags defect,defect-tracking,<kind>" in cmd
    assert "--project <project> " in defects.record_command("C:/tools/agent-memory")
    for bad in ("a b", "x;rm", "..", "-x", 'a"b'):
        assert defects.record_command("C:/tools/agent-memory", bad) is None


# -- promote command (story 9-5, REQ-072 b/c, AD-17) -----------------------------------------------------------

ROOT = "C:/tools/agent-memory"
PROMOTE = f'node "{ROOT}/cli.js" promote lessons/2026-12-01-x.md --topic defect-tracking --project alpha'


def test_promote_command_shape() -> None:
    assert defects.promote_command(ROOT, "lessons/2026-12-01-x.md", "alpha") == PROMOTE
    assert defects.promote_command(ROOT, "lessons/sub/a_b.c-d.md", "alpha").endswith(
        " promote lessons/sub/a_b.c-d.md --topic defect-tracking --project alpha")


@pytest.mark.parametrize("note_path", [
    "lessons/bad name.md", "lessons/x;rm -rf.md", "lessons/a&b.md", 'lessons/a"b.md', "lessons/a'b.md",
    "lessons/../secrets.md", "../lessons/x.md", "lessons/./x.md", "lessons/a|b.md", "lessons/a$(id).md",
    "lessons/a`id`.md", "lessons/a>b.md", "lessons/ä.md", "lessons\\x.md", "/abs/x.md", "lessons//x.md",
    "lessons/-x.md", "lessons/x.txt", "lessons/x", "", "lessons/x.md\n--global", "lessons/x.md ", 5, None,
])
def test_promote_command_unsafe_note_path_is_none(note_path: object) -> None:
    assert defects.promote_command(ROOT, note_path, "alpha") is None


@pytest.mark.parametrize("project", ["a b", "x;rm", "..", "-x", 'a"b', "a&b", "CON", "veda.", "", None, 3])
def test_promote_command_unsafe_project_is_none(project: object) -> None:
    assert defects.promote_command(ROOT, "lessons/x.md", project) is None


@pytest.mark.parametrize("root", [None, 'C:/a"b', "C:/a;b", "C:/a&b", "-x", ""])
def test_promote_command_unset_or_unsafe_root_is_none(root: object) -> None:
    assert defects.promote_command(root, "lessons/x.md", "alpha") is None


@pytest.mark.parametrize("kwargs, expected", [
    ({"seen": 2}, PROMOTE),                                                     # ready to promote
    ({"seen": 1}, None),                                                        # not recurring
    ({"seen": 3, "extra": "promoted_to: ['[[strategies/s]]']"}, None),          # recurring · promoted
    ({"seen": 2, "project": "ghost"}, None),                                    # not in the registry
    ({"seen": 2, "project": None}, None),                                       # no project
])
def test_classify_promote_command(kwargs: dict, expected: str | None) -> None:
    d = defects.classify(note(lesson(**kwargs), "lessons/2026-12-01-x.md"), Ctx())
    assert d["promoteCommand"] == expected
    assert (d["promoteCommand"] is not None) == (d["needsPromote"] and d["projectKnown"])


def test_classify_promote_command_unsafe_path_or_no_root() -> None:
    assert defects.classify(note(lesson(seen=2), "lessons/a b.md"), Ctx())["promoteCommand"] is None
    d = defects.classify(note(lesson(seen=2), "lessons/x.md"), Ctx(memory_root=None))
    assert d["needsPromote"] is True and d["promoteCommand"] is None
