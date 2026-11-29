import { ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { FlatAccount, invalidateAccounts, loadAccounts, onAccountsChanged } from "../api";
import { CreateAccountModal } from "./CreateAccount";

export function useAccounts(): FlatAccount[] {
  const [list, setList] = useState<FlatAccount[]>([]);
  useEffect(() => {
    let alive = true;
    const load = (force = false) => loadAccounts(force).then((a) => alive && setList(a));
    load();
    const off = onAccountsChanged(() => load()); // the cache was just cleared, so all pickers share one fetch
    return () => { alive = false; off(); };
  }, []);
  return list;
}

/** Fit a card into the window below where it starts, so a long list scrolls inside the card
 *  instead of the whole page scrolling. Re-fits when the window resizes or things above it
 *  (banners, filters) change height. Not on narrow screens, where the page stacks. */
export function useFitToWindow<T extends HTMLElement>(ready: unknown = true) {
  const ref = useRef<T>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let frame = 0;
    const fit = () => {
      if (window.innerWidth <= 860) { el.style.maxHeight = ""; return; }
      const top = el.getBoundingClientRect().top + window.scrollY;
      const pad = parseFloat(getComputedStyle(el.closest("main") ?? document.body).paddingBottom) || 0;
      const h = `${Math.max(240, Math.floor(window.innerHeight - top - pad))}px`;
      if (el.style.maxHeight !== h) el.style.maxHeight = h;
    };
    const later = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(fit); };
    fit();
    window.addEventListener("resize", later);
    // content above the card moves it down or up; watching <main> catches that
    const ro = new ResizeObserver(later);
    const main = el.closest("main");
    if (main) ro.observe(main);
    return () => { window.removeEventListener("resize", later); ro.disconnect(); cancelAnimationFrame(frame); };
  }, [ready]);
  return ref;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && onClose(); // a picker may have used this Esc
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`box${wide ? " wide" : ""}`}>
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  );
}

