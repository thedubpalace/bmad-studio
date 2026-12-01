"""Human gate ล็อกด้วยค่าคงที่ในโค้ด ไม่ใช่ใน yaml (AD-8, REQ-047).

กฎ (ตรวจกับ flow เต็ม — default หรือ effective หลัง merge overlay):

1. track ``full`` ต้องมีขั้น ``requirements-review`` ที่ตรง :data:`GATE_STAGE` ทุก field ที่ล็อก
   (agent ``human``, ``gate: human``, ``enabled: true``, ``produces: [requirementsReady]``,
   ไม่มี condition/skill, ไม่ optional) และต้องมาหลังขั้น agent ``ba`` (ย้ายไปก่อนเก็บ requirement ไม่ได้)
2. ทุกขั้นใน ``full`` ที่ enabled ต้องมี ``requirements-review`` เป็นบรรพบุรุษใน ``after`` graph
   **ยกเว้น** ขั้นก่อน gate ที่อนุญาต: agent ∈ :data:`PRE_GATE_AGENTS` และ skill ไม่อยู่ใน
   :data:`GATED_SKILLS` — เป็น allowlist (agent ใหม่ / devops / skill-scout ก็ต้องมาหลัง gate);
   ux-designer/architect/developer/reviewer ของ AD-8 จึงถูกบังคับด้วย (ตรวจตาม agent/skill ไม่ใช่ stage id)
3. ไม่มีขั้นอื่นใดที่ ``produces: requirementsReady`` หรือใช้ agent สงวน ``human`` โดยไม่ใช่ gate ของคน
4. ทุก track ที่ไม่ใช่ ``full`` (``quick`` และ track ใหม่ใด ๆ) ต้องมี ``entry_condition`` เท่ากับ
   :data:`QUICK_ENTRY_CONDITION` ทุกค่า — แก้/ลบไม่ได้; track ``quick`` ต้องมีอยู่
5. ยกเว้น track ``urgent`` (ผู้ใช้ตัดสิน 2026-12-01, AD-8 amend): งานเร่งด่วนที่ข้าม human gate และ reviewer —
   ``entry_condition`` ล็อกเป็น :data:`URGENT_ENTRY_CONDITION` (ไม่ต้องมี requirementsReady, ทุกสถานะโปรเจกต์ของ veda);
   ไม่บังคับให้มี track นี้; ยังห้ามขั้นที่ produces requirementsReady และห้าม agent human (ข้อ 3)
"""
from __future__ import annotations

from collections.abc import Iterable

from bmad_studio.core.flow.schema import Flow, Stage, Track

LOCKED = "locked_gate_violation"
FULL = "full"
QUICK = "quick"
URGENT = "urgent"
GATE_STAGE_ID = "requirements-review"
HUMAN_AGENT = "human"
GATE_PREDECESSOR_AGENT = "ba"
GATED_AGENTS = frozenset({"ux-designer", "architect", "developer", "reviewer"})
#: agent ที่ทำงานก่อน human gate ได้ (สร้างโปรเจกต์ + เก็บ requirement) — นอกนั้นต้องมาหลัง gate
PRE_GATE_AGENTS = frozenset({"project-bootstrapper", GATE_PREDECESSOR_AGENT})
#: skill ที่ออกแบบ/วางแผน/สร้าง/ตรวจโค้ด — ห้ามใช้ก่อน gate แม้ agent จะอยู่ใน PRE_GATE_AGENTS
GATED_SKILLS = frozenset({
    "bmad-architecture", "bmad-create-epics-and-stories", "bmad-sprint-planning", "bmad-build", "bmad-build-auto",
    "bmad-code-review", "bmad-retrospective", "bmad-qa-generate-e2e-tests", "bmad-ux", "bmad-correct-course",
    "bmad-agent-dev", "bmad-agent-architect", "bmad-agent-ux-designer",
})
GATE_FLAG = "requirementsReady"
#: ค่าที่ flow/resolver ใช้เป็นความหมายพิเศษ (agent human ของ gate คน, ค่าของ ``gate``, ชื่อ track, id ของขั้น gate, ชื่อ flow
#: เริ่มต้น) — **ห้ามเป็นชื่อ agent จริง**: resolver คืน ``next: {agent: "human"}`` ที่ gate แล้ว orchestrator อาจ dispatch
#: subagent ชื่อนั้น (review 7-2 round 2 B2). แหล่งเดียว — agent manager อ่านจากที่นี่ (core.agents.RESERVED_NAMES)
RESERVED_AGENT_NAMES = frozenset({HUMAN_AGENT, GATE_STAGE_ID, FULL, QUICK, URGENT, "none", "human", "agent-confirm", "default",
                                  "skipped", "gate"})
