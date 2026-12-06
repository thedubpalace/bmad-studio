// หน้า /defects (REQ-074 a, design.md Addendum — DefectsOverview): ภาพรวม defect ข้ามโปรเจกต์ อ่านอย่างเดียว
// ตัวเลขทั้งหมดมาจาก GET /api/defects (core.defects.summarize — AD-16); หน้านี้แค่เรียง/ซ่อนแถว ไม่รวมยอดใหม่
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Link } from "react-router";

import { api, ApiError } from "../api/client";
import type { DefectProjectRow, DefectsOverview, DefectTopItem } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import { relativeTime } from "./filters";
import { COLUMNS, type ColumnKey, DEFAULT_SORT, defectHref, nextSort, projectHref, type SortState, sortRows,
  visibleRows } from "./overview";
import { publishOverview } from "./overviewStore";
import { DefectStatusBadge, ErrorBanner, MonoBlock, PartialBanner, RecurringFlag, SeenBadge, UnavailableBanner } from "./parts";

type State =
  | { kind: "loading"; slow: boolean }
  | { kind: "ready"; data: DefectsOverview }
  | { kind: "error"; message: string };

const t = en.defectsOverview;

function Header() {
  return (
    <div className="defects-head">
      <div className="defects-head__row">
        <h2 id="defects-overview-title" className="defects-head__title">
          {t.title}
          <span className="defects-head__count muted">{t.subtitle}</span>
        </h2>
      </div>
    </div>
  );
}

function LastSeenCell({ iso }: { iso: string | null | undefined }) {
  const rel = relativeTime(iso);
  if (!iso || !rel) return <span className="muted">{t.never}</span>;
  return <time dateTime={iso} title={iso}>{rel}</time>;
}

function SummaryLine({ open, needsPromote, prevented }: { open: number; needsPromote: number; prevented: number }) {
  return (
    <div className="defects-summary">
      <dl className="defects-summary__stats" aria-label={t.summaryLabel}>
        <div className={`defects-stat defects-stat--open${open > 0 ? " defects-stat--hot" : ""}`}>
          <dt>{t.open}</dt>
          <dd className="mono">{open}</dd>
        </div>
        <div className={`defects-stat defects-stat--recurring${needsPromote > 0 ? " defects-stat--hot" : ""}`}>
          <dt>{t.needsPromote}</dt>
          <dd className="mono">{needsPromote}</dd>
        </div>
        <div className="defects-stat defects-stat--prevented">
          <dt>{t.prevented}</dt>
          <dd className="mono">{prevented}</dd>
        </div>
      </dl>
      <p className="defects-summary__source muted">{t.source}</p>
    </div>
  );
}

