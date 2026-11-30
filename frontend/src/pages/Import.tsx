import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError, Check, FlatAccount, get, invalidateAccounts, notifyChanged, post, STATEMENT_KINDS } from "../api";
import { AccountSelect, ErrorBox, Modal, useAccounts, useAsync } from "../components/common";
import { fdate, inr } from "../format";

type GridRow = { row: number; cells: string[] };
type Grid = { name: string; total_rows: number; head: GridRow[]; tail: GridRow[]; max_cols: number };
type Detection = { format_id: number; name: string; version: number; builtin: boolean; score: number; reasons: string[] };
type Upload = { batch_id: number; file_kind: string; filename: string; detections: Detection[]; grid: Grid[]; already_imported: { batch_id: number; date: string } | null;
  password_protected: boolean; used_saved_password: boolean; password_saved: boolean };

const STEPS = ["Upload", "Detect format", "Map columns", "Review & import"];

export default function ImportPage() {
  const accounts = useAccounts();
  const [step, setStep] = useState(0);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [upload, setUpload] = useState<Upload | null>(null);
  const [formatId, setFormatId] = useState<number | null>(null);
  const [preview, setPreview] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const history = useAsync(() => get("/imports"), [result]);

  async function runPreview(fid: number) {
    if (!upload || !accountId) return;
    setBusy(true); setError(null);
    try {
      setPreview(await post(`/imports/${upload.batch_id}/preview`, { account_id: accountId, format_id: fid }));
      setFormatId(fid);
      setStep(3);
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  async function commit() {
    if (!upload) return;
    setBusy(true); setError(null);
    try {
      setResult(await post(`/imports/${upload.batch_id}/commit`));
      invalidateAccounts();
      notifyChanged();
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  function restart() {
    setStep(0); setUpload(null); setPreview(null); setResult(null); setFormatId(null); setError(null);
  }

  return (
    <>
      <div className="head"><div><h1>Import statement</h1><p>CSV, XLS, XLSX or PDF · one account at a time</p></div>
        {step > 0 && !result && <div className="act"><button className="btn" onClick={restart}>Start over</button></div>}</div>
      <div className="steps">
        {STEPS.map((s, i) => <div key={s} className={`step${i === step ? " on" : ""}${i < step ? " done" : ""}`}><b>{i + 1}</b>{s}</div>)}
      </div>
      <ErrorBox error={error} />

      {step === 0 && (
        <UploadStep accounts={accounts} accountId={accountId} setAccountId={setAccountId}
          onUploaded={(u) => { setUpload(u); if (u.detections.length) { setFormatId(u.detections[0].format_id); setStep(1); } else setStep(2); }} />
      )}

      {step === 1 && upload && (
        <section className="card">
          <h2>Format detection</h2>
          {upload.used_saved_password && <div className="small mut" style={{ marginBottom: 8 }}>🔒 Opened with the password saved for this account.</div>}
          {upload.already_imported && <div className="err">This exact file was already imported on {fdate(upload.already_imported.date, true)}. Its rows will show as duplicates.</div>}
          {upload.detections.map((d) => (
            <div key={d.format_id} className={`match${formatId === d.format_id ? " on" : ""}`} onClick={() => setFormatId(d.format_id)}>
              <input type="radio" checked={formatId === d.format_id} readOnly />
              <div>
                <b>{d.name}</b> <span className="pill">{d.builtin ? "Built-in" : "Custom"}</span> <span className="pill">v{d.version}</span> <span className="pill g">match {d.score}%</span>
                <ul className="small" style={{ margin: "6px 0 0", paddingLeft: 18 }}>{d.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
              </div>
            </div>
          ))}
          <p className="small mut">If none of these is right, map the columns yourself. You can save the result as a new custom format.</p>
          <div className="foot">
            <button className="btn" onClick={() => setStep(2)}>Map columns myself</button>
            <button className="btn pri" disabled={!formatId || busy} onClick={() => formatId && runPreview(formatId)}>Use this format →</button>
          </div>
        </section>
      )}

      {step === 2 && upload && <Wizard upload={upload} onBack={() => setStep(upload.detections.length ? 1 : 0)} onSaved={(fid) => runPreview(fid)} busy={busy} />}

      {step === 3 && preview && !result && <PreviewStep p={preview} busy={busy} onBack={() => setStep(upload?.detections.length ? 1 : 2)} onCommit={commit} />}

      {result && (
        <section className="card">
          <h2>Imported {result.imported} transactions</h2>
          <ul>
            <li>{result.duplicates_skipped} already-imported rows skipped</li>
            <li>{result.by_rule} categorized by rules{result.by_payee ? `, ${result.by_payee} by payee` : ""}</li>
            {result.transfer_pending > 0 && <li>{result.transfer_pending} look like transfers or card payments: pick the account</li>}
            <li>{result.uncategorized} left for you to review</li>
            {result.notes.map((n: string) => <li key={n}>{n}</li>)}
          </ul>
          <div className="row">
            <Link className="btn pri" to="/transactions?status=review">Review uncategorized →</Link>
            <Link className="btn" to="/">Dashboard</Link>
            <button className="btn" onClick={restart}>Import another file</button>
          </div>
        </section>
      )}

      <History data={history.data} reload={history.reload} />
    </>
  );
}

// ---------------- step 1: upload ----------------

function UploadStep({ accounts, accountId, setAccountId, onUploaded }: {
  accounts: FlatAccount[]; accountId: number | null; setAccountId: (n: number | null) => void; onUploaded: (u: Upload) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [password, setPassword] = useState("");
  const [needPw, setNeedPw] = useState(false);
  const [remember, setRemember] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [hover, setHover] = useState(false);
  const [creating, setCreating] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const statementAccounts = (a: FlatAccount) => !a.is_group && !a.archived && STATEMENT_KINDS.includes(a.kind) && a.kind !== "cash";

  async function send() {
    if (!file) return;
    setBusy(true); setError(null);
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);
    if (accountId) form.append("account_id", String(accountId));
    if (password && remember) form.append("remember", "true");
    try {
      const up = await api<Upload>("/imports", { form });
      if (up.password_saved !== !!selected?.has_file_password) invalidateAccounts();
      onUploaded(up);
    } catch (e) {
      const err = e as ApiError;
      if (err.code === "password_required") { setNeedPw(true); setError("This file is password-protected. Enter its password."); }
      else if (err.code === "wrong_password") { setNeedPw(true); setError("That password did not open the file."); }
      else if (err.code === "saved_password_wrong") { setNeedPw(true); setError(err.message); }
      else setError(err.message);
    } finally { setBusy(false); }
  }

  const selected = accounts.find((a) => a.id === accountId);
  const noAccounts = accounts.length > 0 && !accounts.some(statementAccounts);
  return (
    <section className="card">
      <h2>Which account is this statement for?</h2>
      <div className="row">
        <AccountSelect value={accountId} onChange={setAccountId} filter={statementAccounts} placeholder="Choose a bank or card account…" style={{ minWidth: 320 }} />
        <button className="btn" onClick={() => setCreating(true)}>+ New account</button>
      </div>
      {noAccounts && <p className="small mut">You have no bank or card accounts yet. Create one first.</p>}
      {selected?.has_file_password && !needPw && <p className="small mut">🔒 A statement password is saved for {selected.name}; password-protected files open without asking.</p>}
      <div className={`drop${hover ? " hover" : ""}`} onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setHover(true); }} onDragLeave={() => setHover(false)}
        onDrop={(e) => { e.preventDefault(); setHover(false); const f = e.dataTransfer.files[0]; if (f) { setFile(f); setNeedPw(false); setError(null); } }}>
        {file ? <><b>{file.name}</b> · {(file.size / 1024).toFixed(0)} KB · click to choose another</> : <>Drop a .csv, .xls, .xlsx or .pdf file here, or <a>browse</a></>}
        <input ref={input} type="file" accept=".csv,.xls,.xlsx,.txt,.pdf" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) { setFile(f); setNeedPw(false); setError(null); } }} />
      </div>
      {needPw && (
        <div className="f" style={{ maxWidth: 320 }}><label>File password</label>
          <input type="password" autoFocus value={password} onChange={(e) => setPassword(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} />
          <label className="small" style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 6, color: "var(--ink)" }}>
            <input type="checkbox" checked={remember} disabled={!accountId} onChange={(e) => setRemember(e.target.checked)} />
            Remember for {selected ? selected.name : "this account"} (saved encrypted on this computer)
          </label>
        </div>
      )}
      <ErrorBox error={error} />
      <div className="foot"><button className="btn pri" disabled={!file || !accountId || busy} onClick={send}>{busy ? "Reading…" : "Next: detect format →"}</button></div>
      {creating && <QuickAccount onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); setAccountId(id); }} />}
    </section>
  );
}