export function Drawer({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    // Esc closes the drawer unless a picker used it or a dialog is open on top
    const h = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && !document.querySelector(".modal") && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <>
      <div className="shade" onClick={onClose} />
      <aside className="drawer">{children}</aside>
    </>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  return error ? <div className="err">{error}</div> : null;
}

type Filter = (a: FlatAccount) => boolean;
export const pickable: Filter = (a) => !a.is_group && !a.archived;

const CREATE = "create" as const;
type Option = FlatAccount | null | typeof CREATE;

/** Searchable account picker: type any part of the path ("ajr", "food eat"), arrows + Enter to pick.
 *  The last option opens the "New group or account" dialog; a new account that fits the picker is selected. */
export function AccountSelect({ value, onChange, filter = pickable, placeholder = "Choose account…", accounts, style, className, allowCreate = true }: {
  value: number | null | undefined; onChange: (id: number | null) => void; filter?: Filter; placeholder?: string;
  accounts?: FlatAccount[]; style?: React.CSSProperties; className?: string; allowCreate?: boolean;
}) {
  const all = useAccounts();
  const list = (accounts ?? all).filter(filter);
  const label = (a: FlatAccount) => a.path.split(" › ").slice(1).join(" › ") || a.name;
  const selected = list.find((a) => a.id === value) ?? null;

  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState<string | null>(null); // name to prefill
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [pos, setPos] = useState<{ left: number; width: number; top?: number; bottom?: number; maxHeight: number } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const matches = list.filter((a) => { const p = a.path.toLowerCase(); return words.every((w) => p.includes(w)); });
  // first option clears the choice (only when not searching); last one creates a new account
  const options: Option[] = [...(words.length ? [] : [null]), ...matches, ...(allowCreate ? [CREATE] : [])];

  const place = () => {
    const r = inputRef.current?.getBoundingClientRect();
    if (!r) return;
    const below = window.innerHeight - r.bottom - 8, above = r.top - 8;
    const width = Math.max(r.width, 260), left = Math.min(r.left, window.innerWidth - width - 8);
    setPos(below >= 220 || below >= above
      ? { left, width, top: r.bottom + 2, maxHeight: Math.min(320, below) }
      : { left, width, bottom: window.innerHeight - r.top + 2, maxHeight: Math.min(320, above) });
  };
  function show() {
    if (open) return;
    setQuery("");
    setActive(Math.max(0, options.findIndex((o) => o !== CREATE && o?.id === value)));
    place();
    setOpen(true);
  }
  function pick(a: Option) {
    setOpen(false);
    setQuery("");
    if (a === CREATE) {
      inputRef.current?.blur();
      setCreating(query.trim());
    } else onChange(a ? a.id : null);
  }
  async function created(id: number) {
    setCreating(null);
    invalidateAccounts();
    const fresh = (await loadAccounts()).find((a) => a.id === id);
    if (fresh && filter(fresh)) onChange(id); // e.g. a new group can't be picked as a category
  }
  useEffect(() => {
    if (!open) return;
    const h = (e: Event) => { if (!listRef.current?.contains(e.target as Node)) place(); };
    window.addEventListener("scroll", h, true);
    window.addEventListener("resize", h);
    return () => { window.removeEventListener("scroll", h, true); window.removeEventListener("resize", h); };
  }, [open]);
  useEffect(() => { listRef.current?.querySelector(".on")?.scrollIntoView({ block: "nearest" }); }, [active, open]);

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) return show();
      const n = options.length;
      if (n) setActive((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + n) % n);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (open && options[active] !== undefined) pick(options[active]); else show();
    } else if (e.key === "Escape") {
      if (open) { e.preventDefault(); e.stopPropagation(); setOpen(false); setQuery(""); }
    }
  }

  let lastRoot = "";
  return (
    <span className={`acs${className ? ` ${className}` : ""}`} style={style}>
      <input ref={inputRef} value={open ? query : selected ? label(selected) : ""} placeholder={open && selected ? label(selected) : placeholder}
        onChange={(e) => { setQuery(e.target.value); setActive(0); if (!open) show(); }}
        onFocus={show} onClick={show} onBlur={() => { setOpen(false); setQuery(""); }} onKeyDown={onKey}
        role="combobox" aria-expanded={open} autoComplete="off" spellCheck={false} />
      {open && pos && (
        <div ref={listRef} className="acs-list" style={{ position: "fixed", left: pos.left, width: pos.width, top: pos.top, bottom: pos.bottom, maxHeight: pos.maxHeight }}
          onMouseDown={(e) => e.preventDefault()}>
          {words.length > 0 && matches.length === 0 && <div className="acs-empty">No account matches “{query}”</div>}
          {options.map((a, i) => {
            if (a === CREATE) {
              return (
                <div key="create" className={`acs-opt acs-create${i === active ? " on" : ""}`} onMouseEnter={() => setActive(i)} onClick={() => pick(a)}>
                  {query.trim() ? <>+ Create “{query.trim()}”…</> : "+ New group or account…"}
                </div>
              );
            }
            const root = a ? a.path.split(" › ")[0] : "";
            const head = a && root !== lastRoot ? <div className="acs-root">{root}</div> : null;
            if (a) lastRoot = root;
            return (
              <div key={a ? a.id : "none"}>
                {head}
                <div className={`acs-opt${i === active ? " on" : ""}${a && a.id === value ? " sel" : ""}${a ? "" : " mut"}`}
                  onMouseEnter={() => setActive(i)} onClick={() => pick(a)}>{a ? label(a) : placeholder}</div>
              </div>
            );
          })}
        </div>
      )}
      {creating !== null && createPortal(
        <CreateAccountModal initialName={creating} parentId={selected?.parent_id} onClose={() => setCreating(null)} onDone={created} />,
        document.body,
      )}
    </span>
  );
}

export function StatusPill({ status, by }: { status: string; by?: string | null }) {
  if (status === "uncategorized") return <span className="pill y">Uncategorized</span>;
  if (status === "transfer_pending") return <span className="pill y">Transfer? pick account</span>;
  if (status === "transfer") return <span className="pill b">Transfer</span>;
  if (status === "linked") return <span className="pill">Linked</span>;
  return by === "rule" ? <span className="pill">rule</span> : by === "payee" ? <span className="pill">payee</span> : null;
}

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    fn().then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => alive && setError(e.message))
      .finally(() => alive && setLoading(false));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  useEffect(() => {  // an undo elsewhere changed the data
    const on = () => setTick((t) => t + 1);
    window.addEventListener("kanak:reload", on);
    return () => window.removeEventListener("kanak:reload", on);
  }, []);
  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}

