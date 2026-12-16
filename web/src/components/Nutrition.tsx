import { useState } from "react";
import { api } from "../lib/api";
import type { Nutrition, NutrientValue } from "../lib/types";

const ORDER = ["energy_kcal", "protein_g", "carbohydrate_g", "fat_g", "saturated_fat_g", "fiber_g", "sugars_g",
  "added_sugars_g", "sodium_mg", "cholesterol_mg"];

function num(x: number, unit: string) {
  return unit === "kcal" || unit === "mg" ? Math.round(x).toLocaleString() : (Math.round(x * 10) / 10).toString();
}

function Value({ v }: { v: NutrientValue }) {
  const range = v.low != null && v.high != null && (num(v.low, v.unit) !== num(v.high, v.unit));
  return (
    <>
      {num(v.value, v.unit)} {v.unit}
      {range && <span className="muted"> ({num(v.low!, v.unit)}–{num(v.high!, v.unit)})</span>}
      {!v.complete && <span className="muted" title="Some ingredients aren't counted"> · partial</span>}
    </>
  );
}

/** Nutrition per serving from healthagent (only for people linked in both apps), plus Log as meal / Save as usual meal.
 *  The numbers are healthagent's; nothing is logged until the person confirms it there. */
export default function NutritionPanel({ rid, version, n, onChange }: { rid: string; version: number; n: Nutrition; onChange: () => void }) {
  const [eaten, setEaten] = useState("1");
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const post = async (path: string, body: object, ok: (r: { where: string }) => string) => {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await api<{ where: string }>(`/recipes/${rid}/${path}`, { method: "POST", body: JSON.stringify({ version, request_id: crypto.randomUUID().replace(/-/g, ""), ...body }) });
      setMsg(ok(r));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const where = (w: string) => (w === "slack" ? "your #food-log channel" : "the Today page at health.claytondavis.dev");
  const retry = async () => {
    setBusy(true); setErr(null);
    try { await api(`/recipes/${rid}/nutrition`, { method: "POST", body: JSON.stringify({ version }) }); onChange(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <section className="card nutrition">
      <h2>Nutrition <span className="muted small">per serving{n.servings ? ` · makes ${n.servings}` : ""}</span></h2>
      {n.status === "no_servings" && <p className="muted">Add how many servings this makes to see nutrition per serving.</p>}
      {n.status === "estimating" && <p className="muted">healthagent is working it out…</p>}
      {n.status === "error" && <p className="error small">{n.error} <button className="link" disabled={busy} onClick={retry}>Try again</button></p>}
      {n.status === "ready" && n.per_serving && (
        <>
          <table className="nut">
            <tbody>
              {ORDER.filter((k) => n.per_serving![k] || (n.coverage?.missing ?? []).includes(k)).map((k) => (
                <tr key={k}><th>{n.labels?.[k] ?? k}</th><td>{n.per_serving![k] ? <Value v={n.per_serving![k]} /> : <span className="muted">unknown</span>}</td></tr>
              ))}
            </tbody>
          </table>
          {!!n.not_counted?.length && (
            <p className="muted small">Not counted: {n.not_counted.map((x) => `${x.item} (${x.why})`).join(", ")} — totals marked partial may be higher.</p>
          )}
          <p className="muted small">Estimated by healthagent from USDA data. Ranges show uncertainty; unknown means no source, not zero.</p>
          <div className="row">
            <label className="row">Servings eaten
              <input value={eaten} onChange={(e) => setEaten(e.target.value)} inputMode="decimal" size={4} aria-label="Servings eaten" />
            </label>
            <button className="primary" disabled={busy} onClick={() => post("log-meal", { servings: Number(eaten) },
              (r) => `Sent to healthagent — confirm it in ${where(r.where)}. Nothing is logged until you do.`)}>Log as meal</button>
            <button className="secondary" disabled={busy} onClick={() => post("save-meal", {},
              (r) => `Sent — confirm "Save as usual meal" in ${where(r.where)}.`)}>Save as usual meal</button>
          </div>
        </>
      )}
      {msg && <p className="ok small">{msg}</p>}
      {err && <p className="error small">{err}</p>}
    </section>
  );
}
