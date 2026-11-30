import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { del, get, post, put } from "../api";
import { ErrorBox, useAsync } from "../components/common";

const STYLE_LABEL: Record<string, string> = {
  debit_credit: "Debit / Credit columns", signed: "One signed amount", amount_drcr_column: "Amount + Dr/Cr column", amount_drcr_suffix: "Amount with Dr/Cr suffix",
};
const FIELD_LABEL: Record<string, string> = {
  date: "Date", description: "Description", ref: "Reference no.", debit: "Debit (money out)", credit: "Credit (money in)",
  amount: "Amount", drcr: "Dr/Cr flag", balance: "Balance",
};
const KIND_LABEL: Record<string, string> = { bank: "Bank account", credit_card: "Credit card", wallet: "Wallet", loan: "Loan", cash: "Cash" };
const META_LABEL: Record<string, string> = { account_number: "Account number", period: "Period", due_date: "Due date" };
const SUMMARY_LABEL: Record<string, string> = {
  opening: "Opening", closing: "Closing", debits: "Total debits", credits: "Total credits", debit_count: "Debit count",
  credit_count: "Credit count", previous_due: "Previous due", due: "Amount due", min_due: "Minimum due",
};
type Tab = "summary" | "compare" | "json";
const TABS: [Tab, string][] = [["summary", "Summary"], ["compare", "Compare"], ["json", "Settings (JSON)"]];

