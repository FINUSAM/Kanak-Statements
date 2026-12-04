import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { del, get, notifyChanged, patch, post, Txn } from "../api";
import { AccountMultiSelect, AccountSelect, Drawer, ErrorBox, StatusPill, useAccounts, useAsync, useFitToWindow } from "../components/common";
import { ManualEntry, sides, SplitEditor } from "../components/LinesEditor";
import { amountClass, fdate, inr } from "../format";
import { DateRange, monthRange } from "../components/DateRange";

const TABS: [string, string][] = [["", "All"], ["review", "To review"], ["split", "Splits"], ["transfer", "Transfers"]];
const PAGE = 100;

/** Filters live in the address bar, so a filtered view can be bookmarked or opened from another page. */
const FILTER_KEYS = ["account", "xaccount", "category", "month", "from", "to", "dir", "min", "max", "q", "batch"];

const amountArg = (v: string) => (v.replace(/[,₹\s+\-−]/g, "") || null);

export default function Transactions() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const accountIds = (params.get("account") ?? "").split(",").filter(Boolean).map(Number);
  const leftOut = (params.get("xaccount") ?? "").split(",").filter(Boolean).map(Number);  // "all accounts except these"
  const [exclude, setExclude] = useState(leftOut.length > 0);
  useEffect(() => { if (leftOut.length) setExclude(true); }, [leftOut.length]);
  const category = params.get("category");
  // an older link may say ?month=2026-10: that's just the 1st to the 31st
  const month = params.get("month") ?? "";
  const [from, to] = params.get("from") || params.get("to") ? [params.get("from") ?? "", params.get("to") ?? ""]
    : month ? monthRange(month) : ["", ""];
  const dir = params.get("dir") ?? "";
  const batch = params.get("batch");
  const [q, setQ] = useState(params.get("q") ?? "");
  const [min, setMin] = useState(params.get("min") ?? "");
  const [max, setMax] = useState(params.get("max") ?? "");
  const [items, setItems] = useState<Txn[]>([]);
  const [total, setTotal] = useState(0);
  const [sums, setSums] = useState<{ in: number; out: number }>({ in: 0, out: 0 });
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<Txn | null>(null);
  const [manual, setManual] = useState(false);
  const [tick, setTick] = useState(0);
  const accounts = useAccounts();
  const kindOf = (id: number) => accounts.find((a) => a.id === id)?.kind;
  const account = accountIds.length === 1 ? String(accountIds[0]) : null;

  const setParam = (k: string, v: string | null) => setMany({ [k]: v });
  function setMany(kv: Record<string, string | null>) {
    const p = new URLSearchParams(params);
    for (const [k, v] of Object.entries(kv)) v ? p.set(k, v) : p.delete(k);
    setParams(p);
  }
  function setRange(f: string | null, t: string | null) {
    if (f && t && f > t) [f, t] = [t, f];  // picked the wrong way round: still the same dates
    setMany({ month: null, from: f, to: t });
  }
  const filtered = FILTER_KEYS.some((k) => params.get(k));
  function clearAll() {
    const p = new URLSearchParams(params);
    FILTER_KEYS.forEach((k) => p.delete(k));
    setExclude(false);
    setParams(p);
  }

  function query(offset: number, limit = PAGE) {
    const p = filterArgs();
    p.set("limit", String(limit));
    p.set("offset", String(offset));
    return get<{ total: number; money_in: number; money_out: number; items: Txn[] }>(`/transactions?${p}`);
  }
  function filterArgs() {
    const p = new URLSearchParams();
    if (status) p.set("status", status);
    if (accountIds.length) p.set("accounts", accountIds.join(","));
    if (leftOut.length) p.set("exclude_accounts", leftOut.join(","));
    if (category) p.set("categories", category);
    if (from) p.set("date_from", from);
    if (to) p.set("date_to", to);
    if (dir) p.set("direction", dir);
    if (params.get("min")) p.set("min_amount", params.get("min")!);
    if (params.get("max")) p.set("max_amount", params.get("max")!);
    if (batch) p.set("batch_id", batch);
    if (params.get("q")) p.set("q", params.get("q")!);
    if (sort !== "date") p.set("sort", sort);
    if (order) p.set("order", order);
    return p;
  }

  // ?sort=payee&order=asc. Click a heading to sort by it; click it again to turn the order round.
  const sort = params.get("sort") ?? "date";
  const order = params.get("order") as "asc" | "desc" | null;
  const startsDesc = (col: string) => col === "date" || col === "amount";  // newest / largest first, names A to Z
  const isDesc = order ? order === "desc" : startsDesc(sort);
  function sortBy(col: string) {
    const desc = col === sort ? !isDesc : startsDesc(col);
    lastTick.current = null;  // a Shift-click range would mean different rows now
    setMany({ sort: col === "date" ? null : col, order: desc === startsDesc(col) ? null : desc ? "desc" : "asc" });
  }
  const Th = ({ col, label, num }: { col: string; label: string; num?: boolean }) => (
    <th className={`sortable${num ? " num" : ""}${sort === col ? " on" : ""}`} onClick={() => sortBy(col)}
      aria-sort={sort === col ? (isDesc ? "descending" : "ascending") : "none"}
      title={sort === col ? "Click to turn the order round" : `Sort by ${label.toLowerCase()}`}>
      {label}<span className="arrow">{sort === col ? (isDesc ? "▼" : "▲") : "▲"}</span>
    </th>
  );

  // Ticked rows, for categorizing many at once. A different filter or tab starts a fresh selection.
  const [sel, setSel] = useState<Set<number>>(new Set());
  const lastTick = useRef<number | null>(null);
  const filterKey = [...FILTER_KEYS, "status"].map((k) => params.get(k) ?? "").join("|");
  useEffect(() => { setSel(new Set()); lastTick.current = null; }, [filterKey]);
  const allShown = items.length > 0 && items.every((t) => sel.has(t.id));
  function tickRow(i: number, range: boolean) {
    const on = !sel.has(items[i].id);
    const [a, b] = range && lastTick.current !== null && lastTick.current < items.length
      ? [Math.min(lastTick.current, i), Math.max(lastTick.current, i)] : [i, i];
    const next = new Set(sel);
    for (let k = a; k <= b; k++) on ? next.add(items[k].id) : next.delete(items[k].id);
    lastTick.current = i;
    setSel(next);
  }
  async function selectAllMatching() {
    const p = filterArgs();
    p.set("ids_only", "true");
    try { setSel(new Set((await get<{ ids: number[] }>(`/transactions?${p}`)).ids)); } catch (e: any) { setError(e.message); }
  }

  // After an edit the list reloads as many rows as you had loaded ("Load more"), so the place you were
  // working in stays put. A different filter starts again from the first page.
  const loaded = useRef(PAGE);
  const lastFilter = useRef<string | null>(null);
  useEffect(() => {
    const key = params.toString();
    const want = key === lastFilter.current ? Math.max(PAGE, loaded.current) : PAGE;
    lastFilter.current = key;
    let alive = true;
    (async () => {
      const first = await query(0, Math.min(want, 500));  // the server sends at most 500 at a time
      let rows = first.items;
      while (rows.length < want && rows.length < first.total) {
        const r = await query(rows.length, Math.min(want - rows.length, 500));
        if (!r.items.length) break;
        rows = [...rows, ...r.items];
      }
      if (!alive) return;
      loaded.current = rows.length;
      setItems(rows); setTotal(first.total); setSums({ in: first.money_in, out: first.money_out }); setError(null);
    })().catch((e) => alive && setError(e.message));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params, tick]);
  // the boxes follow the address bar (back button, Clear all)
  useEffect(() => { setQ(params.get("q") ?? ""); setMin(params.get("min") ?? ""); setMax(params.get("max") ?? ""); }, [params]);
  // ?txn=123 opens that transaction, e.g. from a person's ledger on the People page
  const txnParam = params.get("txn");
  useEffect(() => {
    if (txnParam) get<Txn>(`/transactions/${txnParam}`).then(setOpen).catch((e) => setError(e.message));
  }, [txnParam]);
  const closeOpen = () => { setOpen(null); if (txnParam) setParam("txn", null); };

  const refresh = () => { setTick((t) => t + 1); notifyChanged(); };
  useEffect(() => {  // an undo changed the data: reload, and close a drawer that may be stale
    const on = () => { setTick((t) => t + 1); setOpen(null); };
    window.addEventListener("kanak:reload", on);
    return () => window.removeEventListener("kanak:reload", on);
  }, []);
  const tableRef = useFitToWindow<HTMLDivElement>(status);
  const more = () => query(items.length).then((r) => { const rows = [...items, ...r.items]; loaded.current = rows.length; setItems(rows); });

  async function quickSet(t: Txn, accountId: number | null) {
    if (!accountId) return;
    try { await post("/transactions/categorize", { ids: [t.id], account_id: accountId }); refresh(); } catch (e: any) { setError(e.message); }
  }

  return (
    <>
      <div className="head">
        <div><h1>Transactions</h1>
          <p className="sums"><span>{total} transaction{total === 1 ? "" : "s"}{batch ? ` from import #${batch}` : ""}</span>
            {total > 0 && <><span>In <b className="pos">{inr(sums.in)}</b></span><span>Out <b className="neg">{inr(sums.out)}</b></span>
              {accountIds.length > 0 && <span>Net <b className={amountClass(sums.in + sums.out)}>{inr(sums.in + sums.out, { sign: true })}</b></span>}</>}</p></div>
        <div className="act"><button className="btn" onClick={() => setManual(true)}>+ Manual entry</button></div>
      </div>
      <div className="row" style={{ marginBottom: 8 }}>
        <div className="tabs">{TABS.map(([v, l]) => <button key={v} className={status === v ? "on" : ""} onClick={() => setParam("status", v || null)}>{l}</button>)}</div>
        <input value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && setParam("q", q || null)}
          onBlur={() => q !== (params.get("q") ?? "") && setParam("q", q || null)}
          placeholder="Search payee, description, amount… (Enter)" style={{ flex: 1, minWidth: 200 }} />
      </div>
      <div className="filters">
        <AccountMultiSelect value={exclude ? leftOut : accountIds} exclude={exclude} style={{ width: 230 }}
          onChange={(ids) => setMany({ [exclude ? "xaccount" : "account"]: ids.length ? ids.join(",") : null, [exclude ? "account" : "xaccount"]: null })}
          onExcludeChange={(x) => {  // keep what was ticked, now meaning the other thing
            const ids = (exclude ? leftOut : accountIds).join(",") || null;
            setExclude(x);
            setMany({ account: x ? null : ids, xaccount: x ? ids : null });
          }} />
        <DateRange from={from} to={to} onChange={setRange} />
        <select value={dir} onChange={(e) => setParam("dir", e.target.value || null)} title="Money in or out of the chosen accounts">
          <option value="">In &amp; out</option><option value="in">Money in</option><option value="out">Money out</option>
        </select>
        <input className="num-in" inputMode="decimal" value={min} onChange={(e) => setMin(e.target.value)} placeholder="Min ₹"
          onKeyDown={(e) => e.key === "Enter" && setParam("min", amountArg(min))} onBlur={() => amountArg(min) !== params.get("min") && setParam("min", amountArg(min))} title="Smallest amount, either way round" />
        <span className="mut">–</span>
        <input className="num-in" inputMode="decimal" value={max} onChange={(e) => setMax(e.target.value)} placeholder="Max ₹"
          onKeyDown={(e) => e.key === "Enter" && setParam("max", amountArg(max))} onBlur={() => amountArg(max) !== params.get("max") && setParam("max", amountArg(max))} title="Largest amount, either way round" />
        {category && <span className="pill">Category: {accounts.find((a) => a.id === Number(category))?.name ?? category}
          <button className="pill-x" onClick={() => setParam("category", null)} title="Remove">×</button></span>}
        {accountIds.length === 1 && <Link className="btn sm" to={`/ledger?account=${accountIds[0]}${from ? `&from=${from}` : ""}${to ? `&to=${to}` : ""}`}
          title="Opening, running and closing balance of this account">Ledger →</Link>}
        {filtered && <button className="btn sm" onClick={clearAll}>Clear all ×</button>}
      </div>
      <ErrorBox error={error} />
      <TransferBanners onChange={refresh} tick={tick} />
      {sel.size > 0 && <BulkBar ids={sel} items={items} total={total} allShown={allShown} onSelectAll={selectAllMatching}
        onClear={() => setSel(new Set())} onDone={() => { setSel(new Set()); refresh(); }} />}

      <div className="grid" style={{ gridTemplateColumns: status === "review" ? "360px 1fr" : "1fr", alignItems: "start" }}>
        {status === "review" && <ReviewGroups onChange={refresh} tick={tick} />}
        <div className="card fit-scroll" style={{ padding: "0 6px 6px" }} ref={tableRef}>
          {items.length === 0 ? <div className="empty">Nothing here.</div> : (
            <table className="sticky-head">
              <thead><tr><th className="pick">
                <input type="checkbox" checked={allShown} title={allShown ? "Untick all" : "Tick every row shown"}
                  ref={(el) => { if (el) el.indeterminate = sel.size > 0 && !allShown; }}
                  onChange={() => { setSel(allShown ? new Set() : new Set(items.map((t) => t.id))); lastTick.current = null; }} />
              </th><Th col="date" label="Date" /><Th col="account" label="Account" /><Th col="payee" label="Payee" />
                <Th col="category" label="Category" /><Th col="amount" label="Amount" num /></tr></thead>
              <tbody>
                {items.map((t, i) => {
                  const view = t.seen_from;
                  // A manual entry has no statement account: show it from the account the money left (or came into)
                  const own = !view && t.is_manual ? sides(t.lines, kindOf) : null;
                  // From the filtered account's side, the "category" is everything else: where the money came from
                  const counters = view ? t.lines.filter((l) => !(view.account_ids ?? [view.account_id]).includes(l.account_id))
                    : own ? own.rest : t.lines.filter((l) => !l.is_source);
                  const open_ = !view && (t.status === "uncategorized" || t.status === "transfer_pending");
                  const amount = view ? view.amount : own?.main ? own.main.amount : t.amount;
                  return (
                    <tr key={t.id} className={`click${sel.has(t.id) ? " picked" : ""}`} onClick={() => setOpen(t)}>
                      <td className="pick" title="Tick (Shift-click ticks every row in between)"
                        onClick={(e) => { e.stopPropagation(); tickRow(i, e.shiftKey); }}>
                        <input type="checkbox" checked={sel.has(t.id)} readOnly tabIndex={-1} />
                      </td>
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

      {open && <TxnDrawer key={open.id} txn={open} onClose={closeOpen} onChanged={() => { closeOpen(); refresh(); }}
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

/** Shown while rows are ticked: put them all in one category (or transfer them to one account) at once. */
function BulkBar({ ids, items, total, allShown, onSelectAll, onClear, onDone }: {
  ids: Set<number>; items: Txn[]; total: number; allShown: boolean;
  onSelectAll: () => void; onClear: () => void; onDone: () => void;
}) {
  const [acc, setAcc] = useState<number | null>(null);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [skipped, setSkipped] = useState(0);
  const n = ids.size;
  // what the server will leave alone (a manual entry has no statement side, a matched transfer is already
  // done) and how many splits would be flattened, counted over every ticked row, loaded on the page or not
  const [check, setCheck] = useState<{ left_alone: number; splits: number } | null>(null);
  useEffect(() => {
    let alive = true;
    const t = window.setTimeout(() => post<{ left_alone: number; splits: number }>("/transactions/categorize/preview", { ids: [...ids] })
      .then((r) => alive && setCheck(r)).catch(() => {}), 250);
    return () => { alive = false; window.clearTimeout(t); };
  }, [ids]);
  const leftAlone = check?.left_alone ?? 0, splits = check?.splits ?? 0;
  const hidden = n - items.filter((t) => ids.has(t.id)).length;  // ticked with "tick all" but not loaded on the page

  async function apply() {
    if (!acc) return;
    setBusy(true); setErr(null);
    try {
      const r = await post<{ updated: number; skipped: number }>("/transactions/categorize", { ids: [...ids], account_id: acc, remember });
      if (r.skipped) { setSkipped(r.skipped); window.setTimeout(onDone, 2500); } else onDone();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="banner bulk">
      <b>{n} ticked</b>
      {allShown && total > n && <button className="linkish" onClick={onSelectAll}>Tick all {total} that match the filters</button>}
      <span className="mut">Categorize as</span>
      <AccountSelect value={acc} onChange={setAcc} placeholder="Choose category or account…" style={{ width: 260 }} />
      <label className="small" title="Adds a rule for each payee, so their future rows are categorized the same way">
        <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Also make a rule for each payee</label>
      <button className="btn pri sm" disabled={!acc || busy} onClick={apply}>{busy ? "Saving…" : `Categorize ${n}`}</button>
      <button className="btn sm" onClick={onClear}>Untick all</button>
      {(splits > 0 || leftAlone > 0 || hidden > 0 || skipped > 0 || err) && <div className="small" style={{ flexBasis: "100%" }}>
        {skipped > 0 ? <span>Done. {skipped} left as they were (manual entries, matched transfers, or already in that account).</span> : <>
          {splits > 0 && <span>{splits} {splits === 1 ? "is a split" : "are splits"} and will become a single category. </span>}
          {leftAlone > 0 && <span className="mut">{leftAlone} manual entr{leftAlone === 1 ? "y" : "ies"} or matched transfer{leftAlone === 1 ? "" : "s"} will be left as they are. </span>}
          {hidden > 0 && <span className="mut">{hidden} of them {hidden === 1 ? "is" : "are"} further down the list. </span>}
        </>}
        {err && <span className="neg">{err}</span>}
      </div>}
    </div>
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
      ) : txn.opening_for ? (
        <p className="small">This is the opening balance of <b>{txn.lines.find((l) => l.account_id === txn.opening_for)?.account}</b>:
          what it held (or owed) before your records of it begin, against Equity › Opening balances. Change it in that
          account's settings on the <Link to="/accounts">Accounts</Link> page, or from its first statement.</p>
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

/** How sure Kanak is that two rows are one transfer, and what it based that on. */
const LEVELS: Record<string, [string, string]> = {
  likely: ["Likely transfer", "Something besides the amount points to a transfer, and nothing against it"],
  check: ["Check", "Only the amount and date match, or the clues disagree: look at both rows before confirming"],
  unlikely: ["Unlikely", "The clues point away from a transfer, e.g. two different people"],
};

function TransferBanners({ onChange, tick }: { onChange: () => void; tick: number }) {
  const { data } = useAsync(() => get("/transfers/suggestions"), [tick]);
  const [err, setErr] = useState<string | null>(null);
  const [showUnlikely, setShowUnlikely] = useState(false);
  if (!data || data.length === 0) return null;
  async function act(path: string, s: any) {
    try { await post(path, { a_id: s.a.id, b_id: s.b.id }); onChange(); } catch (e: any) { setErr(e.message); }
  }
  const main = data.filter((s: any) => s.level !== "unlikely");
  const unlikely = data.filter((s: any) => s.level === "unlikely");
  const side = (t: any) => <>{t.account} <span className={amountClass(t.amount)}>{inr(t.amount, { sign: true })}</span> on {fdate(t.date)}{t.payee && <span className="mut"> · {t.payee}</span>}</>;
  const banner = (s: any) => {
    const [label, help] = LEVELS[s.level ?? "check"];
    const evidence = s.reasons.slice(s.kind === "pair" ? 1 : 0);  // the first pair reason is just "same amount"
    return (
      <div className={`banner xfer ${s.level ?? "check"}`} key={`${s.a.id}-${s.b.id}`}>
        <span className="xfer-badge" title={help}>{label}</span>
        <span>{side(s.a)} ↔ {side(s.b)}</span>
        <span className="xfer-why small">
          {s.kind === "pair" && <span className="mut">{s.reasons[0]}</span>}
          {evidence.map((r: string) => <span key={r} className="for">✓ {r}</span>)}
          {(s.against ?? []).map((r: string) => <span key={r} className="against">✗ {r}</span>)}
          {s.kind === "pair" && evidence.length === 0 && !(s.against ?? []).length && <span className="mut">Nothing else links them</span>}
        </span>
        <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
          <button className="btn sm" onClick={() => act("/transfers/reject", s)}>Not a transfer</button>
          <button className={`btn sm${s.level === "likely" ? " pri" : ""}`} onClick={() => act("/transfers/confirm", s)}>Confirm transfer</button>
        </span>
      </div>
    );
  };
  return (
    <>
      <ErrorBox error={err} />
      {main.slice(0, 5).map(banner)}
      {(main.length > 5 || unlikely.length > 0) && <div className="small mut" style={{ marginBottom: 10 }}>
        {main.length > 5 && <>+ {main.length - 5} more possible transfers. </>}
        {unlikely.length > 0 && <button className="linkish" onClick={() => setShowUnlikely(!showUnlikely)}>
          {showUnlikely ? "Hide" : "Show"} {unlikely.length} unlikely match{unlikely.length === 1 ? "" : "es"}</button>}
      </div>}
      {showUnlikely && unlikely.map(banner)}
    </>
  );
}
