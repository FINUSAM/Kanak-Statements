import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { del, get, post, put } from "../api";
import { ErrorBox, useAsync } from "../components/common";

const STYLE_LABEL: Record<string, string> = {
  debit_credit: "Debit / Credit columns", signed: "One signed amount", amount_drcr_column: "Amount + Dr/Cr column", amount_drcr_suffix: "Amount with Dr/Cr suffix",
};
const FIELD_LABEL: Record<string, string> = {
  date: "Date", description: "Description", ref: "Reference no.", debit: "Debit (money out)", credit: "Credit (money in)",
  amount: "Amount", drcr: "Dr/Cr flag", balance: "Balance",
};

export default function Formats() {
  const { data, error, reload } = useAsync(() => get("/formats"), []);
  const [selId, setSelId] = useState<number | null>(null);
  const [edit, setEdit] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (data && !selId && data.length) setSelId(data[0].id); }, [data, selId]);
  const sel = data?.find((f: any) => f.id === selId);

  async function run(fn: () => Promise<any>) {
    setErr(null);
    try { const r = await fn(); reload(); if (r?.id) setSelId(r.id); setEdit(null); } catch (e: any) { setErr(e.message); }
  }

  return (
    <>
      <div className="head"><div><h1>Bank formats</h1><p>Saved recipes that turn one bank's file layout into standard transactions.</p></div>
        <div className="act"><Link className="btn pri" to="/import">+ New format from a sample file</Link></div></div>
      <ErrorBox error={error ?? err} />
      <div className="grid" style={{ gridTemplateColumns: "1fr 440px", alignItems: "start" }}>
        <div className="card scroll" style={{ padding: 6 }}>
          <table>
            <thead><tr><th>Format</th><th>Amount style</th><th>Date</th><th>Used by</th><th /></tr></thead>
            <tbody>
              {(data ?? []).map((f: any) => (
                <tr key={f.id} className={`click${f.id === selId ? " sel" : ""}`} onClick={() => { setSelId(f.id); setEdit(null); }}>
                  <td><b>{f.name}</b> <span className="pill">v{f.version}</span><div className="small">{f.builtin ? <span className="mut">Built-in</span> : <span className="pill y">Custom</span>}</div></td>
                  <td className="small">{isLines(f.spec) ? "Line records (PDF)" : STYLE_LABEL[f.spec.amount_style] ?? f.spec.amount_style}</td>
                  <td className="mono">{(f.spec.date_formats ?? []).join(", ").replace(/%/g, "").replace(/d/g, "DD").replace(/m/g, "MM").replace(/Y/g, "YYYY").replace(/y/g, "YY").replace(/b/g, "Mon")}</td>
                  <td className="small">{f.used_by.join(", ") || <span className="mut">—</span>}</td>
                  <td onClick={(e) => e.stopPropagation()}>
                    {f.builtin ? <button className="btn sm" onClick={() => run(() => post(`/formats/${f.id}/duplicate`))}>Duplicate &amp; edit</button>
                      : <button className="btn sm danger" onClick={() => window.confirm("Delete this format?") && run(() => del(`/formats/${f.id}`))}>Delete</button>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="info" style={{ margin: 10 }}>Built-in formats can't be changed, so a bank update never breaks your edits. Use <b>Duplicate &amp; edit</b> to make your own copy. New formats are made from a sample file on the Import page.</div>
        </div>

        {sel && (
          <div className="card">
            <h2>{sel.name} · v{sel.version}</h2>
            {sel.notes && <p className="small mut" style={{ marginTop: -6 }}>{sel.notes}</p>}
            {edit === null && isLines(sel.spec) ? (
              <>
                <LinesSpec spec={sel.spec} />
                {!sel.builtin && <div className="foot"><button className="btn" onClick={() => setEdit(JSON.stringify(sel.spec, null, 2))}>Edit as JSON</button></div>}
              </>
            ) : edit === null ? (
              <>
                <table className="small"><tbody>
                  <tr><td className="mut">Detected by</td><td>{sel.spec.header.map((h: string) => <span key={h} className="pill y" style={{ margin: "0 4px 4px 0" }}>{h}</span>)}
                    {sel.spec.detect?.text_any && <div className="mut">+ text “{sel.spec.detect.text_any.join("” or “")}” above the header</div>}</td></tr>
                  <tr><td className="mut">Header row</td><td>Found by scanning for those names (not a fixed row number)</td></tr>
                  <tr><td className="mut">Skip</td><td>Rows above the header · rows without a valid date or amount</td></tr>
                  {sel.spec.stop_at?.length > 0 && <tr><td className="mut">Stop at</td><td className="mono">{sel.spec.stop_at.join(", ")}</td></tr>}
                  <tr><td className="mut">Amounts</td><td>{STYLE_LABEL[sel.spec.amount_style]}{sel.spec.invert_sign && " · signs flipped"} · stored as paise</td></tr>
                  <tr><td className="mut">Duplicate key</td><td>{(sel.spec.dedupe ?? []).join(" + ")}</td></tr>
                  {sel.spec.meta && Object.keys(sel.spec.meta).length > 0 && <tr><td className="mut">Reads from top rows</td><td>{Object.entries(sel.spec.meta).map(([k, v]) => metaLabel(k, v)).join(" · ")}</td></tr>}
                  {sel.spec.summary?.anchor && <tr><td className="mut">Summary check</td><td>Totals under “{sel.spec.summary.anchor}”</td></tr>}
                  {sel.spec.summary?.style === "pairs" && <tr><td className="mut">Summary check</td><td>{summaryLabel(sel.spec.summary.fields)}</td></tr>}
                </tbody></table>
                <h2 style={{ marginTop: 14 }}>Column mapping</h2>
                <table className="small"><thead><tr><th>File column</th><th>Becomes</th></tr></thead><tbody>
                  {sel.spec.header.map((h: string) => {
                    const field = Object.entries(sel.spec.columns).find(([, c]) => c === h)?.[0];
                    return <tr key={h}><td className="mono">{h}</td><td>{field ? FIELD_LABEL[field] : <span className="mut">ignored</span>}</td></tr>;
                  })}
                </tbody></table>
                {!sel.builtin && <div className="foot"><button className="btn" onClick={() => setEdit(JSON.stringify(sel.spec, null, 2))}>Edit as JSON</button></div>}
              </>
            ) : (
              <>
                <textarea rows={22} value={edit} onChange={(e) => setEdit(e.target.value)} />
                <div className="foot"><button className="btn" onClick={() => setEdit(null)}>Cancel</button>
                  <button className="btn pri" onClick={() => run(() => { const spec = JSON.parse(edit); return put(`/formats/${sel.id}`, { name: spec.name ?? sel.name, spec }); })}>Save</button></div>
              </>
            )}
          </div>
        )}
      </div>
    </>
  );
}

const isLines = (spec: any) => spec?.pdf?.mode === "lines";

function metaLabel(key: string, v: any): string {
  return typeof v === "string" ? v : v?.label ?? `${key} (pattern)`;
}

function summaryLabel(fields: Record<string, string | string[]>): string {
  return Object.entries(fields ?? {}).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(" + ") : v}`).join(" · ");
}

/** Read-only view of a PDF format that matches each transaction as one or more lines. */
function LinesSpec({ spec }: { spec: any }) {
  const pdf = spec.pdf ?? {};
  const shapes: string[][] = pdf.records ?? (pdf.record ? [pdf.record] : []);
  return (
    <>
      <table className="small"><tbody>
        <tr><td className="mut">Layout</td><td>PDF, not a table: each transaction is {shapes[0]?.length ?? 1} line{shapes[0]?.length === 1 ? "" : "s"} matched by patterns</td></tr>
        {spec.detect?.text_any && <tr><td className="mut">Detected by</td><td>Lines in this layout + text “{spec.detect.text_any.join("” or “")}”</td></tr>}
        {pdf.ignore?.length > 0 && <tr><td className="mut">Ignored lines</td><td className="mono">{pdf.ignore.join("  ·  ")}</td></tr>}
        {pdf.sections?.length > 0 && <tr><td className="mut">Sections</td><td>{pdf.sections.map((s: any) => <div key={s.match}><span className="mono">{s.match}</span> → {s.sign === "credit" ? "money in" : "money out"}</div>)}</td></tr>}
        <tr><td className="mut">Otherwise</td><td>{pdf.default_sign === "credit" ? "money in" : "money out"}{pdf.credit_if && <> · money in when <span className="mono">{pdf.credit_if}</span></>}</td></tr>
        {spec.stop_at?.length > 0 && <tr><td className="mut">Stop at</td><td className="mono">{spec.stop_at.join(", ")}</td></tr>}
        <tr><td className="mut">Duplicate key</td><td>{(spec.dedupe ?? []).join(" + ")}</td></tr>
        {spec.meta && Object.keys(spec.meta).length > 0 && <tr><td className="mut">Reads</td><td>{Object.entries(spec.meta).map(([k, v]) => metaLabel(k, v)).join(" · ")}</td></tr>}
        {spec.summary?.style === "pairs" && <tr><td className="mut">Summary check</td><td>{summaryLabel(spec.summary.fields)}</td></tr>}
      </tbody></table>
      <h2 style={{ marginTop: 14 }}>Line patterns</h2>
      {shapes.map((shape, i) => (
        <ol key={i} className="small mono" style={{ paddingLeft: 18 }}>{shape.map((p) => <li key={p} style={{ wordBreak: "break-all", whiteSpace: "pre-wrap" }}>{p}</li>)}</ol>
      ))}
      <p className="small mut">Named groups (date, description, amount, …) say which part of a line becomes which field. See docs/formats.md.</p>
    </>
  );
}
