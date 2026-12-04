import { useMemo, useState } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { AccountNode, del, get, invalidateAccounts, patch, RootType } from "../api";
import { AccountSelect, ErrorBox, Modal, useAsync } from "../components/common";
import { CreateAccountModal } from "../components/CreateAccount";
import { inr, monthOptions, rupees, toPaise } from "../format";

const STORE = "kanak.accounts.view";

function loadView(): { closed: number[] | null; quiet: boolean } {
  try {
    const v = JSON.parse(localStorage.getItem(STORE) ?? "null");
    if (v && typeof v === "object") return { closed: Array.isArray(v.closed) ? v.closed : null, quiet: v.quiet !== false };
  } catch { /* private window or blocked storage: use the defaults */ }
  return { closed: null, quiet: true };
}

function saveView(closed: Set<number>, quiet: boolean) {
  try { localStorage.setItem(STORE, JSON.stringify({ closed: [...closed], quiet })); } catch { /* not saved, still works */ }
}

const leaves = (n: AccountNode): number => (n.is_group ? n.children.reduce((s, c) => s + leaves(c), 0) : 1);
/** Nothing in it, nothing this month and no statements: hidden while "Hide unused" is on. */
const quietLeaf = (n: AccountNode) => !n.is_group && !n.balance && !n.activity && !n.imported_to;

/** The two reports, each its own page: the balance sheet, and a month's spending and income. */
export type ReportView = "sheet" | "flow";
const VIEWS: [ReportView, string, string][] = [["sheet", "/reports", "What you have & owe"], ["flow", "/reports/spent-earned", "Spent & earned"]];

