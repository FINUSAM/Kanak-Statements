// Thin client for the FastAPI backend. All money values are integer paise.

export class ApiError extends Error {
  status: number;
  code?: string;
  constructor(message: string, status: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

type Opts = { method?: string; body?: unknown; form?: FormData };

export async function api<T = any>(path: string, opts: Opts = {}): Promise<T> {
  const init: RequestInit = { method: opts.method ?? (opts.body || opts.form ? "POST" : "GET") };
  if (opts.form) init.body = opts.form;
  else if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(`/api${path}`, init);
  const note = res.ok ? res.headers.get("X-Activity") : null;
  if (note) {
    try { window.dispatchEvent(new CustomEvent("kanak:activity", { detail: JSON.parse(decodeURIComponent(note)) })); } catch { /* no pop-up */ }
  }
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) {
    let msg = data?.detail ?? res.statusText;
    if (Array.isArray(msg)) msg = msg.map((d: any) => d.msg).join("; ");
    throw new ApiError(String(msg), res.status, data?.code);
  }
  return data as T;
}

export const get = <T = any>(p: string) => api<T>(p);
export const post = <T = any>(p: string, body?: unknown) => api<T>(p, { method: "POST", body: body ?? {} });
export const put = <T = any>(p: string, body: unknown) => api<T>(p, { method: "PUT", body });
export const patch = <T = any>(p: string, body: unknown) => api<T>(p, { method: "PATCH", body });
export const del = <T = any>(p: string) => api<T>(p, { method: "DELETE" });

export type RootType = "asset" | "liability" | "income" | "expense" | "equity";

export interface FlatAccount {
  id: number; name: string; path: string; parent_id: number | null; root_type: RootType;
  kind: string; is_group: boolean; system: boolean; archived: boolean; last4: string | null;
  has_file_password?: boolean; last_used?: string | null;
}

export interface AccountNode {
  id: number; name: string; parent_id: number | null; root_type: RootType; kind: string;
  is_group: boolean; system: boolean; archived: boolean; last4: string | null;
  opening_balance: number; opening_date: string | null; balance: number; activity: number; has_file_password?: boolean;
  imported_to: string | null; children: AccountNode[];
}

export interface TxnLine { id: number; account_id: number; account: string; amount: number; memo: string | null; is_source: boolean }

export interface Txn {
  id: number; date: string; account_id: number | null; account: string | null; payee_id: number | null; payee: string | null;
  description: string; raw_description: string; type_code: string | null; ref: string | null; upi: string | null;
  amount: number; is_manual: boolean; statement_balance: number | null; status: string; categorized_by: string | null;
  rule: string | null; linked_to_id: number | null; batch_id: number | null; notes: string | null;
  opening_for?: number | null;  // set on an account's opening balance entry
  lines: TxnLine[]; counter_count: number;
  /** Only when the list is filtered to an account this entry didn't come from: the entry from that account's side. */
  seen_from?: { account_id: number; account_ids: number[]; account: string; amount: number; from: string | null };
}

export interface Check { key: string; label: string; status: "pass" | "fail" | "warn" | "skip"; detail: string }

export const STATEMENT_KINDS = ["bank", "credit_card", "wallet", "loan", "cash"];

/** Tell other parts of the UI (e.g. the review badge) that data changed. */
export function notifyChanged() {
  window.dispatchEvent(new Event("kanak:changed"));
}

/** What the server says it just changed (from the X-Activity header); shown as a pop-up with Undo. */
export type ActivityNote = { id: number; title: string; detail: string };

/** After an undo: every page reloads what it shows. */
export function reloadAll() {
  window.dispatchEvent(new Event("kanak:reload"));
  notifyChanged();
}

// Tiny shared cache for the account list used by every picker.
let accountsCache: Promise<FlatAccount[]> | null = null;
const listeners = new Set<() => void>();
export function loadAccounts(force = false): Promise<FlatAccount[]> {
  if (!accountsCache || force) accountsCache = get<FlatAccount[]>("/accounts/flat");
  return accountsCache;
}
export function invalidateAccounts() {
  accountsCache = null;
  listeners.forEach((l) => l());
}
export function onAccountsChanged(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
