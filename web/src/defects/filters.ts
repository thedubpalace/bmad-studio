// FilterBar state ของหน้า Defects (REQ-074 b): เก็บใน query string และกรอง/เรียงบนข้อมูลที่ API ส่งมา
// สถานะ/recurring/promoted มาจาก API (core.defects, AD-16) — ไฟล์นี้ไม่คำนวณใหม่ แค่อ่านฟิลด์เพื่อกรอง
import type { Defect } from "../api/types";

export type DefectStatus = Defect["status"];
export type SortKey = "recurring" | "recent";

export const STATUSES: readonly DefectStatus[] = ["open", "fixed", "prevented"];

export interface DefectFilters {
  statuses: DefectStatus[];
  recurring: boolean;
  tag: string | null;
  agent: string | null;
  sort: SortKey;
}

export const DEFAULT_FILTERS: DefectFilters = { statuses: [...STATUSES], recurring: false, tag: null, agent: null, sort: "recurring" };

/** อ่าน filter จาก query: ไม่มี ``status`` = ทุกสถานะ; ``status=`` (ว่าง) = ไม่เลือกเลย; ค่าที่ไม่รู้จักถูกทิ้ง */
export function parseFilters(params: URLSearchParams): DefectFilters {
  const raw = params.get("status");
  const statuses = raw === null
    ? [...STATUSES]
    : STATUSES.filter((s) => raw.split(",").map((part) => part.trim().toLowerCase()).includes(s));
  const tag = params.get("tag");
  const agent = params.get("agent");
  return {
    statuses,
    recurring: params.get("recurring") === "1",
    tag: tag ? tag : null,
    agent: agent ? agent : null,
    sort: params.get("sort") === "recent" ? "recent" : "recurring",
  };
}

/** query ที่สั้นที่สุดของ filter (ค่าเริ่มต้นไม่ใส่) — คงพารามิเตอร์อื่นที่ไม่เกี่ยวไว้ */
export function writeFilters(filters: DefectFilters, base?: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(base);
  for (const key of ["status", "recurring", "tag", "agent", "sort"]) next.delete(key);
  const all = STATUSES.every((s) => filters.statuses.includes(s));
  if (!all) next.set("status", STATUSES.filter((s) => filters.statuses.includes(s)).join(","));
  if (filters.recurring) next.set("recurring", "1");
  if (filters.tag) next.set("tag", filters.tag);
  if (filters.agent) next.set("agent", filters.agent);
  if (filters.sort === "recent") next.set("sort", "recent");
  return next;
}

/** จำนวน filter ที่อยู่ใน sheet "Filters (n)" (สถานะเป็น chip แยก ไม่นับ) */
export function sheetFilterCount(filters: DefectFilters): number {
  return [filters.recurring, filters.tag !== null, filters.agent !== null, filters.sort !== "recurring"].filter(Boolean).length;
}

export function isDefault(filters: DefectFilters): boolean {
  return STATUSES.every((s) => filters.statuses.includes(s)) && sheetFilterCount(filters) === 0;
}

/** tag ``defect`` อยู่ในทุกรายการ (เป็นเกณฑ์ที่ทำให้เป็น defect) จึงไม่แสดงเป็น chip/ตัวเลือก */
/** tag ของ convention (``defect`` + ``defect-tracking`` ที่คำสั่ง record เติมเพื่อให้เข้า briefing — story 9-5) ไม่ใช่ "ชนิด" */
const CONVENTION_TAGS = new Set(["defect", "defect-tracking"]);

export function displayTags(defect: Defect): string[] {
  return defect.tags.filter((tag) => !CONVENTION_TAGS.has(tag.toLowerCase()));
}

export function tagOptions(defects: Defect[]): string[] {
  return [...new Set(defects.flatMap(displayTags))].sort((a, b) => a.localeCompare(b));
}

export function agentOptions(defects: Defect[]): string[] {
  return [...new Set(defects.flatMap((d) => (d.agent ? [d.agent] : [])))].sort((a, b) => a.localeCompare(b));
}

/**
 * กรองและเรียง: "Most recurring" = ลำดับที่ API ส่งมา (seen มาก→น้อย แล้ว last seen ล่าสุด, core.defects);
 * "Latest seen" = lastSeen ล่าสุดก่อน (ไม่มีค่าไปท้าย) โดยคงลำดับของ API เมื่อเท่ากัน. "Recurring only" ใช้
 * ``needsPromote`` จาก API (seen ≥ 2 และยังไม่ promote) ไม่คำนวณเอง.
 */
export function applyFilters(defects: Defect[], filters: DefectFilters): Defect[] {
  const shown = defects.filter((d) =>
    filters.statuses.includes(d.status)
    && (!filters.recurring || d.needsPromote)
    && (filters.tag === null || d.tags.includes(filters.tag))
    && (filters.agent === null || d.agent === filters.agent));
  if (filters.sort === "recent") {
    return shown
      .map((d, index) => ({ d, index }))
      .sort((a, b) => {
        const x = a.d.lastSeen ?? "";
        const y = b.d.lastSeen ?? "";
        if (x === y) return a.index - b.index;
        if (!x) return 1;
        if (!y) return -1;
        return Date.parse(y) - Date.parse(x) || (x < y ? 1 : -1);
      })
      .map(({ d }) => d);
  }
  return shown;
}

/** URL ภายนอกจาก API ใช้ได้เฉพาะ http(s) ที่มี host (ไม่รับ javascript:/data: แม้ backend ตรวจแล้ว — AD-17) */
export function safeExternalUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    if ((parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.hostname && !parsed.username && !parsed.password) {
      return url;
    }
  } catch {
    return null;
  }
  return null;
}

const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["week", 7 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
];

/** "3 days ago" (อังกฤษ) — null ถ้า parse ไม่ได้ */
export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  const seconds = Math.round((at - now) / 1000);
  const format = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
  for (const [unit, size] of UNITS) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
  }
  return format.format(0, "minute");
}
