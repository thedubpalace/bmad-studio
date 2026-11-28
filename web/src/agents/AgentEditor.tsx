// /agents/new และ /agents/<name> — ฟอร์ม frontmatter + body editor (REQ-042, story 7-2, UX-DR10)
// การตรวจทั้งหมดมาจาก server (core.agents.validate_change ตัวเดียวกับ pipeline, AD-14); ฝั่ง web ตรวจรูปชื่อเบื้องต้นเท่านั้น
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, ApiError } from "../api/client";
import type { AgentDetail, AgentDraftCheck, AgentList } from "../api/types";
import { startChange } from "../changes/changeStore";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";
import { AgentDelete } from "./AgentDelete";
import { SubmoduleBadge } from "./AgentList";

/** tools = null คือไม่จำกัด (ไม่มีบรรทัด tools: ใน frontmatter = ทุก tool) — ต้องเลือกเองชัด ๆ ไม่ใช่ผลของการไม่เลือก */
export type Draft = { name: string; description: string; model: string; tools: string[] | null; body: string };
type Issue = { code: string; error: string; [key: string]: unknown };
type Loaded = { list: AgentList; detail: AgentDetail | null };
type State = { kind: "loading" } | { kind: "ready"; data: Loaded } | { kind: "error"; message: string; notFound: boolean };

export const NAME_RE = /^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

// draft ต่อ agent อยู่ใน memory ของแท็บ — "กลับไปแก้" จากหน้า review แล้ว draft ยังอยู่ (ผูกกับ sha ของไฟล์ที่โหลด)
const drafts = new Map<string, { base: string | null; draft: Draft }>();
export function clearAgentDrafts(): void {
  drafts.clear();
}

export function nameProblem(name: string, existing: string[], create: boolean): string | null {
  if (!create) return null;
  if (!name) return th.agentEditor.nameRequired;
  if (name.length > 64 || !NAME_RE.test(name)) return th.agentEditor.nameFormat;
  if (existing.includes(name)) return th.agentEditor.nameTaken;
  return null;
}

function fromDetail(detail: AgentDetail): Draft {
  return { name: detail.name, description: detail.description, model: detail.model ?? "", tools: detail.tools ?? null,
           body: detail.body ?? "" };
}

function BodyEditor({ id, value, onChange, readOnly }: { id: string; value: string; onChange: (v: string) => void;
                                                          readOnly: boolean }) {
  const gutter = useRef<HTMLPreElement>(null);
  const lines = value.split("\n").length;
  const numbers = useMemo(() => Array.from({ length: lines }, (_, i) => i + 1).join("\n"), [lines]);
  return (
    <div className="body-editor">
      <pre className="body-editor__gutter mono" aria-hidden="true" ref={gutter}>{numbers}</pre>
      <textarea id={id} className="body-editor__input mono" value={value} spellCheck={false} wrap="off" readOnly={readOnly}
                onChange={(e) => onChange(e.target.value)}
                onScroll={(e) => { if (gutter.current) gutter.current.scrollTop = e.currentTarget.scrollTop; }} />
    </div>
  );
}

