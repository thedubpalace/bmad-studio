import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";

import { api, ApiError } from "../api/client";
import type { FlowStatus, StageRow } from "../api/types";
import { Icon } from "../components/Icon";
import { ProjectDefectSummary } from "../defects/ProjectDefectSummary";
import { en } from "../i18n/en";
import { ProjectTabs } from "./ProjectTabs";
import { gateText, nextText, StatusBadge } from "./stageView";

type FlowIssue = { code: string; error: string; stage?: string | null };
type State =
  | { kind: "loading"; slow: boolean }
  | { kind: "ready"; data: FlowStatus }
  | { kind: "invalid"; issues: FlowIssue[]; source: string | null }
  | { kind: "error"; message: string; notFound: boolean };

function ReviewLink({ href }: { href: string }) {
  return (
    <a className="button button--secondary stage-row__review" href={href} target="_blank" rel="noopener noreferrer"
       title={en.flow.goReviewHint}>
      <Icon name="external" size={18} />
      <span>{en.flow.goReview}</span>
      <span className="sr-only"> — {en.flow.goReviewHint}</span>
    </a>
  );
}

function StageItem({ stage, reviewUrl }: { stage: StageRow; reviewUrl: string | null }) {
  const status = stage.status;
  const reason = stage.skipReason ?? stage.note;
  const waitingHuman = stage.gate === "human" && status === "active";
  return (
    <li className={`stage-row stage-row--${status}${stage.locked ? " stage-row--locked" : ""}`}>
      <div className="stage-row__main">
        <StatusBadge status={status} />
        <span className="stage-row__id mono">{stage.id}</span>
        <span className="stage-row__agent">{stage.agent === "human" ? en.flow.gate.human : stage.agent}</span>
        {stage.skill ? <span className="tag mono">{stage.skill}</span> : null}
        {stage.gate !== "none" ? (
          <span className="tag">
            {stage.gate === "human" ? <Icon name="person" size={14} /> : null} {en.flow.gateLabel}: {gateText(stage.gate)}
          </span>
        ) : null}
        {stage.optional ? <span className="tag">{en.flow.optional}</span> : null}
        {stage.locked ? (
          <span className="tag tag--lock">
            <Icon name="lock" size={14} /> {en.flow.locked}
          </span>
        ) : null}
        {stage.overridden ? <span className="tag tag--warn">{en.flow.overridden}</span> : null}
      </div>
      {reason || stage.lockReason ? (
        <p className="stage-row__reason">
          {reason}
          {stage.locked && stage.lockReason ? <span className="stage-row__lock-reason">{stage.lockReason}</span> : null}
        </p>
      ) : null}
      {waitingHuman && reviewUrl ? <ReviewLink href={reviewUrl} /> : null}
    </li>
  );
}

