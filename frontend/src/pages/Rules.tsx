import { useEffect, useState } from "react";
import { del, get, notifyChanged, patch, post, put } from "../api";
import { AccountSelect, ErrorBox, Modal, useAccounts, useAsync } from "../components/common";
import { fdate, inr } from "../format";

const FIELD_LABEL: Record<string, string> = {
  payee: "Payee", description: "Description", raw: "Raw bank text", type_code: "Type code", upi: "UPI ID",
  ref: "Reference", amount: "Amount ₹", direction: "Direction (in/out)", account_id: "Statement account",
};
const OP_LABEL: Record<string, string> = {
  equals: "is", not_equals: "is not", contains: "contains", starts_with: "starts with", ends_with: "ends with",
  regex: "matches pattern", in: "is one of", gt: ">", lt: "<", between: "between",
};

export default function Rules() {
  const [tab, setTab] = useState(0);
  return (
    <>
      <div className="head"><div><h1>Rules</h1><p>How raw bank text becomes a payee, and how a payee becomes a category. Plain logic, no AI.</p></div></div>
      <div className="utabs">
        {["Category rules", "Payee cleaning", "Payees & aliases"].map((t, i) => <button key={t} className={tab === i ? "on" : ""} onClick={() => setTab(i)}>{t}</button>)}
      </div>
      {tab === 0 && <RuleList />}
      {tab === 1 && <Templates />}
      {tab === 2 && <Payees />}
    </>
  );
}

function condText(c: any, accountName: (id: number) => string | undefined) {
  const v = c.field === "account_id"  // show the account's name, not its number
    ? (Array.isArray(c.value) ? c.value : [c.value]).map((id: any) => accountName(Number(id)) ?? id).join(", ")
    : Array.isArray(c.value) ? c.value.join(", ") : c.value;
  return `${FIELD_LABEL[c.field] ?? c.field} ${OP_LABEL[c.op] ?? c.op} “${v}”`;
}

function RuleList() {
  const { data, error, reload } = useAsync(() => get("/rules"), []);
  const [editing, setEditing] = useState<any | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const accounts = useAccounts();
  const accountName = (id: number) => accounts.find((a) => a.id === id)?.path.split(" › ").slice(-2).join(" › ");
  const [err, setErr] = useState<string | null>(null);
  async function move(i: number, dir: number) {
    const ids = data.map((r: any) => r.id);
    const j = i + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    await post("/rules/reorder", { ids });
    reload();
  }
  async function toggle(r: any) {
    await put(`/rules/${r.id}`, { ...r, enabled: !r.enabled });
    reload();
  }
  async function apply() {
    setErr(null);
    try {
      const r = await post("/rules/apply");
      setMsg(`Re-ran rules: ${r.rule ?? 0} categorized by rules, ${r.payee ?? 0} by payee, ${r.none ?? 0} left uncategorized. Your manual choices were not touched.`);
      reload(); notifyChanged();
    } catch (e: any) { setErr(e.message); }
  }
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <span className="small mut">Rules run top to bottom; the first match wins. Anything you categorized by hand is never overwritten.</span>
        <span className="spacer" />
        <button className="btn" onClick={apply}>Re-run rules on past transactions</button>
        <button className="btn pri" onClick={() => setEditing({ name: "", match: "all", enabled: true, conditions: [{ field: "payee", op: "contains", value: "" }], action: { type: "category", account_id: null } })}>+ New rule</button>
      </div>
      <ErrorBox error={error ?? err} />
      {msg && <div className="ok-box">{msg}</div>}
      <div className="card scroll" style={{ padding: 6 }}>
        <table>
          <thead><tr><th /><th>#</th><th>Name</th><th>When</th><th>Then</th><th className="num">Matched</th><th>On</th><th /></tr></thead>
          <tbody>
            {(data ?? []).map((r: any, i: number) => (
              <tr key={r.id} style={{ opacity: r.enabled ? 1 : 0.55 }}>
                <td style={{ whiteSpace: "nowrap" }}><button className="btn sm" onClick={() => move(i, -1)}>↑</button><button className="btn sm" onClick={() => move(i, 1)}>↓</button></td>
                <td>{i + 1}</td><td>{r.name}</td>
                <td>{r.conditions.map((c: any, k: number) => <span key={k}>{k > 0 && <span className="and">{r.match === "any" ? "OR" : "AND"}</span>}<span className="cond">{condText(c, accountName)}</span></span>)}</td>
                <td>{r.action.type === "transfer" && <span className="actn">Transfer →</span>}{r.targets.map((t: string) => <span key={t} className="actn">{t}</span>)}</td>
                <td className="num">{r.hit_count}</td>
                <td><input type="checkbox" checked={r.enabled} onChange={() => toggle(r)} /></td>
                <td><button className="btn sm" onClick={() => setEditing(r)}>Edit</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && <RuleEditor rule={editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); reload(); }} />}
    </>
  );
}

