import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { RecipeView } from "../lib/types";

/** Keep the screen on while cooking (Screen Wake Lock; re-acquired when the tab comes back). */
function useWakeLock() {
  const [on, setOn] = useState(false);
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const wl = (navigator as any).wakeLock;
    if (!wl) return;
    let lock: { release: () => Promise<void>; addEventListener: (e: string, f: () => void) => void } | null = null;
    let alive = true;
    const grab = async () => {
      try {
        lock = await wl.request("screen");
        if (!alive) { lock?.release(); return; }
        setOn(true);
        lock!.addEventListener("release", () => setOn(false));
      } catch { setOn(false); }
    };
    const vis = () => { if (document.visibilityState === "visible") grab(); };
    grab();
    document.addEventListener("visibilitychange", vis);
    return () => { alive = false; document.removeEventListener("visibilitychange", vis); lock?.release().catch(() => {}); };
  }, []);
  return on;
}

/** Full-screen, big-text steps; the current step's ingredients are listed with it; steps check off. */
export default function CookMode({ view, storeKey, back, onCooked }: {
  view: RecipeView; storeKey: string; back: string; onCooked?: () => Promise<void>;
}) {
  const awake = useWakeLock();
  const [marked, setMarked] = useState<"no" | "busy" | "yes">("no");
  const markCooked = async () => {
    if (!onCooked) return;
    setMarked("busy");
    try { await onCooked(); setMarked("yes"); } catch { setMarked("no"); }
  };
  const key = `cook.${storeKey}`;
  const [done, setDone] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch { return []; } });
  const steps = useMemo(() => [...view.steps.filter((s) => s.kind === "prep"), ...view.steps.filter((s) => s.kind !== "prep")], [view]);
  const [cur, setCur] = useState(() => Math.max(0, steps.findIndex((s) => !done.includes(s.id))));
  useEffect(() => { try { localStorage.setItem(key, JSON.stringify(done)); } catch { /* private mode */ } }, [key, done]);
  const ings = Object.fromEntries(view.ingredients.map((i) => [i.id, i]));
  const toggle = (id: string) => setDone((d) => (d.includes(id) ? d.filter((x) => x !== id) : [...d, id]));
  const step = steps[cur];
  const go = (n: number) => setCur(Math.min(steps.length - 1, Math.max(0, n)));
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "ArrowRight") go(cur + 1); if (e.key === "ArrowLeft") go(cur - 1); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  });
  if (!step) return <div className="cook"><p>No steps to show.</p><Link to={back}>Back</Link></div>;
  const uses = step.inputs.filter((x) => ings[x]).map((x) => ings[x]);   // this step's own ingredients

  return (
    <div className="cook">
      <header className="cookbar">
        <Link to={back} className="link">✕ Close</Link>
        <span className="muted small">{view.title} · step {cur + 1} of {steps.length}{awake ? " · screen stays on" : ""}</span>
        <button className="link" onClick={() => { setDone([]); setCur(0); }}>Start over</button>
      </header>
      <ol className="cookdots" aria-label="Steps">
        {steps.map((s, i) => (
          <li key={s.id}><button className={`${i === cur ? "on" : ""}${done.includes(s.id) ? " done" : ""}`} onClick={() => setCur(i)}
            aria-label={`Step ${i + 1}${done.includes(s.id) ? " (done)" : ""}`}>{i + 1}</button></li>
        ))}
      </ol>
      <main className="cookstep" aria-live="polite">
        {step.action && <h2>{step.action}</h2>}
        <p className="big">{step.detail}</p>
        {(step.temp || step.time) && <p className="cookmeta">{[step.temp, step.time].filter(Boolean).join(" · ")}</p>}
        {uses.length > 0 && (
          <ul className="cookings">
            {uses.map((i) => <li key={i.id}><strong>{i.amount}</strong> {i.item}{i.note && <span className="muted">, {i.note}</span>}</li>)}
          </ul>
        )}
        <label className="check bigcheck">
          <input type="checkbox" checked={done.includes(step.id)} onChange={() => { toggle(step.id); if (!done.includes(step.id)) go(cur + 1); }} />
          Done
        </label>
      </main>
      <footer className="cooknav">
        <button onClick={() => go(cur - 1)} disabled={cur === 0}>← Back</button>
        {cur < steps.length - 1 || !onCooked
          ? <button className="primary" onClick={() => go(cur + 1)} disabled={cur === steps.length - 1}>Next →</button>
          : marked === "yes"
            ? <Link className="primary" to={back}>✓ Marked as cooked — back to recipe</Link>
            : <button className="primary" disabled={marked === "busy"} onClick={markCooked}>✓ Mark as cooked</button>}
      </footer>
      <details className="cookall">
        <summary>All ingredients</summary>
        <ul>{view.ingredients.map((i) => <li key={i.id}><strong>{i.amount}</strong> {i.item}</li>)}</ul>
      </details>
    </div>
  );
}
