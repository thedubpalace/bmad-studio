"""Validator ของ flow (REQ-045 a, REQ-046 c, REQ-047 b, AD-1/AD-7/AD-8).

คืนรายการ issue ``{code, error, track?, stage?, field?}`` ภาษาไทย — ว่าง = ผ่าน.
ทุกทางเข้า (revert ใน write pipeline, resolver/CLI, API ใน epic 4) ใช้ฟังก์ชันชุดนี้ที่เดียว.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from bmad_studio.core.flow import policy
from bmad_studio.core.flow.loader import FlowYamlError, load_yaml
from bmad_studio.core.flow.schema import Flow, Stage, Track
from bmad_studio.core.paths import VedaPaths

DEFAULT_TEMPLATE = Path(__file__).resolve().parents[2] / "defaults" / "flow.default.yaml"
issue = policy.issue
MAX_SCHEMA_ISSUES = 50
FlowIssues = list[dict[str, str]]
FileValidator = Callable[[bytes], FlowIssues]


@dataclass(frozen=True)
class Catalog:
    """agent (ไฟล์ ``.claude/agents/<name>.md``) และ skill (โฟลเดอร์ ``.claude/skills/<name>/SKILL.md``) ที่มีจริง.

    ชื่อเทียบแบบตรงตัวพิมพ์ — บน NTFS ``Developer.md`` เปิดได้แต่ไม่ใช่ชื่อที่ policy รู้จัก.
    """

    agents: frozenset[str]
    skills: frozenset[str]
    #: agent ที่ไฟล์ยังมี guard ของ requirementsReady/planReady (body frozen ตาม AD-14) — None = ไม่รู้ (catalog ที่สร้างเอง)
    guarded: frozenset[str] | None = None

    @classmethod
    def scan(cls, paths: VedaPaths) -> Catalog:
        def names(folder: Path, want_dir: bool) -> frozenset[str]:
            try:
                entries = list(os.scandir(folder))
            except OSError:
                return frozenset()
            out = set()
            for entry in entries:
                try:
                    if want_dir:
                        if entry.is_dir(follow_symlinks=False) and os.path.isfile(os.path.join(entry.path, "SKILL.md")):
                            out.add(entry.name)
                    elif entry.is_file(follow_symlinks=False) and entry.name.endswith(".md"):
                        out.add(entry.name[:-3])
                except OSError:
                    continue
            return frozenset(out)

        from bmad_studio.core.agents import guarded_agents

        agents = names(paths.agents_dir, False)
        return cls(agents, names(paths.skills_dir, True), guarded_agents(paths, agents))


def parse_flow(data: Any) -> tuple[Flow | None, list[dict[str, str]]]:
    """object ของ YAML → :class:`Flow` หรือ issue ``schema_invalid`` ต่อจุด (ไม่เดา)."""
    if not isinstance(data, Mapping):
        return None, [issue("schema_invalid", "Flow must be a mapping with version and tracks")]
    try:
        return Flow.model_validate(dict(data)), []
    except ValidationError as exc:
        return None, schema_issues(exc)


def schema_issues(exc: ValidationError) -> list[dict[str, str]]:
    out = []
    errors = exc.errors()
    for err in errors[:MAX_SCHEMA_ISSUES]:
        loc = ".".join(str(part) for part in err.get("loc", ()))
        out.append(issue("schema_invalid", f"Schema error at {loc or '(root)'}: {_schema_reason(err)}", field=loc or None))
    if len(errors) > MAX_SCHEMA_ISSUES:
        out.append(issue("schema_invalid",
                         f"and {len(errors) - MAX_SCHEMA_ISSUES} more schema error(s) (showing first {MAX_SCHEMA_ISSUES})"))
    return out


def _schema_reason(err: Mapping[str, Any]) -> str:
    kind = str(err.get("type", ""))
    return {
        "extra_forbidden": "unknown key",
        "missing": "missing required field",
        "string_pattern_mismatch": "must be lowercase ASCII kebab-case",
        "literal_error": "value not in allowed list",
        "bool_type": "must be true/false",
        "string_type": "must be a string",
        "list_type": "must be a list",
        "dict_type": "must be a mapping",
        "too_long": "too long or too many items",
        "too_short": "must have at least one item",
        "string_too_long": "exceeds maximum length",
    }.get(kind, "invalid value")


def _topo_issues(name: str, track: Track) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for stage in track.stages:
        if stage.id in seen:
            issues.append(issue("duplicate_stage", f"Duplicate stage id {stage.id}", track=name, stage=stage.id))
        seen.add(stage.id)
    by_id = {s.id: s for s in track.stages}
    for stage in track.stages:
        if len(set(stage.after)) != len(stage.after):
            issues.append(issue("duplicate_after", f"Stage {stage.id}: duplicate entry in after", track=name, stage=stage.id))
        for dep in stage.after:
            if dep == stage.id:
                issues.append(issue("cycle", f"Stage {stage.id} references itself in after", track=name, stage=stage.id))
            elif dep not in by_id:
                issues.append(issue("unknown_after", f"Stage {stage.id}: after references unknown stage {dep}",
                                    track=name, stage=stage.id))
    roots = [s for s in track.stages if not s.after]
    if not roots:
        issues.append(issue("no_predecessor", "No starting stage (every stage has after) — cycle detected", track=name))
    for extra in roots[1:]:
        issues.append(issue("no_predecessor", f"Stage {extra.id} has no predecessor (only one starting stage allowed: {roots[0].id})",
                            track=name, stage=extra.id))
    cycle = find_cycle(track.stages)
    if cycle:
        issues.append(issue("cycle", f"Stage cycle detected: {' → '.join(cycle)}", track=name, stage=cycle[0]))
    elif roots:
        reach = {roots[0].id}
        children: dict[str, list[str]] = {}
        for stage in track.stages:
            for dep in stage.after:
                children.setdefault(dep, []).append(stage.id)
        todo = [roots[0].id]
        while todo:
            for child in children.get(todo.pop(), []):
                if child not in reach:
                    reach.add(child)
                    todo.append(child)
        for stage in track.stages:
            if stage.id not in reach and stage not in roots[1:]:
                issues.append(issue("unreachable", f"Stage {stage.id} is unreachable from starting stage {roots[0].id}",
                                    track=name, stage=stage.id))
    return issues


def find_cycle(stages: Iterable[Stage]) -> list[str]:
    """คืนเส้นทางของ cycle แรกที่เจอ (ว่าง = ไม่มี) — iterative DFS ไม่ใช้ recursion."""
    by_id: dict[str, Stage] = {}
    for stage in stages:
        by_id.setdefault(stage.id, stage)
    color: dict[str, int] = {}
    for start in by_id:
        if color.get(start):
            continue
        stack: list[tuple[str, int]] = [(start, 0)]
        path: list[str] = []
        while stack:
            node, index = stack.pop()
            if index == 0:
                color[node] = 1
                path.append(node)
            deps = [d for d in by_id[node].after if d in by_id and d != node]
            if index < len(deps):
                stack.append((node, index + 1))
                nxt = deps[index]
                if color.get(nxt) == 1:
                    return path[path.index(nxt):] + [nxt]
                if not color.get(nxt):
                    stack.append((nxt, 0))
            else:
                color[node] = 2
                path.pop()
    return []


def _catalog_issues(name: str, track: Track, catalog: Catalog) -> list[dict[str, str]]:
    issues = []
    for stage in track.stages:
        if stage.agent != policy.HUMAN_AGENT and stage.agent not in catalog.agents:
            issues.append(issue("unknown_agent", f"Stage {stage.id}: agent {stage.agent} not found in .claude/agents",
                                track=name, stage=stage.id, field="agent"))
        if stage.skill is not None and stage.skill not in catalog.skills:
            issues.append(issue("unknown_skill", f"Stage {stage.id}: skill {stage.skill} not found in .claude/skills",
                                track=name, stage=stage.id, field="skill"))
    return issues


#: skill ที่ลงมือสร้างโค้ด — ต้องมาหลังขั้นวางแผนเหมือน agent developer ไม่ว่า agent ของขั้นจะเป็นใคร
BUILD_SKILLS = frozenset({"bmad-build", "bmad-build-auto", "bmad-agent-dev", "bmad-qa-generate-e2e-tests"})
assert BUILD_SKILLS <= policy.GATED_SKILLS  # skill ที่สร้างโค้ดต้องห้ามก่อน gate ด้วย — สองรายการต้องไม่ลอยออกจากกัน


#: agent ที่ไม่ต้องมีแผนก่อน (allowlist — rework epic 7, lens 3 #1; reviewer/devops ไม่สร้างโค้ดและคงพฤติกรรมเดิม): agent อื่นรวม agent ใหม่ผ่านแอป
#: (เช่น สำเนาของ developer ที่ตัด guard ออก) ต้องมาหลังขั้นที่ produces planReady ใน full track
PRE_PLAN_AGENTS = frozenset({"project-bootstrapper", "ba", "human", "ux-designer", "architect", "reviewer", "devops"})


def needs_plan(stage: Stage, guarded: frozenset[str] | None = None) -> bool:
    """review 7-2 round 2 N4: ข้อยกเว้นของ PRE_PLAN_AGENTS ปลอดภัยเพราะไฟล์ของ agent เหล่านั้น frozen (มี guard ล็อก) —
    ถ้าไฟล์เสีย guard ตัวสุดท้าย (แก้มือ) body แก้ผ่านแอปได้ จึงต้องไม่ได้รับยกเว้นอีก (``guarded`` จาก Catalog.scan)."""
    if guarded is not None and stage.agent in PRE_PLAN_AGENTS and stage.agent != policy.HUMAN_AGENT \
            and stage.agent not in guarded:
        return not policy.legal_producer(stage, "planReady")
    if policy.legal_producer(stage, "planReady"):
        return False  # ผู้วางแผนจริง (architect + skill วางแผน) — ประกาศ produces planReady เฉย ๆ ไม่ได้รับยกเว้น
    return stage.agent not in PRE_PLAN_AGENTS or (stage.skill is not None and stage.skill in BUILD_SKILLS)


def _plan_gate_issues(name: str, track: Track, guarded: frozenset[str] | None = None) -> list[dict[str, str]]:
    """REQ-046: ขั้นที่ลงมือสร้าง (agent developer หรือ skill build) ต้องตามหลังขั้นวางแผนที่ produces planReady.

    ขั้นวางแผนนับเฉพาะที่ enabled และ**ไม่มี condition** — ขั้นที่มี condition ถูกข้ามได้ตาม flag ของโปรเจกต์
    แล้ว developer จะถูกส่งไปทำโดยไม่มีแผน (review 3-1 B1).
    """
    issues = []
    if name != policy.FULL:
        return issues  # quick เข้าได้เฉพาะโปรเจกต์ที่พัฒนาแล้ว (entry_condition)
    by_id = {s.id: s for s in track.stages}
    for stage in track.stages:
        if not stage.enabled or not needs_plan(stage, guarded):
            continue
        before = policy.ancestors(track.stages, stage.id)
        # ขั้นวางแผนที่มี condition นับได้เฉพาะเมื่อขั้นสร้างมี condition เดียวกัน (ถูกข้าม/ทำพร้อมกันเสมอ)
        if not any(a in by_id and by_id[a].enabled and by_id[a].condition in (None, stage.condition)
                   and "planReady" in by_id[a].produces and policy.legal_producer(by_id[a], "planReady")
                   for a in before):
            issues.append(issue("plan_gate_missing",
                                f"Stage {stage.id} ({stage.agent}{', ' + stage.skill if stage.skill else ''}) must follow an enabled, "
                                "unconditional planning stage that produces planReady", track=name, stage=stage.id))
    return issues


def validate_flow(flow: Flow, catalog: Catalog | None = None) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for name, track in flow.tracks.items():
        issues.extend(_topo_issues(name, track))
        if catalog is not None:
            issues.extend(_catalog_issues(name, track, catalog))
        issues.extend(_plan_gate_issues(name, track, catalog.guarded if catalog is not None else None))
    issues.extend(policy.check(flow))
    return issues


def validate_data(data: Any, catalog: Catalog | None = None) -> tuple[Flow | None, list[dict[str, str]]]:
    flow, issues = parse_flow(data)
    if flow is None:
        return None, issues
    issues = validate_flow(flow, catalog)
    return (flow if not issues else None), issues


def yaml_issue(exc: FlowYamlError) -> dict[str, str]:
    where = f" (line {exc.line})" if exc.line else ""
    return {**issue("yaml_invalid", f"{exc.message_th}{where}"), "reason": exc.code}


def validate_flow_bytes(raw: bytes | str, catalog: Catalog | None = None) -> tuple[Flow | None, list[dict[str, str]]]:
    """bytes ของ flow เต็ม (เช่น ``.veda/flow.default.yaml``) → (flow ที่ผ่าน, issues)."""
    try:
        data = load_yaml(raw)
    except FlowYamlError as exc:
        return None, [yaml_issue(exc)]
    return validate_data(data, catalog)


def load_packaged_default() -> Flow:
    """default template ที่มากับแพ็กเกจ — ต้องผ่าน schema และ policy เสมอ (test ยืนยัน)."""
    flow, issues = validate_flow_bytes(DEFAULT_TEMPLATE.read_bytes())
    if flow is None:
        raise RuntimeError(f"Packaged default flow is invalid: {issues}")
    return flow

