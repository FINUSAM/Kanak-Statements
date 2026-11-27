import { useMemo, useState } from "react";
import { FlatAccount, post, put, Txn } from "../api";
import { inr, rupees, toPaise } from "../format";
import { AccountSelect, ErrorBox, useAccounts } from "./common";

type Row = { account_id: number | null; amount: string; memo: string };

/** Category / split editor for a statement transaction.
 *  The bank line is fixed; these rows say where the money really went and must add up to it. */
export function SplitEditor({ txn, onSaved }: { txn: Txn; onSaved: (t: Txn) => void }) {
  const accounts = useAccounts();
  const target = -txn.amount; // counter lines must sum to this
  const sign = target < 0 ? -1 : 1;
  const initial: Row[] = txn.lines.filter((l) => !l.is_source && !isUncat(l.account, accounts, l.account_id))
    .map((l) => ({ account_id: l.account_id, amount: rupees(Math.abs(l.amount)), memo: l.memo ?? "" }));
  const [rows, setRows] = useState<Row[]>(initial.length ? initial : [{ account_id: null, amount: rupees(Math.abs(target)), memo: "" }]);
  const [rule, setRule] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const people = accounts.filter((a) => a.kind === "person" && !a.archived);
  const meAccount = rows.find((r) => r.account_id && !people.some((p) => p.id === r.account_id))?.account_id ?? null;

  const used = rows.reduce((s, r) => s + (toPaise(r.amount) ?? 0), 0);
  const remaining = Math.abs(target) - used;

  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  function splitEqually(personIds: number[], myCategory: number | null) {
    const ids: (number | null)[] = [myCategory, ...personIds];
    const total = Math.abs(target);
    const base = Math.floor(total / ids.length);
    setRows(ids.map((id, i) => ({ account_id: id, amount: rupees(base + (i === 0 ? total - base * ids.length : 0)), memo: "" })));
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
              <td style={{ width: "100%" }}><AccountSelect value={r.account_id} onChange={(id) => set(i, { account_id: id })} style={{ width: "100%" }} /></td>
              <td className="num"><input value={r.amount} onChange={(e) => set(i, { amount: e.target.value })} /></td>
              <td>{rows.length > 1 && <button className="btn sm" onClick={() => setRows(rows.filter((_, j) => j !== i))}>×</button>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="row" style={{ marginTop: 6 }}>
        <button className="btn sm" onClick={() => setRows([...rows, { account_id: null, amount: rupees(Math.max(remaining, 0)), memo: "" }])}>+ Add line</button>
        {remaining !== 0 && rows.length > 0 && (
          <button className="btn sm" onClick={() => { const last = rows.length - 1; set(last, { amount: rupees((toPaise(rows[last].amount) ?? 0) + remaining) }); }}>Put remainder on last line</button>
        )}
      </div>
      {people.length > 0 && (
        <>
          <div className="small" style={{ marginTop: 12 }}><b>Split equally</b> between you and…</div>
          <div className="who">
            {people.map((p) => (
              <label key={p.id}>
                <input type="checkbox" checked={picked.includes(p.id)} onChange={(e) => setPicked(e.target.checked ? [...picked, p.id] : picked.filter((x) => x !== p.id))} />{p.name}
              </label>
            ))}
            <button className="btn sm" disabled={!picked.length} onClick={() => splitEqually(picked, meAccount)}>Apply</button>
          </div>
        </>
      )}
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

/** Entries that are not on any statement: cash, or someone else paying for you. */
export function ManualEntry({ initial, onSaved }: { initial?: Txn | null; onSaved: () => void }) {
  const accounts = useAccounts();
  const src = initial?.lines.find((l) => l.amount < 0);
  const [dt, setDt] = useState(initial?.date ?? new Date().toISOString().slice(0, 10));
  const [desc, setDesc] = useState(initial?.description ?? "");
  const [from, setFrom] = useState<number | null>(src?.account_id ?? null);
  const [total, setTotal] = useState(src ? rupees(-src.amount) : "");
  const [rows, setRows] = useState<Row[]>(
    initial ? initial.lines.filter((l) => l.amount > 0).map((l) => ({ account_id: l.account_id, amount: rupees(l.amount), memo: l.memo ?? "" }))
      : [{ account_id: null, amount: "", memo: "" }]);
  const [error, setError] = useState<string | null>(null);
  const totalP = toPaise(total) ?? 0;
  const used = rows.reduce((s, r) => s + (toPaise(r.amount) ?? 0), 0);
  const fromAcc = useMemo(() => accounts.find((a) => a.id === from), [accounts, from]);
  const set = (i: number, patch: Partial<Row>) => setRows(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));

  async function save() {
    setError(null);
    if (!from || !totalP) return setError("Fill in who paid and the total");
    const lines = [{ account_id: from, amount: -totalP, memo: null as string | null },
      ...rows.filter((r) => r.account_id && toPaise(r.amount)).map((r) => ({ account_id: r.account_id!, amount: toPaise(r.amount)!, memo: r.memo || null }))];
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
      <div className="row">
        <div className="f" style={{ flex: 2 }}><label>Paid by / money came from</label>
          <AccountSelect value={from} onChange={setFrom} placeholder="Cash, a person, an account…" />
        </div>
        <div className="f" style={{ flex: 1 }}><label>Total ₹</label><input value={total} onChange={(e) => setTotal(e.target.value)} placeholder="900.00" /></div>
      </div>
      <b className="small">What was it for</b>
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
      {fromAcc?.kind === "person" && (
        <p className="small mut">Tip: if {fromAcc.name} paid for everyone, add a line back to <b>{fromAcc.name}</b> for their own share. Only your share then counts as owed.</p>
      )}
      <div className={`rem ${totalP && used === totalP ? "ok" : "bad"}`}><span>Assigned</span><span>{inr(used)} of {inr(totalP)}</span></div>
      <ErrorBox error={error} />
      <div className="foot"><button className="btn pri" disabled={!totalP || used !== totalP} onClick={save}>Save</button></div>
    </div>
  );
}
