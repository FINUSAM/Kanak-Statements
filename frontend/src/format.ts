const inrFmt = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const inrShort = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });

/** ₹1,23,456.78 — paise in. `sign` adds + for positives. */
export function inr(paise: number | null | undefined, opts: { sign?: boolean; short?: boolean } = {}): string {
  if (paise === null || paise === undefined) return "—";
  const v = Math.abs(paise) / 100;
  const body = (opts.short ? inrShort : inrFmt).format(v);
  const s = paise < 0 ? "−" : opts.sign && paise > 0 ? "+" : "";
  return `${s}₹${body}`;
}

/** "123.45" / "1,234" -> paise. Returns null if not a number. */
export function toPaise(text: string): number | null {
  const t = text.replace(/[,₹\s]/g, "");
  if (!t || !/^-?\d*(\.\d{0,2})?$/.test(t) || t === "-" || t === ".") return null;
  return Math.round(parseFloat(t) * 100);
}

export function rupees(paise: number): string {
  return (paise / 100).toFixed(2);
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function fdate(iso: string | null | undefined, withYear = false): string {
  if (!iso) return "—";
  const [y, m, d] = iso.slice(0, 10).split("-");
  return `${d} ${MONTHS[parseInt(m, 10) - 1]}${withYear ? ` ${y}` : ""}`;
}

export function monthOptions(count = 18): { value: string; label: string }[] {
  const out = [];
  const now = new Date();
  for (let i = 0; i < count; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    out.push({ value: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`, label: `${MONTHS[d.getMonth()]} ${d.getFullYear()}` });
  }
  return out;
}

export function amountClass(paise: number): string {
  return paise < 0 ? "neg" : paise > 0 ? "pos" : "";
}

export const KIND_LABEL: Record<string, string> = {
  group: "Group", category: "Category", bank: "Bank", credit_card: "Credit card", wallet: "Wallet",
  cash: "Cash", person: "Person", loan: "Loan", system: "System",
};
