// GitBadge — แสดงสถานะ git รวมใน header/sidebar โดยใช้ store ร่วมกันเพื่อยิง GET /api/git/status ครั้งเดียวต่อการเปลี่ยนหน้า (REQ-044, UX-DR11, retro epic-8 A1)
import { useEffect, useSyncExternalStore } from "react";
import { Link, useLocation } from "react-router";

import { api } from "../api/client";
import type { GitStatus } from "../api/types";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";

export const GIT_REFRESH_EVENT = "bmad-git-refresh";

interface BadgeSnapshot {
  status: GitStatus | null;
  failed: boolean;
}

let snapshot: BadgeSnapshot = { status: null, failed: false };
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

function emit(next: BadgeSnapshot): void {
  snapshot = next;
  listeners.forEach((fn) => fn());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function getSnapshot(): BadgeSnapshot {
  return snapshot;
}

function fetchStatus(): void {
  if (inflight) return;
  inflight = api
    .get<GitStatus>("/api/git/status")
    .then(
      (data) => {
        emit({ status: data, failed: false });
      },
      () => {
        emit({ status: snapshot.status, failed: true });
      },
    )
    .finally(() => {
      inflight = null;
    });
}

export function resetGitBadgeStore(): void {
  snapshot = { status: null, failed: false };
  inflight = null;
}

export function notifyGitChanged(): void {
  if (listeners.size > 0) {
    fetchStatus();
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(GIT_REFRESH_EVENT));
  }
}

export function GitBadge() {
  const location = useLocation();
  const { status, failed } = useSyncExternalStore(subscribe, getSnapshot, getSnapshot);

  useEffect(() => {
    fetchStatus();
  }, [location.pathname]);

  if (failed || status?.badgeState === "error") {
    return (
      <Link to="/changes" className="git-badge git-badge--error">
        <span className="git-badge__dot" aria-hidden="true" />
        <Icon name="alert" size={16} />
        <span>{th.git.badgeError}</span>
      </Link>
    );
  }
  if (!status) {
    return (
      <Link to="/changes" className="git-badge">
        <span className="git-badge__dot" aria-hidden="true" />
        <Icon name="git" size={16} />
        <span>{th.git.loading}</span>
      </Link>
    );
  }
  if (status.badgeState === "submodule") {
    return (
      <Link to="/changes" className="git-badge git-badge--submodule">
        <span className="git-badge__dot" aria-hidden="true" />
        <Icon name="link" size={16} />
        <span>{th.git.badgeSubmodule}</span>
      </Link>
    );
  }
  if (status.badgeState === "dirty") {
    return (
      <Link to="/changes" className="git-badge git-badge--dirty">
        <span className="git-badge__dot" aria-hidden="true" />
        <Icon name="git" size={16} />
        <span>{th.git.badgeDirty(status.studioDirtyCount ?? 0)}</span>
      </Link>
    );
  }
  return (
    <Link to="/changes" className="git-badge git-badge--clean">
      <span className="git-badge__dot" aria-hidden="true" />
      <Icon name="check" size={16} />
      <span>{th.git.badgeClean}</span>
    </Link>
  );
}