function QuickAccount({ onClose, onCreated }: { onClose: () => void; onCreated: (id: number) => void }) {
  const accounts = useAccounts();
  const [name, setName] = useState("");
  const [kind, setKind] = useState("bank");
  const [last4, setLast4] = useState("");
  const [error, setError] = useState<string | null>(null);
  const parentPath = kind === "credit_card" ? "Liabilities › Credit cards" : kind === "wallet" ? "Assets › Cash & wallets" : kind === "loan" ? "Liabilities › Loans" : "Assets › Bank accounts";
  async function save() {
    const parent = accounts.find((a) => a.path === parentPath);
    try {
      const r = await post("/accounts", { name, parent_id: parent?.id, kind, last4: last4 || null });
      invalidateAccounts();
      onCreated(r.id);
    } catch (e: any) { setError(e.message); }
  }
  return (
    <Modal title="New account" onClose={onClose}>
      <div className="f"><label>Name</label><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. SBI Savings" /></div>
      <div className="row">
        <div className="f" style={{ flex: 1 }}><label>Kind</label>
          <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="bank">Bank account</option><option value="credit_card">Credit card</option><option value="wallet">Wallet</option><option value="loan">Loan</option></select></div>
        <div className="f" style={{ flex: 1 }}><label>Last 4 digits (optional)</label><input value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, "").slice(-4))} /></div>
      </div>
      <p className="small mut">Goes under {parentPath}. You can move it later.</p>
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onClose}>Cancel</button><button className="btn pri" disabled={!name.trim()} onClick={save}>Create</button></div>
    </Modal>
  );
}

