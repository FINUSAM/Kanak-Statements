import { useState } from "react";
import { Link } from "react-router-dom";
import { get } from "../api";
import { ErrorBox, useAsync } from "../components/common";
import { fdate, inr, monthOptions } from "../format";

const LEVEL_COLOR: Record<string, string> = { bad: "var(--red)", warn: "var(--brand)", ok: "var(--green)" };

export default function Dashboard() {
  const months = monthOptions();
  const [month, setMonth] = useState<string | null>(null); // null: the server picks the latest month with data
  const { data: d, error } = useAsync(() => get(`/dashboard${month ? `?month=${month}` : ""}`), [month]);

  if (error) return <ErrorBox error={error} />;
  if (!d) return <div className="empty">Loading…</div>;
  const max = Math.max(1, ...d.series.map((m: any) => Math.max(m.income + m.uncategorized_in, m.expense + m.uncategorized_out)));
  const spendMax = Math.max(1, ...d.spending.map((x: any) => x.amount));
  const noData = d.accounts.every((a: any) => !a.imported_to);

  return (
    <>
      <div className="head">
        <div><h1>Dashboard</h1><p>{d.month_label} · all amounts in ₹</p></div>
        <div className="act">
          <select value={month ?? d.month} onChange={(e) => setMonth(e.target.value)}>
            {months.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
          <Link className="btn pri" to="/import">+ Import statement</Link>
        </div>
      </div>

      {noData && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h2>Welcome to Kanak</h2>
          <p className="mut" style={{ margin: 0 }}>Start by adding your bank accounts on the <Link to="/accounts">Accounts</Link> page, then <Link to="/import">import a statement</Link>.</p>
        </div>
      )}

      <div className="grid tiles">
        <div className="card tile"><div className="l">Net worth</div><div className="v">{inr(d.net_worth, { short: true })}</div><div className="s">Assets − liabilities, incl. people</div></div>
        <div className="card tile"><div className="l">Money in ({d.month_label.split(" ")[0]})</div><div className="v pos">{inr(d.income, { short: true })}</div>
          <div className="s">{d.uncategorized_in ? <>+ {inr(d.uncategorized_in, { short: true })} not yet categorized</> : "Categorized income"}</div></div>
        <div className="card tile"><div className="l">Money out ({d.month_label.split(" ")[0]})</div><div className="v neg">{inr(d.expense, { short: true })}</div>
          <div className="s">{d.uncategorized_out ? <>+ {inr(d.uncategorized_out, { short: true })} not yet categorized</> : "Your share only · transfers excluded"}</div></div>
        <div className="card tile"><div className="l">People (net)</div><div className="v">{inr(d.people_net, { short: true })}</div>
          <div className="s"><span className="pos">{inr(d.owed_to_you, { short: true })} owed to you</span> · <span className="neg">{inr(d.you_owe, { short: true })} you owe</span></div></div>
        <div className="card tile"><div className="l">To review</div><div className="v">{d.to_review}</div><div className="s"><Link to="/transactions?status=review">Categorize now →</Link></div></div>
      </div>

      <div className="grid two" style={{ marginTop: 16 }}>
        <div className="card">
          <h2>Cash flow · last 6 months</h2>
          <div className="legend">
            <span><i style={{ background: "var(--in)" }} />Money in</span><span><i style={{ background: "var(--out)" }} />Money out</span>
            <span><i style={{ background: "var(--uncat)" }} />Not categorized yet</span><span>Transfers between your accounts are excluded</span>
          </div>
          <div className="chart">
            {d.series.map((m: any) => (
              <div className="mon" key={m.month} title={`${m.label}: in ${inr(m.income)} (+${inr(m.uncategorized_in)} uncategorized) · out ${inr(m.expense)} (+${inr(m.uncategorized_out)} uncategorized)`}>
                <Stack a={m.income} b={m.uncategorized_in} max={max} cls="in" />
                <Stack a={m.expense} b={m.uncategorized_out} max={max} cls="out" />
              </div>
            ))}
          </div>
          <div className="mlabels">{d.series.map((m: any) => <span key={m.month}>{m.label}</span>)}</div>
        </div>
        <div className="card">
          <h2>Spending by group · {d.month_label}</h2>
          {d.spending.length === 0 && <div className="mut small">No categorized spending this month.</div>}
          {d.spending.map((x: any) => (
            <div className="hb" key={x.account_id}>
              <Link to={`/transactions?category=${x.account_id}&month=${d.month}`} style={{ color: "inherit", textDecoration: "none" }}>{x.name}</Link>
              <div className="t"><i style={{ width: `${(100 * x.amount) / spendMax}%` }} /></div>
              <span className="num">{inr(x.amount, { short: true })}</span>
            </div>
          ))}
        </div>
      </div>

      <div className="grid two" style={{ marginTop: 16 }}>
        <div className="card scroll">
          <h2>Account balances</h2>
          <table>
            <thead><tr><th>Account</th><th>Group</th><th>Imported up to</th><th className="num">Balance</th></tr></thead>
            <tbody>
              {d.accounts.map((a: any) => (
                <tr key={a.id}>
                  <td><Link to={`/transactions?account=${a.id}`} style={{ color: "inherit" }}>{a.name}</Link>{a.last4 && <span className="mut"> ••{a.last4}</span>}{a.card && <CardLine c={a.card} />}</td>
                  <td className="mut">{a.group}</td>
                  <td className="mut">{a.imported_to ? fdate(a.imported_to, true) : a.kind === "cash" ? "manual" : "—"}</td>
                  <td className={`num ${a.balance < 0 ? "neg" : ""}`}>{inr(a.balance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h2>Data health</h2>
          {d.health.length === 0 && <div className="mut small">Nothing to report yet.</div>}
          <ul className="health">
            {d.health.map((h: any, i: number) => (
              <li key={i}><span className="dot" style={{ background: LEVEL_COLOR[h.level] }} />
                <div><b>{h.title}</b><div className="small mut">{h.detail}</div></div></li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

const CARD_STATE: Record<string, [string, string]> = {
  paid: ["g", "Paid"], min_paid: ["y", "Minimum paid"], due: ["y", "Due"], overdue: ["r", "Overdue"],
};

/** Under a card's balance: what its last statement asked for and what has been paid since. */
function CardLine({ c }: { c: any }) {
  const [cls, label] = CARD_STATE[c.state] ?? ["", c.state];
  return (
    <div className="small" style={{ fontWeight: 400, marginTop: 3, whiteSpace: "normal", minWidth: 160 }}>
      <span className={`pill ${cls}`}>{label}</span>{" "}
      <span className="mut">
        {c.state === "paid" ? <>statement {inr(c.due)} cleared</> : <>{inr(c.left)} left of {inr(c.due)}</>}
        {c.due_date && c.state !== "paid" && <> · by {fdate(c.due_date, true)}</>}
        {c.min_due != null && c.state === "due" && <> · min {inr(c.min_due)}</>}
      </span>
    </div>
  );
}

function Stack({ a, b, max, cls }: { a: number; b: number; max: number; cls: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", justifyContent: "flex-end", height: "100%", width: "40%", maxWidth: 26 }}>
      {b > 0 && <div style={{ height: `${(100 * b) / max}%`, background: "var(--uncat)", borderRadius: a ? "4px 4px 0 0" : "4px 4px 0 0" }} />}
      <div className={`bar ${cls}`} style={{ height: `${(100 * a) / max}%`, width: "100%", maxWidth: "none", borderRadius: b > 0 ? 0 : undefined }} />
    </div>
  );
}
