import { useEffect, useMemo, useRef, useState } from "react";
import { FlatAccount, invalidateAccounts, post, put, STATEMENT_KINDS, Txn, TxnLine } from "../api";
import { inr, rupees, toPaise } from "../format";
import { AccountSelect, ErrorBox, useAccounts } from "./common";

type Row = { account_id: number | null; amount: string; memo: string; fixed?: boolean; me?: boolean };

/** Keep a split adding up: amounts you typed stay as they are; the other lines share what is left
 *  equally (the first of them takes the odd paise). With every line typed, nothing moves. */
function tally(rows: Row[], total: number): Row[] {
  const free = rows.map((r, i) => (r.fixed ? -1 : i)).filter((i) => i >= 0);
  if (!free.length) return rows;
  const left = Math.max(0, total - rows.reduce((s, r) => s + (r.fixed ? toPaise(r.amount) ?? 0 : 0), 0));
  const base = Math.floor(left / free.length);
  return rows.map((r, i) => (r.fixed ? r : { ...r, amount: rupees(base + (i === free[0] ? left - base * free.length : 0)) }));
}

/** "Uppa › General" for a person inside a group under People, else just the name. */
export function personLabel(a: FlatAccount): string {
  const parts = a.path.split(" › ").slice(2);
  return parts.length ? parts.join(" › ") : a.name;
}

const RECENT = 8;

/** People to split with: the ones you picked sit in their own row; below them a search box and the
 *  people you assigned something to most recently (when you did it, not the transaction's date),
 *  with everyone else behind "Show all". */
function PeoplePicker({ people, picked, setPicked, onApply }:
  { people: FlatAccount[]; picked: number[]; setPicked: (ids: number[]) => void; onApply: () => void }) {
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  const byId = new Map(people.map((p) => [p.id, p]));
  const rest = people.filter((p) => !picked.includes(p.id));
  const recent = [...rest].filter((p) => p.last_used).sort((a, b) => (b.last_used ?? "").localeCompare(a.last_used ?? "")).slice(0, RECENT);
  const needle = q.trim().toLowerCase();
  const showsAll = all || recent.length === 0 || rest.length <= RECENT + 2;
  const shown = needle ? rest.filter((p) => personLabel(p).toLowerCase().includes(needle))
    : showsAll ? rest : recent;
  const hidden = needle || showsAll ? 0 : rest.length - shown.length;
  const pick = (id: number) => setPicked([...picked, id]);

  return (
    <>
      <div className="small" style={{ marginTop: 12 }}><b>Split equally</b> between you and…</div>
      {picked.length > 0 && (
        <div className="who picked">
          {picked.map((id) => byId.get(id) && (
            <span key={id} className="chip">{personLabel(byId.get(id)!)}
              <button title="Remove" onClick={() => setPicked(picked.filter((x) => x !== id))}>×</button>
            </span>
          ))}
          <button className="btn sm pri" onClick={onApply}>Split between {picked.length + 1}</button>
        </div>
      )}
      <input className="who-search" value={q} placeholder="Search people…" onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && shown.length === 1) { pick(shown[0].id); setQ(""); }
          if (e.key === "Escape") setQ("");
        }} />
      <div className="who">
        {!needle && !showsAll && <span className="small mut">Recent:</span>}
        {shown.map((p) => (
          <label key={p.id}><input type="checkbox" checked={false} onChange={() => pick(p.id)} />{personLabel(p)}</label>
        ))}
        {needle && !shown.length && <span className="small mut">No one matches “{q.trim()}”</span>}
        {hidden > 0 && <button className="btn sm" onClick={() => setAll(true)}>Show all {rest.length}</button>}
        {all && !needle && recent.length > 0 && rest.length > RECENT + 2 && <button className="btn sm" onClick={() => setAll(false)}>Show recent only</button>}
      </div>
    </>
  );
}

