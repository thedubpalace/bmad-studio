// หน้า Review → Confirm ของทุกการเขียนไฟล์ (design.md "DiffPreview + ConfirmWrite", REQ-043, AD-5)
// สองขั้นอยู่คนละ state ใน URL (?step=review|confirm) — back ของเบราว์เซอร์ไม่เขียนซ้ำ
// UI ไม่ใช่กลไกความปลอดภัย: server ตรวจ token, typed confirmation และ errors เองทุกครั้ง
import { useEffect, useId, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import { ApiError } from "../api/client";
import type { ChangePreview } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import {
  acknowledgeAndRefresh,
  clearPending,
  commitPending,
  hasUnsavedChange,
  refreshPreview,
  usePendingChange,
  type PendingChange,
} from "./changeStore";
import { DiffView, type DiffMode } from "./DiffView";
import { lineCount, VIRTUALIZE_OVER, WHITESPACE_CODES } from "./diffModel";

export const HOLD_MS = 800;
const WIDE = "(min-width: 960px)";
const REDUCED = "(prefers-reduced-motion: reduce)";

function useMedia(query: string): boolean {
  const get = () => (typeof window !== "undefined" && typeof window.matchMedia === "function" ? window.matchMedia(query).matches : false);
  const [matches, setMatches] = useState(get);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const mql = window.matchMedia(query);
    const onChange = () => setMatches(mql.matches);
    onChange();
    mql.addEventListener?.("change", onChange);
    return () => mql.removeEventListener?.("change", onChange);
  }, [query]);
  return matches;
}

/** ชื่อที่ต้องพิมพ์ยืนยัน — มาจาก server เท่านั้น (ไม่เดาจาก path) */
function confirmPhrase(preview: ChangePreview): string | null {
  const phrase = preview.confirm_phrase?.trim();
  return phrase ? phrase : null;
}

function Summary({ preview }: { preview: ChangePreview }) {
  const high = preview.impact === "high";
  return (
    <div className="review-summary">
      <p className="review-summary__label">{en.review.fileLabel}</p>
      <p className="mono path">{preview.path}</p>
      <ul className="review-summary__meta">
        <li>{preview.op === "create" ? en.review.opCreate : preview.op === "delete" ? en.review.opDelete : en.review.opModify}</li>
        <li className="mono">{en.review.lineStats(preview.diff.added, preview.diff.removed)}</li>
        <li className={high ? "tag tag--warn" : "tag"}>
          <Icon name={high ? "alert" : "check"} size={16} />
          <span>{high ? en.review.impactHigh : en.review.impactNormal}</span>
        </li>
      </ul>
      {preview.path === "CLAUDE.md" ? (
        <p className="review-summary__note">
          <Icon name="lock" size={16} /> {en.review.claudeMdUntouched}
        </p>
      ) : null}
    </div>
  );
}

