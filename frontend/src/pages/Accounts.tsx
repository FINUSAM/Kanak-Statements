import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AccountNode, del, get, invalidateAccounts, patch } from "../api";
import { AccountSelect, ErrorBox, Modal, useAsync } from "../components/common";
import { CreateAccountModal } from "../components/CreateAccount";
import { inr, KIND_LABEL, monthOptions, rupees, toPaise } from "../format";

export default function Accounts() {
  const months = monthOptions();
  const [month, setMonth] = useState(months[0].value);
  const [archived, setArchived] = useState(false);
  const { data: tree, error, reload } = useAsync(() => get<AccountNode[]>(`/accounts?month=${month}&include_archived=${archived}`), [month, archived]);
  const [closed, setClosed] = useState<Set<number>>(new Set());
  const [creating, setCreating] = useState<{ parent: number } | null>(null);
  const [editing, setEditing] = useState<AccountNode | null>(null);
  const navigate = useNavigate();
  const txnsOf = (id: number) => `/transactions?account=${id}`;  // all time: the balance column is all time too

  const refresh = () => { invalidateAccounts(); reload(); };
  const toggle = (id: number) => setClosed((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });

  const rows: JSX.Element[] = [];
  const walk = (nodes: AccountNode[], depth: number) => {
    for (const n of nodes) {
      const isClosed = closed.has(n.id);
      const cls = n.parent_id === null ? "root grp" : n.is_group ? "grp" : "";
      rows.push(
        <tr key={n.id} className={n.is_group ? cls : "click"} title={n.is_group ? undefined : "Show this account's transactions"}
          onClick={() => (n.is_group ? toggle(n.id) : navigate(txnsOf(n.id)))}>
          <td style={{ paddingLeft: 10 + depth * 22 }}>
            <span className={`car${isClosed ? " closed" : ""}`}>{n.is_group ? "▾" : ""}</span>
            {n.is_group ? n.name : <Link to={txnsOf(n.id)} onClick={(e) => e.stopPropagation()} style={{ color: "inherit" }}>{n.name}</Link>}
            {n.last4 && <span className="mut"> ••{n.last4}</span>}
            {n.archived && <span className="pill" style={{ marginLeft: 6 }}>archived</span>}
            {n.is_group && n.children.length === 0 && <span className="mut small"> (empty)</span>}
          </td>
          <td>{n.parent_id === null ? <span className="small mut">fixed type</span> : n.is_group ? <span className="small mut">Group</span> : <span className="pill">{KIND_LABEL[n.kind] ?? n.kind}</span>}</td>
          <td className="num">{n.root_type === "income" || n.root_type === "expense" ? amt(n.activity) : <span className="mut">{n.activity ? amt(n.activity) : "—"}</span>}</td>
          <td className="num">{n.root_type === "income" || n.root_type === "expense" ? <span className="mut">—</span> : <Balance n={n} />}</td>
          <td className="num" onClick={(e) => e.stopPropagation()}>
            <span className="rowact">
              {n.is_group && <button className="btn sm" onClick={() => setCreating({ parent: n.id })}>+ Add</button>}{" "}
              {!(n.system && n.parent_id === null) && !n.system && <button className="btn sm" onClick={() => setEditing(n)}>Edit</button>}
            </span>
          </td>
        </tr>,
      );
      if (n.is_group && !isClosed) walk(n.children, depth + 1);
    }
  };
  if (tree) walk(tree, 0);

  return (
    <>
      <div className="head">
        <div><h1>Accounts</h1><p>Your chart of accounts. The 5 top-level types are fixed; everything under them is yours.</p></div>
        <div className="act">
          <label className="small"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived</label>
          <select value={month} onChange={(e) => setMonth(e.target.value)}>{months.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select>
          <button className="btn" onClick={() => setClosed(new Set(tree?.map((t) => t.id)))}>Collapse all</button>
          <button className="btn" onClick={() => setClosed(new Set())}>Expand all</button>
          <button className="btn pri" onClick={() => setCreating({ parent: tree?.[0]?.children?.[0]?.id ?? tree?.[0]?.id ?? 0 })}>+ New group / account</button>
        </div>
      </div>
      <ErrorBox error={error} />
      <div className="grid two" style={{ gridTemplateColumns: "1fr 300px" }}>
        <div className="card scroll tree" style={{ padding: 6 }}>
          <table>
            <thead><tr><th>Name</th><th>Type</th><th className="num">Activity this month</th><th className="num">Balance</th><th /></tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </div>
        <div className="card small">
          <h2>How this works</h2>
          <ul style={{ paddingLeft: 18, margin: 0 }}>
            <li><b>Groups</b> nest to any depth. <b>Accounts</b> are the leaves transactions post to.</li>
            <li>Banks, cards, wallets and cash are accounts. So are categories (Groceries, Rent) and people.</li>
            <li><b>People</b>: a <span className="pos">positive</span> balance means they owe you, <span className="neg">negative</span> means you owe them.</li>
            <li>Accounts with transactions can be <b>archived</b>, not deleted.</li>
            <li>Moving an account to another group keeps its history.</li>
            <li>Set <b>last 4 digits</b> on bank and card accounts so imports can check the file belongs to them.</li>
          </ul>
        </div>
      </div>
      {creating && <CreateAccountModal parentId={creating.parent} onClose={() => setCreating(null)} onDone={() => { setCreating(null); refresh(); }} />}
      {editing && <EditModal node={editing} onClose={() => setEditing(null)} onDone={() => { setEditing(null); refresh(); }} />}
    </>
  );
}

function amt(v: number) {
  return v ? inr(v) : <span className="mut">—</span>;
}

function Balance({ n }: { n: AccountNode }) {
  if (n.kind === "person" && !n.is_group) {
    if (n.balance > 0) return <><span className="pos">{inr(n.balance)}</span> <span className="pill g">owes you</span></>;
    if (n.balance < 0) return <><span className="neg">{inr(n.balance)}</span> <span className="pill r">you owe</span></>;
  }
  return n.balance ? <span className={n.balance < 0 ? "neg" : ""}>{inr(n.balance)}</span> : <span className="mut">—</span>;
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
