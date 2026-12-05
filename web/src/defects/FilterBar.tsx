// FilterBar (REQ-074 b): chip สถานะเลื่อนในกรอบของตัวเอง; ที่เหลือ inline เมื่อจอ ≥ 640 หรืออยู่ใน bottom sheet "Filters (n)"
import { useId, useState } from "react";
import { createPortal } from "react-dom";

import { Icon } from "../components/Icon";
import { Sheet } from "../flows/FlowEditor";
import { en } from "../i18n/en";
import { DEFAULT_FILTERS, type DefectFilters, sheetFilterCount, STATUSES, type SortKey } from "./filters";

function MoreControls({ value, onChange, tags, agents }: {
  value: DefectFilters; onChange: (next: DefectFilters) => void; tags: string[]; agents: string[];
}) {
  const id = useId();
  return (
    <>
      <label className="check defect-filters__check">
        <input type="checkbox" checked={value.recurring} onChange={(e) => onChange({ ...value, recurring: e.target.checked })} />
        <span>{en.defects.filters.recurringOnly}</span>
      </label>
      <div className="field defect-filters__field">
        <label className="field__label" htmlFor={`${id}-tag`}>{en.defects.filters.tag}</label>
        <select id={`${id}-tag`} className="input" value={value.tag ?? ""}
                onChange={(e) => onChange({ ...value, tag: e.target.value || null })}>
          <option value="">{en.defects.filters.any}</option>
          {/* ค่าใน query ที่ไม่มีในข้อมูลยังแสดงเพื่อให้ล้างได้ */}
          {value.tag && !tags.includes(value.tag) ? <option value={value.tag}>{value.tag}</option> : null}
          {tags.map((tag) => <option key={tag} value={tag}>{tag}</option>)}
        </select>
      </div>
      <div className="field defect-filters__field">
        <label className="field__label" htmlFor={`${id}-agent`}>{en.defects.filters.agent}</label>
        <select id={`${id}-agent`} className="input" value={value.agent ?? ""}
                onChange={(e) => onChange({ ...value, agent: e.target.value || null })}>
          <option value="">{en.defects.filters.any}</option>
          {value.agent && !agents.includes(value.agent) ? <option value={value.agent}>{value.agent}</option> : null}
          {agents.map((agent) => <option key={agent} value={agent}>{agent}</option>)}
        </select>
      </div>
      <div className="field defect-filters__field">
        <label className="field__label" htmlFor={`${id}-sort`}>{en.defects.filters.sort}</label>
        <select id={`${id}-sort`} className="input" value={value.sort}
                onChange={(e) => onChange({ ...value, sort: e.target.value as SortKey })}>
          <option value="recurring">{en.defects.filters.sortRecurring}</option>
          <option value="recent">{en.defects.filters.sortRecent}</option>
        </select>
      </div>
    </>
  );
}

export function FilterBar({ value, onChange, tags, agents }: {
  value: DefectFilters; onChange: (next: DefectFilters) => void; tags: string[]; agents: string[];
}) {
  const [draft, setDraft] = useState<DefectFilters | null>(null);
  const count = sheetFilterCount(value);
  const toggle = (status: DefectFilters["statuses"][number]) => {
    const on = value.statuses.includes(status);
    onChange({ ...value, statuses: on ? value.statuses.filter((s) => s !== status) : [...value.statuses, status] });
  };
  return (
    <div className="defect-filters" role="group" aria-label={en.defects.filters.label}>
      <div className="defect-filters__chips" role="group" aria-label={en.defects.filters.statusLabel}>
        {STATUSES.map((status) => (
          <button key={status} type="button" className={`filter-chip filter-chip--${status}`}
                  aria-pressed={value.statuses.includes(status)} onClick={() => toggle(status)}>
            {value.statuses.includes(status) ? <Icon name="check" size={14} /> : null}
            {en.defects.status[status]}
          </button>
        ))}
      </div>
      <div className="defect-filters__more">
        <MoreControls value={value} onChange={onChange} tags={tags} agents={agents} />
      </div>
      <button type="button" className="button button--secondary defect-filters__open" aria-haspopup="dialog"
              onClick={() => setDraft(value)}>
        <Icon name="filter" size={18} /> {en.defects.filters.open(count)}
      </button>
      {/* portal: the page panel is .glass (backdrop-filter), which would make the fixed overlay relative to the panel */}
      {draft ? createPortal(
        <Sheet title={en.defects.filters.sheetTitle} onClose={() => setDraft(null)}>
          <div className="defect-sheet">
            <MoreControls value={draft} onChange={setDraft} tags={tags} agents={agents} />
            <div className="defect-sheet__actions">
              <button type="button" className="button button--secondary"
                      onClick={() => setDraft({ ...DEFAULT_FILTERS, statuses: draft.statuses })}>
                {en.defects.filters.clear}
              </button>
              <button type="button" className="button button--primary" onClick={() => {
                onChange(draft);
                setDraft(null);
              }}>
                {en.defects.filters.apply}
              </button>
            </div>
          </div>
        </Sheet>,
        document.body,
      ) : null}
    </div>
  );
}
