import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { del, get, invalidateAccounts, notifyChanged, post } from "../api";
import { Drawer, ErrorBox, Modal, useAccounts, useAsync, useFitToWindow } from "../components/common";
import { ManualEntry, personLabel } from "../components/LinesEditor";
import { fdate, inr } from "../format";

const COLORS = ["#2563eb", "#db2777", "#059669", "#8b5cf6", "#d97706", "#0891b2", "#dc2626", "#4f46e5"];
const color = (id: number) => COLORS[id % COLORS.length];

function Status({ b }: { b: number }) {
  return b > 0 ? <span className="pos">owes you</span> : b < 0 ? <span className="neg">you owe</span> : <span className="mut">settled</span>;
}

// Kept in this browser only: the person you last opened, and how the list is sorted
const LAST = "kanak.people.last", SORT = "kanak.people.sort";
type Sort = { by: "name" | "amount"; desc: boolean };
function readStore<T>(key: string, fallback: T): T {
  try { const v = JSON.parse(localStorage.getItem(key) ?? "null"); return v ?? fallback; } catch { return fallback; }
}
function writeStore(key: string, v: unknown) {
  try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* private window: not kept */ }
}

export default function People() {
  const { data: people, error, reload } = useAsync(() => get("/people"), []);
  // the chosen person lives in the address bar (?person=12), so a reload or the back button keeps them
  const [params, setParams] = useSearchParams();
  const sel = Number(params.get("person")) || null;
  const setSel = (id: number, replace = false) => {
    const p = new URLSearchParams(params);
    p.set("person", String(id));
    setParams(p, { replace });
    writeStore(LAST, id);
  };
  const [adding, setAdding] = useState(false);
  const [entry, setEntry] = useState(false);
  const [sort, setSortState] = useState<Sort>(() => {
    const s = readStore<Sort | null>(SORT, null);
    return s && (s.by === "name" || s.by === "amount") ? { by: s.by, desc: !!s.desc } : { by: "name", desc: false };
  });
  // picking the same sort again turns it round; a new one starts A–Z, or biggest owed to you first
  const sortBy = (by: Sort["by"]) => {
    const next = { by, desc: sort.by === by ? !sort.desc : by === "amount" };
    setSortState(next);
    writeStore(SORT, next);
  };
  const active = (people ?? []).filter((p: any) => !p.archived);
  const owed = active.filter((p: any) => p.balance > 0).reduce((s: number, p: any) => s + p.balance, 0);
  const owe = -active.filter((p: any) => p.balance < 0).reduce((s: number, p: any) => s + p.balance, 0);
  const accounts = useAccounts();
  const [q, setQ] = useState("");
  // "Uppa › General" for people inside a group, so two "General"s can be told apart
  const labels = new Map(accounts.map((a) => [a.id, personLabel(a)]));
  const label = (p: any): string => labels.get(p.id) ?? p.name;
  const byName = (a: any, b: any) => label(a).localeCompare(label(b), undefined, { sensitivity: "base" });
  const sorted = [...active].sort((a: any, b: any) => {
    const d = sort.by === "amount" ? a.balance - b.balance || byName(a, b) : byName(a, b);
    return sort.desc ? -d : d;
  });
  const needle = q.trim().toLowerCase();
  const shown = needle ? sorted.filter((p: any) => label(p).toLowerCase().includes(needle)) : sorted;
  const person = active.find((p: any) => p.id === sel);
  const listRef = useFitToWindow<HTMLDivElement>(active.length > 0);

  // No one chosen in the address bar (or they're gone): open the person you last looked at, else the top of the list
  useEffect(() => {
    if (!people || !active.length || active.some((p: any) => p.id === sel)) return;
    const last = readStore<number | null>(LAST, null);
    setSel(active.some((p: any) => p.id === last) ? last! : sorted[0].id, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [people, sel]);
  const arrow = (by: Sort["by"]) => (sort.by === by ? (sort.desc ? " ↓" : " ↑") : "");

  return (
    <>
      <div className="head">
        <div><h1>People</h1><p>One account per person. The balance can go either way.</p></div>
        <div className="act"><button className="btn" onClick={() => setEntry(true)}>+ Shared expense / loan</button><button className="btn pri" onClick={() => setAdding(true)}>+ Add person</button></div>
      </div>
      <ErrorBox error={error} />
      <div className="grid tiles" style={{ marginBottom: 16 }}>
        <div className="card tile"><div className="v pos">{inr(owed)}</div><div className="l">owed to you · {active.filter((p: any) => p.balance > 0).length} people</div></div>
        <div className="card tile"><div className="v neg">{inr(owe)}</div><div className="l">you owe · {active.filter((p: any) => p.balance < 0).length} people</div></div>
        <div className="card tile"><div className="v">{inr(owed - owe)}</div><div className="l">net in your favour</div></div>
      </div>
      {active.length === 0 ? (
        <div className="card empty">No people yet. Add the friends and family you lend to, borrow from, or split bills with.</div>
      ) : (
        <div className="grid" style={{ gridTemplateColumns: "300px 1fr", alignItems: "start" }}>
          <div className="card people-list" ref={listRef}>
            <input className="people-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={`Search ${active.length} people…`}
              onKeyDown={(e) => { if (e.key === "Escape") setQ(""); if (e.key === "Enter" && shown.length) setSel(shown[0].id); }} />
            <div className="row small people-sort">
              <span className="mut">Sort</span>
              <div className="tabs">
                <button className={sort.by === "name" ? "on" : ""} onClick={() => sortBy("name")} title="Click again to turn it round">Name{arrow("name")}</button>
                <button className={sort.by === "amount" ? "on" : ""} onClick={() => sortBy("amount")}
                  title="Most owed to you first, most you owe last. Click again to turn it round">Amount{arrow("amount")}</button>
              </div>
            </div>
            <div className="people-scroll">
            {shown.map((p: any) => (
              <div key={p.id} className={`person${p.id === sel ? " on" : ""}`} onClick={() => setSel(p.id)}>
                <div className="av" style={{ background: color(p.id) }}>{label(p)[0]}</div>
                <div style={{ flex: 1, minWidth: 0 }}>{label(p)}<div className="small mut">{p.entries} {p.entries === 1 ? "entry" : "entries"}</div></div>
                <div style={{ textAlign: "right", fontWeight: 600 }} className={p.balance > 0 ? "pos" : p.balance < 0 ? "neg" : ""}>
                  {inr(Math.abs(p.balance))}<div className="small" style={{ fontWeight: 400 }}><Status b={p.balance} /></div></div>
              </div>
            ))}
            {needle && !shown.length && <div className="empty small">No one matches “{q.trim()}”</div>}
            </div>
          </div>
          {person && <PersonDetail person={person} path={accounts.find((a) => a.id === person.id)?.path} onChange={() => { reload(); notifyChanged(); }} />}
        </div>
      )}
      {adding && <AddPerson onClose={() => setAdding(false)} onDone={(id) => { setAdding(false); invalidateAccounts(); reload(); setSel(id); }} />}
      {entry && (
        <Drawer onClose={() => setEntry(false)}>
          <h3>Shared expense or loan</h3>
          <p className="small mut">Examples: <b>Rahul paid ₹900 for a movie, your share ₹300</b>: paid by People › Rahul, total 900, lines Entertainment 300 + Rahul 600.
            <br /><b>You lent ₹2,000 in cash</b>: paid by Cash in hand, total 2000, line People › Rahul 2000.</p>
          <ManualEntry onSaved={() => { setEntry(false); reload(); notifyChanged(); }} />
        </Drawer>
      )}
    </>
  );
}

function PersonDetail({ person, path, onChange }: { person: any; path?: string; onChange: () => void }) {
  const { data: hist } = useAsync(() => get(`/people/${person.id}/history`), [person.id, person.balance, person.entries]);
  const nav = useNavigate();
  const inTxns = (txn?: number) => nav(`/transactions?account=${person.id}${txn ? `&txn=${txn}` : ""}`);
  const [alias, setAlias] = useState("");
  const [error, setError] = useState<string | null>(null);
  async function addAlias() {
    if (!alias.trim()) return;
    try { await post(`/people/${person.id}/aliases`, { text: alias }); setAlias(""); onChange(); } catch (e: any) { setError(e.message); }
  }
  return (
    <div className="card">
      <div className="row">
        <div className="av" style={{ background: color(person.id), width: 48, height: 48, fontSize: 20 }}>{person.name[0]}</div>
        <div><h2 style={{ margin: 0 }}>{person.name}</h2><div className="small mut">{path ? path.split(" › ").slice(0, -1).join(" › ") : "Assets › People"}</div></div>
        <span className="spacer" />
        <div style={{ textAlign: "right" }}><div style={{ fontSize: 28, fontWeight: 700 }} className={person.balance > 0 ? "pos" : person.balance < 0 ? "neg" : ""}>{inr(Math.abs(person.balance))}</div><Status b={person.balance} /></div>
      </div>
      <div className="row" style={{ marginTop: 10, justifyContent: "flex-end" }}>
        <button className="btn sm" onClick={() => inTxns()} title="All of this person's entries on the Transactions page">See in Transactions →</button>
        <span className="spacer" />
        <span className="small mut">Export ledger:</span>
        <a className="btn sm" href={`/api/people/${person.id}/export?format=xlsx`} download>Excel</a>
        <a className="btn sm" href={`/api/people/${person.id}/export?format=csv`} download>CSV</a>
      </div>
      <div className="scroll" style={{ marginTop: 14 }}>
        <table>
          <thead><tr><th>Date</th><th>What</th><th>Via</th><th className="num">Change</th><th className="num">Balance</th></tr></thead>
          <tbody>
            {(hist ?? []).map((h: any, i: number) => (
              <tr key={i} className="click" onClick={() => inTxns(h.transaction_id)} title="Open in Transactions to edit"><td style={{ whiteSpace: "nowrap" }}>{fdate(h.date, true)}</td><td>{h.description}{h.total !== null && <div className="small mut">total {inr(Math.abs(h.total))}</div>}{h.note && <div className="note">✎ {h.note}</div>}</td>
                <td className="small mut">{h.via}</td><td className={`num ${h.amount > 0 ? "pos" : "neg"}`}>{inr(h.amount, { sign: true })}</td><td className="num"><b>{inr(h.balance)}</b></td></tr>
            ))}
            {hist && hist.length === 0 && <tr><td colSpan={5} className="mut">No entries yet.</td></tr>}
          </tbody>
        </table>
      </div>
      <p className="small mut"><span className="pos">+</span> means they owe you more (you paid for them, or lent). <span className="neg">−</span> means they paid you back, or paid for you.</p>
      <h2 style={{ marginTop: 18 }}>Matching names &amp; UPI IDs</h2>
      <p className="small mut" style={{ marginTop: -6 }}>Bank lines with these names or UPI IDs go to {person.name} automatically, including past ones.</p>
      <div>
        {person.aliases.map((a: any) => <span className="alias" key={a.id}>{a.key.toLowerCase()} <button title="Remove" onClick={() => del(`/aliases/${a.id}`).then(onChange)}>×</button></span>)}
      </div>
      <div className="row" style={{ marginTop: 6 }}>
        <input value={alias} onChange={(e) => setAlias(e.target.value)} placeholder="e.g. rahul.k@okaxis or RAHUL KUMAR" style={{ flex: 1 }} onKeyDown={(e) => e.key === "Enter" && addAlias()} />
        <button className="btn" onClick={addAlias}>+ Add alias</button>
      </div>
      <ErrorBox error={error} />
    </div>
  );
}

function AddPerson({ onClose, onDone }: { onClose: () => void; onDone: (id: number) => void }) {
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [error, setError] = useState<string | null>(null);
  async function save() {
    try {
      const r = await post("/people", { name, aliases: aliases.split(",").map((s) => s.trim()).filter(Boolean) });
      onDone(r.id);
    } catch (e: any) { setError(e.message); }
  }
  return (
    <Modal title="Add person" onClose={onClose}>
      <div className="f"><label>Name</label><input autoFocus value={name} onChange={(e) => setName(e.target.value)} /></div>
      <div className="f"><label>UPI IDs or bank names (optional, comma separated)</label><input value={aliases} onChange={(e) => setAliases(e.target.value)} placeholder="rahul.k@okaxis, RAHUL KUMAR" /></div>
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onClose}>Cancel</button><button className="btn pri" disabled={!name.trim()} onClick={save}>Add</button></div>
    </Modal>
  );
}