QUICK_ENTRY_STATUSES = ("developing", "developed", "running", "deployed")
QUICK_ENTRY_CONDITION = {"requirementsReady": True, "status": list(QUICK_ENTRY_STATUSES)}
#: urgent = งานเร่งด่วน: ไม่ต้องผ่าน human gate (requirementsReady ไม่บังคับ) — ทุกสถานะโปรเจกต์ที่ veda ใช้
URGENT_ENTRY_STATUSES = ("registered", "bootstrapped", "requirements-ready", "design-ready", "developing", "developed",
                         "running", "deployed")
URGENT_ENTRY_CONDITION = {"requirementsReady": False, "status": list(URGENT_ENTRY_STATUSES)}

GATE_LOCKED_FIELDS = {
    "agent": HUMAN_AGENT,
    "skill": None,
    "enabled": True,
    "optional": False,
    "gate": "human",
    "produces": [GATE_FLAG],
    "condition": None,
}

LOCK_REASON_GATE = "Human requirements approval stage is locked — approve at app-dashboard /review only"
LOCK_REASON_ENTRY = "Quick track entry condition is locked: requires requirementsReady and a developed status"
LOCK_REASON_URGENT_ENTRY = ("Urgent track entry condition is locked: skips the human requirements gate and code review, "
                            "for urgent work only")


def entry_condition_for(track: str) -> dict:
    """entry_condition ที่ล็อกของ track ที่ไม่ใช่ full."""
    return URGENT_ENTRY_CONDITION if track == URGENT else QUICK_ENTRY_CONDITION


def entry_lock_reason(track: str) -> str:
    return LOCK_REASON_URGENT_ENTRY if track == URGENT else LOCK_REASON_ENTRY


def issue(code: str, message_th: str, *, track: str | None = None, stage: str | None = None,
          field: str | None = None) -> dict[str, str]:
    out = {"code": code, "error": message_th}
    if track is not None:
        out["track"] = track
    if stage is not None:
        out["stage"] = stage
    if field is not None:
        out["field"] = field
    return out


def ancestors(stages: Iterable[Stage], stage_id: str) -> set[str]:
    """บรรพบุรุษทั้งหมดของ ``stage_id`` ตาม ``after`` (ทน cycle และ id ที่ไม่มีจริง)."""
    by_id = {s.id: s for s in stages}
    seen: set[str] = set()
    todo = list(by_id[stage_id].after) if stage_id in by_id else []
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.add(current)
        if current in by_id:
            todo.extend(by_id[current].after)
    return seen


def _entry_matches(name: str, track: Track) -> bool:
    cond, expected = track.entry_condition, entry_condition_for(name)
    return cond is not None and cond.requirementsReady is expected["requirementsReady"] \
        and list(cond.status) == expected["status"]


def check(flow: Flow) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    full = flow.tracks.get(FULL)
    if full is None:
        issues.append(issue(LOCKED, "full track with human requirements approval stage is required", track=FULL))
    else:
        issues.extend(_check_full(full))
    if QUICK not in flow.tracks:
        issues.append(issue(LOCKED, "quick track with locked entry_condition is required", track=QUICK))
    for name, track in flow.tracks.items():
        if name == FULL:
            continue
        if not _entry_matches(name, track):
            expected = entry_condition_for(name)
            issues.append(issue(LOCKED, f"Track {name}: entry_condition must be requirementsReady: "
                                        f"{str(expected['requirementsReady']).lower()} and status in "
                                        f"{', '.join(expected['status'])} (locked — cannot edit or remove)",
                                track=name, field="entry_condition"))
        issues.extend(_check_reserved(name, track, gate_id=None))
    return issues