/** Pick any number of accounts, groups included (a group means everything under it).
 *  Shows as one button ("Savings, Cash +2"); the list opens below with a search box and checkboxes.
 *  With onExcludeChange, a switch at the top turns the ticks into "leave these out" ("All except Cash"). */
export function AccountMultiSelect({ value, onChange, placeholder = "All accounts", style, exclude = false, onExcludeChange }: {
  value: number[]; onChange: (ids: number[]) => void; placeholder?: string; style?: React.CSSProperties;
  exclude?: boolean; onExcludeChange?: (exclude: boolean) => void;
}) {
  const all = useAccounts().filter((a) => !a.archived && a.parent_id !== null);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const box = useRef<HTMLSpanElement>(null);
  const byId = new Map(all.map((a) => [a.id, a]));
  const chosen = new Set(value);
  // a ticked group ticks everything under it
  const implied = (a: FlatAccount): boolean => {
    for (let p = a.parent_id; p !== null; p = byId.get(p)?.parent_id ?? null) if (chosen.has(p)) return true;
    return false;
  };
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); setOpen(false); } };
    document.addEventListener("mousedown", away);
    window.addEventListener("keydown", esc, true);
    return () => { document.removeEventListener("mousedown", away); window.removeEventListener("keydown", esc, true); };
  }, [open]);

  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const list = all.filter((a) => { const p = a.path.toLowerCase(); return words.every((w) => p.includes(w)); });
  const toggle = (id: number) => {
    if (chosen.has(id)) return onChange(value.filter((v) => v !== id));
    // ticking a group drops its members that were ticked one by one: the group covers them
    const under = (a: FlatAccount | undefined): boolean => { for (let p = a?.parent_id ?? null; p !== null; p = byId.get(p)?.parent_id ?? null) if (p === id) return true; return false; };
    onChange([...value.filter((v) => !under(byId.get(v))), id]);
  };
  const names = value.map((id) => byId.get(id)?.name).filter(Boolean) as string[];
  const some = names.length === 0 ? "" : names.length <= 2 ? names.join(", ") : `${names.slice(0, 2).join(", ")} +${names.length - 2}`;
  const label = names.length === 0 ? placeholder : exclude ? `All except ${some}` : some;
  let lastRoot = "";
  return (
    <span className="ms" style={style} ref={box}>
      <button type="button" className={`ms-btn${names.length ? " on" : ""}${names.length && exclude ? " except" : ""}`} onClick={() => { setOpen(!open); setQuery(""); }} title={(exclude ? "Leaving out: " : "") + names.join(", ")}>{label}</button>
      {open && (
        <div className="acs-list ms-list">
          <div className="ms-head">
            {onExcludeChange && <div className="tabs ms-mode">
              <button type="button" className={exclude ? "" : "on"} onClick={() => onExcludeChange(false)} title="Show only entries in the ticked accounts">Show only</button>
              <button type="button" className={exclude ? "on" : ""} onClick={() => onExcludeChange(true)} title="Show everything except entries that touch the ticked accounts">Leave out</button>
            </div>}
            <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Find an account or group…" />
          </div>
          <div className="ms-body">
            {list.length === 0 && <div className="acs-empty">No account matches “{query}”</div>}
            {list.map((a) => {
              const parts = a.path.split(" › ");
              const root = parts[0];
              const head = root !== lastRoot ? <div className="acs-root">{root}</div> : null;
              lastRoot = root;
              const inGroup = implied(a);
              return (
                <div key={a.id}>
                  {head}
                  <label className={`ms-opt${a.is_group ? " grp" : ""}${inGroup ? " mut" : ""}`} style={{ paddingLeft: 12 + (words.length ? 0 : (parts.length - 2) * 14) }}>
                    <input type="checkbox" checked={chosen.has(a.id) || inGroup} disabled={inGroup} onChange={() => toggle(a.id)} />
                    {words.length ? parts.slice(1).join(" › ") : a.name}{a.is_group && <span className="mut small"> · all</span>}
                  </label>
                </div>
              );
            })}
          </div>
          <div className="ms-foot">
            <button type="button" className="btn sm" disabled={!value.length} onClick={() => onChange([])}>Clear</button>
            <span className="mut small">{value.length ? `${value.length} ${exclude ? "left out" : "chosen"}` : "none ticked: all accounts"}</span>
            <button type="button" className="btn sm pri" onClick={() => setOpen(false)}>Done</button>
          </div>
        </div>
      )}
    </span>
  );
}
