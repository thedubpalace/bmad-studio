// store ร่วมของ GET /api/defects (REQ-074, AD-16/17): badge ใน nav และหน้า /defects ใช้ผลเดียวกัน
// badge = summary.needsPromoteCount จาก API; unavailable/error/ยังไม่โหลด = null (ซ่อน badge ไม่แสดง 0 ปลอม)
import { useEffect, useSyncExternalStore } from "react";
import { useLocation } from "react-router";

import { api } from "../api/client";
import type { DefectsOverview } from "../api/types";

interface Snapshot {
  data: DefectsOverview | null;
  failed: boolean;
}

/** ไม่ยิงซ้ำทุกการเปลี่ยนหน้า: badge เปลี่ยนเมื่อ vault เปลี่ยน ซึ่งไม่บ่อย */
export const BADGE_MAX_AGE_MS = 60_000;

let snapshot: Snapshot = { data: null, failed: false };
let fetchedAt = 0;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit(next: Snapshot): void {
  snapshot = next;
  listeners.forEach((fn) => fn());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function getSnapshot(): Snapshot {
  return snapshot;
}

/** หน้า /defects ส่งผลที่โหลดเองเข้ามา ให้ badge ตรงกับตัวเลขบนหน้าเสมอ */
export function publishOverview(data: DefectsOverview | null, failed = false): void {
  fetchedAt = Date.now();
  emit({ data, failed });
}

export function refreshOverview(force = false): void {
  if (inflight) return;
  if (!force && fetchedAt && Date.now() - fetchedAt < BADGE_MAX_AGE_MS) return;
  inflight = api
    .get<DefectsOverview>("/api/defects")
    .then(
      (data) => publishOverview(data),
      () => publishOverview(null, true),
    )
    .finally(() => {
      inflight = null;
    });
}

export function resetOverviewStore(): void {
  snapshot = { data: null, failed: false };
  fetchedAt = 0;
  inflight = null;
}

/** ค่า badge: จำนวน > 0 เท่านั้น; 0 / unavailable / error / ยังไม่รู้ = null */
export function badgeCount(data: DefectsOverview | null): number | null {
  if (!data || data.availability.state === "unavailable" || !data.summary) return null;
  const n = data.summary.needsPromoteCount;
  return Number.isFinite(n) && n > 0 ? n : null;
}

export function useDefectsBadge(): number | null {
  const location = useLocation();
  const { data, failed } = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
  useEffect(() => {
    refreshOverview();
  }, [location.pathname]);
  return failed ? null : badgeCount(data);
}
