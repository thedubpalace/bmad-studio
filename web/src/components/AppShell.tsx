import type { ReactNode } from "react";
import { NavLink } from "react-router";

import { useSession } from "../auth/SessionContext";
import { GitBadge } from "../changes/GitBadge";
import { en } from "../i18n/en";
import { Icon, type IconName } from "./Icon";
import { CsrfBanner } from "./SessionDialogs";

export interface NavItem {
  to: string;
  label: string;
  icon: IconName;
  end?: boolean;
}

// 5 กลุ่มหลักตาม design.md (Layout & Navigation)
export const NAV_ITEMS: NavItem[] = [
  { to: "/", label: en.nav.projects, icon: "projects", end: true },
  { to: "/flow/default", label: en.nav.defaultFlow, icon: "flow" },
  { to: "/agents", label: en.nav.agents, icon: "agent" },
  { to: "/bmad", label: en.nav.bmad, icon: "bmad" },
  { to: "/changes", label: en.nav.changes, icon: "changes" },
];

function navClass({ isActive }: { isActive: boolean }) {
  return isActive ? "nav-item nav-item--active" : "nav-item";
}

function ReviewLink({ compact = false }: { compact?: boolean }) {
  const { session } = useSession();
  if (!session?.review_url) return null;
  return (
    <a
      className={compact ? "icon-button" : "nav-item nav-item--external"}
      href={session.review_url}
      target="_blank"
      rel="noopener noreferrer"
      title={en.nav.openReviewHint}
      aria-label={compact ? `${en.nav.openReview} — ${en.nav.openReviewHint}` : undefined}
    >
      {compact ? null : <span>{en.nav.openReview}</span>}
      <Icon name="external" size={18} />
    </a>
  );
}

function UserBlock() {
  const { session, logout } = useSession();
  if (!session) return null;
  return (
    <div className="user-block">
      <p className="user-block__name">
        <span className="user-block__label">{en.nav.signedInAs}</span> <span className="mono">{session.username}</span>
      </p>
      <p className="user-block__role">{session.role === "admin" ? en.nav.roleAdmin : en.nav.roleViewer}</p>
      <button type="button" className="nav-item nav-item--button" onClick={() => void logout()}>
        <Icon name="logout" />
        <span>{en.nav.logout}</span>
      </button>
    </div>
  );
}

export function AppShell({ title, children }: { title: string; children: ReactNode }) {
  const { logout } = useSession();
  return (
    <div className="shell">
      <a className="skip-link" href="#main">
        {en.nav.skipToContent}
      </a>
      <aside className="sidenav glass" aria-label={en.nav.label}>
        <p className="sidenav__brand">{en.appName}</p>
        <nav className="sidenav__nav">
          {NAV_ITEMS.map((item) => (
            <NavLink key={item.to} to={item.to} end={item.end} className={navClass}>
              <Icon name={item.icon} />
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="sidenav__footer">
          <GitBadge />
          <ReviewLink />
          <UserBlock />
        </div>
      </aside>

      <header className="topbar glass">
        <h1 className="topbar__title">{title}</h1>
        <div className="topbar__actions">
          <GitBadge />
          <ReviewLink compact />
          <button type="button" className="icon-button" onClick={() => void logout()} aria-label={en.nav.logout}>
            <Icon name="logout" />
          </button>
        </div>
      </header>

      <main id="main" className="content" tabIndex={-1}>
        <CsrfBanner />
        <h1 className="page-title">{title}</h1>
        {children}
      </main>

      <nav className="tabbar glass" aria-label={en.nav.label}>
        {NAV_ITEMS.map((item) => (
          <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => (isActive ? "tab tab--active" : "tab")}>
            <Icon name={item.icon} />
            <span className="tab__label">{item.label}</span>
          </NavLink>
        ))}
      </nav>
    </div>
  );
}
