// แถวสรุป defect ใต้ callout "Next step" ของหน้า /p/<name> (REQ-075, design.md Addendum — ProjectDefectSummary)
// โหลดแยกจาก flow-status (AD-17): ล้ม/unavailable ไม่กระทบหน้าสถานะ และไม่เปลี่ยนสถานะขั้นใดของ flow (AD-13)
// ตัวเลขมาจาก data.summary ของ API (core.defects.summarize — AD-16) ไม่นับเองจาก defects[]
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router";

import { api } from "../api/client";
import type { DefectProjectRow, ProjectDefects } from "../api/types";
import { Icon } from "../components/Icon";
import { en } from "../i18n/en";
import { RecurringFlag } from "./parts";

type State =
  | { kind: "loading" }
  | { kind: "ready"; summary: DefectProjectRow }
  | { kind: "unavailable" }
  | { kind: "error" };

const t = en.defectSummary;

function isCounts(value: unknown): value is DefectProjectRow {
  if (!value || typeof value !== "object") return false;
  const row = value as Record<string, unknown>;
  return ["total", "open", "recurring", "needsPromote"].every((k) => typeof row[k] === "number");
}

export function ProjectDefectSummary({ name }: { name: string }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const requestId = useRef(0);
  const href = `/p/${encodeURIComponent(name)}/defects`;

  const load = useCallback(async () => {
    const id = ++requestId.current; // คำขอเก่าที่ตอบช้ากว่าต้องไม่ทับผลล่าสุด
    const set = (next: State) => {
      if (id === requestId.current) setState(next);
    };
    set({ kind: "loading" });
    try {
      const data = await api.get<ProjectDefects>(`/api/projects/${encodeURIComponent(name)}/defects`);
      if (data?.availability?.state === "unavailable") set({ kind: "unavailable" });
      else if (isCounts(data?.summary)) set({ kind: "ready", summary: data.summary });
      else set({ kind: "error" });
    } catch {
      set({ kind: "error" });
    }
  }, [name]);

  useEffect(() => {
    void load();
    return () => {
      requestId.current += 1; // unmount: ทิ้งผลที่ค้าง
    };
  }, [load]);

  if (state.kind === "loading") {
    return (
      <div className="defect-summary defect-summary--loading" aria-hidden="true">
        <span className="skeleton-bar defect-summary__skeleton" />
      </div>
    );
  }

  if (state.kind === "error") {
    return (
      <div className="defect-summary defect-summary--error" role="status">
        <span className="defect-summary__text">
          <Icon name="alert" size={16} /> {t.label} · {t.error}
        </span>
        <button type="button" className="button button--secondary defect-summary__retry" onClick={() => void load()}>
          {en.errors.retry}
        </button>
      </div>
    );
  }

  if (state.kind === "unavailable") {
    return (
      <div className="defect-summary defect-summary--unavailable">
        <Link className="defect-summary__link" to={href} title={t.unavailableHint}>
          <Icon name="alert" size={16} />
          <span>{t.label} · {t.unavailable}</span>
        </Link>
      </div>
    );
  }

  const { summary } = state;
  if (summary.total === 0) {
    return (
      <div className="defect-summary defect-summary--none">
        <Link className="defect-summary__link" to={href}>
          <span>{t.label} · {t.none}</span>
        </Link>
      </div>
    );
  }

  return (
    <div className="defect-summary">
      <Link className="defect-summary__link" to={href}>
        <span>{t.label} · {t.open(summary.open)} · {t.recurring(summary.recurring)}</span>
      </Link>
      {summary.needsPromote > 0 ? (
        <span className="defect-summary__warn">
          <RecurringFlag defect={{ recurring: true, promoted: false }} />
          <span>{t.notPromoted(summary.needsPromote)}</span>
        </span>
      ) : null}
    </div>
  );
}
