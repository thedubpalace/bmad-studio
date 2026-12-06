"""Pydantic model ของ response (AD-12) — export เป็น OpenAPI แล้ว generate เป็น ``web/src/api/types.ts``."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class ErrorEnvelope(BaseModel):
    ok: Literal[False]
    code: str
    error: str
    details: Any | None = None


class SessionData(BaseModel):
    authenticated: bool
    username: str | None = None
    role: Literal["admin", "viewer"] | None = None
    csrf: str | None = None
    review_url: str | None = None


class SessionEnvelope(BaseModel):
    ok: Literal[True]
    data: SessionData


class SectionError(BaseModel):
    code: str
    error: str
    reason: str | None = None


class SkillItem(BaseModel):
    id: str
    description: str
    override_team: bool
    override_user: bool


class AgentItem(BaseModel):
    id: str
    name: str | None = None
    title: str | None = None
    module: str | None = None
    description: str | None = None


class ResolvedConfig(BaseModel):
    """The part that comes from resolve_config.py; ``error`` is set when the script is unusable (the rest still shows)."""
    ok: bool
    agents: list[AgentItem] = []
    core: dict[str, Any] = {}
    error: SectionError | None = None


class ToolStatus(BaseModel):
    uv: bool
    resolve_script: bool


class Inventory(BaseModel):
    version: str | None
    skills: list[SkillItem]
    config: ResolvedConfig
    tools: ToolStatus


class InventoryEnvelope(BaseModel):
    ok: Literal[True]
    data: Inventory


class DiffLine(BaseModel):
    type: Literal["context", "add", "del"]
    old: int | None = None
    new: int | None = None
    text: str
    spans: list[list[int]] = []


class DiffHunk(BaseModel):
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[DiffLine]


class Diff(BaseModel):
    hunks: list[DiffHunk]
    added: int
    removed: int
    truncated: bool = False  # true = ใหญ่เกินจะแสดงรายบรรทัด (hunks ว่าง, มีแค่ added/removed)
    old_eof_newline: bool = True  # false = ไม่มี newline ท้ายไฟล์ (UI แสดงป้าย)
    new_eof_newline: bool = True


class Issue(BaseModel):
    code: str
    error: str
    #: key ของ config/override ที่คำเตือนนี้หมายถึง (story 6-1/6-3)
    keys: list[str] | None = None
    line: int | None = None


class ChangePreview(BaseModel):
    preview_id: str
    path: str
    kind: str
    op: Literal["create", "modify", "delete"]
    impact: Literal["normal", "high"]
    confirm_phrase: str | None = None
    base_sha256: str | None = None
    proposed_sha256: str | None = None  # None = ย้ายไฟล์ไป backup
    diff: Diff
    warnings: list[Issue] = []
    errors: list[Issue] = []
    confirm_token: str
    expires_at: str
    #: ข้อมูลแสดงผลของ kind (เช่น ``effective`` หลังบันทึกจาก resolve script ของ BMAD) — ไม่มีผลต่อการยืนยัน
    view: dict[str, Any] | None = None


class ChangePreviewEnvelope(BaseModel):
    ok: Literal[True]
    data: ChangePreview


class ChangeCommit(BaseModel):
    change_id: str
    path: str
    op: Literal["create", "modify", "delete"]
    sha256: str | None = None
    backup: str
    at: str
    replayed: bool
    #: ลบ agent (story 7-3): ไฟล์ถูกย้ายไปที่นี่ (``.veda/agent-backups/…md.bak``)
    archived_to: str | None = None
    #: revert ของการลบที่ไม่ได้ลบสำเนา: missing / changed / path_forbidden / unreadable / remove_failed
    archive_left: str | None = None
    #: รายการ revert ของการลบที่ลบสำเนาใน .veda/agent-backups แล้ว
    unarchived: str | None = None


class ChangeCommitEnvelope(BaseModel):
    ok: Literal[True]
    data: ChangeCommit


ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorEnvelope} for status in (401, 403, 422, 429, 503)
}


class ChangeEntry(BaseModel):
    change_id: str
    at: str
    path: str
    kind: str
    op: Literal["create", "modify", "delete"]
    added: int
    removed: int
    impact: Literal["normal", "high"] = "normal"
    reverts: str | None = None
    new_sha256: str | None = None
    current_sha256: str | None = None
    changed_since: bool


class ChangeListEnvelope(BaseModel):
    ok: Literal[True]
    data: list[ChangeEntry]


class ChangeDiff(BaseModel):
    change_id: str
    path: str
    op: Literal["create", "modify", "delete"]
    kind: str
    at: str
    diff: Diff


class ChangeDiffEnvelope(BaseModel):
    ok: Literal[True]
    data: ChangeDiff


CHANGE_ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorEnvelope} for status in (400, 401, 403, 409, 411, 413, 422, 429, 500, 503)
}


# -- flow status (REQ-050, AD-1/AD-12) — ค่าทั้งหมดคำนวณใน core.flow.resolve ---------------------

StageStatus = Literal["done", "active", "pending", "skipped"]
GateKind = Literal["none", "human", "agent-confirm"]


class FlowIssue(BaseModel):
    code: str
    error: str
    project: str | None = None  # ตรวจข้ามโปรเจกต์ของ flow เริ่มต้น (story 4-3)
    track: str | None = None
    stage: str | None = None
    field: str | None = None
    reason: str | None = None


class NextStage(BaseModel):
    stage: str
    agent: str
    skill: str | None = None
    gate: GateKind
    optional: bool
    status: StageStatus
    note: str | None = None


class StageDefault(BaseModel):
    agent: str
    skill: str | None = None
    enabled: bool
    optional: bool
    after: list[str]
    gate: GateKind
    produces: list[str]
    condition: str | None = None


class StageRow(BaseModel):
    id: str
    agent: str
    skill: str | None = None
    gate: GateKind
    after: list[str]
    enabled: bool
    optional: bool
    condition: str | None = None
    status: StageStatus
    skipReason: str | None = None
    note: str | None = None
    locked: bool
    lockReason: str | None = None
    overridden: bool
    default: StageDefault | None = None


class LockedItem(BaseModel):
    stage: str | None = None
    field: str | None = None
    reason: str


class EntryCheck(BaseModel):
    ok: bool
    requirementsReady: bool
    status: list[str]
    projectStatus: str | None = None
    reason: str | None = None


class FlowSource(BaseModel):
    default: str
    overlay: str | None = None


class FlowWarning(BaseModel):
    code: str
    error: str
    stage: str | None = None


class FlowStatus(BaseModel):
    project: str
    hasSprint: bool
    flow: FlowSource
    registry: dict[str, Any]
    track: Literal["full", "quick", "urgent"]
    next: NextStage | None = None
    stages: list[StageRow]
    locked: list[LockedItem]
    entry: EntryCheck | None = None
    complete: bool
    hints: list[str] = []
    warnings: list[FlowWarning] = []
    reviewUrl: str | None = None


class FlowStatusEnvelope(BaseModel):
    ok: Literal[True]
    data: FlowStatus


class StageChip(BaseModel):
    id: str
    agent: str
    status: StageStatus
    skipReason: str | None = None
    gate: GateKind


class ProjectFlowError(BaseModel):
    code: str
    source: str
    issues: list[FlowIssue]


class ProjectSummary(BaseModel):
    project: str
    description: str | None = None
    status: str | None = None
    error: ProjectFlowError | None = None
    next: NextStage | None = None
    complete: bool
    overridden: bool
    stages: list[StageChip]


class ProjectListEnvelope(BaseModel):
    ok: Literal[True]
    data: list[ProjectSummary]


# -- flow editor (story 4-1, REQ-046/047, AD-1/AD-12) — lock/overridden/validation คำนวณใน core.flow.editor -----

class FlowStage(BaseModel):
    id: str
    agent: str
    skill: str | None = None
    enabled: bool
    optional: bool
    after: list[str]
    gate: GateKind
    produces: list[str]
    condition: str | None = None


class EntryConditionModel(BaseModel):
    requirementsReady: bool
    status: list[str]


class FlowTrackModel(BaseModel):
    entry_condition: EntryConditionModel | None = None
    stages: list[FlowStage]


class FlowModel(BaseModel):
    version: int
    tracks: dict[str, FlowTrackModel]


class EditorStage(FlowStage):
    locked: bool
    lockReason: str | None = None
    overridden: bool
    overriddenFields: list[str] = []
    default: StageDefault | None = None
    mustFollowLocked: bool


class LockedField(BaseModel):
    field: str
    reason: str


class EditorTrack(BaseModel):
    entry_condition: EntryConditionModel | None = None
    stages: list[EditorStage]
    lockedFields: list[LockedField] = []


class FieldOptions(BaseModel):
    gates: list[GateKind]
    conditions: list[str]
    reservedAgents: list[str] = []  # agent สงวนที่ไม่มีไฟล์ใน .claude/agents (เช่น human ของ gate)


class FlowEditor(BaseModel):
    project: str
    target: str
    hasFrontend: bool | None = None
    base_sha256: str | None = None
    editable: bool = True
    notEditableReason: str | None = None
    exists: bool
    flow: FlowSource
    version: int
    tracks: dict[str, EditorTrack]
    defaultFlow: FlowModel
    issues: list[FlowIssue] = []
    loadError: bool
    policyFix: FlowModel | None = None
    overrides: int
    warnings: list[FlowIssue] = []
    options: FieldOptions


class FlowEditorEnvelope(BaseModel):
    ok: Literal[True]
    data: FlowEditor


class FlowDraftCheck(BaseModel):
    errors: list[FlowIssue]
    warnings: list[FlowIssue]
    ackRequired: list[str]
    overlay: dict[str, Any] | None = None
    overrides: int
    resetsToDefault: bool
    tracks: dict[str, EditorTrack] | None = None


class FlowDraftCheckEnvelope(BaseModel):
    ok: Literal[True]
    data: FlowDraftCheck


class AgentName(BaseModel):
    name: str
    description: str


class AgentNameListEnvelope(BaseModel):
    ok: Literal[True]
    data: list[AgentName]


class SkillUse(BaseModel):
    flow: str  # "default" หรือชื่อโปรเจกต์
    kind: Literal["default", "project"] = "project"  # ชื่อโปรเจกต์ "default" ไม่ชนกับ flow เริ่มต้น
    track: str
    stage: str
    enabled: bool


class SkillName(BaseModel):
    # field ของ story 4-1 (StageInspector) — รูปเดิม
    id: str
    description: str
    # story 6-2 (REQ-051)
    group: Literal["bmad", "veda"] = "bmad"
    overrideTeam: bool = False
    overrideUser: bool = False
    customizable: bool = False
    flowCount: int = 0
    #: False = อ่าน flow เริ่มต้นไม่ได้หรือไม่ได้ขอ (``?usage=0``) — ห้ามแสดงว่า "ไม่ถูกใช้"
    usageKnown: bool = False
    usedIn: list[SkillUse] = []


class FlowRef(BaseModel):
    flow: str
    kind: Literal["default", "project", "projects-list"] = "project"


class SkillDetail(SkillName):
    skillMd: str
    skillMdTruncated: bool
    skillMdLimit: int
    skillMdError: Literal["not_contained", "unreadable"] | None = None
    skillMdPath: str
    unreadable: list[FlowRef] = []


class SkillDetailEnvelope(BaseModel):
    ok: Literal[True]
    data: SkillDetail


class MissingSkill(BaseModel):
    id: str
    usedIn: list[SkillUse]
    flowCount: int


class SkillReferences(BaseModel):
    missing: list[MissingSkill]
    unreadable: list[FlowRef]
    flows: int
    known: bool = True


class SkillReferencesEnvelope(BaseModel):
    ok: Literal[True]
    data: SkillReferences


class SkillNameListEnvelope(BaseModel):
    ok: Literal[True]
    data: list[SkillName]


# -- ข้อเสนอผูก flow กับ CLAUDE.md (REQ-049, story 5-2) — คำนวณใน core.claude_md ------------------------

class ClaudeMdBlock(BaseModel):
    block: Literal["flow-resolver-rule", "dispatch-table", "defect-tracking"]
    #: missing = ยังไม่ใช้, applied = ใช้แล้ว, stale = ล้าสมัย, invalid = marker ผิดรูป, unavailable = ไม่มีไฟล์
    state: Literal["missing", "applied", "stale", "invalid", "unavailable"]


class AgentGuardMatch(BaseModel):
    line: int
    flag: str
    stage: str
    text: str
    applied: bool
    #: ข้อเดียวกันมี gate อื่น (requirementsReady/planReady/…) — ไม่เสนอ diff ให้คนแยกเงื่อนไขเอง (review 5-2 B1)
    manual: bool = False
    otherGates: list[str] = []


class AgentGuardSuggestion(BaseModel):
    agent: str
    path: str
    sha256: str | None = None
    guards: list[AgentGuardMatch]
    state: Literal["suggested", "manual", "applied"]
    diff: Diff | None = None


class ClaudeMdProposals(BaseModel):
    path: str
    exists: bool
    base_sha256: str | None = None
    issues: list[Issue] = []
    blocks: list[ClaudeMdBlock]
    agentGuards: list[AgentGuardSuggestion]
    command: str
    #: repo ใน resolver_project มี pyproject.toml (false = คำสั่งใน block จะรันไม่ได้บนเครื่องนี้)
    resolverProjectFound: bool = True
    #: ตั้ง BMAD_STUDIO_AGENT_MEMORY_ROOT แล้ว (false = block defect-tracking ใช้ placeholder แทน path)
    memoryRootConfigured: bool = False


class ClaudeMdProposalsEnvelope(BaseModel):
    ok: Literal[True]
    data: ClaudeMdProposals


# -- config 3 ชั้น (REQ-040, story 6-1) — คำนวณใน core.config_model -----------------------------------------

class ConfigLayer(BaseModel):
    exists: bool
    text: str | None = None
    sha256: str | None = None
    issue: Issue | None = None


class ConfigRowHas(BaseModel):
    base: bool
    team: bool
    user: bool
    effective: bool


class ConfigRow(BaseModel):
    key: str
    #: id ที่ไม่ชนกัน (JSON ของ path) — ชื่อ key ใน TOML มีจุดได้
    id: str
    path: list[str]
    base: Any | None = None
    team: Any | None = None
    user: Any | None = None
    effective: Any | None = None
    has: ConfigRowHas


class ConfigLayers(BaseModel):
    team: ConfigLayer
    user: ConfigLayer


class ConfigTargets(BaseModel):
    team: str
    user: str


class ConfigView(BaseModel):
    layers: ConfigLayers
    targets: ConfigTargets
    rows: list[ConfigRow]
    baseAvailable: bool
    effectiveAvailable: bool
    issues: list[Issue] = []


class ConfigViewEnvelope(BaseModel):
    ok: Literal[True]
    data: ConfigView


# -- override ของ skill (REQ-041, story 6-3) — คำนวณใน core.override_model ------------------------------------

class OverrideFieldHas(BaseModel):
    team: bool
    user: bool
    effective: bool


class OverrideField(BaseModel):
    key: str
    id: str
    path: list[str]
    rule: Literal["replace", "append", "keyed"]
    keyedBy: str | None = None
    type: Literal["string", "number", "boolean", "list", "table", "complex"]
    default: Any | None = None
    instruction: bool
    team: Any | None = None
    user: Any | None = None
    effective: Any | None = None
    has: OverrideFieldHas


class OverrideOutside(BaseModel):
    team: list[str]
    user: list[str]


class SkillOverride(BaseModel):
    skill: str
    targets: ConfigTargets
    layers: ConfigLayers
    fields: list[OverrideField]
    outside: OverrideOutside
    effectiveAvailable: bool
    issues: list[Issue] = []


class SkillOverrideEnvelope(BaseModel):
    ok: Literal[True]
    data: SkillOverride


# -- agent manager (REQ-042, Epic 7) — คำนวณใน core.agents ----------------------------------------------

class AgentUse(BaseModel):
    flow: str
    kind: Literal["default", "project"] = "project"
    track: str
    stage: str
    enabled: bool


class AgentIssue(BaseModel):
    code: str
    error: str


class AgentSummary(BaseModel):
    name: str
    path: str
    description: str
    model: str | None = None
    tools: list[str] | None = None
    references: list[AgentUse] = []
    referenceCount: int = 0
    #: False = อ่าน flow บางไฟล์ไม่ได้ — ห้ามแสดงว่า "ไม่ถูกอ้าง" และลบไม่ได้
    referencesKnown: bool = True
    #: None = อ่าน CLAUDE.md ไม่ได้
    inDispatchTable: bool | None = None
    descriptionIssues: list[AgentIssue] = []
    issues: list[AgentIssue] = []
    sha256: str | None = None


class AgentList(BaseModel):
    agents: list[AgentSummary]
    #: มี .claude/agents/.backup (ที่เก็บรุ่นเก่า) — Claude Code อาจโหลดสำเนาในนั้นเป็น agent ชื่อซ้ำ
    legacyBackup: bool = False
    unreadableFlows: list[FlowRef] = []
    referencesKnown: bool = True
    models: list[str]
    tools: list[str]
    template: str


class AgentListEnvelope(BaseModel):
    ok: Literal[True]
    data: AgentList


class AgentGuardUnit(BaseModel):
    line: int
    flag: Literal["locked", "design"]
    text: str


class AgentDetail(AgentSummary):
    body: str | None = None
    guards: list[AgentGuardUnit] = []
    editable: bool = False
    #: ไฟล์มี guard ของ requirementsReady/planReady — body แก้ผ่านแอปไม่ได้ (AD-14 frozen)
    bodyLocked: bool = False
    #: description อ้าง gate — แก้ผ่านแอปไม่ได้ (agent_description_gate_locked)
    descriptionLocked: bool = False


class AgentDetailEnvelope(BaseModel):
    ok: Literal[True]
    data: AgentDetail


class AgentDraftCheck(BaseModel):
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    exists: bool


class AgentDraftCheckEnvelope(BaseModel):
    ok: Literal[True]
    data: AgentDraftCheck


class GitFile(BaseModel):
    path: str
    status: Literal["modified", "added", "deleted", "renamed", "untracked"]
    xy: str
    staged: bool
    unstaged: bool
    untracked: bool
    studio: bool
    isSubmodulePointer: bool = False


class GitRepoStatus(BaseModel):
    id: Literal["veda", "agents"]
    label: str
    available: bool
    error: str | None = None
    branch: str | None = None
    ahead: int | None = None
    behind: int | None = None
    submodulePointerChanged: bool = False
    canCommit: bool = False
    blockedReason: str | None = None
    studioFiles: list[GitFile] = []
    otherFiles: list[GitFile] = []


class GitStatus(BaseModel):
    badgeState: Literal["clean", "dirty", "submodule", "error"]
    studioDirtyCount: int = 0
    submodulePointerChanged: bool = False
    repos: list[GitRepoStatus]


class GitStatusEnvelope(BaseModel):
    ok: Literal[True]
    data: GitStatus


class GitPreview(BaseModel):
    preview_id: str
    kind: Literal["git-commit"]
    repo: Literal["veda", "agents"]
    files: list[str]
    message: str
    confirm_token: str
    expires_at: str
    noPush: bool = True


class GitPreviewEnvelope(BaseModel):
    ok: Literal[True]
    data: GitPreview


class GitCommitResult(BaseModel):
    commit_sha: str | None = None
    repo: Literal["veda", "agents"]
    files: list[str]
    message: str
    committed_at: str
    noPush: bool = True
    submodulePointerChanged: bool = False


class GitCommitEnvelope(BaseModel):
    ok: Literal[True]
    data: GitCommitResult


# -- defects (story 9-2, REQ-073, AD-15..17) — สถานะคำนวณใน core.defects เท่านั้น ---------------------------

DefectStatus = Literal["open", "fixed", "prevented"]


class DefectAvailability(BaseModel):
    state: Literal["ok", "partial", "unavailable"]
    reason: Literal["not_configured", "vault_not_found", "vault_unreadable"] | None = None
    unreadable: int
    vaultPath: str | None = None


class FixRef(BaseModel):
    sha: str
    url: str | None = None


class DefectEvidence(BaseModel):
    kind: Literal["review", "retro"]
    path: str
    exists: bool


class Defect(BaseModel):
    id: str
    notePath: str
    title: str
    project: str | None = None
    projectKnown: bool
    agent: str | None = None
    tags: list[str]
    created: str | None = None
    lastSeen: str | None = None
    seen: int
    what: str | None = None
    cause: str | None = None
    rule: str | None = None
    verification: str | None = None
    status: DefectStatus
    recurring: bool
    promoted: bool
    needsPromote: bool
    fixRefs: list[FixRef]
    evidence: list[DefectEvidence]
    memoryUrl: str | None = None
    promoteCommand: str | None = None


class DefectCounts(BaseModel):
    total: int
    open: int
    fixed: int
    prevented: int
    recurring: int
    needsPromote: int
    lastSeen: str | None = None


class DefectProjectRow(DefectCounts):
    project: str | None = None
    known: bool


class DefectTopItem(BaseModel):
    id: str
    title: str
    project: str | None = None
    projectKnown: bool
    seen: int
    status: DefectStatus
    promoted: bool
    needsPromote: bool
    lastSeen: str | None = None


class DefectSummary(BaseModel):
    totals: DefectCounts
    projects: list[DefectProjectRow]
    topRecurring: list[DefectTopItem]
    needsPromoteCount: int


class DefectsOverview(BaseModel):
    availability: DefectAvailability
    summary: DefectSummary | None = None  # None เมื่อ unavailable — ไม่ใช่ 0
    recordCommand: str | None = None
    memoryUrl: str | None = None


class DefectsOverviewEnvelope(BaseModel):
    ok: Literal[True]
    data: DefectsOverview


class ProjectDefects(BaseModel):
    project: str
    availability: DefectAvailability
    defects: list[Defect] | None = None  # None เมื่อ unavailable
    summary: DefectProjectRow | None = None
    recordCommand: str | None = None
    memoryUrl: str | None = None


class ProjectDefectsEnvelope(BaseModel):
    ok: Literal[True]
    data: ProjectDefects
