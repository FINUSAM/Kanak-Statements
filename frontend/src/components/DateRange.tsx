import { useEffect, useState } from "react";
import { monthOptions } from "../format";

/** A local date as YYYY-MM-DD (toISOString would give yesterday before 5:30 am in India). */
export function iso(d: Date) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
export function monthRange(m: string): [string, string] {
  const [y, mo] = m.split("-").map(Number);
  return [`${m}-01`, `${m}-${String(new Date(y, mo, 0).getDate()).padStart(2, "0")}`];
}
/** Quick picks for the date boxes: each fills From and To. */
export function presetRange(v: string): [string, string] {
  const now = new Date();
  if (v === "30d") return [iso(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 29)), iso(now)];
  if (v === "3m") return [iso(new Date(now.getFullYear(), now.getMonth() - 2, 1)), iso(now)];
  if (v === "year") return [`${now.getFullYear()}-01-01`, iso(now)];
  if (/^\d{4}-\d{2}$/.test(v)) return monthRange(v);
  return ["", ""];
}
export const PRESETS: [string, string][] = [["", "All time"], ["30d", "Last 30 days"], ["3m", "Last 3 months"], ["year", "This year"]];

/** A date box that only changes the filter once a whole date is in, or when you leave it. While you
 *  type, the browser reports "" (a part is half typed) and years like 0002: neither should filter. */
export function DateBox({ value, onChange, title }: { value: string; onChange: (v: string | null) => void; title: string }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const whole = (v: string) => /^\d{4}-\d{2}-\d{2}$/.test(v) && Number(v.slice(0, 4)) >= 1990;
  // typing "3" then "1" for the 31st passes through the 3rd: wait for a short pause before filtering
  useEffect(() => {
    if (text === value || !whole(text)) return;
    const t = setTimeout(() => onChange(text), 800);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return (
    <input type="date" value={text} title={title}
      onChange={(e) => setText(e.target.value)}
      onKeyDown={(e) => { if (e.key === "Enter" && whole(text) && text !== value) onChange(text); }}
      onBlur={(e) => {  // emptied on purpose clears it; half typed (badInput) goes back to what it was
        const v = e.target.value;
        if (!v && !e.target.validity.badInput) { if (value) onChange(null); }
        else if (!whole(v)) setText(value);
        else if (v !== value) onChange(v);
      }} />
  );
}

/** From and To date boxes plus quick picks (last 30 days, this year, a month). Either date may be empty;
 *  dates picked the wrong way round are swapped. */
export function DateRange({ from, to, onChange }: { from: string; to: string; onChange: (from: string | null, to: string | null) => void }) {
  const months = monthOptions(24);
  const set = (f: string | null, t: string | null) => (f && t && f > t ? onChange(t, f) : onChange(f, t));
  const pickValue = [...PRESETS.map(([v]) => v), ...months.map((m) => m.value)]
    .find((v) => { const [f, t] = presetRange(v); return f === from && t === to; }) ?? "custom";
  return (
    <span className="row" style={{ gap: 6 }}>
      <span className="mut small">From</span><DateBox value={from} onChange={(v) => set(v, to || null)} title="From this day (included)" />
      <span className="mut small">to</span><DateBox value={to} onChange={(v) => set(from || null, v)} title="Up to this day (included)" />
      <select value={pickValue} onChange={(e) => { const [f, t] = presetRange(e.target.value); set(f || null, t || null); }} title="Quick picks: fill From and To">
        {PRESETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        <optgroup label="Month">{months.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</optgroup>
        {pickValue === "custom" && <option value="custom" disabled>Your dates</option>}
      </select>
    </span>
  );
}
