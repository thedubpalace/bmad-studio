// store ร่วมของ GET /api/defects (REQ-074, AD-16/17): badge ใน nav และหน้า /defects ใช้ผลเดียวกัน
// badge = summary.needsPromoteCount จาก API; unavailable/error/ยังไม่โหลด = null (ซ่อน badge ไม่แสดง 0 ปลอม)
import { useEffect, useSyncExternalStore } from "react";
import { useLocation } from "react-router";

import { api, ApiError } from "../api/client";
import type { DefectsOverview } from "../api/types";

export interface OverviewSnapshot {
  data: DefectsOverview | null;
  failed: boolean;
  /** ข้อความ error จาก API (เฉพาะ failed) */
  message?: string | null;
}
type Snapshot = OverviewSnapshot;

/** ไม่ยิงซ้ำทุกการเปลี่ยนหน้า: badge เปลี่ยนเมื่อ vault เปลี่ยน ซึ่งไม่บ่อย */
export const BADGE_MAX_AGE_MS = 60_000;

let snapshot: Snapshot = { data: null, failed: false };
let fetchedAt = 0;
let inflight: Promise<Snapshot> | null = null;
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

function publish(next: Snapshot): Snapshot {
  fetchedAt = Date.now();
  emit(next);
  return next;
}

/**
 * โหลด GET /api/defects ผ่าน store ที่เดียว — badge ใน nav และหน้า /defects ได้ผลเดียวกันเสมอ (review 9-4 N1):
 * มี request ค้างอยู่ = คืน promise เดิม (ไม่ยิงซ้ำ); ยังสดและไม่ force = คืนค่าเดิม; หน้า /defects ใช้ force (resync ทุกครั้งที่เปิด)
 */
export function refreshOverview(force = false): Promise<Snapshot> {
  if (inflight) return inflight;
  if (!force && fetchedAt && Date.now() - fetchedAt < BADGE_MAX_AGE_MS) return Promise.resolve(snapshot);
  const request: Promise<Snapshot> = api
    .get<DefectsOverview>("/api/defects")
    .then(
      (data) => publish({ data, failed: false }),
      (error: unknown) => publish({ data: null, failed: true, message: error instanceof ApiError ? error.message : null }),
    )
    .finally(() => {
      if (inflight === request) inflight = null;
    });
  inflight = request;
  return request;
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
    void refreshOverview();
  }, [location.pathname]);
  return failed ? null : badgeCount(data);
}