// ---------------- step 2: mapping wizard ----------------

const FIELDS: [string, string][] = [
  ["", "— ignore —"], ["date", "Date"], ["description", "Description"], ["ref", "Reference no."],
  ["debit", "Debit (money out)"], ["credit", "Credit (money in)"], ["amount", "Amount"], ["drcr", "Dr/Cr flag"], ["balance", "Balance"],
];
const DATE_FORMATS: [string, string][] = [
  ["%d/%m/%Y", "DD/MM/YYYY (01/11/2026)"], ["%d/%m/%y", "DD/MM/YY (01/11/26)"], ["%d-%m-%Y", "DD-MM-YYYY"], ["%d-%m-%y", "DD-MM-YY"],
  ["%d %b '%y", "DD Mon 'YY (16 Aug '26)"], ["%d %b %Y", "DD Mon YYYY"], ["%d-%b-%Y", "DD-Mon-YYYY"], ["%d-%b-%y", "DD-Mon-YY"],
  ["%Y-%m-%d", "YYYY-MM-DD"], ["%d.%m.%Y", "DD.MM.YYYY"],
];

function Wizard({ upload, onBack, onSaved, busy }: { upload: Upload; onBack: () => void; onSaved: (fid: number) => void; busy: boolean }) {
  const [sheet, setSheet] = useState(0);
  const [headerRow, setHeaderRow] = useState<number | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [style, setStyle] = useState("debit_credit");
  const [dateFmt, setDateFmt] = useState("%d/%m/%Y");
  const [stopAt, setStopAt] = useState("");
  const [dedupe, setDedupe] = useState("date,amount,balance");
  const [invert, setInvert] = useState(false);
  const [name, setName] = useState("");
  const [test, setTest] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    get(`/imports/${upload.batch_id}/suggest`).then((s) => {
      setSheet(s.sheet ?? 0);
      if (s.header_row) setHeaderRow(s.header_row);
      setMapping(s.columns ?? {});
      if (s.amount_style) setStyle(s.amount_style);
      if (s.date_format) setDateFmt(s.date_format);
      if (s.columns?.ref) setDedupe("ref");
    }).catch(() => {});
  }, [upload.batch_id]);

  const grid = upload.grid[sheet];
  const header = useMemo(() => grid?.head.find((r) => r.row === headerRow)?.cells ?? [], [grid, headerRow]);
  const spec = useMemo(() => ({
    header: header.filter((h) => h.trim()),
    columns: mapping, amount_style: style, date_formats: [dateFmt], invert_sign: invert,
    stop_at: stopAt.trim() ? [stopAt.trim()] : [], dedupe: dedupe.split(","),
    description: { join_lines: "space" },
  }), [header, mapping, style, dateFmt, invert, stopAt, dedupe]);

  useEffect(() => {
    if (!headerRow) return;
    const t = setTimeout(() => {
      post("/formats/test", { batch_id: upload.batch_id, spec }).then(setTest).catch((e) => setTest({ ok: false, errors: [e.message] }));
    }, 350);
    return () => clearTimeout(t);
  }, [spec, headerRow, upload.batch_id]);

  function setColumn(colName: string, field: string) {
    const m = Object.fromEntries(Object.entries(mapping).filter(([f, c]) => c !== colName && f !== field));
    if (field) m[field] = colName;
    setMapping(m);
  }

  async function save() {
    setError(null);
    try {
      const f = await post("/formats", { name: name.trim() || `${upload.filename} format`, spec });
      onSaved(f.id);
    } catch (e: any) { setError(e.message); }
  }

  if (!grid) return <div className="card">This file has no readable sheet.</div>;
  return (
    <section className="card">
      <div className="row"><h2 style={{ margin: 0 }}>Map columns</h2><span className="spacer" />
        <Link className="small" to="/formats" target="_blank" title="Opens in a new tab, so this one keeps your work">See how the built-in formats are set up ↗</Link></div>
      <p className="small mut" style={{ marginTop: 4 }}>Click a row number to mark the <b>header row</b>. Pick what each column means. Everything above the header is ignored; rows without a valid date are skipped.</p>
      {upload.file_kind === "pdf" && (
        <div className="banner" style={{ marginBottom: 10 }}>
          <div><b>PDF:</b> each line of the PDF is a row here and each separate piece of text is a cell, so cells may not line up yet.
            Mark the table's header row and map its columns: when the file is read, every piece of text goes under the header it sits beneath,
            wrapped descriptions are joined, and the header repeated on each page is ignored. Check the parsed rows below.
            If the statement isn't a table (a phone-style list), it needs a line-based format: see <span className="mono">docs/formats.md</span>.</div>
        </div>
      )}
      {upload.grid.length > 1 && (
        <div className="f" style={{ maxWidth: 240 }}><label>Sheet</label>
          <select value={sheet} onChange={(e) => { setSheet(Number(e.target.value)); setHeaderRow(null); }}>{upload.grid.map((g, i) => <option key={i} value={i}>{g.name}</option>)}</select></div>
      )}
      <div className="scroll" style={{ maxHeight: 420, overflowY: "auto", border: "1px solid var(--line)", borderRadius: 8 }}>
        <table className="raw">
          <tbody>
            {headerRow && (
              <tr className="map"><td />
                {Array.from({ length: grid.max_cols }, (_, ci) => {
                  const col = header[ci] ?? "";
                  const field = Object.entries(mapping).find(([, c]) => c === col && col)?.[0] ?? "";
                  return <td key={ci}>{col.trim() ? (
                    <select className={field ? "set" : ""} value={field} onChange={(e) => setColumn(col, e.target.value)}>
                      {FIELDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                    </select>) : null}</td>;
                })}
              </tr>
            )}
            {grid.head.map((r) => (
              <tr key={r.row} className={headerRow && r.row < headerRow ? "meta" : r.row === headerRow ? "hdr" : ""}>
                <td className="rn" title="Use as header row" onClick={() => setHeaderRow(r.row)}>{r.row}</td>
                {Array.from({ length: grid.max_cols }, (_, ci) => <td key={ci} title={r.cells[ci]}>{r.cells[ci] ?? ""}</td>)}
              </tr>
            ))}
            {grid.tail.length > 0 && <tr><td className="rn">…</td><td colSpan={grid.max_cols} className="mut">…</td></tr>}
            {grid.tail.map((r) => (
              <tr key={r.row}><td className="rn">{r.row}</td>{Array.from({ length: grid.max_cols }, (_, ci) => <td key={ci} title={r.cells[ci]}>{r.cells[ci] ?? ""}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(220px,1fr))", marginTop: 14 }}>
        <div className="f"><label>Amount style</label>
          <select value={style} onChange={(e) => setStyle(e.target.value)}>
            <option value="debit_credit">Separate debit &amp; credit columns</option>
            <option value="amount_drcr_column">One amount column + Dr/Cr column</option>
            <option value="signed">One signed amount column (− = money out)</option>
            <option value="amount_drcr_suffix">Amount with “Dr”/“Cr” at the end</option>
          </select></div>
        <div className="f"><label>Date format</label>
          <select value={dateFmt} onChange={(e) => setDateFmt(e.target.value)}>{DATE_FORMATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></div>
        <div className="f"><label>Stop reading at the row starting with (optional)</label><input value={stopAt} onChange={(e) => setStopAt(e.target.value)} placeholder="e.g. Statement Summary" /></div>
        <div className="f"><label>Duplicate check uses</label>
          <select value={dedupe} onChange={(e) => setDedupe(e.target.value)}>
            <option value="date,amount,balance">Date + amount + balance (needs a balance column)</option>
            <option value="ref">Reference no. (when every row has a unique one)</option>
            <option value="date,amount,description">Date + amount + description</option>
          </select></div>
        <div className="f"><label>Signs</label><label className="small" style={{ color: "var(--ink)" }}><input type="checkbox" checked={invert} onChange={(e) => setInvert(e.target.checked)} /> Flip signs (card files where purchases are positive)</label></div>
        <div className="f"><label>Save format as</label><input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Federal Bank · Savings" /></div>
      </div>

      {test && (
        <div style={{ marginTop: 8 }}>
          {!test.ok ? <div className="err">{test.errors.join("; ")}</div> : (
            <>
              <div className="ok-box">Found {test.rows_found} transaction rows{test.skipped_count ? `, skipped ${test.skipped_count} non-transaction rows` : ""}{test.reversed ? " (file is newest-first; it will be reversed)" : ""}.</div>
              <div className="scroll"><table>
                <thead><tr><th>Date</th><th>Description</th><th>Ref</th><th className="num">Amount</th><th className="num">Balance</th></tr></thead>
                <tbody>{test.rows.slice(0, 8).map((r: any) => (
                  <tr key={r.row}><td>{fdate(r.date, true)}</td><td className="rd">{r.description}</td><td className="small mut">{r.ref}</td>
                    <td className={`num ${r.amount < 0 ? "neg" : "pos"}`}>{inr(r.amount, { sign: true })}</td><td className="num">{inr(r.balance)}</td></tr>))}</tbody>
              </table></div>
            </>
          )}
        </div>
      )}
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onBack}>← Back</button>
        <button className="btn pri" disabled={!test?.ok || !test.rows_found || busy} onClick={save}>Save format &amp; review →</button></div>
    </section>
  );
}

// ---------------- step 3: preview ----------------

function CheckIcon({ s }: { s: Check["status"] }) {
  return s === "pass" ? <span className="check-ok">✓</span> : s === "fail" ? <span className="check-fail">✗</span> : s === "warn" ? <span className="check-warn">!</span> : <span className="mut">–</span>;
}

function PreviewStep({ p, busy, onBack, onCommit }: { p: any; busy: boolean; onBack: () => void; onCommit: () => void }) {
  const [showDup, setShowDup] = useState(false);
  const [showSkipped, setShowSkipped] = useState(false);
  const fails = p.checks.filter((c: Check) => c.status === "fail");
  const failed = fails.length > 0;
  // A gap to the statements already imported is about what's missing, not about this file
  const onlyGap = failed && fails.every((c: Check) => c.key === "continuity");
  const rows = p.rows.filter((r: any) => showDup || !r.duplicate);
  return (
    <section>
      <div className="grid tiles" style={{ marginBottom: 16 }}>
        <div className="card tile"><div className="v">{p.rows_found}</div><div className="l">transaction rows found</div></div>
        <div className="card tile"><div className="v pos">{p.rows_new}</div><div className="l">new, will be imported</div></div>
        <div className="card tile"><div className="v mut">{p.rows_duplicate}</div><div className="l">already imported · skipped</div></div>
        <div className="card tile"><div className="v">{p.auto_categorized}</div><div className="l">auto-categorized · {p.rows_new - p.auto_categorized} left for review</div></div>
        <div className="card tile"><div className="v" style={{ fontSize: 16 }}>{fdate(p.period_from, true)} – {fdate(p.period_to, true)}</div><div className="l">statement period{p.header_row ? ` · header at row ${p.header_row}` : ""}</div></div>
        {p.summary?.due != null && (
          <div className="card tile"><div className="v neg" style={{ fontSize: 16 }}>{inr(p.summary.due)}</div>
            <div className="l">total due{p.meta?.due_date ? ` by ${fdate(p.meta.due_date, true)}` : ""}{p.summary.min_due != null ? ` · min ${inr(p.summary.min_due)}` : ""}</div></div>
        )}
      </div>
      <div className="card" style={{ marginBottom: 16 }}>
        <h2>Checks</h2>
        <table><tbody>
          {p.checks.map((c: Check) => <tr key={c.key}><td style={{ width: 200 }}><CheckIcon s={c.status} /> {c.label}</td><td>{c.detail}</td></tr>)}
        </tbody></table>
        {failed && (onlyGap
          ? <div className="warnbox">This file reads correctly, but it doesn't join up with the statements you already have (see Continuity): a statement in between is probably missing. It's safe to import; import the missing one too and this clears up.</div>
          : <div className="err">A check failed. You can still import, but look at the rows first: the file may be cut off or the wrong format may be selected.</div>)}
        {p.skipped_count > 0 && (
          <div className="small" style={{ marginTop: 8 }}>
            {p.skipped_count} non-transaction rows were skipped. <button className="btn link" onClick={() => setShowSkipped(!showSkipped)}>{showSkipped ? "hide" : "show"}</button>
            {showSkipped && <ul className="mono">{p.skipped.map((s: any) => <li key={s.row}>row {s.row}: {s.reason} · {s.cells.join(" | ")}</li>)}</ul>}
          </div>
        )}
      </div>
      <div className="card scroll">
        <div className="row" style={{ marginBottom: 8 }}><h2 style={{ margin: 0 }}>Preview</h2><span className="spacer" />
          {p.rows_duplicate > 0 && <label className="small"><input type="checkbox" checked={showDup} onChange={(e) => setShowDup(e.target.checked)} /> show already-imported rows</label>}</div>
        <table>
          <thead><tr><th>Status</th><th>Date</th><th>Payee</th><th>Category</th><th className="num">Amount</th><th className="num">Balance</th></tr></thead>
          <tbody>
            {rows.slice(0, 400).map((r: any) => (
              <tr key={r.row} className={r.duplicate ? "dup" : ""}>
                <td>{r.duplicate ? <span className="pill">Already imported</span> : <span className="pill g">New</span>}</td>
                <td>{fdate(r.date)}</td>
                <td>{r.payee}<div className="rd" title={r.raw_description}>{r.type_code ? `${r.type_code} · ` : ""}{r.description}</div></td>
                <td>{r.duplicate ? "" : r.category ? <>{r.category} <span className="pill" title={r.category_source}>{r.category_source?.startsWith("rule") ? "rule" : "payee"}</span></> : <span className="pill y">Uncategorized</span>}</td>
                <td className={`num ${r.amount < 0 ? "neg" : "pos"}`}>{inr(r.amount, { sign: true })}</td>
                <td className="num">{inr(r.balance)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length > 400 && <p className="small mut">Showing the first 400 rows.</p>}
        <div className="foot"><button className="btn" onClick={onBack}>← Back</button>
          <button className="btn pri" disabled={busy || p.rows_new === 0} onClick={onCommit}>{busy ? "Importing…" : `Import ${p.rows_new} transactions`}</button></div>
      </div>
    </section>
  );
}

// ---------------- history ----------------

function History({ data, reload }: { data: any[] | null; reload: () => void }) {
  const nav = useNavigate();
  const [error, setError] = useState<string | null>(null);
  if (!data || data.length === 0) return null;
  async function undo(id: number) {
    if (!window.confirm("Undo this import? All its transactions (and categories you set on them) will be removed.")) return;
    try { await post(`/imports/${id}/undo`); reload(); invalidateAccounts(); notifyChanged(); } catch (e: any) { setError(e.message); }
  }
  return (
    <section className="card scroll" style={{ marginTop: 24 }}>
      <h2>Import history</h2>
      <ErrorBox error={error} />
      <table>
        <thead><tr><th>#</th><th>File</th><th>Account</th><th>Period</th><th className="num">New</th><th className="num">Dupes</th><th>Checks</th><th /></tr></thead>
        <tbody>
          {data.map((b) => (
            <tr key={b.id} className={b.status === "undone" ? "dup" : ""}>
              <td>{b.id}</td><td className="small">{b.filename}</td><td>{b.account}</td>
              <td className="small">{fdate(b.period_from, true)} – {fdate(b.period_to, true)}</td>
              <td className="num">{b.rows_new}</td><td className="num">{b.rows_duplicate}</td>
              <td>{b.checks.map((c: Check) => <span key={c.key} title={`${c.label}: ${c.detail}`} style={{ marginRight: 4 }}><CheckIcon s={c.status} /></span>)}</td>
              <td className="num">{b.status === "committed" ? <>
                <button className="btn sm" onClick={() => nav(`/transactions?batch=${b.id}`)}>View</button>{" "}
                <button className="btn sm danger" onClick={() => undo(b.id)}>Undo</button></> : <span className="pill">undone</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