/** หน้า /p/<name> — สถานะ flow ของโปรเจกต์ (REQ-050, UX-DR8): อ่านอย่างเดียว ไม่มีปุ่มอนุมัติ */
export function ProjectFlowPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const requested = params.get("track");
  const track = requested === "quick" || requested === "urgent" ? requested : "full";
  const [state, setState] = useState<State>({ kind: "loading", slow: false });
  const requestId = useRef(0);

  const load = useCallback(async () => {
    // คำขอที่ช้ากว่าและเก่ากว่า (สลับ track/โปรเจกต์เร็ว ๆ) ต้องไม่ทับผลของคำขอล่าสุด
    const id = ++requestId.current;
    const set = (next: State | ((s: State) => State)) => {
      if (id === requestId.current) setState(next);
    };
    set({ kind: "loading", slow: false });
    const slowTimer = window.setTimeout(() => set((s) => (s.kind === "loading" ? { kind: "loading", slow: true } : s)), 400);
    try {
      const data = await api.get<FlowStatus>(`/api/projects/${encodeURIComponent(name)}/flow-status?track=${track}`);
      set({ kind: "ready", data });
    } catch (error) {
      if (error instanceof ApiError && error.code === "flow_invalid") {
        const details = (error.details ?? {}) as { issues?: FlowIssue[]; source?: string };
        set({ kind: "invalid", issues: details.issues ?? [], source: details.source ?? null });
      } else {
        set({
          kind: "error",
          message: error instanceof ApiError ? error.message : en.flow.loadFailed,
          notFound: error instanceof ApiError && error.status === 404,
        });
      }
    } finally {
      window.clearTimeout(slowTimer);
    }
  }, [name, track]);

  useEffect(() => {
    void load();
  }, [load]);

  const header = (
    <div className="flow-head">
      <Link className="flow-head__back" to="/">
        ← {en.flow.back}
      </Link>
      <h2 id="flow-project-name" className="flow-head__name mono">
        {name}
      </h2>
      <Link className="button button--secondary" to={`/p/${encodeURIComponent(name)}/flow`}>
        <Icon name="flow" size={18} /> {en.flowEditor.editLink}
      </Link>
      <div className="segmented" role="group" aria-label={en.flow.track}>
        {(["full", "quick", "urgent"] as const).map((t) => (
          <button key={t} type="button" className="segmented__item" aria-pressed={track === t}
                  onClick={() => setParams(t === "full" ? {} : { track: t })}>
            {t === "full" ? en.flow.trackFull : t === "quick" ? en.flow.trackQuick : en.flow.trackUrgent}
          </button>
        ))}
      </div>
      <ProjectTabs name={name} />
    </div>
  );

  if (state.kind === "loading") {
    return (
      <section className="panel glass" aria-busy="true" aria-live="polite" aria-labelledby="flow-project-name">
        {header}
        {state.slow ? <p className="muted">{en.flow.loading}</p> : null}
      </section>
    );
  }
  if (state.kind === "error") {
    return (
      <section className="panel surface-solid error-panel" role="alert" aria-labelledby="flow-project-name">
        {header}
        <p className="error-panel__title">
          <Icon name="alert" />
          <span>{state.notFound ? en.flow.notFound : en.flow.loadFailed}</span>
        </p>
        {!state.notFound ? (
          <>
            <p>{state.message}</p>
            <button type="button" className="button button--secondary" onClick={() => void load()}>
              {en.errors.retry}
            </button>
          </>
        ) : null}
      </section>
    );
  }
  if (state.kind === "invalid") {
    return (
      <section className="panel surface-solid" role="alert" aria-labelledby="flow-project-name">
        {header}
        <div className="issue-box issue-box--error">
          <p className="issue-box__title">
            <Icon name="alert" /> {en.flow.invalidTitle}
          </p>
          <p>
            {en.flow.invalidBody}
            {state.source ? <span className="path mono"> ({state.source})</span> : null}
          </p>
          <ul>
            {state.issues.map((issue, index) => (
              <li key={index}>
                <span className="mono">{issue.code}</span>
                {issue.stage ? <span className="mono"> · {issue.stage}</span> : null}: {issue.error}
              </li>
            ))}
          </ul>
        </div>
      </section>
    );
  }

  const { data } = state;
  const reviewUrl = data.reviewUrl ?? null; // ลิงก์ /review มาจาก server (BMAD_STUDIO_REVIEW_URL)
  return (
    <section className="panel glass flow-status" aria-labelledby="flow-project-name">
      {header}
      <p className="muted flow-status__source mono">{en.flow.flowSource(data.flow.default, data.flow.overlay ?? null)}</p>
      {track === "urgent" ? <p className="callout" role="note">{en.flow.urgentNote}</p> : null}
      <div className="callout" id="flow-next" aria-live="polite">
        <strong>{en.flow.nextStep}:</strong>{" "}
        {data.entry && !data.entry.ok ? (
          <span>
            {en.flow.entryBlocked} — {data.entry.reason}
          </span>
        ) : data.next ? (
          <span className="mono-mix">{nextText(data.next)}</span>
        ) : data.complete ? (
          <span>{en.flow.nextNone}</span>
        ) : (
          <span>{en.flow.nextBlocked}</span>
        )}
        {data.next?.gate === "human" && reviewUrl ? <ReviewLink href={reviewUrl} /> : null}
      </div>
      <ProjectDefectSummary name={name} />
      {data.locked
        .filter((item) => !item.stage)
        .map((item) => (
          <p key={item.field ?? item.reason} className="banner flow-status__lock">
            <Icon name="lock" size={18} />
            <span>
              {en.flow.locked}
              {item.field ? <span className="mono"> {item.field}</span> : null}: {item.reason}
            </span>
          </p>
        ))}
      {!data.hasSprint && track === "full" ? <p className="muted">{en.flow.noSprint}</p> : null}
      {data.hints?.map((hint) => (
        <p key={hint} className="banner">
          <Icon name="flow" size={18} /> <span>{en.flow.hint}: {hint}</span>
        </p>
      ))}
      {data.warnings?.map((warning, index) => (
        <p key={index} className="banner banner--warn">
          <Icon name="alert" size={18} /> <span>{en.flow.warning}: {warning.error}</span>
        </p>
      ))}
      <ol className="stage-list" aria-label={en.flow.stagesLabel}>
        {data.stages.map((stage) => (
          <StageItem key={stage.id} stage={stage} reviewUrl={reviewUrl} />
        ))}
      </ol>
    </section>
  );
}
