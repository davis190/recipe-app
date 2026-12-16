import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { ImportJob, ImportStart, RecipeSummary } from "../lib/types";

const looksLikeUrl = (s: string) => /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/\S*)?$/i.test(s.trim());

/** Paste a link or recipe text; polls the import job and opens the recipe when it's ready. */
export default function ImportBox({ cbid, onDone }: { cbid: string; onDone: () => void }) {
  const nav = useNavigate();
  const [value, setValue] = useState("");
  const [job, setJob] = useState<ImportJob | null>(null);
  const [dupes, setDupes] = useState<RecipeSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => () => { if (timer.current) window.clearTimeout(timer.current); }, []);

  const poll = (id: string) => {
    timer.current = window.setTimeout(async () => {
      try {
        const j = await api<ImportJob>(`/imports/${id}`);
        setJob(j);
        if (j.status === "done") {
          onDone();
          setValue("");
          if (j.recipes?.length === 1) nav(`/recipes/${j.recipes[0].rid}`);
        } else if (j.status !== "failed") poll(id);
      } catch (e) {
        setError((e as Error).message);
      }
    }, 2000);
  };

  const submit = async (force = false) => {
    setBusy(true); setError(null); setDupes(null); setJob(null);
    const v = value.trim();
    const body = looksLikeUrl(v) ? { cbid, url: v, force } : { cbid, text: v };
    try {
      const out = await api<ImportStart>("/imports", { method: "POST", body: JSON.stringify(body) });
      if (out.status === "duplicate") setDupes(out.existing);
      else { setJob(out.job); poll(out.job.id); }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const working = job && (job.status === "queued" || job.status === "running");
  return (
    <section className="card import">
      <h2>Add a recipe</h2>
      <textarea value={value} onChange={(e) => setValue(e.target.value)} rows={value.includes("\n") ? 8 : 2}
        placeholder="Paste a link to a recipe, or paste the recipe text" aria-label="Recipe link or text" disabled={!!working} />
      <div className="row">
        <button className="primary" disabled={busy || !!working || !value.trim()} onClick={() => submit()}>
          {looksLikeUrl(value) ? "Import link" : "Import text"}
        </button>
        {working && <span className="muted small"><span className="spinner" aria-hidden /> Reading the recipe… this takes about a minute.</span>}
      </div>
      {job?.status === "failed" && <p className="error">{job.error}</p>}
      {job?.status === "done" && (job.recipes?.length ?? 0) > 1 && (
        <p>Imported {job.recipes!.length} recipes: {job.recipes!.map((r, i) => <span key={r.rid}>{i ? ", " : ""}<Link to={`/recipes/${r.rid}`}>{r.title}</Link></span>)}</p>
      )}
      {dupes && (
        <div className="notice-inline">
          <p>You already have this recipe: {dupes.map((d, i) => <span key={d.rid}>{i ? ", " : ""}<Link to={`/recipes/${d.rid}`}>{d.title}</Link></span>)}.</p>
          <button className="link" onClick={() => submit(true)}>Import it again anyway</button>
        </div>
      )}
      {error && <p className="error">{error}</p>}
    </section>
  );
}
