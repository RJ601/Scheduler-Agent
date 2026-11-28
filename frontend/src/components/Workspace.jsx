import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { CircleHelp, User } from "lucide-react";
import Sidebar from "./Sidebar";
import { api } from "../api";
import { clearToken } from "../auth";

export function ProfileMenu() {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [guide, setGuide] = useState(false);
  const [budget, setBudget] = useState(null);
  const [budgetError, setBudgetError] = useState(false);
  async function toggleGuide() {
    if (guide) { setGuide(false); return; }
    setOpen(false);
    setGuide(true);
    setBudget(null);
    setBudgetError(false);
    try {
      setBudget(await api("GET", "/api/ai-budget"));
    } catch {
      setBudgetError(true);
    }
  }
  const navigate = useNavigate();
  async function logout() {
    try {
      await api("POST", "/api/auth/logout");
      clearToken();
      navigate("/auth", { replace: true });
    } catch (err) {
      setError(err.message);
    }
  }
  return <div className="pop-wrap header-actions" onKeyDown={(event) => {
    if (event.key === "Escape") { setOpen(false); setGuide(false); }
  }}>
    <button type="button" className="round-btn" aria-label="Quick guide" aria-expanded={guide} onClick={toggleGuide}><CircleHelp size={16} /></button>
    <button type="button" className="round-btn" aria-label="Profile" aria-expanded={open} onClick={() => { setGuide(false); setOpen(!open); }}><User size={15} /></button>
    {guide && <section className="profile-menu quick-guide" aria-label="Quick guide">
      <h2>Quick guide</h2>
      <ol>
        <li><Link to="/settings" onClick={() => setGuide(false)}>Set your preferences</Link> in Settings.</li>
        <li><Link to="/schedule" onClick={() => setGuide(false)}>Build your schedule.</Link></li>
        <li><Link to="/deadlines" onClick={() => setGuide(false)}>Sync Classroom or add your current projects.</Link></li>
        <li><Link to="/weekly-plan" onClick={() => setGuide(false)}>Generate your weekly plan.</Link></li>
        <li><Link to="/" onClick={() => setGuide(false)}>Generate your to-do list.</Link></li>
      </ol>
      <p role="status">{budget ? `${budget.remaining} of ${budget.total} AI actions left today` : budgetError ? "AI balance unavailable" : "Checking AI balance..."}</p>
    </section>}
    {open && <div className="profile-menu">
      <Link to="/settings" onClick={() => setOpen(false)}>Settings</Link>
      <button type="button" onClick={logout}>Log out</button>
      {error && <p role="alert">{error}</p>}
    </div>}
  </div>;
}

export default function Workspace({ title, children }) {
  return <div className="app">
    <Sidebar />
    <main className="main">
      <header className="topbar"><div className="crumb">{title}</div><ProfileMenu /></header>
      <section className="content planner-content">{children}</section>
    </main>
  </div>;
}