function IssueList({ issues, tone }: { issues: Issue[]; tone: "error" | "warn" }) {
  if (!issues.length) return null;
  return (
    <ul className={`agent-issues agent-issues--${tone}`} role="status">
      {issues.map((item, i) => (
        <li key={`${item.code}-${i}`}>
          <Icon name="alert" size={16} /> <span>{item.error}</span> <span className="mono muted">({item.code})</span>
          {Array.isArray(item.guards) ? (
            <ul className="agent-issues__guards">
              {(item.guards as Array<{ line: number; text: string }>).map((g) => (
                <li key={g.line} className="mono">{th.agentEditor.lineN(g.line)} {g.text}</li>
              ))}
            </ul>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

export function AgentEditor({ name }: { name: string | null }) {
  const create = name === null;
  const key = name ?? "\u0000new";
  const navigate = useNavigate();
  const ids = { name: useId(), description: useId(), model: useId(), toolSearch: useId(), body: useId() };
  const [state, setState] = useState<State>({ kind: "loading" });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [check, setCheck] = useState<AgentDraftCheck | null>(null);
  const [toolQuery, setToolQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const list = await api.get<AgentList>("/api/agents");
      const detail = create ? null : await api.get<AgentDetail>(`/api/agents/${encodeURIComponent(name ?? "")}`);
      const base = detail?.sha256 ?? null;
      const saved = drafts.get(key);
      // draft ของหน้าสร้างที่ชื่อถูกสร้างไปแล้ว (บันทึกสำเร็จ) = ทิ้ง ไม่เปิดฟอร์มเดิมที่ชื่อซ้ำ
      const usable = saved && saved.base === base && !(create && list.agents.some((a) => a.name === saved.draft.name));
      const initial = usable && saved ? saved.draft
        : detail ? fromDetail(detail)
        : { name: "", description: "", model: list.models[0] ?? "", tools: ["Read"], body: list.template };
      setDraft(initial);
      setState({ kind: "ready", data: { list, detail } });
    } catch (cause) {
      const notFound = cause instanceof ApiError && cause.status === 404;
      setState({ kind: "error", message: cause instanceof ApiError ? cause.message : th.agents.loadFailed, notFound });
    }
  }, [create, key, name]);

  useEffect(() => {
    void load();
  }, [load]);

  const data = state.kind === "ready" ? state.data : null;
  const base = data?.detail?.sha256 ?? null;
  const existing = useMemo(() => (data ? data.list.agents.map((a) => a.name) : []), [data]);
  const localProblem = draft ? nameProblem(draft.name, existing, create) : null;

  // เก็บ draft ทุกครั้งที่แก้ + ตรวจกับ server แบบ debounce (REQ-042 b: validate ทันที)
  useEffect(() => {
    if (!draft || !data) return;
    drafts.set(key, { base, draft });
    if (localProblem || (!create && !data.detail?.editable)) {
      setCheck(null);
      return;
    }
    const target = create ? draft.name : (name ?? "");
    let live = true;
    const timer = window.setTimeout(() => {
      api.post<AgentDraftCheck>(`/api/agents/${encodeURIComponent(target)}/validate`, { fields: toFields(draft), create })
        .then((result) => { if (live) setCheck(result); })
        .catch(() => { if (live) setCheck(null); });
    }, 300);
    return () => { live = false; window.clearTimeout(timer); };
  }, [draft, data, key, base, create, name, localProblem]);

  if (state.kind === "loading") {
    return <section className="panel glass" aria-busy="true"><p className="muted">{th.agents.loading}</p></section>;
  }
  if (state.kind === "error") {
    return (
      <section className="panel surface-solid error-panel" role="alert">
        <p className="error-panel__title"><Icon name="alert" /><span>{state.notFound ? th.agentEditor.notFound : th.agents.loadFailed}</span></p>
        <p>{state.message}</p>
        <Link className="button button--secondary" to="/agents">{th.agentEditor.backToList}</Link>
      </section>
    );
  }
  if (!draft) return null;
  const { list, detail } = state.data;
  const editable = create || Boolean(detail?.editable);
  // AD-14 frozen: ช่องที่ server ไม่ยอมให้แก้แสดงเป็นอ่านอย่างเดียวพร้อมเหตุผลตั้งแต่แรก
  const bodyLocked = !create && Boolean(detail?.bodyLocked);
  const descriptionLocked = !create && Boolean(detail?.descriptionLocked);
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch });
  const serverErrors = (check?.errors ?? []) as Issue[];
  const warnings = (check?.warnings ?? []) as Issue[];
  // server ตรวจแล้วพบ error = ยังเปิด review ไม่ได้ (หน้า review ก็บล็อกอยู่แล้ว — ตรงนี้ไม่ให้ไปเสียเที่ยว)
  const blocked = Boolean(localProblem) || !editable || busy || serverErrors.length > 0;
  const tools = list.tools.filter((t) => !toolQuery || t.toLowerCase().includes(toolQuery.trim().toLowerCase()));
  const lockedGuards = (detail?.guards ?? []).filter((g) => g.flag === "locked");

  const review = async () => {
    setBusy(true);
    setError(null);
    const target = create ? draft.name : (name ?? "");
    try {
      await startChange({ kind: "agent", target: `.claude/agents/${target}.md`,
                          payload: { fields: toFields(draft), create }, base_sha256: base },
                        `/agents/${create ? "new" : encodeURIComponent(target)}`, JSON.stringify(toFields(draft), null, 2));
      navigate("/changes/review?step=review");
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : th.errors.unexpected);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="agent-editor-layout">
      <section className="panel glass agent-editor" aria-labelledby="agent-editor-title">
        <p><Link className="agent-back" to="/agents">{th.agentEditor.backToList}</Link></p>
        <h2 id="agent-editor-title" className="section-title">
          {create ? th.agentEditor.createTitle : <span className="mono">{name}</span>} <SubmoduleBadge />
        </h2>
        {!editable ? <p className="form-error" role="status"><Icon name="alert" size={16} /> {th.agentEditor.notEditable}</p> : null}
        {(detail?.issues ?? []).map((item, i) => (
          <p key={`${item.code}-${i}`} className="form-error" role="status"><Icon name="alert" size={16} /> {item.error}</p>
        ))}

        <div className="field">
          <label className="field__label" htmlFor={ids.name}>{th.agentEditor.name}</label>
          <input id={ids.name} className="input mono" value={draft.name} readOnly={!create} autoComplete="off"
                 spellCheck={false} aria-invalid={Boolean(localProblem)} aria-describedby={`${ids.name}-hint`}
                 onChange={(e) => set({ name: e.target.value.trim() })} />
          <p id={`${ids.name}-hint`} className={localProblem ? "form-error" : "hint"}>
            {localProblem ?? (create ? th.agentEditor.nameHint : th.agentEditor.nameFixed)}
          </p>
        </div>

        <div className="field">
          <label className="field__label" htmlFor={ids.description}>{th.agentEditor.description}</label>
          <textarea id={ids.description} className="input agent-editor__description" value={draft.description} rows={3}
                    disabled={!editable} readOnly={descriptionLocked} onChange={(e) => set({ description: e.target.value })}
                    aria-describedby={`${ids.description}-hint`} />
          <p id={`${ids.description}-hint`} className={descriptionLocked ? "hint agent-frozen" : "hint"}>
            {descriptionLocked ? th.agentEditor.descriptionLocked : th.agentEditor.descriptionHint(draft.description.length)}
          </p>
        </div>

        <div className="field">
          <label className="field__label" htmlFor={ids.model}>{th.agentEditor.model}</label>
          <select id={ids.model} className="input" value={draft.model} disabled={!editable}
                  onChange={(e) => set({ model: e.target.value })}>
            <option value="">{th.agents.modelInherit}</option>
            {list.models.map((m) => <option key={m} value={m}>{m}</option>)}
            {draft.model && !list.models.includes(draft.model) ? <option value={draft.model}>{draft.model}</option> : null}
          </select>
        </div>

        <fieldset className="field agent-tools" disabled={!editable}>
          <legend className="field__label">{th.agentEditor.tools}</legend>
          <label className="agent-tools__all">
            <input type="checkbox" checked={draft.tools === null}
                   onChange={(e) => set({ tools: e.target.checked ? null : ["Read"] })} />
            <span>{th.agentEditor.toolsAll}</span>
          </label>
          <p className="hint">{draft.tools === null ? th.agentEditor.toolsAllHint
            : draft.tools.length ? th.agentEditor.toolsSelected(draft.tools.length) : th.agentEditor.toolsNone}</p>
          <label className="sr-only" htmlFor={ids.toolSearch}>{th.agentEditor.toolSearch}</label>
          {draft.tools === null ? null : <input id={ids.toolSearch} className="input" type="search" placeholder={th.agentEditor.toolSearch}
                 value={toolQuery} onChange={(e) => setToolQuery(e.target.value)} />}
          <div className="agent-tools__chips">
            {draft.tools === null ? null : tools.map((t) => {
              const chosen = draft.tools ?? [];
              const on = chosen.includes(t);
              return (
                <button key={t} type="button" className="chip mono" aria-pressed={on}
                        onClick={() => set({ tools: on ? chosen.filter((x) => x !== t) : [...chosen, t] })}>
                  {on ? <Icon name="check" size={14} /> : null} {t}
                </button>
              );
            })}
          </div>
        </fieldset>

        <div className="field">
          <label className="field__label" htmlFor={ids.body}>{th.agentEditor.body}</label>
          <BodyEditor id={ids.body} value={draft.body} onChange={(body) => set({ body })} readOnly={!editable || bodyLocked} />
          <p className={bodyLocked ? "hint agent-frozen" : "hint"}>
            {bodyLocked ? th.agentEditor.bodyLocked : th.agentEditor.bodyCount(draft.body.split("\n").length, draft.body.length)}
          </p>
        </div>

        {lockedGuards.length ? (
          <div className="agent-locked surface-solid" role="note">
            <p className="agent-locked__title"><Icon name="lock" size={16} /> {th.agentEditor.lockedTitle}</p>
            <ul>{lockedGuards.map((g) => <li key={g.line} className="mono">{th.agentEditor.lineN(g.line)} {g.text}</li>)}</ul>
          </div>
        ) : null}

        <div aria-live="polite">
          <IssueList issues={serverErrors} tone="error" />
          <IssueList issues={warnings} tone="warn" />
        </div>
        {error ? <p className="form-error" role="alert">{error}</p> : null}

        {(!create && detail?.inDispatchTable === false) ? (
          <div className="info-box" role="note">
            <p>{th.agentEditor.dispatchNotice}</p>
            <Link to="/changes#claude-md">{th.agentEditor.dispatchLink}</Link>
          </div>
        ) : null}

        <div className="agent-editor__sticky">
          <button type="button" className="button button--primary" disabled={blocked} aria-disabled={blocked}
                  onClick={() => void review()}>
            {busy ? th.agentEditor.reviewing : th.agentEditor.review}
          </button>
        </div>
      </section>
      {!create && detail ? <AgentDelete agent={detail} /> : null}
    </div>
  );
}

export function toFields(draft: Draft) {
  return { name: draft.name, description: draft.description, model: draft.model || null,
           tools: draft.tools, body: draft.body };
}