function RuleEditor({ rule, onClose, onSaved }: { rule: any; onClose: () => void; onSaved: () => void }) {
  const [r, setR] = useState<any>(JSON.parse(JSON.stringify(rule)));
  const [test, setTest] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const setCond = (i: number, patch: any) => setR({ ...r, conditions: r.conditions.map((c: any, j: number) => (j === i ? { ...c, ...patch } : c)) });
  const setAction = (patch: any) => setR({ ...r, action: { ...r.action, ...patch } });

  useEffect(() => {
    const t = setTimeout(() => {
      if (r.conditions.some((c: any) => c.value === "" || c.value === null)) return setTest(null);
      post("/rules/test", { match: r.match, conditions: r.conditions }).then(setTest).catch(() => setTest(null));
    }, 400);
    return () => clearTimeout(t);
  }, [r.conditions, r.match]);

  async function save(applyNow: boolean) {
    setError(null);
    try {
      if (r.id) await put(`/rules/${r.id}`, r); else await post("/rules", r);
      if (applyNow) { await post("/rules/apply"); notifyChanged(); }
      onSaved();
    } catch (e: any) { setError(e.message); }
  }
  const lines = r.action.lines ?? [{ account_id: null, percent: 50 }, { account_id: null, percent: 50 }];

  return (
    <Modal title={r.id ? `Edit rule` : "New rule"} onClose={onClose} wide>
      <div className="f"><label>Name</label><input value={r.name} onChange={(e) => setR({ ...r, name: e.target.value })} placeholder="e.g. Rent split with flatmate" /></div>
      <div className="row" style={{ marginBottom: 6 }}><b className="small">When</b>
        <select value={r.match} onChange={(e) => setR({ ...r, match: e.target.value })}><option value="all">all of these match</option><option value="any">any of these match</option></select></div>
      {r.conditions.map((c: any, i: number) => (
        <div className="row" key={i} style={{ marginBottom: 6 }}>
          <select value={c.field} onChange={(e) => setCond(i, { field: e.target.value })}>{Object.entries(FIELD_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
          <select value={c.op} onChange={(e) => setCond(i, { op: e.target.value })}>
            {(c.field === "amount" ? ["equals", "gt", "lt", "between"] : c.field === "account_id" ? ["equals", "not_equals"] : ["equals", "not_equals", "contains", "starts_with", "ends_with", "regex", "in"])
              .map((k) => <option key={k} value={k}>{OP_LABEL[k]}</option>)}
          </select>
          {c.field === "account_id" ? <AccountSelect value={c.value ? Number(c.value) : null} onChange={(id) => setCond(i, { value: id })} />
            : c.field === "direction" ? <select value={c.value} onChange={(e) => setCond(i, { value: e.target.value })}><option value="">…</option><option value="in">money in</option><option value="out">money out</option></select>
            : <input style={{ flex: 1 }} value={Array.isArray(c.value) ? c.value.join(",") : c.value ?? ""} onChange={(e) => setCond(i, { value: e.target.value })}
                placeholder={c.op === "between" ? "1000,5000" : c.op === "in" ? "Swiggy,Zomato" : ""} />}
          {r.conditions.length > 1 && <button className="btn sm" onClick={() => setR({ ...r, conditions: r.conditions.filter((_: any, j: number) => j !== i) })}>×</button>}
        </div>
      ))}
      <button className="btn sm" onClick={() => setR({ ...r, conditions: [...r.conditions, { field: "description", op: "contains", value: "" }] })}>+ Condition</button>

      <div className="row" style={{ margin: "14px 0 6px" }}><b className="small">Then</b>
        <select value={r.action.type} onChange={(e) => setR({ ...r, action: { type: e.target.value, account_id: r.action.account_id ?? null, lines: e.target.value === "split" ? lines : undefined } })}>
          <option value="category">Set category</option><option value="split">Split by %</option><option value="transfer">It's a transfer to…</option>
        </select>
      </div>
      {r.action.type !== "split" ? (
        <AccountSelect value={r.action.account_id} onChange={(id) => setAction({ account_id: id })} placeholder={r.action.type === "transfer" ? "Ask me each time" : "Choose account…"} style={{ width: "100%" }} />
      ) : (
        <>
          {lines.map((l: any, i: number) => (
            <div className="row" key={i} style={{ marginBottom: 6 }}>
              <AccountSelect value={l.account_id} onChange={(id) => setAction({ lines: lines.map((x: any, j: number) => (j === i ? { ...x, account_id: id } : x)) })} style={{ flex: 1 }} />
              <input style={{ width: 80, textAlign: "right" }} value={l.percent} onChange={(e) => setAction({ lines: lines.map((x: any, j: number) => (j === i ? { ...x, percent: Number(e.target.value) || 0 } : x)) })} />%
              {lines.length > 2 && <button className="btn sm" onClick={() => setAction({ lines: lines.filter((_: any, j: number) => j !== i) })}>×</button>}
            </div>
          ))}
          <button className="btn sm" onClick={() => setAction({ lines: [...lines, { account_id: null, percent: 0 }] })}>+ Line</button>
          <span className="small mut"> Total {lines.reduce((s: number, l: any) => s + (Number(l.percent) || 0), 0)}%</span>
        </>
      )}

      {test && (
        <div className="info" style={{ marginTop: 12 }}>
          <b>Matches {test.count} past transaction{test.count === 1 ? "" : "s"}</b>
          {test.items.slice(0, 6).map((t: any) => <div key={t.id} className="row"><span>{fdate(t.date, true)} · {t.payee}</span><span className="spacer" /><span>{inr(t.amount, { sign: true })}{t.manual && " (set by hand, won't change)"}</span></div>)}
        </div>
      )}
      <ErrorBox error={error} />
      <div className="foot">
        {r.id && <button className="btn danger" onClick={() => window.confirm("Delete this rule?") && del(`/rules/${r.id}`).then(onSaved)}>Delete</button>}
        <span className="spacer" />
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn" onClick={() => save(false)}>Save</button>
        <button className="btn pri" onClick={() => save(true)}>Save &amp; apply</button>
      </div>
    </Modal>
  );
}

function Templates() {
  const { data, reload } = useAsync(() => get("/templates"), []);
  const [form, setForm] = useState({ name: "", pattern: "", payee_override: "", example: "" });
  const [test, setTest] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!form.pattern || !form.example) return setTest(null);
    post("/templates/test", { pattern: form.pattern, text: form.example }).then(setTest).catch(() => setTest(null));
  }, [form.pattern, form.example]);
  async function add() {
    setError(null);
    try { await post("/templates", form); setForm({ name: "", pattern: "", payee_override: "", example: "" }); reload(); } catch (e: any) { setError(e.message); }
  }
  return (
    <div className="grid" style={{ gridTemplateColumns: "1fr 380px", alignItems: "start" }}>
      <div className="card scroll">
        <h2>Payee cleaning templates</h2>
        <p className="small mut" style={{ marginTop: -6 }}>Each pattern pulls the payee name out of the bank narration, before aliases and rules run. Checked top to bottom.</p>
        <table>
          <thead><tr><th>Name</th><th>Pattern</th><th>Example → payee</th><th /></tr></thead>
          <tbody>
            {(data ?? []).map((t: any) => (
              <tr key={t.id}><td>{t.name}{t.builtin && <div className="small mut">built-in</div>}</td>
                <td className="mono" style={{ maxWidth: 320, wordBreak: "break-all" }}>{t.pattern}</td>
                <td><div className="rd">{t.example}</div>→ <b>{t.example_payee}</b></td>
                <td>{!t.builtin && <button className="btn sm danger" onClick={() => del(`/templates/${t.id}`).then(reload)}>Delete</button>}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card">
        <h2>Add your own</h2>
        <div className="f"><label>Name</label><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
        <div className="f"><label>Pattern (regex with a (?P&lt;payee&gt;…) group)</label><input className="mono" value={form.pattern} onChange={(e) => setForm({ ...form, pattern: e.target.value })} placeholder="^BIL/(?P<payee>[^/]+)/" /></div>
        <div className="f"><label>…or a fixed payee name</label><input value={form.payee_override} onChange={(e) => setForm({ ...form, payee_override: e.target.value })} /></div>
        <div className="f"><label>Example text to test</label><input className="mono" value={form.example} onChange={(e) => setForm({ ...form, example: e.target.value })} /></div>
        {test && (test.ok ? (test.matched ? <div className="ok-box">Matched · payee = <b>{test.groups.payee ?? form.payee_override}</b></div> : <div className="err">No match</div>) : <div className="err">{test.error}</div>)}
        <ErrorBox error={error} />
        <div className="foot"><button className="btn pri" disabled={!form.name || !form.pattern} onClick={add}>Add template</button></div>
      </div>
    </div>
  );
}

function Payees() {
  const [q, setQ] = useState("");
  const { data, reload } = useAsync(() => get(`/payees${q ? `?q=${encodeURIComponent(q)}` : ""}`), [q]);
  const [sel, setSel] = useState<any | null>(null);
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search payees…" style={{ width: 300 }} />
        <span className="small mut">Many raw names and UPI IDs can point to one clean payee. A payee can also have a default account.</span>
      </div>
      <div className="card scroll" style={{ padding: 6 }}>
        <table>
          <thead><tr><th>Payee</th><th>Aliases (raw names / UPI IDs)</th><th>Default account</th><th className="num">Transactions</th><th /></tr></thead>
          <tbody>
            {(data ?? []).slice(0, 300).map((p: any) => (
              <tr key={p.id}><td>{p.name}{p.upi_count > 1 && <div><span className="pill y" title="Banks cut names short; these may be different people">{p.upi_count} UPI IDs · may be different people</span></div>}</td>
                <td className="mono small">{p.aliases.map((a: any) => a.key.toLowerCase()).join(" · ")}</td>
                <td>{p.account ?? <span className="mut">—</span>}</td><td className="num">{p.count}</td>
                <td><button className="btn sm" onClick={() => setSel(p)}>Edit</button></td></tr>
            ))}
          </tbody>
        </table>
      </div>
      {sel && <PayeeEditor payee={sel} all={data ?? []} onClose={() => setSel(null)} onSaved={() => { setSel(null); reload(); }} />}
    </>
  );
}

function PayeeEditor({ payee, all, onClose, onSaved }: { payee: any; all: any[]; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(payee.name);
  const [account, setAccount] = useState<number | null>(payee.account_id);
  const [alias, setAlias] = useState("");
  const [mergeInto, setMergeInto] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try { await fn(); onSaved(); notifyChanged(); } catch (e: any) { setError(e.message); }
  }
  return (
    <Modal title={`Payee: ${payee.name}`} onClose={onClose}>
      <div className="f"><label>Name</label><input value={name} onChange={(e) => setName(e.target.value)} /></div>
      <div className="f"><label>Default account (used when no rule matches)</label>
        <AccountSelect value={account} onChange={setAccount} placeholder="None" /></div>
      <div className="f"><label>Add alias (raw bank name or UPI ID)</label>
        <div className="row"><input value={alias} onChange={(e) => setAlias(e.target.value)} style={{ flex: 1 }} />
          <button className="btn" disabled={!alias.trim()} onClick={() => run(() => post(`/payees/${payee.id}/aliases`, { text: alias }))}>Add</button></div></div>
      {payee.upi_count > 1 && (
        <div className="f"><label>Different people under one short name?</label>
          <div className="row"><span className="small mut" style={{ flex: 1 }}>{payee.upi_count} UPI IDs use this payee. Give each its own payee (the busiest one keeps this name).</span>
            <button className="btn" onClick={() => run(() => post(`/payees/${payee.id}/split`))}>Split by UPI ID</button></div></div>
      )}
      <div className="f"><label>Merge into another payee</label>
        <div className="row"><select value={mergeInto ?? ""} onChange={(e) => setMergeInto(Number(e.target.value) || null)} style={{ flex: 1 }}>
          <option value="">Choose…</option>{all.filter((p) => p.id !== payee.id).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
          <button className="btn" disabled={!mergeInto} onClick={() => run(() => post("/payees/merge", { from_id: payee.id, into_id: mergeInto }))}>Merge</button></div></div>
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn pri" onClick={() => run(() => patch(`/payees/${payee.id}`, { name, account_id: account, clear_account: !account }))}>Save</button></div>
    </Modal>
  );
}