function TopRecurring({ items }: { items: DefectTopItem[] }) {
  return (
    <section className="defects-section" aria-labelledby="defects-top-title">
      <h3 id="defects-top-title" className="defects-section__title">{t.topTitle}</h3>
      {items.length === 0 ? (
        <p className="muted defects-section__empty">{t.noRecurring}</p>
      ) : (
        <ol className="top-recurring">
          {items.map((item) => {
            const linked = item.projectKnown && item.project;
            return (
              <li key={item.id} className={`top-recurring__row${item.needsPromote ? " top-recurring__row--hot" : ""}`}>
                <span className="top-recurring__seen"><SeenBadge seen={item.seen} /></span>
                <span className="top-recurring__title">
                  {linked ? <Link to={defectHref(item.project as string, item.id)}>{item.title}</Link> : item.title}
                </span>
                <span className="top-recurring__meta">
                  <span className="top-recurring__project mono">
                    {item.project ?? t.noProject}
                    {item.project && !item.projectKnown ? <span className="muted"> ({t.notInRegistry})</span> : null}
                  </span>
                  <DefectStatusBadge status={item.status} />
                  <RecurringFlag defect={{ recurring: true, promoted: item.promoted }} />
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

function ProjectName({ row }: { row: DefectProjectRow }) {
  if (!row.project) return <span className="muted">{t.noProject}</span>;
  if (!row.known) {
    return (
      <span className="mono">
        {row.project}
        <span className="muted"> ({t.notInRegistry})</span>
      </span>
    );
  }
  return <Link className="mono" to={projectHref(row.project)}>{row.project}</Link>;
}

function SortHeader({ column, sort, onSort }: { column: ColumnKey; sort: SortState; onSort: (key: ColumnKey) => void }) {
  const active = sort.key === column;
  const label = t.columns[column];
  return (
    <th scope="col" aria-sort={active ? sort.dir : "none"} className={column === "project" ? undefined : "num"}>
      <button type="button" className="sort-header" onClick={() => onSort(column)} aria-label={t.sortBy(label)}>
        <span>{label}</span>
        <Icon name={active && sort.dir === "ascending" ? "up" : "down"} size={14} />
      </button>
    </th>
  );
}

function ByProject({ rows }: { rows: DefectProjectRow[] }) {
  const [sort, setSort] = useState<SortState>(DEFAULT_SORT);
  const [showEmpty, setShowEmpty] = useState(false);
  const toggleId = useId();
  const shown = useMemo(() => sortRows(visibleRows(rows, showEmpty), sort), [rows, showEmpty, sort]);
  const hidden = rows.length - visibleRows(rows, false).length;
  const onSort = (key: ColumnKey) => setSort((current) => nextSort(current, key));

  return (
    <section className="defects-section" aria-labelledby="defects-by-project-title">
      <div className="defects-section__head">
        <h3 id="defects-by-project-title" className="defects-section__title">{t.byProjectTitle}</h3>
        {hidden > 0 ? (
          <label className="defects-toggle" htmlFor={toggleId}>
            <span className="switch">
              <input id={toggleId} type="checkbox" role="switch" checked={showEmpty}
                     onChange={(e) => setShowEmpty(e.target.checked)} />
              <span className="switch__track" aria-hidden="true" />
            </span>
            <span>{t.showEmpty}</span>
          </label>
        ) : null}
      </div>

      {/* ≥ 640: ตาราง; < 640: รายการซ้อน (สลับด้วย CSS — display:none ตัดออกจาก a11y tree) */}
      <table className="defects-table">
        <caption className="sr-only">{t.byProjectCaption}</caption>
        <thead>
          <tr>
            {COLUMNS.map((column) => <SortHeader key={column} column={column} sort={sort} onSort={onSort} />)}
          </tr>
        </thead>
        <tbody>
          {shown.map((row) => (
            <tr key={row.project ?? "\u0000none"} className={row.needsPromote > 0 ? "defects-table__row--hot" : undefined}>
              <th scope="row"><ProjectName row={row} /></th>
              <td className="num mono">{row.open}</td>
              <td className="num mono">{row.recurring}</td>
              <td className="num mono">{row.fixed}</td>
              <td className="num mono">{row.prevented}</td>
              <td className="num"><LastSeenCell iso={row.lastSeen} /></td>
            </tr>
          ))}
        </tbody>
      </table>

      <ul className="defects-stack" aria-label={t.byProjectTitle}>
        {shown.map((row) => {
          const chips = (
            <span className="defects-stack__chips">
              <span className="defects-chip">{t.chip(t.columns.open, row.open)}</span>
              <span className="defects-chip">{t.chip(t.columns.recurring, row.recurring)}</span>
              <span className="defects-chip">{t.chip(t.columns.fixed, row.fixed)}</span>
              <span className="defects-chip">{t.chip(t.columns.prevented, row.prevented)}</span>
            </span>
          );
          const linked = row.known && row.project;
          return (
            <li key={row.project ?? "\u0000none"} className={`defects-stack__item${row.needsPromote > 0 ? " defects-stack__item--hot" : ""}`}>
              {linked ? (
                <Link className="defects-stack__link" to={projectHref(row.project as string)}>
                  <span className="defects-stack__name">
                    <span className="mono">{row.project}</span>
                    <Icon name="chevron" size={18} />
                  </span>
                  {chips}
                </Link>
              ) : (
                <div className="defects-stack__link defects-stack__link--plain">
                  <span className="defects-stack__name"><ProjectName row={row} /></span>
                  {chips}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function SummarySkeleton() {
  return (
    <div className="defects-summary defects-summary--skeleton" aria-hidden="true">
      <div className="defects-summary__stats">
        {[0, 1, 2].map((i) => (
          <div key={i} className="defects-stat">
            <span className="skeleton-bar skeleton-bar--short" />
            <span className="skeleton-bar skeleton-bar--stat" />
          </div>
        ))}
      </div>
    </div>
  );
}

export function DefectsOverviewPage() {
  const [state, setState] = useState<State>({ kind: "loading", slow: false });
  const requestId = useRef(0);

  const load = useCallback(async () => {
    const id = ++requestId.current;
    const set = (next: State | ((s: State) => State)) => {
      if (id === requestId.current) setState(next);
    };
    set({ kind: "loading", slow: false });
    const slowTimer = window.setTimeout(() => set((s) => (s.kind === "loading" ? { kind: "loading", slow: true } : s)), 400);
    try {
      const data = await api.get<DefectsOverview>("/api/defects");
      if (id === requestId.current) publishOverview(data); // badge ใน nav ใช้ผลเดียวกับหน้า
      set({ kind: "ready", data });
    } catch (error) {
      if (id === requestId.current) publishOverview(null, true);
      set({ kind: "error", message: error instanceof ApiError ? error.message : en.errors.unexpected });
    } finally {
      window.clearTimeout(slowTimer);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const body = (() => {
    if (state.kind === "loading") {
      return state.slow ? (
        <>
          <p className="sr-only" role="status">{t.loading}</p>
          <SummarySkeleton />
        </>
      ) : null;
    }
    if (state.kind === "error") {
      return <ErrorBanner title={en.defects.errorTitle} detail={state.message} onRetry={() => void load()} />;
    }
    const { availability, summary } = state.data;
    if (availability.state === "unavailable" || !summary) {
      return <UnavailableBanner availability={availability} onRetry={() => void load()} />;
    }
    const partial = <PartialBanner availability={availability} />;
    if (summary.totals.total === 0) {
      return (
        <>
          {partial}
          <EmptyState title={t.emptyTitle} body={en.defects.emptyBody} icon="shield"
                      action={state.data.recordCommand ? (
                        <div className="defects-empty__command">
                          <p className="muted">{en.defects.recordHint}</p>
                          <MonoBlock text={state.data.recordCommand} what="command" />
                        </div>
                      ) : undefined} />
        </>
      );
    }
    return (
      <>
        <SummaryLine open={summary.totals.open} needsPromote={summary.needsPromoteCount} prevented={summary.totals.prevented} />
        {partial}
        <TopRecurring items={summary.topRecurring} />
        <ByProject rows={summary.projects} />
      </>
    );
  })();

  return (
    <section className="panel glass defects-page defects-overview" aria-labelledby="defects-overview-title"
             aria-busy={state.kind === "loading" ? true : undefined}>
      <Header />
      {body}
    </section>
  );
}