export default function Reports({ view }: { view: ReportView }) {
  const months = monthOptions();
  const [month, setMonth] = useState(months[0].value);
  const [archived, setArchived] = useState(false);
  const { data: tree, error, reload } = useAsync(() => get<AccountNode[]>(`/accounts?month=${month}&include_archived=${archived}`), [month, archived]);
  const saved = useMemo(loadView, []);
  const [closed, setClosed] = useState<Set<number> | null>(saved.closed ? new Set(saved.closed) : null);
  const [quiet, setQuiet] = useState(saved.quiet);
  const [q, setQ] = useState("");
  const [help, setHelp] = useState(false);
  const [creating, setCreating] = useState<{ parent: number } | null>(null);
  const [editing, setEditing] = useState<AccountNode | null>(null);
  const navigate = useNavigate();
  const txnsOf = (id: number) => `/transactions?account=${id}`;  // all time: the balance column is all time too
  const monthLabel = months.find((m) => m.value === month)?.label ?? month;

  // First visit: big groups (People, the larger expense groups) start folded so the page fits on screen
  const shut = useMemo(() => {
    if (closed) return closed;
    const s = new Set<number>();
    const walk = (ns: AccountNode[], depth: number) => ns.forEach((n) => {
      if (n.is_group && depth > 0 && leaves(n) > 8) s.add(n.id);
      if (n.is_group) walk(n.children, depth + 1);
    });
    if (tree) walk(tree, 0);
    return s;
  }, [closed, tree]);
  const setShut = (s: Set<number>) => { setClosed(s); saveView(s, quiet); };
  const toggleQuiet = (v: boolean) => { setQuiet(v); saveView(shut, v); };

  const refresh = () => { invalidateAccounts(); reload(); };
  const toggle = (id: number) => { const n = new Set(shut); n.has(id) ? n.delete(id) : n.add(id); setShut(n); };

  const needle = q.trim().toLowerCase();
  const matches = (n: AccountNode): boolean => (n.is_group ? n.children.some(matches) : n.name.toLowerCase().includes(needle));
  const shown = (n: AccountNode): boolean =>
    needle ? matches(n) : n.parent_id === null || (n.is_group ? n.children.length === 0 || n.children.some(shown) : !(quiet && quietLeaf(n)));
  // the root types this page shows (the other page has the rest)
  const onPage = (n: AccountNode) => (view === "sheet") === ["asset", "liability", "equity"].includes(n.root_type);
  const pageRoots = tree?.filter(onPage) ?? [];
  let hidden = 0;
  const countHidden = (ns: AccountNode[]) => ns.forEach((n) => { if (n.is_group) countHidden(n.children); else if (quietLeaf(n)) hidden++; });
  countHidden(pageRoots);
  let found = 0;

  /** Rows of one side. `flip` shows what you owe and what you earned as positive (the right-hand side). */
  const rowsOf = (roots: AccountNode[], mode: "sheet" | "flow", flip: boolean) => {
    const rows: JSX.Element[] = [];
    const sign = (v: number, n: AccountNode) => (flip && n.root_type === "liability" ? -v : v);
    const walk = (nodes: AccountNode[], depth: number) => {
      for (const n of nodes) {
        if (!shown(n)) continue;
        const isClosed = !needle && shut.has(n.id);
        const cls = n.parent_id === null ? "root grp" : n.is_group ? "grp" : "click";
        const count = n.is_group ? leaves(n) : 0;
        if (!n.is_group) found++;
        rows.push(
          <tr key={n.id} className={cls} title={n.is_group ? undefined : "Show this account's transactions"}
            onClick={() => (n.is_group ? toggle(n.id) : navigate(txnsOf(n.id)))}>
            <td className="name-cell" style={{ paddingLeft: 8 + depth * 16 }}>
              <span className={`car${isClosed ? " closed" : ""}`}>{n.is_group ? "▾" : ""}</span>
              {n.is_group ? n.name : <Link to={txnsOf(n.id)} onClick={(e) => e.stopPropagation()} style={{ color: "inherit" }}>{n.name}</Link>}
              {n.last4 && <span className="mut"> ••{n.last4}</span>}
              {n.archived && <span className="pill" style={{ marginLeft: 6 }}>archived</span>}
              {n.is_group && count === 0 && <span className="mut small"> (empty)</span>}
              {n.is_group && isClosed && count > 0 && <span className="mut small" style={{ fontWeight: 400 }}> · {count}</span>}
              {/* shown on hover over the end of the name, so they never need a column of their own */}
              <span className="rowact" onClick={(e) => e.stopPropagation()}>
                <Link className="btn sm" to={`/ledger?account=${n.id}`} title="Opening, running and closing balance">Ledger</Link>
                {n.is_group && <button className="btn sm" title="Add a group or account inside" onClick={() => setCreating({ parent: n.id })}>+</button>}
                {!n.system && <button className="btn sm" title="Edit" onClick={() => setEditing(n)}>✎</button>}
              </span>
            </td>
            {mode === "sheet" && <td className="num mut">{n.activity ? inr(sign(n.activity, n)) : "—"}</td>}
            <td className="num">{mode === "flow" ? amt(n.activity) : <Balance n={n} value={sign(n.balance, n)} />}</td>
          </tr>,
        );
        if (n.is_group && !isClosed) walk(n.children, depth + 1);
      }
    };
    walk(roots, 0);
    return rows;
  };

  const root = (t: RootType) => tree?.filter((n) => n.root_type === t) ?? [];
  const total = (t: RootType) => root(t).reduce((s, n) => s + n.balance, 0);
  const flow = (t: RootType) => root(t).reduce((s, n) => s + n.activity, 0);
  // Assets = what you owe + equity + what you've earned minus spent so far (income and expenses aren't closed
  // into equity). Opening balances are entries against Equity › Opening balances, so equity includes them.
  const assets = total("asset"), owed = -total("liability"), equity = total("equity");
  const result = total("income") - total("expense");
  const earned = flow("income"), spent = flow("expense");

  const subGroups = (ns: AccountNode[], depth = 0): number[] =>
    ns.flatMap((n) => (n.is_group ? [...(depth > 0 ? [n.id] : []), ...subGroups(n.children, depth + 1)] : []));
  const head = (mode: "sheet" | "flow") => (
    <thead><tr><th>Account</th>{mode === "sheet" && <th className="num">{monthLabel.split(" ")[0]}</th>}
      <th className="num">{mode === "sheet" ? "Balance" : monthLabel}</th></tr></thead>
  );
  // Both tables of a side share these widths, so the total at the bottom lines up with the rows above
  const cols = (mode: "sheet" | "flow") => (
    <colgroup><col />{mode === "sheet" && <col style={{ width: 120 }} />}<col style={{ width: mode === "sheet" ? 190 : 150 }} /></colgroup>
  );
  const foot = (label: string, value: number, mode: "sheet" | "flow") => (
    <table className="side-total">{cols(mode)}<tbody><tr><td>{label}</td>{mode === "sheet" && <td />}<td className="num">{inr(value)}</td></tr></tbody></table>
  );
  // The two sides of a row are the same height, with each total at the bottom, like a balance sheet
  const side = (title: string, roots: AccountNode[], mode: "sheet" | "flow", flip: boolean, footer: JSX.Element, extra?: JSX.Element) => (
    <div className="card tree compact side-panel">
      <h2>{title}</h2>
      <table>{cols(mode)}{head(mode)}<tbody>{rowsOf(roots, mode, flip)}{extra}</tbody></table>
      <div style={{ flex: 1 }} />
      {footer}
    </div>
  );

  return (
    <>
      <div className="head">
        <div><h1>Reports</h1><p>{view === "sheet" ? "What you have and what you owe, as of today" : `What you spent and earned in ${monthLabel}`} · <a href="#" onClick={(e) => { e.preventDefault(); setHelp(!help); }}>{help ? "hide help" : "how this works"}</a></p></div>
        <div className="act">
          <button className="btn pri" onClick={() => setCreating({ parent: pageRoots[0]?.children?.[0]?.id ?? pageRoots[0]?.id ?? 0 })}>+ New group / account</button>
        </div>
      </div>
      <div className="tabs" style={{ marginBottom: 12 }}>
        {VIEWS.map(([v, to, label]) => <NavLink key={v} to={to} end className={view === v ? "on" : ""}>{label}</NavLink>)}
      </div>
      {help && (
        <div className="card small" style={{ marginBottom: 12 }}>
          <ul style={{ paddingLeft: 18, margin: 0 }}>
            {view === "sheet"
              ? <li><b>Left:</b> what you have (assets, including what people owe you). <b>Right:</b> what you owe, your opening equity, and what you've earned minus spent so far. Both sides add up to the same total. The month column shows each account's change in that month.</li>
              : <li><b>Left:</b> what you spent in the month, by category. <b>Right:</b> what you earned. Pick another month above.</li>}
            <li><b>Groups</b> nest to any depth. <b>Accounts</b> are the leaves transactions post to. The 5 top-level types are fixed.</li>
            <li><b>People</b>: a <span className="pos">positive</span> balance means they owe you, <span className="neg">negative</span> means you owe them.</li>
            <li>Accounts with transactions can be <b>archived</b>, not deleted. Moving an account to another group keeps its history.</li>
            <li>Set <b>last 4 digits</b> on bank and card accounts so imports can check the file belongs to them.</li>
          </ul>
        </div>
      )}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 12 }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find an account…" style={{ flex: 1, minWidth: 180, maxWidth: 320 }} />
        <select value={month} onChange={(e) => setMonth(e.target.value)} title={view === "sheet" ? "Month for the change column" : "Month to show"}>
          {months.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
        <label className="small"><input type="checkbox" checked={quiet} onChange={(e) => toggleQuiet(e.target.checked)} /> Hide unused{quiet && hidden ? ` (${hidden})` : ""}</label>
        <label className="small"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived</label>
        <span style={{ flex: 1 }} />
        <button className="btn sm" onClick={() => setShut(new Set([...shut, ...subGroups(pageRoots)]))}>Collapse all</button>
        <button className="btn sm" onClick={() => { const keep = new Set(shut); subGroups(pageRoots).forEach((id) => keep.delete(id)); setShut(keep); }}>Expand all</button>
      </div>
      <ErrorBox error={error} />
      {tree && (
        <>
          {view === "sheet" ? (
          <div className="grid two sheet">
            {side("What you have", root("asset"), "sheet", false, foot("Total", assets, "sheet"))}
            {side("What you owe & equity", [...root("liability"), ...root("equity")], "sheet", true, foot("Total", owed + equity + result, "sheet"),
              needle ? undefined : (
                <>
                  <tr className="root" title="Income minus expenses since your records begin">
                    <td style={{ paddingLeft: 8 }}><span className="car" />Earned − spent so far</td><td className="num mut">{earned - spent ? inr(earned - spent) : "—"}</td>
                    <td className={`num ${result < 0 ? "neg" : ""}`}>{inr(result)}</td>
                  </tr>
                </>))}
          </div>
          ) : (
          <div className="grid two sheet">
            {side(`Spent · ${monthLabel}`, root("expense"), "flow", false, foot("Total spent", spent, "flow"))}
            {side(`Earned · ${monthLabel}`, root("income"), "flow", false, foot("Total earned", earned, "flow"))}
          </div>
          )}
          {needle && found === 0 && <div className="empty">No account matches “{q}”.</div>}
        </>
      )}
      {creating && <CreateAccountModal parentId={creating.parent} onClose={() => setCreating(null)} onDone={() => { setCreating(null); refresh(); }} />}
      {editing && <EditModal node={editing} onClose={() => setEditing(null)} onDone={() => { setEditing(null); refresh(); }} />}
    </>
  );
}