/** Category / split editor for a statement transaction.
 *  The bank line is fixed; these rows say where the money really went and must add up to it. */
export function SplitEditor({ txn, onSaved }: { txn: Txn; onSaved: (t: Txn) => void }) {
  const accounts = useAccounts();
  const target = -txn.amount; // counter lines must sum to this
  const sign = target < 0 ? -1 : 1;
  const initial: Row[] = txn.lines.filter((l) => !l.is_source && !isUncat(l.account, accounts, l.account_id))
    .map((l) => ({ account_id: l.account_id, amount: rupees(Math.abs(l.amount)), memo: l.memo ?? "" }));
  const [rows, setRowsRaw] = useState<Row[]>(initial.length ? initial : [{ account_id: null, amount: rupees(Math.abs(target)), memo: "" }]);
  const setRows = (next: Row[]) => setRowsRaw(tally(next, Math.abs(target)));
  const [rule, setRule] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const people = accounts.filter((a) => a.kind === "person" && !a.archived);
  const meAccount = rows.find((r) => r.account_id && !people.some((p) => p.id === r.account_id))?.account_id ?? null;

  const used = rows.reduce((s, r) => s + (toPaise(r.amount) ?? 0), 0);
  const remaining = Math.abs(target) - used;

  // Typing an amount re-tallies the other lines; picking an account doesn't move any money
  const set = (i: number, patch: Partial<Row>) => {
    const next = rows.map((r, j) => (j === i ? { ...r, ...patch } : r));
    if ("amount" in patch) setRows(next);
    else setRowsRaw(next);
  };

  function splitEqually(personIds: number[], myCategory: number | null) {
    const ids: (number | null)[] = [myCategory, ...personIds];
    const total = Math.abs(target);
    const base = Math.floor(total / ids.length);
    setRowsRaw(ids.map((id, i) => ({ account_id: id, amount: rupees(base + (i === 0 ? total - base * ids.length : 0)), memo: "", me: i === 0 })));
  }

  async function save() {
    setError(null);
    const lines = rows.filter((r) => r.account_id && toPaise(r.amount)).map((r) => ({
      account_id: r.account_id!, amount: sign * (toPaise(r.amount) ?? 0), memo: r.memo || null,
    }));
    if (!lines.length) return setError("Pick at least one account");
    setSaving(true);
    try {
      onSaved(await put<Txn>(`/transactions/${txn.id}/lines`, { lines, create_rule: rule }));
      invalidateAccounts();  // so the people you just used show first under "Recent" next time
    } catch (e: any) {
      setError(e.message);
    } finally {
      setSaving(false);
    }
  }

  const [picked, setPicked] = useState<number[]>([]);
  return (
    <div>
      <p className="small mut" style={{ margin: "0 0 8px" }}>
        {txn.amount < 0 ? "Money out" : "Money in"} of <b>{inr(Math.abs(txn.amount))}</b>. Say where it went. Use several lines to split it, e.g. your share plus what a friend owes you.
      </p>
      <table className="lines-table">
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td style={{ width: "100%" }}><AccountSelect value={r.account_id} onChange={(id) => set(i, { account_id: id })} style={{ width: "100%" }}
                placeholder={r.me ? "Your share: pick a category…" : undefined} /></td>
              <td className="num"><input value={r.amount} title={r.fixed ? "You typed this amount; the other lines share the rest" : "Shares what is left; type an amount to fix it"}
                onChange={(e) => set(i, { amount: e.target.value, fixed: true })} /></td>
              <td>{rows.length > 1 && <button className="btn sm" onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 6 }}>
        <button className="btn sm" onClick={() => setRows([...rows, { account_id: null, amount: "0.00", memo: "" }])}>+ Add line</button>
        {remaining !== 0 && rows.length > 0 && (
          <button className="btn sm" onClick={() => { const last = rows.length - 1; set(last, { amount: rupees(Math.max(0, (toPaise(rows[last].amount) ?? 0) + remaining)), fixed: true }); }}>Put remainder on last line</button>
        )}
      </div>
      {people.length > 0 && <PeoplePicker people={people} picked={picked} setPicked={setPicked} onApply={() => splitEqually(picked, meAccount)} />}
      <div className={`rem ${remaining === 0 ? "ok" : "bad"}`}>
        <span>Remaining to assign</span><span>{inr(remaining)}{remaining === 0 ? " ✓" : ""}</span>
      </div>
      {txn.payee && (
        <label className="small"><input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} /> Make a rule: always do this for “{txn.payee}”</label>
      )}
      <ErrorBox error={error} />
      <div className="foot"><button className="btn pri" disabled={saving || remaining !== 0} onClick={save}>Save</button></div>
    </div>
  );
}