function Issues({ preview }: { preview: ChangePreview }) {
  const errors = preview.errors ?? [];
  const warnings = preview.warnings ?? [];
  const whitespace = errors.some((e) => WHITESPACE_CODES.has(e.code));
  return (
    <>
      {errors.length ? (
        <section className="issue-box issue-box--error" aria-labelledby="review-errors">
          <h3 id="review-errors" className="issue-box__title">
            <Icon name="cross" size={18} /> {en.review.errorsTitle}
          </h3>
          {whitespace ? <p className="issue-box__lead">{en.review.whitespaceOnly}</p> : null}
          <ul>
            {errors.map((e, i) => (
              <li key={`${e.code}-${i}`}>{e.error}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {warnings.length ? (
        <section className="issue-box issue-box--warn" aria-labelledby="review-warnings">
          <h3 id="review-warnings" className="issue-box__title">
            <Icon name="alert" size={18} /> {en.review.warningsTitle}
          </h3>
          <ul>
            {warnings.map((w, i) => (
              <li key={`${w.code}-${i}`}>
                {w.error}
                {w.keys?.length ? (
                  <span className="issue-keys">
                    <span className="sr-only">{en.effective.keys}: </span>
                    {w.keys.map((k) => (
                      <code key={k} className="mono issue-keys__key">
                        {k}
                      </code>
                    ))}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}

interface EffectiveChange {
  key: string;
  value?: unknown;
  removed?: boolean;
}

function showValue(value: unknown): string {
  // ไม่ตัดความยาว: ค่าที่ agent จะอ่านต้องเห็นครบก่อนยืนยัน (review 6-3) — CSS ตัดบรรทัดให้
  return typeof value === "string" ? value : JSON.stringify(value) ?? "";
}

/** ค่าที่ใช้จริงหลังบันทึก — คำนวณโดย resolve script ของ BMAD บน mirror ชั่วคราว (AD-10) ไม่ใช่โดย UI */
function EffectivePanel({ preview }: { preview: ChangePreview }) {
  const view = preview.view as { changed?: EffectiveChange[]; changedTotal?: number; beforeAvailable?: boolean } | null | undefined;
  if (!view || !Array.isArray(view.changed)) return null;
  const total = typeof view.changedTotal === "number" ? view.changedTotal : view.changed.length;
  const hidden = total - view.changed.length;
  const textual = (preview.warnings ?? []).some((w) => w.code === "prompt_text_change" || w.code === "override_activation_change");
  return (
    <section className="effective-panel surface-solid" aria-labelledby="review-effective">
      <h3 id="review-effective" className="issue-box__title">
        {en.effective.title}
      </h3>
      <p className="muted">{view.beforeAvailable === false ? en.effective.beforeUnknown : en.effective.changed(total)}</p>
      {textual ? <p className="hint">{en.effective.localNote}</p> : null}
      {view.changed.length ? (
        <dl className="effective-list">
          {view.changed.map((c) => (
            <div key={c.key} className="effective-list__row">
              <dt className="mono">{c.key}</dt>
              <dd className="mono">{c.removed ? en.effective.removed : showValue(c.value)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {hidden > 0 ? <p className="muted">{en.effective.more(hidden)}</p> : null}
    </section>
  );
}

const OUTSIDE = "override_outside_surface";

/** key นอก surface ที่ยังไม่ได้ยืนยัน (ทุก kind รวม revert) — ยืนยันแล้วเปิดตัวอย่างใหม่ */
function OutsideAck({ preview }: { preview: ChangePreview }) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  if (!(preview.errors ?? []).some((e) => e.code === `${OUTSIDE}_unconfirmed`)) return null;
  const keys = (preview.warnings ?? []).find((w) => w.code === OUTSIDE)?.keys ?? [];
  return (
    <section className="issue-box issue-box--warn" aria-labelledby="review-outside">
      <h3 id="review-outside" className="issue-box__title"><Icon name="alert" size={18} /> {en.override.outsideTitle}</h3>
      <p>{en.override.outsideBody}</p>
      <span className="issue-keys">{keys.map((k) => <code key={k} className="mono issue-keys__key">{k}</code>)}</span>
      <button type="button" className="button button--secondary" aria-disabled={busy}
              onClick={() => {
                if (busy) return;
                setBusy(true);
                setFailed(null);
                acknowledgeAndRefresh(OUTSIDE).catch((cause) => setFailed(cause instanceof ApiError ? cause.message : en.errors.unexpected))
                  .finally(() => setBusy(false));
              }}>
        {en.override.outsideAckRefresh}
      </button>
      {failed ? <p className="form-error" role="alert">{failed}</p> : null}
    </section>
  );
}

function ReviewStep({ pending, onNext }: { pending: PendingChange; onNext: () => void }) {
  const navigate = useNavigate();
  const wide = useMedia(WIDE);
  const [mode, setMode] = useState<DiffMode>(wide ? "split" : "unified");
  const [wrap, setWrap] = useState(false);
  const blockedId = useId();
  const { preview } = pending;
  const blocked = (preview.errors ?? []).length > 0;
  const long = lineCount(preview.diff) > VIRTUALIZE_OVER;
  const effectiveMode: DiffMode = wide ? mode : "unified";

  return (
    <>
      <Summary preview={preview} />
      <Issues preview={preview} />
      <OutsideAck preview={preview} />
      <EffectivePanel preview={preview} />
      <div className="diff-toolbar" role="group" aria-label={en.review.viewLabel}>
        <div className="segmented">
          <button type="button" className="segmented__item" aria-pressed={effectiveMode === "unified"} onClick={() => setMode("unified")}>
            {en.review.viewUnified}
          </button>
          <button
            type="button"
            className="segmented__item"
            aria-pressed={effectiveMode === "split"}
            aria-disabled={!wide}
            onClick={() => wide && setMode("split")}
          >
            {en.review.viewSplit}
          </button>
        </div>
        <label className="check">
          <input type="checkbox" checked={wrap && !long} disabled={long} onChange={(e) => setWrap(e.target.checked)} />
          <span>{en.review.wrap}</span>
        </label>
        {!wide ? <p className="hint">{en.review.splitNeedsWidth}</p> : null}
        {long ? <p className="hint">{en.review.wrapDisabledLong}</p> : null}
      </div>
      <DiffView diff={preview.diff} path={preview.path} mode={effectiveMode} wrap={wrap} />
      <div className="review-actions">
        <button type="button" className="button button--secondary" onClick={() => navigate(pending.returnTo)}>
          {en.review.back}
        </button>
        <div className="review-actions__primary">
          <button
            type="button"
            className="button button--primary"
            aria-disabled={blocked}
            aria-describedby={blocked ? blockedId : undefined}
            onClick={() => !blocked && onNext()}
          >
            {en.review.next}
          </button>
          {blocked ? (
            <p id={blockedId} className="form-error">
              {en.review.nextBlocked}
            </p>
          ) : null}
        </div>
      </div>
    </>
  );
}

function HoldButton({ enabled, busy, onConfirm, describedBy, label }: { enabled: boolean; busy: boolean; onConfirm: () => void; describedBy?: string; label: string }) {
  const [progress, setProgress] = useState(0);
  const timer = useRef<number | null>(null);
  const start = useRef(0);
  const confirmRef = useRef(onConfirm);
  confirmRef.current = onConfirm;

  const cancel = () => {
    if (timer.current !== null) cancelAnimationFrame(timer.current);
    timer.current = null;
    setProgress(0);
  };
  const tick = () => {
    const p = Math.min(1, (performance.now() - start.current) / HOLD_MS);
    setProgress(p);
    if (p >= 1) {
      timer.current = null;
      setProgress(0);
      confirmRef.current();
      return;
    }
    timer.current = requestAnimationFrame(tick);
  };
  useEffect(() => cancel, []);

  const down = (event: ReactPointerEvent<HTMLButtonElement>) => {
    // ปุ่มหลักเท่านั้น (คลิกขวา/ปุ่มอื่นไม่เริ่มนับ); พิมพ์ตรงแล้ว = คลิกธรรมดา
    if (event.button !== 0 || busy || enabled || timer.current !== null) return;
    try {
      event.currentTarget.setPointerCapture?.(event.pointerId);
    } catch {
      /* jsdom / pointer ที่ไม่รองรับ capture */
    }
    start.current = performance.now();
    timer.current = requestAnimationFrame(tick);
  };

  return (
    <button
      type="button"
      className="button button--primary hold-button"
      aria-disabled={busy}
      aria-describedby={describedBy}
      style={{ ["--hold" as string]: progress }}
      onPointerDown={down}
      onPointerUp={cancel}
      onPointerCancel={cancel}
      onLostPointerCapture={cancel}
      onContextMenu={(e) => e.preventDefault()}
      onClick={() => {
        if (!busy && enabled) onConfirm();
      }}
    >
      <span className="hold-button__ring" aria-hidden="true" />
      {busy ? en.review.writing : label}
    </button>
  );
}

function ConfirmStep({ pending, onBack }: { pending: PendingChange; onBack: () => void }) {
  const { preview } = pending;
  const reduced = useMedia(REDUCED);
  const high = preview.impact === "high";
  const phrase = confirmPhrase(preview);
  const [typed, setTyped] = useState("");
  const inputId = useId();
  const reasonId = useId();
  const busy = pending.outcome.kind === "writing";
  const missingPhrase = high && phrase === null;
  const typedOk = phrase !== null && typed.trim() === phrase;
  // ข้อความปุ่มตรงกับการกระทำ (design.md): เขียนไฟล์ / คืนค่าไฟล์
  const label = pending.request.kind === "revert" ? en.review.writeRevert
    : pending.request.kind === "agent-delete" ? en.review.writeAgentDelete : en.review.write;
  // กดค้างเป็นทางเลือกที่ design.md อนุญาตแทนการพิมพ์ — ส่งชื่อที่ server กำหนดให้ server ตรวจ
  const submit = () => {
    if (missingPhrase) return;
    void commitPending(high ? phrase : null);
  };

  return (
    <>
      <ul className="confirm-summary">
        <li className="mono path">{preview.path}</li>
        <li className="mono">{en.review.lineStats(preview.diff.added, preview.diff.removed)}</li>
        <li>{preview.op === "delete" ? en.review.willMoveToBackup : en.review.willBackup}</li>
        {(preview.warnings ?? []).map((w, i) => (
          <li key={`${w.code}-${i}`} className="confirm-summary__warn">
            <Icon name="alert" size={16} /> {w.error}
          </li>
        ))}
      </ul>
      {missingPhrase ? (
        <p className="form-error" role="alert">
          {en.review.missingPhrase}
        </p>
      ) : null}
      {high && phrase !== null ? (
        <div className="field confirm-field">
          <label className="field__label" htmlFor={inputId}>
            {en.review.typeToConfirm(phrase)}
          </label>
          <input
            id={inputId}
            className="input mono"
            autoComplete="off"
            spellCheck={false}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && typedOk && !busy) submit();
            }}
          />
          {reduced ? null : <p className="hint">{en.review.holdHint}</p>}
        </div>
      ) : null}
      <div className="review-actions">
        <button type="button" className="button button--secondary" onClick={onBack} disabled={busy}>
          {en.review.backToReview}
        </button>
        <div className="review-actions__primary">
          {high && !reduced && !missingPhrase ? (
            <HoldButton enabled={typedOk} busy={busy} onConfirm={submit} describedBy={typedOk ? undefined : reasonId} label={label} />
          ) : (
            <button
              type="button"
              className="button button--primary"
              aria-disabled={busy || missingPhrase || (high && !typedOk)}
              aria-describedby={high && !typedOk ? reasonId : undefined}
              onClick={() => {
                if (!busy && (!high || typedOk)) submit();
              }}
            >
              {busy ? en.review.writing : label}
            </button>
          )}
          {high && !typedOk && !missingPhrase ? (
            <p id={reasonId} className="hint">
              {reduced ? en.review.writeBlockedReduced : en.review.writeBlocked}
            </p>
          ) : null}
        </div>
      </div>
    </>
  );
}

/** ชื่อโปรเจกต์จาก details ของ ux_ack_stale (ข้อมูลจาก server — แสดงเป็นข้อความเท่านั้น) */
function staleProjects(details: unknown): string[] {
  if (!details || typeof details !== "object") return [];
  const value = (details as { projects?: unknown }).projects;
  return Array.isArray(value) ? value.filter((p): p is string => typeof p === "string" && p !== "*unchecked*").slice(0, 50) : [];
}

function RefreshButton() {
  const [, setParams] = useSearchParams();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="banner__actions">
      <button
        type="button"
        className="button button--primary"
        aria-disabled={busy}
        onClick={() => {
          if (busy) return;
          setBusy(true);
          setError(null);
          refreshPreview().then(
            () => {
              setBusy(false);
              setParams({ step: "review" }, { replace: true });
            },
            (cause: unknown) => {
              setBusy(false);
              setError(cause instanceof ApiError ? cause.message : en.errors.unexpected);
            },
          );
        }}
      >
        {busy ? en.review.refreshing : en.review.refresh}
      </button>
      {error ? <p className="form-error">{error}</p> : null}
    </div>
  );
}

function Outcome({ pending }: { pending: PendingChange }) {
  const navigate = useNavigate();
  const [copy, setCopy] = useState<"" | "ok" | "fail">("");
  const outcome = pending.outcome;

  if (outcome.kind === "done") {
    return (
      <div className="banner banner--ok" role="status">
        <Icon name="check" />
        <p>{outcome.result.replayed ? en.review.savedReplayed : en.review.savedBanner(outcome.result.backup)}</p>
        {outcome.result.archived_to ? <p className="mono">{en.review.archivedTo(outcome.result.archived_to)}</p> : null}
        {outcome.result.archive_left ? <p>{en.review.archiveLeft(outcome.result.archive_left)}</p> : null}
        <Link className="button button--secondary" to="/changes" onClick={() => clearPending()}>
          {en.review.toChanges}
        </Link>
      </div>
    );
  }
  if (outcome.kind === "conflict") {
    return (
      <div className="banner banner--danger" role="alert">
        <Icon name="alert" />
        <div>
          <p className="banner__title">{en.review.conflictTitle}</p>
          <p>{en.review.conflictBody}</p>
        </div>
        <div className="banner__actions">
          <button
            type="button"
            className="button button--primary"
            onClick={() => {
              const to = pending.returnTo;
              clearPending();
              navigate(to, { replace: true });
            }}
          >
            {en.review.reload}
          </button>
          {pending.draft !== undefined ? (
            <button
              type="button"
              className="button button--secondary"
              onClick={() => {
                const clip = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
                if (!clip) {
                  setCopy("fail");
                  return;
                }
                clip.writeText(pending.draft ?? "").then(
                  () => setCopy("ok"),
                  () => setCopy("fail"),
                );
              }}
            >
              {copy === "ok" ? en.review.copied : copy === "fail" ? en.review.copyFailed : en.review.copyDraft}
            </button>
          ) : null}
        </div>
      </div>
    );
  }
  if (outcome.kind === "expired") {
    return (
      <div className="banner banner--warn" role="alert">
        <Icon name="alert" />
        <div>
          <p className="banner__title">{en.review.expiredTitle}</p>
          <p>{en.review.expiredBody}</p>
        </div>
        <RefreshButton />
      </div>
    );
  }
  if (outcome.kind === "reask") {
    const projects = staleProjects(outcome.error.details);
    return (
      <div className="banner banner--warn" role="alert">
        <Icon name="alert" />
        <div>
          <p className="banner__title">{en.review.reaskTitle}</p>
          <p>{en.review.reaskBody}</p>
          {projects.length > 0 ? <p>{en.review.reaskProjects(projects)}</p> : null}
        </div>
        <RefreshButton />
      </div>
    );
  }
  if (outcome.kind === "unknown") {
    return (
      <div className="banner banner--danger" role="alert">
        <Icon name="alert" />
        <div>
          <p className="banner__title">{en.review.unknownTitle}</p>
          <p>{en.review.unknownBody}</p>
        </div>
        <Link className="button button--secondary" to="/changes">
          {en.review.toChanges}
        </Link>
      </div>
    );
  }
  if (outcome.kind === "failed") {
    return (
      <div className="banner banner--danger" role="alert">
        <Icon name="alert" />
        <div>
          <p className="banner__title">{en.review.failedTitle}</p>
          <p>{outcome.error.message}</p>
          <p>{en.review.nothingChanged}</p>
        </div>
      </div>
    );
  }
  return null;
}

export function ChangeReview() {
  const pending = usePendingChange();
  const [params, setParams] = useSearchParams();
  const heading = useRef<HTMLHeadingElement>(null);
  const requested = params.get("step") === "confirm" ? "confirm" : "review";
  const blocked = (pending?.preview.errors ?? []).length > 0;
  const step = requested === "confirm" && !blocked ? "confirm" : "review";
  const outcome = pending?.outcome.kind ?? "idle";
  const settled =
    outcome === "done" || outcome === "conflict" || outcome === "expired" || outcome === "reask" || outcome === "unknown";
  // ไม่ย้าย focus ตอนเริ่มเขียน (ผู้ใช้ยังอยู่ที่ปุ่ม) — ย้ายเมื่อเปลี่ยนขั้นหรือได้ผล
  const focusKey = outcome === "writing" ? "idle" : outcome;

  useEffect(() => {
    heading.current?.focus();
  }, [step, focusKey, pending?.preview.preview_id]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedChange()) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  if (!pending) {
    return (
      <section className="panel glass">
        <EmptyState title={en.review.noPendingTitle} body={en.review.noPendingBody} />
      </section>
    );
  }

  const title = outcome === "done" ? en.review.doneTitle : step === "confirm" ? en.review.confirmTitle : en.review.reviewTitle;
  return (
    <section className={`review surface-solid review--${step}`} key={`${step}-${pending.preview.preview_id}`}>
      <p className="review__step">{en.review.stepLabel(step === "confirm" ? 2 : 1)}</p>
      <h2 className="review__title" tabIndex={-1} ref={heading}>
        {title}
      </h2>
      <Outcome pending={pending} />
      {settled ? null : step === "confirm" ? (
        <ConfirmStep pending={pending} onBack={() => setParams({ step: "review" })} />
      ) : (
        <ReviewStep pending={pending} onNext={() => setParams({ step: "confirm" })} />
      )}
    </section>
  );
}
