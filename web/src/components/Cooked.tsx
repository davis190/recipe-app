import { useState } from "react";
import { api } from "../lib/api";
import type { CookedSummary } from "../lib/types";

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
export const dayLabel = (iso: string) => {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  const diff = Math.round((new Date(new Date().toDateString()).getTime() - dt.getTime()) / 86400000);
  if (diff === 0) return "today";
  if (diff === 1) return "yesterday";
  return dt.toLocaleDateString(undefined, { month: "short", day: "numeric", ...(y !== new Date().getFullYear() ? { year: "numeric" } : {}) });
};

/** "Cooked 3× · last Dec 10" for the header. */
export function CookedBadge({ c }: { c: CookedSummary }) {
  if (c.count) return <span className="cookedbadge">✓ Cooked {c.count > 1 ? `${c.count}× · last ` : ""}{dayLabel(c.last!)}</span>;
  if (c.before) return <span className="cookedbadge">✓ Cooked before</span>;
  return null;
}

/** Log a cook and/or leave a kitchen note; the household's log and everyone's notes below. */
export function CookedPanel({ rid, c, onChange }: { rid: string; c: CookedSummary; onChange: (c: CookedSummary) => void }) {
  const [note, setNote] = useState("");
  const [didCook, setDidCook] = useState(true);
  const [day, setDay] = useState(today());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError(null);
    try {
      const r = await api<{ cooked: CookedSummary }>(`/recipes/${rid}/cooked`, { method: "POST",
        body: JSON.stringify({ cooked: didCook, day, note: note.trim() || undefined }) });
      onChange(r.cooked); setNote(""); setDay(today());
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  };
  const remove = async (cid: string) => {
    if (!confirm("Delete this?")) return;
    try { onChange((await api<{ cooked: CookedSummary }>(`/recipes/${rid}/cooked/${cid}`, { method: "DELETE" })).cooked); }
    catch (err) { setError((err as Error).message); }
  };
  return (
    <div className="cooked">
      <p className="small cookedline">
        {c.count ? <><strong>Your household cooked this {c.count === 1 ? "once" : `${c.count} times`}</strong> — last {dayLabel(c.last!)}.</>
          : c.before ? <strong>You’ve rated this, so it counts as cooked.</strong> : <span className="muted">Not cooked yet.</span>}
      </p>
      <form className="cookedform" onSubmit={send}>
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={1000} aria-label="Kitchen note"
          placeholder="How did it go? Notes for next time — swaps, timing, who loved it…" />
        <div className="row">
          <label className="check small"><input type="checkbox" checked={didCook} onChange={(e) => setDidCook(e.target.checked)} /> We cooked it</label>
          {didCook && <input type="date" value={day} max={today()} onChange={(e) => setDay(e.target.value)} aria-label="Day cooked" className="small" />}
          <button className="primary" disabled={busy || (!didCook && !note.trim())}>
            {didCook ? (note.trim() ? "Save" : "Mark as cooked") : "Add note"}</button>
        </div>
        {error && <p className="error small">{error}</p>}
      </form>
      {c.entries.length > 0 && (
        <ul className="list cooklog">
          {c.entries.map((e) => (
            <li key={e.cid} className="member">
              <div className="grow">
                {e.note ? <>“{e.note}”</> : <span className="muted">Cooked it</span>}
                <div className="muted small">{e.you ? "You" : e.by} · {e.cooked ? `cooked ${dayLabel(e.day)}` : dayLabel(e.day)}</div>
              </div>
              {e.you && <button className="link small" onClick={() => remove(e.cid)}>Delete</button>}
            </li>
          ))}
        </ul>
      )}
      <p className="muted small">Notes are seen by your household and the people in this recipe’s cookbooks — never on public links.</p>
    </div>
  );
}
