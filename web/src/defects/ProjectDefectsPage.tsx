// หน้า /p/<name>/defects (REQ-074, design.md Addendum — ProjectDefectsPage): อ่านอย่างเดียว ไม่มีปุ่มเขียน vault
// ข้อมูล/สถานะทั้งหมดมาจาก GET /api/projects/{name}/defects (AD-16/17) — หน้านี้แค่กรอง/เรียง/แสดง
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";

import { api, ApiError } from "../api/client";
import type { ProjectDefects } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import { ProjectTabs } from "../projects/ProjectTabs";
import { DefectRow } from "./DefectRow";
import { FilterBar } from "./FilterBar";
import { agentOptions, applyFilters, DEFAULT_FILTERS, type DefectFilters, isDefault, parseFilters, safeExternalUrl,
  tagOptions, writeFilters } from "./filters";
import { ExternalLink, MonoBlock } from "./parts";

type State =
  | { kind: "loading"; slow: boolean }
  | { kind: "ready"; data: ProjectDefects }
  | { kind: "error"; message: string; notFound: boolean };

const SKELETON_ROWS = 5;

function Skeleton() {
  return (
    <ul className="defect-list defect-list--skeleton" aria-hidden="true">
      {Array.from({ length: SKELETON_ROWS }, (_, i) => (
        <li key={i} className="defect-row defect-row--skeleton">
          <span className="skeleton-bar skeleton-bar--short" />
          <span className="skeleton-bar" />
        </li>
      ))}
    </ul>
  );
}

function Header({ name, memoryUrl, count }: { name: string; memoryUrl: string | null; count: string | null }) {
  const base = `/p/${encodeURIComponent(name)}`;
  return (
    <div className="defects-head">
      <nav aria-label={en.defects.breadcrumb} className="breadcrumb">
        <ol>
          <li><Link to="/">{en.defects.projects}</Link></li>
          <li><Link to={base} className="mono">{name}</Link></li>
          <li aria-current="page">{en.defects.title}</li>
        </ol>
      </nav>
      <div className="defects-head__row">
        <h2 id="defects-title" className="defects-head__title">
          {en.defects.title}
          {count ? <span className="defects-head__count muted">{count}</span> : null}
        </h2>
        {memoryUrl ? (
          <div className="defects-head__memory">
            <ExternalLink href={memoryUrl} className="defects-head__memory-link">{en.defects.openMemory}</ExternalLink>
            <p className="hint">{en.defects.openMemoryHint}</p>
          </div>
        ) : null}
      </div>
      <ProjectTabs name={name} />
    </div>
  );
}

