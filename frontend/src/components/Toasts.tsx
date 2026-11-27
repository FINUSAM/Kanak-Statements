import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ActivityNote, post, reloadAll } from "../api";

type Toast = ActivityNote & { key: number; state: "done" | "undoing" | "undone" | "error"; error?: string };

const SHOW_MS = 10000;

/** A small pop-up after every change, saying what happened, with Undo and a link to the history. */
export function Toasts() {
  const [list, setList] = useState<Toast[]>([]);
  const timers = useRef(new Map<number, number>());

  const drop = (key: number) => {
    window.clearTimeout(timers.current.get(key));
    timers.current.delete(key);
    setList((l) => l.filter((t) => t.key !== key));
  };
  const later = (key: number, ms: number) => {
    window.clearTimeout(timers.current.get(key));
    timers.current.set(key, window.setTimeout(() => drop(key), ms));
  };
  const patch = (key: number, p: Partial<Toast>) => setList((l) => l.map((t) => (t.key === key ? { ...t, ...p } : t)));

  useEffect(() => {
    const on = (e: Event) => {
      const note = (e as CustomEvent<ActivityNote>).detail;
      const key = Date.now() + Math.random();
      setList((l) => [...l.slice(-2), { ...note, key, state: "done" }]);
      later(key, SHOW_MS);
    };
    window.addEventListener("kanak:activity", on);
    return () => window.removeEventListener("kanak:activity", on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function undo(t: Toast) {
    patch(t.key, { state: "undoing" });
    window.clearTimeout(timers.current.get(t.key));
    try {
      await post(`/activity/${t.id}/undo`);
      patch(t.key, { state: "undone" });
      reloadAll();
      later(t.key, 3000);
    } catch (e: any) {
      patch(t.key, { state: "error", error: e.message });
      later(t.key, SHOW_MS);
    }
  }

  if (!list.length) return null;
  return (
    <div className="toasts" role="status" aria-live="polite">
      {list.map((t) => (
        <div key={t.key} className="toast" onMouseEnter={() => window.clearTimeout(timers.current.get(t.key))}
          onMouseLeave={() => t.state !== "undoing" && later(t.key, t.state === "undone" ? 2000 : 5000)}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <b>{t.state === "undone" ? `Undone: ${t.title}` : t.title}</b>
            {t.detail && <div className="small toast-detail">{t.detail}</div>}
            {t.state === "error" && <div className="small neg">{t.error}</div>}
          </div>
          {t.state === "done" && <button className="btn sm" onClick={() => undo(t)}>Undo</button>}
          {t.state === "undoing" && <span className="small mut">Undoing…</span>}
          {t.state === "undone" && <span className="small pos">✓</span>}
          <Link to="/activity" className="small" onClick={() => drop(t.key)}>History</Link>
          <button className="toast-x" title="Close" onClick={() => drop(t.key)}>×</button>
        </div>
      ))}
    </div>
  );
}
