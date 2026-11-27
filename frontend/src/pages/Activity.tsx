import { useEffect, useState } from "react";
import { get, post, reloadAll } from "../api";
import { ErrorBox, useFitToWindow } from "../components/common";

type Item = { id: number; created_at: string; kind: string; title: string; details: string[]; undone_at: string | null; undoable: boolean };

const PAGE = 50;
const SHOWN = 3;

function dayLabel(d: Date): string {
  const today = new Date();
  const yesterday = new Date(today.getTime() - 86400000);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
  return d.toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" });
}

const time = (d: Date) => d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

/** Everything you changed, newest first, with Undo. */
export default function Activity() {
  const [items, setItems] = useState<Item[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [errs, setErrs] = useState<Record<number, string>>({});
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const [tick, setTick] = useState(0);
  const ref = useFitToWindow<HTMLDivElement>(items.length > 0);

  useEffect(() => {
    get(`/activity?limit=${PAGE}`).then((r) => { setItems(r.items); setTotal(r.total); setError(null); }).catch((e) => setError(e.message));
  }, [tick]);
  useEffect(() => {
    const on = () => setTick((t) => t + 1);
    window.addEventListener("kanak:reload", on);
    window.addEventListener("kanak:activity", on);
    return () => { window.removeEventListener("kanak:reload", on); window.removeEventListener("kanak:activity", on); };
  }, []);

  const more = () => get(`/activity?limit=${PAGE}&offset=${items.length}`).then((r) => setItems([...items, ...r.items]));

  async function undo(a: Item) {
    setBusy(a.id);
    setErrs({ ...errs, [a.id]: "" });
    try {
      await post(`/activity/${a.id}/undo`);
      reloadAll();
    } catch (e: any) {
      setErrs({ ...errs, [a.id]: e.message });
    } finally {
      setBusy(null);
    }
  }

  let lastDay = "";
  return (
    <>
      <div className="head">
        <div><h1>Activity</h1><p>Everything you changed, newest first. Undo puts it back exactly as it was.</p></div>
      </div>
      <ErrorBox error={error} />
      <div className="card fit-scroll" ref={ref} style={{ padding: "6px 16px" }}>
        {items.length === 0 && !error && <div className="empty">Nothing yet. Categorize something, confirm a transfer or import a statement and it shows up here.</div>}
        {items.map((a) => {
          const when = new Date(a.created_at);
          const day = dayLabel(when);
          const header = day !== lastDay ? <div className="act-day">{day}</div> : null;
          lastDay = day;
          const shown = open[a.id] ? a.details : a.details.slice(0, SHOWN);
          return (
            <div key={a.id}>
              {header}
              <div className={`act-item${a.undone_at ? " undone" : ""}`}>
                <div className="act-time small mut">{time(when)}</div>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <b>{a.title}</b>{a.undone_at && <span className="pill" style={{ marginLeft: 8 }}>Undone {time(new Date(a.undone_at))}</span>}
                  <ul className="act-details">{shown.map((d, i) => <li key={i}>{d}</li>)}</ul>
                  {a.details.length > SHOWN && (
                    <button className="btn link small" onClick={() => setOpen({ ...open, [a.id]: !open[a.id] })}>
                      {open[a.id] ? "Show less" : `Show all ${a.details.length}`}</button>
                  )}
                  {errs[a.id] && <div className="small neg" style={{ marginTop: 4 }}>{errs[a.id]}</div>}
                </div>
                <div>{a.undoable && <button className="btn sm" disabled={busy === a.id} onClick={() => undo(a)}>{busy === a.id ? "Undoing…" : "Undo"}</button>}</div>
              </div>
            </div>
          );
        })}
        {items.length < total && <div className="foot"><button className="btn" onClick={more}>Load more ({total - items.length} left)</button></div>}
      </div>
    </>
  );
}
