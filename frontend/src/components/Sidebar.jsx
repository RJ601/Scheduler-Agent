// ---------------------------------------------------------------------------
// Navigation shared by the signed-in workspace pages.
// ---------------------------------------------------------------------------

import { NavLink } from "react-router-dom";
import { CheckSquare, CalendarDays, Hourglass, ListChecks } from "lucide-react";

// NavLink tells us if its link is the current page (isActive),
// which we use to add the "active" class (lime highlight)
const navClass = ({ isActive }) => `nav-item ${isActive ? "active" : ""}`;

export default function Sidebar() {
  return (
    <aside className="sidebar">
      <div className="brand">
        <img src="/logo.png" alt="Pause logo" className="brand-logo" />
        <div>
          <div className="brand-name">Pause</div>
          <div className="brand-tag">because you deserve it</div>
        </div>
      </div>

      <nav className="nav">
        {/* "end" makes "/" match only the exact home page, not every page */}
        <NavLink to="/" end className={navClass}><CheckSquare size={16} /> Tasks</NavLink>
        <NavLink to="/schedule" className={navClass}><CalendarDays size={16} /> Schedule</NavLink>
        <NavLink to="/weekly-plan" className={navClass}><ListChecks size={16} /> Weekly plan</NavLink>
        <NavLink to="/deadlines" className={navClass}><Hourglass size={16} /> Deadlines</NavLink>
      </nav>
    </aside>
  );
}