export function ProjectDefectsPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const { hash } = useLocation();
  const [state, setState] = useState<State>({ kind: "loading", slow: false });
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const requestId = useRef(0);
  const filters = useMemo(() => parseFilters(params), [params]);

  const load = useCallback(async () => {
    // คำขอเก่าที่ตอบช้ากว่าต้องไม่ทับผลของคำขอล่าสุด (pattern เดียวกับ ProjectFlowPage)
    const id = ++requestId.current;
    const set = (next: State | ((s: State) => State)) => {
      if (id === requestId.current) setState(next);
    };
    set({ kind: "loading", slow: false });
    const slowTimer = window.setTimeout(() => set((s) => (s.kind === "loading" ? { kind: "loading", slow: true } : s)), 400);
    try {
      const data = await api.get<ProjectDefects>(`/api/projects/${encodeURIComponent(name)}/defects`);
      set({ kind: "ready", data });
    } catch (error) {
      set({
        kind: "error",
        message: error instanceof ApiError ? error.message : en.errors.unexpected,
        notFound: error instanceof ApiError && error.status === 404,
      });
    } finally {
      window.clearTimeout(slowTimer);
    }
  }, [name]);

  useEffect(() => {
    setExpanded(new Set()); // another project: rows from the previous one are not expanded
    void load();
  }, [load]);

  const defects = state.kind === "ready" ? state.data.defects ?? null : null;

  // deep link #<id>: ขยายแถวนั้นแล้วเลื่อนไปหา
  useEffect(() => {
    if (!defects || !hash) return;
    let target: string;
    try {
      target = decodeURIComponent(hash.slice(1));
    } catch {
      return;
    }
    if (!defects.some((d) => d.id === target)) return;
    setExpanded((prev) => (prev.has(target) ? prev : new Set(prev).add(target)));
    const frame = window.requestAnimationFrame(() => {
      document.getElementById(target)?.scrollIntoView?.({ block: "start" });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [defects, hash]);

  const shown = useMemo(() => (defects ? applyFilters(defects, filters) : []), [defects, filters]);
  const tags = useMemo(() => (defects ? tagOptions(defects) : []), [defects]);
  const agents = useMemo(() => (defects ? agentOptions(defects) : []), [defects]);

  const setFilters = (next: DefectFilters) => setParams(writeFilters(next, params), { replace: true, preventScrollReset: true });
  const toggle = (id: string) => setExpanded((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    return next;
  });

  const data = state.kind === "ready" ? state.data : null;
  const memoryUrl = safeExternalUrl(data?.memoryUrl);
  const count = defects && defects.length > 0 ? en.defects.shownOf(shown.length, defects.length) : null;
  const header = <Header name={name} memoryUrl={memoryUrl} count={count} />;

  if (state.kind === "loading") {
    return (
      <section className="panel glass defects-page" aria-busy="true" aria-labelledby="defects-title">
        {header}
        {state.slow ? (
          <>
            <p className="sr-only" role="status">{en.defects.loading}</p>
            <Skeleton />
          </>
        ) : null}
      </section>
    );
  }

  if (state.kind === "error") {
    return (
      <section className="panel glass defects-page" aria-labelledby="defects-title">
        {header}
        <div className="banner banner--danger defects-banner" role="alert">
          <Icon name="alert" size={18} />
          <p>
            <span className="banner__title">{state.notFound ? en.defects.notFound : en.defects.errorTitle}</span>
            {!state.notFound ? <span className="defects-banner__detail">{state.message}</span> : null}
          </p>
          {!state.notFound ? (
            <div className="banner__actions">
              <button type="button" className="button button--secondary" onClick={() => void load()}>{en.errors.retry}</button>
            </div>
          ) : null}
        </div>
      </section>
    );
  }

  const { availability } = state.data;
  if (availability.state === "unavailable" || !defects) {
    // vault ไม่พร้อม: ไม่ใช่ error และไม่แสดงตัวเลข (AD-17) — กระทบเฉพาะส่วน Defects
    const reason = availability.reason ? en.defects.unavailableReason[availability.reason] ?? availability.reason : null;
    return (
      <section className="panel glass defects-page" aria-labelledby="defects-title">
        {header}
        <div className="banner banner--warn defects-banner defects-banner--unavailable" role="status">
          <Icon name="alert" size={18} />
          <div className="defects-banner__body">
            <p className="banner__title">{en.defects.unavailableTitle}</p>
            {reason ? <p>{reason}</p> : null}
            <p className="muted">{en.defects.unavailableFix}</p>
            {availability.vaultPath ? (
              <p className="defects-banner__path">
                <span className="muted">{en.defects.vaultPath}: </span>
                <span className="mono">{availability.vaultPath}</span>
              </p>
            ) : null}
          </div>
          <div className="banner__actions">
            <button type="button" className="button button--secondary" onClick={() => void load()}>{en.errors.retry}</button>
          </div>
        </div>
      </section>
    );
  }

  const partial = availability.state === "partial" && availability.unreadable > 0 ? (
    <p className="banner defects-banner defects-banner--partial" role="status">
      <Icon name="alert" size={18} />
      <span>{en.defects.partial(availability.unreadable)}</span>
    </p>
  ) : null;

  if (defects.length === 0) {
    return (
      <section className="panel glass defects-page" aria-labelledby="defects-title">
        {header}
        {partial}
        <EmptyState title={en.defects.emptyTitle(name)} body={en.defects.emptyBody} icon="shield"
                    action={state.data.recordCommand ? (
                      <div className="defects-empty__command">
                        <p className="muted">{en.defects.recordHint}</p>
                        <MonoBlock text={state.data.recordCommand} what="command" />
                      </div>
                    ) : undefined} />
      </section>
    );
  }

  return (
    <section className="panel glass defects-page" aria-labelledby="defects-title">
      {header}
      {partial}
      <FilterBar value={filters} onChange={setFilters} tags={tags} agents={agents} />
      <p className="sr-only" aria-live="polite">{en.defects.liveShown(shown.length)}</p>
      {shown.length === 0 ? (
        <div className="defects-nomatch">
          <p>{en.defects.noMatch}</p>
          {!isDefault(filters) ? (
            <button type="button" className="button button--secondary" onClick={() => setFilters(DEFAULT_FILTERS)}>
              {en.defects.clearFilters}
            </button>
          ) : null}
        </div>
      ) : (
        <ul className="defect-list" aria-label={en.defects.listLabel}>
          {shown.map((defect) => (
            <DefectRow key={defect.id} defect={defect} expanded={expanded.has(defect.id)} onToggle={() => toggle(defect.id)} />
          ))}
        </ul>
      )}
    </section>
  );
}