function amt(v: number) {
  return v ? inr(v) : <span className="mut">—</span>;
}

function Balance({ n, value }: { n: AccountNode; value: number }) {
  if (n.kind === "person" && !n.is_group) {
    if (value > 0) return <><span className="pill g">owes you</span> <span className="pos">{inr(value)}</span></>;
    if (value < 0) return <><span className="pill r">you owe</span> <span className="neg">{inr(value)}</span></>;
  }
  return value ? <span className={value < 0 ? "neg" : ""}>{inr(value)}</span> : <span className="mut">—</span>;
}

function EditModal({ node, onClose, onDone }: { node: AccountNode; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(node.name);
  const [parent, setParent] = useState<number | null>(node.parent_id);
  const [last4, setLast4] = useState(node.last4 ?? "");
  const [opening, setOpening] = useState(node.opening_balance ? rupees(node.opening_balance) : "");
  const [openingDate, setOpeningDate] = useState(node.opening_date ?? "");
  const [error, setError] = useState<string | null>(null);
  const statementLike = ["bank", "credit_card", "wallet", "loan", "cash"].includes(node.kind);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try { await fn(); onDone(); } catch (e: any) { setError(e.message); }
  }
  return (
    <Modal title={`Edit ${node.name}`} onClose={onClose}>
      <div className="f"><label>Name</label><input value={name} onChange={(e) => setName(e.target.value)} /></div>
      <div className="f"><label>Inside group</label>
        <AccountSelect value={parent} onChange={setParent} filter={(a) => a.is_group && a.root_type === node.root_type && a.id !== node.id} placeholder="Choose a group…" />
      </div>
      {statementLike && (
        <div className="row">
          <div className="f" style={{ flex: 1 }}><label>Last 4 digits</label><input value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, "").slice(-4))} /></div>
          <div className="f" style={{ flex: 1 }}><label>Opening balance ₹</label><input value={opening} onChange={(e) => setOpening(e.target.value)} /></div>
          <div className="f" style={{ flex: 1 }}><label>As of</label><input type="date" value={openingDate} onChange={(e) => setOpeningDate(e.target.value)} /></div>
        </div>
      )}
      {node.has_file_password && (
        <div className="row small" style={{ marginBottom: 12 }}>
          <span>🔒 A statement password is saved for this account (encrypted).</span>
          <span className="spacer" />
          <button className="btn sm" onClick={() => run(async () => { await patch(`/accounts/${node.id}`, { forget_file_password: true }); invalidateAccounts(); })}>Forget password</button>
        </div>
      )}
      <ErrorBox error={error} />
      <div className="foot">
        <button className="btn danger" onClick={() => run(() => del(`/accounts/${node.id}`))}>Delete</button>
        <button className="btn" onClick={() => run(() => patch(`/accounts/${node.id}`, { archived: !node.archived }))}>{node.archived ? "Unarchive" : "Archive"}</button>
        <span className="spacer" />
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn pri" onClick={() => run(() => patch(`/accounts/${node.id}`, {
          name, parent_id: parent, last4: statementLike ? last4 : undefined,
          opening_balance: statementLike ? toPaise(opening) ?? 0 : undefined, opening_date: statementLike && openingDate ? openingDate : undefined,
        }))}>Save</button>
      </div>
    </Modal>
  );
}
