import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { del, get, notifyChanged, patch, post, Txn } from "../api";
import { AccountSelect, Drawer, ErrorBox, StatusPill, useAccounts, useAsync, useFitToWindow } from "../components/common";
import { ManualEntry, sides, SplitEditor } from "../components/LinesEditor";
import { amountClass, fdate, inr, monthOptions } from "../format";

const TABS: [string, string][] = [["", "All"], ["review", "To review"], ["split", "Splits"], ["transfer", "Transfers"]];
const PAGE = 100;

export default function Transactions() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const account = params.get("account");
  const category = params.get("category");
  const month = params.get("month") ?? "";
  const batch = params.get("batch");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [items, setItems] = useState<Txn[]>([]);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Txn | null>(null);
  const [manual, setManual] = useState(false);
  const [tick, setTick] = useState(0);
  const months = monthOptions(24);
  const accounts = useAccounts();
  const kindOf = (id: number) => accounts.find((a) => a.id === id)?.kind;

  const setParam = (k: string, v: string | null) => { const p = new URLSearchParams(params); v ? p.set(k, v) : p.delete(k); setParams(p); };

  function query(offset: number) {
    const p = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (status) p.set("status", status);
    if (account) p.set("account_id", account);
    if (category) p.set("category_id", category);
    if (month) p.set("month", month);
    if (batch) p.set("batch_id", batch);
    if (params.get("q")) p.set("q", params.get("q")!);
    return get<{ total: number; items: Txn[] }>(`/transactions?${p}`);
  }

  useEffect(() => {
    query(0).then((r) => { setItems(r.items); setTotal(r.total); setError(null); }).catch((e) => setError(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, tick]);

  const refresh = () => { setTick((t) => t + 1); notifyChanged(); };
  useEffect(() => {  // an undo changed the data: reload, and close a drawer that may be stale
    const on = () => { setTick((t) => t + 1); setOpen(null); };
    window.addEventListener("kanak:reload", on);
    return () => window.removeEventListener("kanak:reload", on);
  }, []);
  const tableRef = useFitToWindow<HTMLDivElement>(status);
  const more = () => query(items.length).then((r) => setItems([...items, ...r.items]));

  async function quickSet(t: Txn, accountId: number | null) {
    if (!accountId) return;
    try { await post("/transactions/categorize", { ids: [t.id], account_id: accountId }); refresh(); } catch (e: any) { setError(e.message); }
  }

  return (
    <>
      <div className="head">
        <div><h1>Transactions</h1><p>{total} transactions{batch ? ` from import #${batch}` : ""}</p></div>
        <div className="act"><button className="btn" onClick={() => setManual(true)}>+ Manual entry</button></div>
      </div>
      <div className="row" style={{ marginBottom: 14 }}>
        <div className="tabs">{TABS.map(([v, l]) => <button key={v} className={status === v ? "on" : ""} onClick={() => setParam("status", v || null)}>{l}</button>)}</div>
        <AccountSelect value={account ? Number(account) : null} onChange={(id) => setParam("account", id ? String(id) : null)} placeholder="All accounts" />
        <select value={month} onChange={(e) => setParam("month", e.target.value || null)}>
          <option value="">All time</option>{months.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
        <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && setParam("q", q || null)}
          placeholder="Search payee, description, amount… (Enter)" style={{ flex: 1, minWidth: 200 }} />
        {(category || batch) && <button className="btn sm" onClick={() => { const p = new URLSearchParams(params); p.delete("category"); p.delete("batch"); setParams(p); }}>Clear filter ×</button>}
      </div>
      <ErrorBox error={error} />
      <TransferBanners onChange={refresh} tick={tick} />

      <div className="grid" style={{ gridTemplateColumns: status === "review" ? "360px 1fr" : "1fr", alignItems: "start" }}>
        {status === "review" && <ReviewGroups onChange={refresh} tick={tick} />}
        <div className="card fit-scroll" style={{ padding: "0 6px 6px" }} ref={tableRef}>
          {items.length === 0 ? <div className="empty">Nothing here.</div> : (
            <table className="sticky-head">
              <thead><tr><th>Date</th><th>Account</th><th>Payee</th><th>Category</th><th className="num">Amount</th></tr></thead>
              <tbody>
                {items.map((t) => {
                  const view = t.seen_from;
                  // A manual entry has no statement account: show it from the account the money left (or came into)
                  const own = !view && t.is_manual ? sides(t.lines, kindOf) : null;
                  // From the filtered account's side, the "category" is everything else: where the money came from
                  const counters = view ? t.lines.filter((l) => l.account_id !== view.account_id)
                    : own ? own.rest : t.lines.filter((l) => !l.is_source);
                  const open_ = !view && (t.status === "uncategorized" || t.status === "transfer_pending");
                  const amount = view ? view.amount : own?.main ? own.main.amount : t.amount;
                  return (
                    <tr key={t.id} className="click" onClick={() => setOpen(t)}>
                      <td style={{ whiteSpace: "nowrap" }}>{fdate(t.date, true)}</td>
                      <td className="small"><AccountName path={view ? view.account : own?.main ? own.main.account : t.account} />
                        {(view || own) && <div className="mut" style={{ fontSize: 11, whiteSpace: "nowrap" }}>{view?.from ? `from ${view.from.split(" › ").pop()}` : "manual entry"}</div>}</td>
                      <td>{t.payee ?? t.description}<div className="rd" title={t.raw_description}>{t.type_code ? `${t.type_code} · ` : ""}{t.description}</div>
                        {t.notes && <div className="note" title={t.notes}>✎ {t.notes}</div>}</td>
                      <td onClick={(e) => open_ && e.stopPropagation()}>
                        {open_ ? (
                          <div className="row"><AccountSelect value={null} onChange={(id) => quickSet(t, id)} placeholder={t.status === "transfer_pending" ? "Transfer to which account?" : "Uncategorized"} style={{ maxWidth: 230 }} /></div>
                        ) : counters.length > 1 ? (
                          <>{view ? <span className="small">From</span> : <span className="pill b">Split · {counters.length}</span>}<div className="small mut">{counters.map((l) => `${l.account.split(" › ").pop()} ${inr(Math.abs(l.amount), { short: true })}`).join(" · ")}</div></>
                        ) : (
                          <>{counters[0]?.account} <StatusPill status={t.status} by={t.categorized_by} /></>
                        )}
                      </td>
                      <td className={`num ${amountClass(amount)}`}>{inr(amount, { sign: true })}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {items.length < total && <div className="foot"><button className="btn" onClick={more}>Load more ({total - items.length} left)</button></div>}
        </div>
      </div>

      {open && <TxnDrawer key={open.id} txn={open} onClose={() => setOpen(null)} onChanged={() => { setOpen(null); refresh(); }}
        onNote={(notes) => { setItems((xs) => xs.map((x) => (x.id === open.id ? { ...x, notes } : x))); }} />}
      {manual && (
        <Drawer onClose={() => setManual(false)}>
          <h3>Manual entry</h3>
          <p className="small mut">For things not on any statement: cash, or someone else paying for you.</p>
          <ManualEntry onSaved={() => { setManual(false); refresh(); }}
            defaultFrom={account ? Number(account) : null} defaultFor={category ? Number(category) : null} />
        </Drawer>
      )}
    </>
  );
}

/** The row's payee: rename it, or split it when one short bank name covers several UPI IDs. */
/** "Bank accounts › Slice": the group in small grey above the name, so a card and a bank account with the same name differ. */
function AccountName({ path }: { path: string | null }) {
  if (!path) return <span className="mut">manual</span>;
  const parts = path.split(" › ");
  const name = parts.pop();
  return <>{parts.length > 0 && <div className="mut" style={{ fontSize: 11, whiteSpace: "nowrap" }}>{parts.join(" › ")} ›</div>}{name}</>;
}

function PayeeBox({ payeeId, upi, onChanged }: { payeeId: number; upi: string | null; onChanged: () => void }) {
  const { data: p } = useAsync(() => get(`/payees/${payeeId}`), [payeeId]);
  const [name, setName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function act(fn: () => Promise<unknown>) {
    setError(null);
    try { await fn(); notifyChanged(); onChanged(); } catch (e: any) { setError(e.message); }
  }
  if (!p) return null;
  return (
    <div style={{ marginBottom: 12 }}>
      {name === null ? (
        <div className="row small">
          <span className="mut">Payee</span> <b>{p.name}</b>
          <span className="mut">· {p.count} transaction{p.count === 1 ? "" : "s"}</span>
          <button className="btn sm" onClick={() => setName(p.name)}>Rename</button>
        </div>
      ) : (
        <div className="row">
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} style={{ flex: 1 }} placeholder="e.g. Muhammed Nisham"
            onKeyDown={(e) => { if (e.key === "Enter" && name.trim()) act(() => patch(`/payees/${payeeId}`, { name })); if (e.key === "Escape") { e.preventDefault(); setName(null); } }} />
          <button className="btn sm pri" disabled={!name.trim()} onClick={() => act(() => patch(`/payees/${payeeId}`, { name }))}>Save</button>
          <button className="btn sm" onClick={() => setName(null)}>Cancel</button>
        </div>
      )}
      {p.upi_count > 1 && (
        <div className="banner" style={{ marginTop: 8 }}>
          <div><b>“{p.name}” covers {p.upi_count} different UPI IDs.</b> Banks cut names short, so these may be different people.
            Split them so each UPI ID{upi ? <> (this one is <span className="mono">{upi}</span>)</> : null} gets its own payee and its own rules.</div>
          <button className="btn sm" style={{ marginTop: 6 }} onClick={() => act(() => post(`/payees/${payeeId}/split`))}>Split into one payee per UPI ID</button>
        </div>
      )}
      <ErrorBox error={error} />
    </div>
  );
}

/** Your own words on an entry: why it went where it did. Saved when you click away. */
function NoteBox({ txn, onNote }: { txn: Txn; onNote: (notes: string | null) => void }) {
  const [text, setText] = useState(txn.notes ?? "");
  const [saved, setSaved] = useState(txn.notes ?? "");
  const [state, setState] = useState<"" | "saving" | "saved" | string>("");
  async function save() {
    if (text.trim() === saved.trim()) return;
    setState("saving");
    try {
      const t = await patch<Txn>(`/transactions/${txn.id}`, { notes: text });
      setSaved(t.notes ?? ""); setText(t.notes ?? ""); onNote(t.notes); setState("saved");
    } catch (e: any) { setState(e.message); }
  }
  return (
    <div className="f" style={{ marginBottom: 12 }}>
      <label>Note <span className="mut">(optional, only for you)</span>
        {state === "saving" && <span className="mut"> · saving…</span>}{state === "saved" && <span className="pos"> · saved ✓</span>}
        {state && state !== "saving" && state !== "saved" && <span className="neg"> · {state}</span>}</label>
      <textarea className="note-input" rows={2} value={text} onChange={(e) => { setText(e.target.value); setState(""); }} onBlur={save}
        placeholder="Why it's here, e.g. Faaz's phone EMI, he pays me back monthly" />
    </div>
  );
}

function TxnDrawer({ txn, onClose, onChanged, onNote }: { txn: Txn; onClose: () => void; onChanged: () => void; onNote: (notes: string | null) => void }) {
  const [error, setError] = useState<string | null>(null);
  async function act(fn: () => Promise<unknown>) {
    try { await fn(); onChanged(); } catch (e: any) { setError(e.message); }
  }
  return (
    <Drawer onClose={onClose}>
      <h3>{txn.payee ?? txn.description}</h3>
      <div className="small mut">{fdate(txn.date, true)} · {txn.account ?? "manual entry"}{txn.batch_id ? ` · import #${txn.batch_id}` : ""}</div>
      <div style={{ fontSize: 24, fontWeight: 650, margin: "10px 0" }} className={txn.is_manual ? "" : amountClass(txn.amount)}>{txn.is_manual ? inr(txn.amount) : inr(txn.amount, { sign: true })}</div>
      {txn.payee_id && !txn.is_manual && <PayeeBox payeeId={txn.payee_id} upi={txn.upi} onChanged={onChanged} />}
      {!txn.is_manual && (
        <div className="info" style={{ marginBottom: 12 }}>
          <div className="mono" style={{ whiteSpace: "pre-wrap", color: "var(--ink)" }}>{txn.raw_description}</div>
          <div style={{ marginTop: 6 }}>
            {txn.type_code && <>Type <b>{txn.type_code}</b> · </>}{txn.ref && <>Ref {txn.ref} · </>}{txn.upi && <>UPI <b>{txn.upi}</b> · </>}
            {txn.statement_balance !== null && <>Balance after {inr(txn.statement_balance)}</>}
          </div>
          {txn.rule && <div>Categorized by rule <b>{txn.rule}</b></div>}
          {txn.categorized_by === "payee" && <div>Categorized from the payee's default account</div>}
        </div>
      )}
      <NoteBox txn={txn} onNote={onNote} />
      <ErrorBox error={error} />
      {txn.status === "linked" ? (
        <div>
          <p>This row is the other side of a confirmed transfer (#{txn.linked_to_id}), so it isn't counted twice.</p>
          <button className="btn" onClick={() => act(() => post(`/transactions/${txn.id}/unlink`))}>Unlink</button>
        </div>
      ) : txn.is_manual ? (
        <>
          <ManualEntry initial={txn} onSaved={onChanged} />
          <div className="foot"><button className="btn danger" onClick={() => window.confirm("Delete this manual entry?") && act(() => del(`/transactions/${txn.id}`))}>Delete entry</button></div>
        </>
      ) : (
        <>
          <SplitEditor txn={txn} onSaved={onChanged} />
          {txn.categorized_by === "manual" && <div className="foot"><button className="btn sm" onClick={() => act(() => post(`/transactions/${txn.id}/reset`))}>Forget my choice, let rules decide</button></div>}
        </>
      )}
    </Drawer>
  );
}

function ReviewGroups({ onChange, tick }: { onChange: () => void; tick: number }) {
  const { data, error } = useAsync(() => get("/review/groups"), [tick]);
  const [choice, setChoice] = useState<Record<string, number | null>>({});
  const [remember, setRemember] = useState<Record<string, boolean>>({});
  const [err, setErr] = useState<string | null>(null);
  const ref = useFitToWindow<HTMLDivElement>(!!data);
  if (!data) return <div className="card">{error ?? "Loading…"}</div>;
  async function apply(g: any) {
    const key = String(g.payee_id ?? g.ids[0]);
    const acc = choice[key] ?? g.suggestion?.account_id;
    if (!acc) return;
    try { await post("/transactions/categorize", { ids: g.ids, account_id: acc, remember: !!remember[key] }); onChange(); } catch (e: any) { setErr(e.message); }
  }
  return (
    <div className="card fit-scroll" ref={ref}>
      <h2>Uncategorized, grouped by payee</h2>
      <p className="small mut" style={{ marginTop: -6 }}>Categorize a whole group at once. Tick “always” to create a rule for future imports.</p>
      <ErrorBox error={err} />
      {data.length === 0 && <div className="ok-box">All caught up 🎉</div>}
      {data.slice(0, 40).map((g: any) => {
        const key = String(g.payee_id ?? g.ids[0]);
        const val = choice[key] ?? g.suggestion?.account_id ?? null;
        return (
          <div className="pg" key={key}>
            <div className="row"><b>{g.payee}</b>{g.transfer_pending && <span className="pill y">transfer?</span>}<span className="spacer" /><span className="mut small">{g.count} · {inr(g.total, { sign: true })}</span></div>
            <div className="rd">{g.examples[0]}</div>
            {g.suggestion && <div className="small mut">Suggested: {g.suggestion.account} ({g.suggestion.times} of {g.suggestion.of} times)</div>}
            <div className="row" style={{ marginTop: 6 }}>
              <AccountSelect value={val} onChange={(id) => setChoice({ ...choice, [key]: id })} style={{ flex: 1, minWidth: 150 }} />
              <button className="btn sm pri" disabled={!val} onClick={() => apply(g)}>Apply to {g.count}</button>
            </div>
            {g.payee_id && <label className="small"><input type="checkbox" checked={!!remember[key]} onChange={(e) => setRemember({ ...remember, [key]: e.target.checked })} /> Always use this for {g.payee}</label>}
          </div>
        );
      })}
      {data.length > 40 && <div className="small mut">+ {data.length - 40} more payees</div>}
    </div>
  );
}

function TransferBanners({ onChange, tick }: { onChange: () => void; tick: number }) {
  const { data } = useAsync(() => get("/transfers/suggestions"), [tick]);
  const [err, setErr] = useState<string | null>(null);
  if (!data || data.length === 0) return null;
  async function act(path: string, s: any) {
    try { await post(path, { a_id: s.a.id, b_id: s.b.id }); onChange(); } catch (e: any) { setErr(e.message); }
  }
  return (
    <>
      <ErrorBox error={err} />
      {data.slice(0, 5).map((s: any) => (
        <div className="banner" key={`${s.a.id}-${s.b.id}`}>
          <b>{s.kind === "already_recorded" ? "Other side of a transfer:" : "Possible transfer:"}</b>
          <span>{s.a.account} <span className={amountClass(s.a.amount)}>{inr(s.a.amount, { sign: true })}</span> on {fdate(s.a.date)} ↔ {s.b.account} <span className={amountClass(s.b.amount)}>{inr(s.b.amount, { sign: true })}</span> on {fdate(s.b.date)}</span>
          <span className="small mut">{s.reasons.join(" · ")}</span>
          <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
            <button className="btn sm" onClick={() => act("/transfers/reject", s)}>Not a transfer</button>
            <button className="btn sm pri" onClick={() => act("/transfers/confirm", s)}>Confirm transfer</button>
          </span>
        </div>
      ))}
      {data.length > 5 && <div className="small mut" style={{ marginBottom: 10 }}>+ {data.length - 5} more possible transfers</div>}
    </>
  );
}
