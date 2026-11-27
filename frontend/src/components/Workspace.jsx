import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { User } from "lucide-react";
import Sidebar from "./Sidebar";
import { api } from "../api";
import { clearToken } from "../auth";

export function ProfileMenu() {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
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
  return <div className="pop-wrap">
    <button className="round-btn" aria-label="Profile" aria-expanded={open} onClick={() => setOpen(!open)}><User size={15} /></button>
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