export default function Formats() {
  const { data, error, reload } = useAsync(() => get("/formats"), []);
  const [params, setParams] = useSearchParams();
  const [edit, setEdit] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [onlyDiff, setOnlyDiff] = useState(false);
  const [copied, setCopied] = useState(false);
  // the chosen format, tab and comparison live in the address bar, so a reload keeps them
  const set = (kv: Record<string, string | null>) => {
    const p = new URLSearchParams(params);
    for (const [k, v] of Object.entries(kv)) v ? p.set(k, v) : p.delete(k);
    setParams(p, { replace: true });
  };
  const list: any[] = data ?? [];
  const sel = list.find((f) => f.id === Number(params.get("f"))) ?? list[0];
  const tab = (TABS.find(([t]) => t === params.get("tab"))?.[0] ?? "summary") as Tab;
  const other = list.find((f) => f.id === Number(params.get("vs")) && f.id !== sel?.id);
  const pick = (id: number) => { set({ f: String(id) }); setEdit(null); };

  async function run(fn: () => Promise<any>) {
    setErr(null);
    try { const r = await fn(); reload(); if (r?.id) pick(r.id); setEdit(null); } catch (e: any) { setErr(e.message); }
  }
  function copy() {
    navigator.clipboard?.writeText(JSON.stringify(sel.spec, null, 2)).then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1500); });
  }

  return (
    <>
      <div className="head"><div><h1>Bank formats</h1><p>Saved recipes that turn one bank's file layout into standard transactions.</p></div>
        <div className="act"><Link className="btn pri" to="/import">+ New format from a sample file</Link></div></div>
      <ErrorBox error={error ?? err} />
      <div className="grid" style={{ gridTemplateColumns: tab === "compare" ? "minmax(0,1fr) minmax(0,1.7fr)" : "minmax(0,1.2fr) minmax(0,1fr)", alignItems: "start" }}>
        <div className="card scroll" style={{ padding: 6 }}>
          <table>
            <thead><tr><th>Format</th><th>Amount style</th>{tab !== "compare" && <><th>Date</th><th>Used by</th></>}</tr></thead>
            <tbody>
              {list.map((f) => (
                <tr key={f.id} className={`click${f.id === sel?.id ? " sel" : ""}`} onClick={() => pick(f.id)}>
                  <td><b>{f.name}</b> <span className="pill">v{f.version}</span><div className="small">{f.builtin ? <span className="mut">Built-in</span> : <span className="pill y">Custom</span>}
                    {other?.id === f.id && <span className="pill b" style={{ marginLeft: 6 }}>comparing</span>}</div></td>
                  <td className="small">{isLines(f.spec) ? "Line records (PDF)" : STYLE_LABEL[f.spec.amount_style] ?? f.spec.amount_style}</td>
                  {tab !== "compare" && <>
                    <td className="mono">{(f.spec.date_formats ?? []).map(readableDate).join(", ")}</td>
                    <td className="small">{f.used_by.join(", ") || <span className="mut">—</span>}</td></>}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="info" style={{ margin: 10 }}>Built-in formats can't be changed, so a bank update never breaks your edits. Use <b>Duplicate &amp; edit</b> to make your own copy. New formats are made from a sample file on the Import page; <b>Compare</b> puts one next to a built-in, setting by setting.</div>
        </div>

        {sel && (
          <div className="card">
            <div className="row" style={{ alignItems: "flex-start" }}><h2 style={{ flex: 1 }}>{sel.name} · v{sel.version}</h2>
              {sel.builtin ? <button className="btn sm" onClick={() => run(() => post(`/formats/${sel.id}/duplicate`))} title="Make your own copy to change">Duplicate &amp; edit</button>
                : <button className="btn sm danger" onClick={() => window.confirm("Delete this format?") && run(() => del(`/formats/${sel.id}`))}>Delete</button>}</div>
            {sel.notes && <p className="small mut" style={{ marginTop: -6 }}>{sel.notes}</p>}
            <div className="tabs" style={{ margin: "6px 0 12px" }}>
              {TABS.map(([t, l]) => <button key={t} className={tab === t ? "on" : ""} onClick={() => { set({ tab: t === "summary" ? null : t }); setEdit(null); }}>{l}</button>)}
            </div>

            {tab === "summary" && <>
              <SettingsTable rows={describe(sel.spec)} />
              {!isLines(sel.spec) && <>
                <h2 style={{ marginTop: 14 }}>Every column in the file</h2>
                <table className="small"><thead><tr><th>File column</th><th>Becomes</th></tr></thead><tbody>
                  {(sel.spec.header ?? []).map((h: string, i: number) => {
                    const field = fieldOf(sel.spec, i);
                    return <tr key={i}><td className="mono">{h}</td><td>{field ? FIELD_LABEL[field] ?? field : <span className="mut">ignored</span>}</td></tr>;
                  })}
                </tbody></table>
              </>}
            </>}

            {tab === "compare" && <>
              <div className="row" style={{ marginBottom: 10 }}>
                <span className="mut small">Compare with</span>
                <select value={other?.id ?? ""} onChange={(e) => set({ vs: e.target.value || null })}>
                  <option value="">Choose a format…</option>
                  {list.filter((f) => f.id !== sel.id).map((f) => <option key={f.id} value={f.id}>{f.name} · v{f.version}{f.builtin ? "" : " (custom)"}</option>)}
                </select>
                {other && <label className="small"><input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} /> Only what differs</label>}
              </div>
              {other ? <CompareTable a={sel} b={other} onlyDiff={onlyDiff} />
                : <p className="small mut">Pick another format to see the two side by side, setting by setting, with the differences marked.</p>}
            </>}

            {tab === "json" && (edit === null ? <>
              <p className="small mut" style={{ marginTop: 0 }}>Every setting exactly as saved. The meaning of each one is in docs/formats.md in the repository.</p>
              <pre className="spec-json">{JSON.stringify(sel.spec, null, 2)}</pre>
              <div className="foot">
                <button className="btn" onClick={copy}>{copied ? "Copied ✓" : "Copy"}</button>
                {!sel.builtin && <button className="btn" onClick={() => setEdit(JSON.stringify(sel.spec, null, 2))}>Edit as JSON</button>}
              </div>
            </> : <>
              <textarea rows={22} value={edit} onChange={(e) => setEdit(e.target.value)} />
              <div className="foot"><button className="btn" onClick={() => setEdit(null)}>Cancel</button>
                <button className="btn pri" onClick={() => run(() => { const spec = JSON.parse(edit); return put(`/formats/${sel.id}`, { name: spec.name ?? sel.name, spec }); })}>Save</button></div>
            </>)}
          </div>
        )}
      </div>
    </>
  );
}

const isLines = (spec: any) => spec?.pdf?.mode === "lines";

/** "%d-%m-%Y" → "DD-MM-YYYY" */
function readableDate(f: string): string {
  return f.replace(/%d/g, "DD").replace(/%m/g, "MM").replace(/%Y/g, "YYYY").replace(/%y/g, "YY").replace(/%b/g, "Mon")
    .replace(/%B/g, "Month").replace(/%H|%I/g, "hh").replace(/%M/g, "mm").replace(/%S/g, "ss").replace(/%p/g, "AM/PM");
}

/** "Dr / Cr#1" → "Dr / Cr (the 1st column with that name)" */
function colName(c: string): string {
  const m = /^(.*)#(\d+)$/.exec(c);
  if (!m) return c;
  const n = Number(m[2]);
  return `${m[1]} (the ${n}${n === 1 ? "st" : n === 2 ? "nd" : n === 3 ? "rd" : "th"} column with that name)`;
}

/** Which field the i-th header column becomes; a "Name#N" mapping picks the Nth column called Name. */
function fieldOf(spec: any, i: number): string | undefined {
  const header: string[] = spec.header ?? [];
  const norm = (s: string) => s.trim().toLowerCase();
  const nth = header.slice(0, i + 1).filter((h) => norm(h) === norm(header[i])).length;
  const twins = header.filter((h) => norm(h) === norm(header[i])).length;
  return Object.entries(spec.columns ?? {}).find(([, c]) => {
    const m = /^(.*)#(\d+)$/.exec(String(c));
    if (m) return norm(m[1]) === norm(header[i]) && Number(m[2]) === nth;
    return norm(String(c)) === norm(header[i]) && nth === twins;  // a plain name is the last column with it
  })?.[0];
}

function metaValue(v: any): [string, boolean] {
  if (typeof v === "string") return [`next to “${v}”`, false];
  if (v?.below) return [`below “${v.below}”`, false];
  if (v?.pattern) return [v.pattern, true];
  return [JSON.stringify(v), true];
}

type Row = { group: string; label: string; value: string; mono?: boolean };

/** Every setting of a format in plain words, in a fixed order, so two formats line up row by row. */
function describe(spec: any): Row[] {
  const rows: Row[] = [];
  const add = (group: string, label: string, value: string | undefined | null, mono = false) => {
    if (value) rows.push({ group, label, value, mono });
  };
  const lines = isLines(spec);
  const cols = spec.columns ?? {};
  const pdf = spec.pdf ?? {};

  add("About", "Account kind", KIND_LABEL[spec.account_kind] ?? spec.account_kind);
  add("About", "Bank", spec.bank);
  add("About", "Layout", lines ? "PDF lines, matched by patterns (no table)" : "A table with a header row (found by its names, not a fixed row)");

  add("Recognising the file", "Header names", (spec.header ?? []).map((h: string) => `“${h}”`).join("  "));
  add("Recognising the file", lines ? "Text in the file" : "Text above the header", spec.detect?.text_any?.map((t: string) => `“${t}”`).join(" or "));

  add("Reading rows", "Date formats", (spec.date_formats ?? []).map(readableDate).join(", "), true);
  if (!lines) {
    add("Reading rows", "Amount style", STYLE_LABEL[spec.amount_style] ?? spec.amount_style);
    add("Reading rows", "Signs", spec.invert_sign ? "Flipped (purchases are positive in the file)" : "As in the file");
  } else {
    for (const sct of pdf.sections ?? []) add("Reading rows", `Section ${sct.match}`, sct.sign === "credit" ? "money in" : "money out");
    add("Reading rows", "Otherwise", pdf.default_sign === "credit" ? "money in" : "money out");
    add("Reading rows", "Money in when", pdf.credit_if, true);
  }
  add("Reading rows", "Stop at", (spec.stop_at ?? []).map((t: string) => `“${t}”`).join(", "));

  if (!lines) for (const f of Object.keys(FIELD_LABEL)) add("Columns", FIELD_LABEL[f], cols[f] && colName(cols[f]), true);

  const d = spec.description ?? {};
  add("Description", "Cell split over lines", d.join_lines === "nospace" ? "Joined with no space" : d.join_lines === "space" ? "Joined with a space" : null);
  add("Description", "Type code taken from", d.type_code, true);
  (d.strip ?? []).forEach((p: string, i: number) => add("Description", i ? "…and removes" : "Removes", p, true));

  for (const [k, v] of Object.entries(spec.meta ?? {})) {
    const [val, mono] = metaValue(v);
    add("Statement details", META_LABEL[k] ?? k, val, mono);
  }

  const s = spec.summary ?? {};
  const fields = Object.entries(s.fields ?? {}).map(([k, v]) => `${SUMMARY_LABEL[k] ?? k} ← ${Array.isArray(v) ? v.join(" + ") : v}`).join(" · ");
  add("Checks", "Totals printed", fields
    ? `${s.anchor ? `Under “${s.anchor}”` : s.style === "below" ? "Each value below its label" : s.style === "pairs" ? "Label / value pairs" : ""}: ${fields}`
    : cols.balance ? "None; the running balance is the check" : "None");
  add("Checks", "Duplicate key", (spec.dedupe ?? []).join(" + "));

  if (lines) {
    const shapes: string[][] = pdf.records ?? (pdf.record ? [pdf.record] : []);
    shapes.forEach((shape, i) => shape.forEach((p, j) =>
      add("PDF lines", `${shapes.length > 1 ? `Shape ${i + 1}, ` : ""}line ${j + 1}`, p, true)));
    (pdf.ignore ?? []).forEach((p: string, i: number) => add("PDF lines", i ? "…and ignores" : "Ignores lines", p, true));
  }
  return rows;
}

function SettingsTable({ rows }: { rows: Row[] }) {
  return (
    <table className="small spec-table"><tbody>
      {rows.map((r, i) => (
        <Fragment key={i}>
          {(i === 0 || rows[i - 1].group !== r.group) && <tr className="spec-group"><td colSpan={2}>{r.group}</td></tr>}
          <tr><td className="mut">{r.label}</td><td className={r.mono ? "mono" : ""}>{r.value}</td></tr>
        </Fragment>
      ))}
    </tbody></table>
  );
}

function CompareTable({ a, b, onlyDiff }: { a: any; b: any; onlyDiff: boolean }) {
  const ra = describe(a.spec), rb = describe(b.spec);
  const key = (r: Row) => `${r.group}\u0000${r.label}`;
  const ma = new Map(ra.map((r) => [key(r), r])), mb = new Map(rb.map((r) => [key(r), r]));
  // a's order, with each of b's extra settings slotted in right after the one it follows in b
  // (or at the end of its group), so e.g. Debit and Credit sit where Amount would be
  const order: Row[] = [...ra];
  rb.forEach((r, i) => {
    if (ma.has(key(r))) return;
    const prev = i > 0 && rb[i - 1].group === r.group ? order.findIndex((x) => key(x) === key(rb[i - 1])) : -1;
    const at = prev >= 0 ? prev : order.map((x) => x.group).lastIndexOf(r.group);
    order.splice(at >= 0 ? at + 1 : order.length, 0, r);
  });
  const rows = order.map((r) => {
    const x = ma.get(key(r)), y = mb.get(key(r));
    return { r, x, y, same: (x?.value ?? "") === (y?.value ?? "") };
  }).filter((o) => !onlyDiff || !o.same);
  const differ = order.filter((r) => (ma.get(key(r))?.value ?? "") !== (mb.get(key(r))?.value ?? "")).length;

  return (
    <>
      <p className="small mut" style={{ marginTop: 0 }}>{differ} setting{differ === 1 ? "" : "s"} differ{differ === 1 ? "s" : ""}, marked in colour.</p>
      <table className="small spec-table compare"><thead><tr><th style={{ width: "22%" }}>Setting</th><th>{a.name} · v{a.version}</th><th>{b.name} · v{b.version}</th></tr></thead><tbody>
        {rows.map(({ r, x, y, same }, i) => (
          <Fragment key={key(r)}>
            {(i === 0 || rows[i - 1].r.group !== r.group) && <tr className="spec-group"><td colSpan={3}>{r.group}</td></tr>}
            <tr className={same ? "" : "diff"}>
              <td className="mut">{r.label}</td>
              <td className={x?.mono ? "mono" : ""}>{x?.value ?? <span className="mut">—</span>}</td>
              <td className={y?.mono ? "mono" : ""}>{y?.value ?? <span className="mut">—</span>}</td>
            </tr>
          </Fragment>
        ))}
      </tbody></table>
    </>
  );
}
