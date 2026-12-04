import { useState } from "react";
import { post } from "../api";
import { KIND_LABEL, toPaise } from "../format";
import { AccountSelect, ErrorBox, Modal, useAccounts } from "./common";

const ROOT_KINDS: Record<string, string[]> = {
  asset: ["bank", "cash", "wallet", "person", "category"],
  liability: ["credit_card", "loan", "category"],
  income: ["category"], expense: ["category"], equity: ["category"],
};

/** The "New group or account" dialog, used by the Reports pages and by every account picker. */
export function CreateAccountModal({ parentId, initialName = "", onClose, onDone }: {
  parentId?: number | null; initialName?: string; onClose: () => void; onDone: (id: number, isGroup: boolean) => void;
}) {
  const accounts = useAccounts();
  const [isGroup, setIsGroup] = useState(false);
  const [name, setName] = useState(initialName);
  const [parent, setParent] = useState<number | null>(parentId || null);
  const [kind, setKind] = useState("");
  const [last4, setLast4] = useState("");
  const [opening, setOpening] = useState("");
  const [openingDate, setOpeningDate] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const parentAcc = accounts.find((a) => a.id === parent);
  const kinds = parentAcc ? ROOT_KINDS[parentAcc.root_type] : ["category"];
  const defaultKind = parentAcc?.path.includes("People") ? "person" : parentAcc?.path.includes("Bank") ? "bank"
    : parentAcc?.path.includes("Credit cards") ? "credit_card" : parentAcc?.path.includes("Cash") ? "cash" : kinds[0];
  const k = kinds.includes(kind) ? kind : defaultKind;

  async function save() {
    setError(null);
    setBusy(true);
    try {
      const r = await post<{ id: number }>("/accounts", {
        name, parent_id: parent, is_group: isGroup, kind: isGroup ? null : k, last4: last4 || null,
        opening_balance: toPaise(opening) ?? 0, opening_date: openingDate || null,
      });
      onDone(r.id, isGroup);
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  }

  return (
    <Modal title="New group or account" onClose={onClose}>
      <div className="f"><label>What are you creating?</label>
        <div className="tabs"><button className={!isGroup ? "on" : ""} onClick={() => setIsGroup(false)}>Account</button><button className={isGroup ? "on" : ""} onClick={() => setIsGroup(true)}>Group</button></div>
      </div>
      <div className="f"><label>Name</label><input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. SBI Savings, Swiggy Instamart, Rahul"
        onKeyDown={(e) => e.key === "Enter" && name.trim() && parent && !busy && save()} /></div>
      <div className="f"><label>Inside group</label>
        <AccountSelect value={parent} onChange={setParent} filter={(a) => a.is_group && !a.archived} placeholder="Choose a group…" accounts={accounts} allowCreate={false} />
      </div>
      {!isGroup && (
        <>
          <div className="f"><label>Kind</label>
            <select value={k} onChange={(e) => setKind(e.target.value)}>{kinds.map((x) => <option key={x} value={x}>{KIND_LABEL[x]}</option>)}</select>
          </div>
          {["bank", "credit_card", "wallet", "loan"].includes(k) && (
            <div className="row">
              <div className="f" style={{ flex: 1 }}><label>Last 4 digits</label><input value={last4} onChange={(e) => setLast4(e.target.value.replace(/\D/g, "").slice(-4))} placeholder="4821" /></div>
              <div className="f" style={{ flex: 1 }}><label>Opening balance ₹ (optional)</label><input value={opening} onChange={(e) => setOpening(e.target.value)} placeholder="Set from first import" /></div>
              <div className="f" style={{ flex: 1 }}><label>As of</label><input type="date" value={openingDate} onChange={(e) => setOpeningDate(e.target.value)} /></div>
            </div>
          )}
          {["bank", "credit_card", "wallet", "loan"].includes(k) && <p className="small mut">Leave the opening balance empty: the first import sets it from the statement.</p>}
        </>
      )}
      <ErrorBox error={error} />
      <div className="foot"><button className="btn" onClick={onClose}>Cancel</button><button className="btn pri" disabled={!name.trim() || !parent || busy} onClick={save}>Create</button></div>
    </Modal>
  );
}
