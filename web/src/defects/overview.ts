// การเรียง/ซ่อนแถวของตาราง By project (REQ-074 a) — ใช้ตัวเลขที่ API รวมมาแล้ว (core.defects.summarize, AD-16) ไม่รวมใหม่
import type { DefectProjectRow } from "../api/types";

export type ColumnKey = "project" | "open" | "recurring" | "fixed" | "prevented" | "lastSeen";
export type SortDir = "ascending" | "descending";

export interface SortState {
  key: ColumnKey;
  dir: SortDir;
}

export const COLUMNS: readonly ColumnKey[] = ["project", "open", "recurring", "fixed", "prevented", "lastSeen"];

/** ค่าเริ่มต้นตาม design: Recurring แล้ว Open (มาก→น้อย) */
export const DEFAULT_SORT: SortState = { key: "recurring", dir: "descending" };

/** คลิกหัวคอลัมน์: คอลัมน์ใหม่เริ่มที่ทิศที่มีประโยชน์ (ชื่อ A→Z, ตัวเลข/วันที่ มาก→น้อย); คลิกซ้ำกลับทิศ */
export function nextSort(current: SortState, key: ColumnKey): SortState {
  if (current.key === key) return { key, dir: current.dir === "ascending" ? "descending" : "ascending" };
  return { key, dir: key === "project" ? "ascending" : "descending" };
}

function name(row: DefectProjectRow): string {
  return row.project ?? "";
}

function time(row: DefectProjectRow): number {
  const at = row.lastSeen ? Date.parse(row.lastSeen) : Number.NaN;
  return Number.isNaN(at) ? Number.NEGATIVE_INFINITY : at;
}

function value(row: DefectProjectRow, key: ColumnKey): number {
  if (key === "lastSeen") return time(row);
  if (key === "project") return 0;
  return row[key];
}

export function sortRows(rows: readonly DefectProjectRow[], sort: SortState): DefectProjectRow[] {
  const sign = sort.dir === "ascending" ? 1 : -1;
  return [...rows].sort((a, b) => {
    if (sort.key === "project") {
      const byName = name(a).localeCompare(name(b), "en");
      if (byName !== 0) return sign * byName;
    } else {
      const primary = value(a, sort.key) - value(b, sort.key);
      if (primary !== 0 && !Number.isNaN(primary)) return sign * Math.sign(primary);
      // tie-break ตาม design: Recurring แล้ว Open (มาก→น้อย) แล้วชื่อ
      if (sort.key !== "recurring" && b.recurring !== a.recurring) return b.recurring - a.recurring;
      if (sort.key !== "open" && b.open !== a.open) return b.open - a.open;
    }
    return name(a).localeCompare(name(b), "en");
  });
}

/** โปรเจกต์ที่ไม่มี defect (total 0) ซ่อนเป็นค่าเริ่มต้น */
export function visibleRows(rows: readonly DefectProjectRow[], showEmpty: boolean): DefectProjectRow[] {
  return showEmpty ? [...rows] : rows.filter((row) => row.total > 0);
}

/** ลิงก์ไปแถวของ defect ในหน้าโปรเจกต์ — id ถูก encode (มี "/") และหน้าโปรเจกต์ decode กลับ */
export function defectHref(project: string, id: string): string {
  return `/p/${encodeURIComponent(project)}/defects#${encodeURIComponent(id)}`;
}

export function projectHref(project: string): string {
  return `/p/${encodeURIComponent(project)}/defects`;
}
