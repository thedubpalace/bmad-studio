import { NavLink } from "react-router";

import { en } from "../i18n/en";

/** แถบย่อยของส่วน BMAD: ภาพรวม / Config / Skill (design.md IA ข้อ 4) */
export function BmadNav() {
  const items: Array<[string, string, boolean]> = [
    ["/bmad", en.bmadNav.overview, true],
    ["/bmad/config", en.bmadNav.config, false],
    ["/bmad/skills", en.bmadNav.skills, false],
  ];
  return (
    <nav className="bmad-nav" aria-label={en.bmadNav.label}>
      {items.map(([to, label, end]) => (
        <NavLink key={to} to={to} end={end} className="bmad-nav__link">
          {label}
        </NavLink>
      ))}
    </nav>
  );
}