def _check_full(full: Track) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    if full.entry_condition is not None:
        issues.append(issue(LOCKED, "full track must not have entry_condition (uses human gate stage instead)", track=FULL,
                            field="entry_condition"))
    gates = [s for s in full.stages if s.id == GATE_STAGE_ID]
    gate = gates[0] if gates else None
    if gate is None:
        issues.append(issue(LOCKED, f"Missing {GATE_STAGE_ID} stage (human requirements approval) — cannot be removed",
                            track=FULL, stage=GATE_STAGE_ID))
    else:
        for name, expected in GATE_LOCKED_FIELDS.items():
            if getattr(gate, name) != expected:
                issues.append(issue(LOCKED, f"Stage {GATE_STAGE_ID}: field {name} is locked and must be {expected!r}",
                                    track=FULL, stage=GATE_STAGE_ID, field=name))
        by_id = {s.id: s for s in full.stages}
        before = ancestors(full.stages, GATE_STAGE_ID)
        if not any(by_id[a].agent == GATE_PREDECESSOR_AGENT and by_id[a].enabled and by_id[a].condition is None
                   for a in before if a in by_id):
            issues.append(issue(LOCKED, f"Stage {GATE_STAGE_ID} must follow an enabled, unconditional requirements stage (agent ba) — cannot be moved",
                                track=FULL, stage=GATE_STAGE_ID, field="after"))
    for stage in full.stages:
        if stage.id == GATE_STAGE_ID:
            continue
        if not stage.enabled or pre_gate_allowed(stage):
            continue
        if GATE_STAGE_ID not in ancestors(full.stages, stage.id):
            issues.append(issue(LOCKED, f"Stage {stage.id} (agent {stage.agent}) must follow "
                                        f"{GATE_STAGE_ID} — cannot bypass the human gate", track=FULL, stage=stage.id))
    issues.extend(_check_reserved(FULL, full, gate_id=GATE_STAGE_ID))
    return issues


def pre_gate_allowed(stage: Stage) -> bool:
    """ขั้นนี้อยู่ก่อน gate ได้ไหม (allowlist)."""
    return stage.agent in PRE_GATE_AGENTS and (stage.skill is None or stage.skill not in GATED_SKILLS)


#: flag ที่ผลิตได้เฉพาะ agent/skill ที่กำหนด (allowlist — rework epic 7, lens 4 B1): ขั้นใดก็ตามที่ประกาศ produces
#: planReady เคยได้รับยกเว้นจาก plan gate และถูกนับเป็น "แผน" ของขั้นถัดไป — ตอนนี้ต้องเป็นผู้วางแผนจริงเท่านั้น
#: agent ที่ผลิต flag ได้ — skill ใดก็ได้ยกเว้น skill ที่สร้างโค้ด (BUILD_SKILLS); agent เหล่านี้มี guard ล็อกจึงแก้ body ผ่านแอปไม่ได้
RESERVED_PRODUCERS: dict[str, str] = {"planReady": "architect"}  # designReady: ปิด/เปลี่ยน ux มีทาง warning+ack ของตัวเอง (ux_guard)


def legal_producer(stage: Stage, flag: str) -> bool:
    from bmad_studio.core.flow.validate import BUILD_SKILLS

    return stage.agent == RESERVED_PRODUCERS[flag] and stage.skill not in BUILD_SKILLS


def _check_reserved(track_name: str, track: Track, gate_id: str | None) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for stage in track.stages:
        for flag, agent in RESERVED_PRODUCERS.items():
            if flag in stage.produces and not legal_producer(stage, flag):
                issues.append(issue(LOCKED, f"Stage {stage.id}: {flag} can only be produced by agent {agent} without a build skill",
                                    track=track_name, stage=stage.id, field="produces"))
        if stage.id == gate_id:
            continue
        if GATE_FLAG in stage.produces:
            issues.append(issue(LOCKED, f"Stage {stage.id}: only {GATE_STAGE_ID} may produce requirementsReady",
                                track=track_name, stage=stage.id, field="produces"))
        if stage.agent == HUMAN_AGENT and stage.gate != "human":
            issues.append(issue(LOCKED, f"Stage {stage.id}: agent human is only allowed on human gate stages",
                                track=track_name, stage=stage.id, field="agent"))
    return issues


def lock_reason(track: str, stage_id: str) -> str | None:
    """เหตุผลที่ขั้นนี้ถูกล็อก (สำหรับ ``locked``/``lockReason`` ของ API/resolver)."""
    if track == FULL and stage_id == GATE_STAGE_ID:
        return LOCK_REASON_GATE
    return None
