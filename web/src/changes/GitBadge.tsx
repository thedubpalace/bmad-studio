// GitBadge — แสดงสถานะ git รวมใน header/sidebar (REQ-044, UX-DR11)
import { useCallback, useEffect, useState } from "react";
import { Link, useLocation } from "react-router";

import { api } from "../api/client";
import type { GitStatus } from "../api/types";
import { Icon } from "../components/Icon";
import { th } from "../i18n/th";

export const GIT_REFRESH_EVENT = "bmad-git-refresh";

export function notifyGitChanged(): void {
  window.dispatchEvent(new CustomEvent(GIT_REFRESH_EVENT));
}

export function GitBadge() {
  const location = useLocation();
  const [status, setStatus] = useState<GitStatus | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    let active = true;
    api.get<GitStatus>("/api/git/status").then(
      (data) => {
        if (!active) return;
        setStatus(data);
        setFailed(false);
      },
      () => {
        if (!active) return;
        setFailed(true);
      },
    );
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const cancel = load();
    const onRefresh = () => {
      load();
    };
    window.addEventListener(GIT_REFRESH_EVENT, onRefresh);
    return () => {
      cancel();
      window.removeEventListener(GIT_REFRESH_EVENT, onRefresh);
    };
  }, [load, location.pathname]);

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
