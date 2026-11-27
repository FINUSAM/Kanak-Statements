import { ReactNode, useEffect, useState } from "react";
import { FlatAccount, loadAccounts, onAccountsChanged } from "../api";

export function useAccounts(): FlatAccount[] {
  const [list, setList] = useState<FlatAccount[]>([]);
  useEffect(() => {
    let alive = true;
    const load = (force = false) => loadAccounts(force).then((a) => alive && setList(a));
    load();
    const off = onAccountsChanged(() => load(true));
    return () => { alive = false; off(); };
  }, []);
  return list;
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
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
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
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

/** A <select> of accounts, grouped by top-level type, showing the path without the root. */
export function AccountSelect({ value, onChange, filter = pickable, placeholder = "Choose account…", accounts, style, className }: {
  value: number | null | undefined; onChange: (id: number | null) => void; filter?: Filter; placeholder?: string;
  accounts?: FlatAccount[]; style?: React.CSSProperties; className?: string;
}) {
  const all = useAccounts();
  const list = (accounts ?? all).filter(filter);
  const groups: Record<string, FlatAccount[]> = {};
  for (const a of list) (groups[a.path.split(" › ")[0]] ??= []).push(a);
  return (
    <select value={value ?? ""} onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)} style={style} className={className}>
      <option value="">{placeholder}</option>
      {Object.entries(groups).map(([root, accs]) => (
        <optgroup key={root} label={root}>
          {accs.map((a) => (
            <option key={a.id} value={a.id}>{a.path.split(" › ").slice(1).join(" › ") || a.name}</option>
          ))}
        </optgroup>
      ))}
    </select>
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
  return { data, error, loading, reload: () => setTick((t) => t + 1) };
}
