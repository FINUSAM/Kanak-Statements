import { useState } from "react";
import { AccountNode, del, get, invalidateAccounts, patch, post } from "../api";
import { AccountSelect, ErrorBox, Modal, useAccounts, useAsync } from "../components/common";
import { inr, KIND_LABEL, monthOptions, rupees, toPaise } from "../format";

const ROOT_KINDS: Record<string, string[]> = {
  asset: ["bank", "cash", "wallet", "person", "category"],
  liability: ["credit_card", "loan", "category"],
  income: ["category"], expense: ["category"], equity: ["category"],
};

export default function Accounts() {
  const months = monthOptions();
  const [month, setMonth] = useState(months[0].value);
  const [archived, setArchived] = useState(false);
  const { data: tree, error, reload } = useAsync(() => get<AccountNode[]>(`/accounts?month=${month}&include_archived=${archived}`), [month, archived]);
  const [closed, setClosed] = useState<Set<number>>(new Set());
  const [creating, setCreating] = useState<{ parent: number } | null>(null);
  const [editing, setEditing] = useState<AccountNode | null>(null);

  const refresh = () => { invalidateAccounts(); reload(); };
  const toggle = (id: number) => setClosed((c) => { const n = new Set(c); n.has(id) ? n.delete(id) : n.add(id); return n; });

  const rows: JSX.Element[] = [];
  const walk = (nodes: AccountNode[], depth: number) => {
    for (const n of nodes) {
      const isClosed = closed.has(n.id);
      const cls = n.parent_id === null ? "root grp" : n.is_group ? "grp" : "";
      rows.push(
        <tr key={n.id} className={cls} onClick={() => n.is_group && toggle(n.id)}>
          <td style={{ paddingLeft: 10 + depth * 22 }}>
            <span className={`car${isClosed ? " closed" : ""}`}>{n.is_group ? "▾" : ""}</span>
            {n.name}{n.last4 && <span className="mut"> ••{n.last4}</span>}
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
      {creating && <CreateModal parentId={creating.parent} onClose={() => setCreating(null)} onDone={() => { setCreating(null); refresh(); }} />}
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

function CreateModal({ parentId, onClose, onDone }: { parentId: number; onClose: () => void; onDone: () => void }) {
  const accounts = useAccounts();
  const [isGroup, setIsGroup] = useState(false);
  const [name, setName] = useState("");
  const [parent, setParent] = useState<number | null>(parentId || null);
  const [kind, setKind] = useState("");
  const [last4, setLast4] = useState("");
  const [opening, setOpening] = useState("");
  const [openingDate, setOpeningDate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const parentAcc = accounts.find((a) => a.id === parent);
  const kinds = parentAcc ? ROOT_KINDS[parentAcc.root_type] : ["category"];
  const defaultKind = parentAcc?.path.includes("People") ? "person" : parentAcc?.path.includes("Bank") ? "bank"
    : parentAcc?.path.includes("Credit cards") ? "credit_card" : kinds[0];
  const k = kind || defaultKind;

  async function save() {
    setError(null);
    try {
      await post("/accounts", {
        name, parent_id: parent, is_group: isGroup, kind: isGroup ? null : k, last4: last4 || null,
        opening_balance: toPaise(opening) ?? 0, opening_date: openingDate || null,
      });
      onDone();
    } catch (e: any) { setError(e.message); }
  }

  return (
    <Modal title="New group or account" onClose={onClose}>
      <div className="f"><label>What are you creating?</label>
        <div className="tabs"><button className={!isGroup ? "on" : ""} onClick={() => setIsGroup(false)}>Account</button><button className={isGroup ? "on" : ""} onClick={() => setIsGroup(true)}>Group</button></div>
      </div>
      <div className="f"><label>Name</label><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. SBI Savings, Swiggy Instamart, Rahul" /></div>
      <div className="f"><label>Inside group</label>
        <AccountSelect value={parent} onChange={setParent} filter={(a) => a.is_group && !a.archived} placeholder="Choose a group…" accounts={accounts} />
      </div>
      {!isGroup && (
        <>
          <div className="f"><label>Kind</label>
            <select value={k} onChange={(e) => setKind(e.target.value)}>{kinds.map((x) => <option key={x} value={x}>{KIND_LABEL[x]}</option>)}</select>
          </div>
          {["bank", "credit_card", "wallet", "loan"].includes(k) && (
            <div className="row">
              <div className="f" style={{ flex: 1 }}><label>Last 4 digits</label><input value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, "").slice(-4))} placeholder="4821" /></div>
              <div className="f" style={{ flex: 1 }}><label>Opening balance ₹ (optional)</label><input value={opening} onChange={(e) => setOpening(e.target.value)} placeholder="Set from first import" /></div>
              <div className="f" style={{ flex: 1 }}><label>As of</label><input type="date" value={openingDate} onChange={(e) => setOpeningDate(e.target.value)} /></div>
            </div>
          )}
          {["bank", "credit_card", "wallet", "loan"].includes(k) && <p className="small mut">Leave the opening balance empty: the first import sets it from the statement.</p>}
        </>
      )}
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onClose}>Cancel</button><button className="btn pri" disabled={!name.trim() || !parent} onClick={save}>Create</button></div>
    </Modal>
  );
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