function isUncat(path: string, accounts: FlatAccount[], id: number) {
  const a = accounts.find((x) => x.id === id);
  return a ? a.system && a.name === "Uncategorized" : path === "Uncategorized";
}

type Dir = "out" | "in";

/** Which way a manual entry goes: "paid" has one line giving money (the main account) and the rest
 *  receiving it; "received" is the other way round. With one line each way, it's read from your own
 *  money's side (cash, a bank account) when the accounts' kinds are known. */
export function sides(lines: TxnLine[], kindOf?: (id: number) => string | undefined): { dir: Dir; main: TxnLine | undefined; rest: TxnLine[] } {
  const neg = lines.filter((l) => l.amount < 0), pos = lines.filter((l) => l.amount > 0);
  const own = (l: TxnLine) => STATEMENT_KINDS.includes(kindOf?.(l.account_id) ?? "");
  if ((pos.length === 1 && neg.length > 1) || (pos.length === 1 && neg.length === 1 && own(pos[0]) && !own(neg[0])))
    return { dir: "in", main: pos[0], rest: neg };
  return { dir: "out", main: neg[0], rest: pos };
}

/** Entries that are not on any statement: cash, or someone else paying for you. */
export function ManualEntry({ initial, onSaved, defaultFrom, defaultFor }: {
  initial?: Txn | null; onSaved: () => void;
  /** For a new entry: start with these accounts picked (the ones the transaction list is filtered to). */
  defaultFrom?: number | null; defaultFor?: number | null;
}) {
  const accounts = useAccounts();
  const start = useMemo(() => (initial ? sides(initial.lines) : null), [initial]);
  const [dir, setDir] = useState<Dir>(start?.dir ?? "out");
  const [dt, setDt] = useState(initial?.date ?? new Date().toISOString().slice(0, 10));
  const [desc, setDesc] = useState(initial?.description ?? "");
  const [from, setFrom] = useState<number | null>(start ? start.main?.account_id ?? null : defaultFrom ?? null);
  const [total, setTotal] = useState(start?.main ? rupees(Math.abs(start.main.amount)) : "");
  const [rows, setRows] = useState<Row[]>(
    start ? start.rest.map((l) => ({ account_id: l.account_id, amount: rupees(Math.abs(l.amount)), memo: l.memo ?? "" }))
      : [{ account_id: defaultFor ?? null, amount: "", memo: "" }]);
  const [error, setError] = useState<string | null>(null);
  const totalP = toPaise(total) ?? 0;
  const used = rows.reduce((s, r) => s + (toPaise(r.amount) ?? 0), 0);
  const fromAcc = useMemo(() => accounts.find((a) => a.id === from), [accounts, from]);
  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  // An entry with one line each way could be read either way round: once the accounts are known, show
  // "received into" your cash or bank account rather than "paid from" the person who gave it.
  const flipped = useRef(false);
  useEffect(() => {
    if (flipped.current || !initial || !accounts.length || initial.lines.length !== 2) return;
    flipped.current = true;
    const kind = (id: number) => accounts.find((a) => a.id === id)?.kind ?? "";
    const pos = initial.lines.find((l) => l.amount > 0), neg = initial.lines.find((l) => l.amount < 0);
    if (pos && neg && STATEMENT_KINDS.includes(kind(pos.account_id)) && !STATEMENT_KINDS.includes(kind(neg.account_id))) {
      setDir("in"); setFrom(pos.account_id);
      setRows([{ account_id: neg.account_id, amount: rupees(-neg.amount), memo: neg.memo ?? "" }]);
    }
  }, [accounts, initial]);

  async function save() {
    setError(null);
    if (!from || !totalP) return setError(dir === "out" ? "Fill in where the money was paid from and the total" : "Fill in where the money was received and the total");
    if (totalP < 0 || rows.some((r) => (toPaise(r.amount) ?? 0) < 0)) return setError("Use the Paid / Received switch instead of minus amounts");
    const sign = dir === "out" ? 1 : -1;  // paid: money leaves the main account and goes to the lines
    const lines = [{ account_id: from, amount: -sign * totalP, memo: null as string | null },
      ...rows.filter((r) => r.account_id && toPaise(r.amount)).map((r) => ({ account_id: r.account_id!, amount: sign * toPaise(r.amount)!, memo: r.memo || null }))];
    try {
      const body = { date: dt, description: desc || "Manual entry", lines };
      if (initial) await put(`/transactions/${initial.id}`, body);
      else await post("/transactions", body);
      onSaved();
    } catch (e: any) {
      setError(e.message);
    }
  }

  return (
    <div>
      <div className="row">
        <div className="f" style={{ flex: 1 }}><label>Date</label><input type="date" value={dt} onChange={(e) => setDt(e.target.value)} /></div>
        <div className="f" style={{ flex: 2 }}><label>Description</label><input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="e.g. Movie, Rahul paid" /></div>
      </div>
      <div className="tabs" style={{ marginBottom: 12 }}>
        <button className={dir === "out" ? "on" : ""} onClick={() => setDir("out")}>Paid</button>
        <button className={dir === "in" ? "on" : ""} onClick={() => setDir("in")}>Received</button>
      </div>
      <div className="row">
        <div className="f" style={{ flex: 2 }}><label>{dir === "out" ? "Paid from / paid by" : "Received into"}</label>
          <AccountSelect value={from} onChange={setFrom} placeholder={dir === "out" ? "Cash, a person, an account…" : "Cash, an account…"} />
        </div>
        <div className="f" style={{ flex: 1 }}><label>Total ₹</label><input value={total} onChange={(e) => setTotal(e.target.value)} placeholder="900.00" /></div>
      </div>
      <b className="small">{dir === "out" ? "What was it for" : "Where it came from"}</b>
      <table className="lines-table" style={{ marginTop: 6 }}>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              <td style={{ width: "100%" }}><AccountSelect value={r.account_id} onChange={(id) => set(i, { account_id: id })} style={{ width: "100%" }} /></td>
              <td className="num"><input value={r.amount} onChange={(e) => set(i, { amount: e.target.value })} /></td>
              <td>{rows.length > 1 && <button className="btn sm" onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="btn sm" onClick={() => setRows([...rows, { account_id: null, amount: rupees(Math.max(totalP - used, 0)), memo: "" }])}>+ Add line</button>
      {dir === "out" && fromAcc?.kind === "person" && (
        <p className="small mut">Tip: if {fromAcc.name} paid for everyone, add a line back to <b>{fromAcc.name}</b> for their own share. Only your share then counts as owed.</p>
      )}
      <div className={`rem ${totalP && used === totalP ? "ok" : "bad"}`}><span>Assigned</span><span>{inr(used)} of {inr(totalP)}</span></div>
      <ErrorBox error={error} />
      <div className="foot"><button className="btn pri" disabled={!totalP || used !== totalP} onClick={save}>Save</button></div>
    </div>
  );
}
