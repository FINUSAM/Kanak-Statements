import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import { useEffect, useState } from "react";
import "./styles.css";
import { get } from "./api";
import Dashboard from "./pages/Dashboard";
import Transactions from "./pages/Transactions";
import ImportPage from "./pages/Import";
import Accounts from "./pages/Accounts";
import People from "./pages/People";
import LedgerPage from "./pages/Ledger";
import Rules from "./pages/Rules";
import Formats from "./pages/Formats";
import ActivityPage from "./pages/Activity";
import { Toasts } from "./components/Toasts";

type Theme = "light" | "dark" | "auto";
const THEMES: [Theme, string, string][] = [
  ["light", "☀ Light", "Always light"], ["dark", "☾ Dark", "Always dark"], ["auto", "Auto", "Follow the computer's setting"],
];

/** Light / Dark / Auto. The choice is kept in this browser; index.html applies it before the first paint. */
function ThemeSwitch() {
  const [theme, setTheme] = useState<Theme>(() => {
    try { const t = localStorage.getItem("kanak-theme"); return t === "light" || t === "dark" ? t : "auto"; } catch { return "auto"; }
  });
  useEffect(() => {
    const el = document.documentElement;
    if (theme === "auto") delete el.dataset.theme;
    else el.dataset.theme = theme;
    try { if (theme === "auto") localStorage.removeItem("kanak-theme"); else localStorage.setItem("kanak-theme", theme); } catch { /* private window */ }
  }, [theme]);
  return (
    <div className="theme" role="radiogroup" aria-label="Theme">
      {THEMES.map(([k, label, title]) => (
        <button key={k} role="radio" aria-checked={theme === k} className={theme === k ? "on" : ""} title={title} onClick={() => setTheme(k)}>{label}</button>
      ))}
    </div>
  );
}

function Nav() {
  const [review, setReview] = useState<number | null>(null);
  useEffect(() => {
    const load = () => get("/dashboard").then((d) => setReview(d.to_review)).catch(() => {});
    load();
    window.addEventListener("kanak:changed", load);
    return () => window.removeEventListener("kanak:changed", load);
  }, []);
  return (
    <nav className="side">
      <div className="logo">Kan<b>ak</b></div>
      <NavLink to="/" end>Dashboard</NavLink>
      <NavLink to="/transactions">Transactions {review ? <span className="cnt">{review}</span> : null}</NavLink>
      <NavLink to="/import">Import</NavLink>
      <NavLink to="/accounts">Accounts</NavLink>
      <NavLink to="/ledger">Ledger</NavLink>
      <NavLink to="/people">People</NavLink>
      <NavLink to="/rules">Rules</NavLink>
      <NavLink to="/formats">Bank formats</NavLink>
      <NavLink to="/activity">Activity</NavLink>
      <ThemeSwitch />
    </nav>
  );
}

function App() {
  return (
    <BrowserRouter>
      <div className="app">
        <Nav />
        <main>
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/transactions" element={<Transactions />} />
            <Route path="/import" element={<ImportPage />} />
            <Route path="/accounts" element={<Accounts />} />
            <Route path="/people" element={<People />} />
            <Route path="/ledger" element={<LedgerPage />} />
            <Route path="/rules" element={<Rules />} />
            <Route path="/formats" element={<Formats />} />
            <Route path="/activity" element={<ActivityPage />} />
          </Routes>
        </main>
      </div>
      <Toasts />
    </BrowserRouter>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
