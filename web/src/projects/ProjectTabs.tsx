import { NavLink } from "react-router";

import { en } from "../i18n/en";

/** แท็บข้อความใต้ header ของโปรเจกต์: Status | Flow | Defects (design.md Addendum — เส้นใต้ 2px ไม่ใช่แถบข้าง) */
export function ProjectTabs({ name }: { name: string }) {
  const base = `/p/${encodeURIComponent(name)}`;
  const items = [
    { to: base, label: en.projectTabs.status, end: true },
    { to: `${base}/flow`, label: en.projectTabs.flow, end: true },
    { to: `${base}/defects`, label: en.projectTabs.defects, end: true },
  ];
  return (
    <nav className="project-tabs" aria-label={en.projectTabs.label}>
      {items.map((item) => (
        <NavLink key={item.to} to={item.to} end={item.end}
                 className={({ isActive }) => (isActive ? "project-tabs__item project-tabs__item--active" : "project-tabs__item")}>
          {item.label}
        </NavLink>
      ))}
    </nav>
  );
}
