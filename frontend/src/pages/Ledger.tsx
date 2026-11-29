import { useNavigate, useSearchParams } from "react-router-dom";
import { get } from "../api";
import { AccountSelect, ErrorBox, useAsync, useFitToWindow } from "../components/common";
import { DateRange } from "../components/DateRange";
import { amountClass, fdate, inr } from "../format";

type Row = { transaction_id: number; date: string; description: string; detail: string; against: string;
  account: string | null; status: string; note: string | null; amount: number; balance: number };
type Ledger = { account_id: number; name: string; path: string; root_type: string; kind: string; is_group: boolean;
  flipped: boolean; from: string | null; to: string | null; opening: number; closing: number;
  money_in: number; money_out: number; count: number; rows: Row[] };

/** What a rise and a fall mean for each kind of account (amounts are shown so that a rise is +). */
const WORDS: Record<string, [string, string]> = {
  asset: ["Money in", "Money out"], liability: ["Owed more", "Paid off"], income: ["Earned", "Taken back"],
  expense: ["Spent", "Refunded"], equity: ["Added", "Taken out"],
};
const anyAccount = (a: { archived: boolean; parent_id: number | null }) => !a.archived && a.parent_id !== null;

/** One account's (or group's) ledger: opening balance, every entry with the balance after it, closing
 *  balance, for any dates. Everything lives in the address bar (?account=&from=&to=). */
export default function LedgerPage() {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const account = Number(params.get("account")) || null;
  const from = params.get("from") ?? "", to = params.get("to") ?? "";
  const set = (kv: Record<string, string | null>) => {
    const p = new URLSearchParams(params);
    for (const [k, v] of Object.entries(kv)) v ? p.set(k, v) : p.delete(k);
    setParams(p);
  };
  const query = new URLSearchParams();
  if (from) query.set("date_from", from);
  if (to) query.set("date_to", to);
  const { data, error } = useAsync<Ledger | null>(
    () => (account ? get<Ledger>(`/accounts/${account}/ledger?${query}`) : Promise.resolve(null)), [account, from, to]);
  const led = data && data.account_id === account ? data : null;
  const tableRef = useFitToWindow<HTMLDivElement>(!!led);
  const [up, down] = WORDS[led?.root_type ?? "asset"] ?? ["Up", "Down"];
  const colour = (v: number) => (led?.root_type === "asset" ? amountClass(v) : "");
  const exportHref = (format: string) => `/api/accounts/${account}/ledger/export?format=${format}${query.toString() ? `&${query}` : ""}`;

  return (
    <>
      <div className="head">
        <div><h1>Ledger</h1><p>Opening balance, every entry with the balance after it, and the closing balance, for any account and dates.</p></div>
        {led && <div className="act">
          <span className="small mut">Export:</span>
          <a className="btn sm" href={exportHref("xlsx")} download>Excel</a>
          <a className="btn sm" href={exportHref("csv")} download>CSV</a>
        </div>}
      </div>
      <div className="filters">
        <AccountSelect value={account} onChange={(id) => set({ account: id ? String(id) : null })} filter={anyAccount}
          allowCreate={false} placeholder="Choose an account or group…" style={{ width: 320 }} />
        <DateRange from={from} to={to} onChange={(f, t) => set({ from: f, to: t })} />
        {led && <button className="btn sm" onClick={() => nav(`/transactions?account=${account}${from ? `&from=${from}` : ""}${to ? `&to=${to}` : ""}`)}
          title="The same entries on the Transactions page, to edit them">See in Transactions →</button>}
      </div>
      <ErrorBox error={error} />
      {!account && <div className="card mut">Pick an account above. A group (e.g. Bank accounts) shows all the accounts in it together.</div>}
      {led && <>
        <div className="grid tiles" style={{ margin: "12px 0" }}>
          <div className="card tile"><div className="l">Opening{led.from ? ` · ${fdate(led.from, true)}` : ""}</div><div className="v">{inr(led.opening)}</div></div>
          <div className="card tile"><div className="l">{up}</div><div className="v">{inr(led.money_in)}</div></div>
          <div className="card tile"><div className="l">{down}</div><div className="v">{inr(-led.money_out)}</div></div>
          <div className="card tile"><div className="l">Closing{led.to ? ` · ${fdate(led.to, true)}` : ""}</div><div className="v">{inr(led.closing)}</div>
            <div className="s">{led.count} entr{led.count === 1 ? "y" : "ies"}</div></div>
        </div>
        {led.flipped && <p className="small mut" style={{ marginTop: 0 }}>Shown the way the Accounts page shows it: + means {up.toLowerCase()}, − means {down.toLowerCase()}.</p>}
        <div className="card fit-scroll" style={{ padding: "0 6px 6px" }} ref={tableRef}>
          <table className="sticky-head">
            <thead><tr><th>Date</th><th>What</th><th>Against</th>{led.is_group && <th>Account</th>}<th className="num">Change</th><th className="num">Balance</th></tr></thead>
            <tbody>
              <tr className="ledger-edge"><td>{led.from ? fdate(led.from, true) : ""}</td><td colSpan={led.is_group ? 4 : 3}><b>Opening balance</b></td><td className="num"><b>{inr(led.opening)}</b></td></tr>
              {led.rows.map((r) => (
                <tr key={r.transaction_id} className="click" title="Open in Transactions to edit"
                  onClick={() => nav(`/transactions?account=${account}&txn=${r.transaction_id}`)}>
                  <td style={{ whiteSpace: "nowrap" }}>{fdate(r.date, true)}</td>
                  <td>{r.description}{r.detail && r.detail !== r.description && <div className="small mut mono">{r.detail}</div>}
                    {r.note && <div className="note">✎ {r.note}</div>}</td>
                  <td className="small mut">{r.against}</td>
                  {led.is_group && <td className="small mut">{r.account}</td>}
                  <td className={`num ${colour(r.amount)}`}>{inr(r.amount, { sign: true })}</td>
                  <td className="num"><b>{inr(r.balance)}</b></td>
                </tr>
              ))}
              {led.rows.length === 0 && <tr><td colSpan={6} className="mut">No entries in these dates.</td></tr>}
              <tr className="ledger-edge"><td>{led.to ? fdate(led.to, true) : ""}</td><td colSpan={led.is_group ? 4 : 3}><b>Closing balance</b></td><td className="num"><b>{inr(led.closing)}</b></td></tr>
            </tbody>
          </table>
        </div>
      </>}
    </>
  );
}
