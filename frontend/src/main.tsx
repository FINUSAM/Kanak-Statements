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
import Rules from "./pages/Rules";
import Formats from "./pages/Formats";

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
      <NavLink to="/people">People</NavLink>
      <NavLink to="/rules">Rules</NavLink>
      <NavLink to="/formats">Bank formats</NavLink>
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
            <Route path="/rules" element={<Rules />} />
            <Route path="/formats" element={<Formats />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
