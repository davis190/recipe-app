import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { ImportJob, ImportStart, RecipeSummary } from "../lib/types";
import { uploadFiles } from "../lib/upload";

const looksLikeUrl = (s: string) => /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/\S*)?$/i.test(s.trim());
const STAGE: Record<string, string> = {
  fetching: "Getting the recipe…", transcribing: "Listening to the video…", reading: "Reading the recipe…", tagging: "Tagging…",
};

/** Paste a link or text, or choose photos / a PDF / a video; polls the import job and opens the recipe. */
export default function ImportBox({ cbid, onDone, initial = "" }: { cbid: string; onDone: () => void; initial?: string }) {
  const nav = useNavigate();
  const [value, setValue] = useState(initial);
  const [job, setJob] = useState<ImportJob | null>(null);
  const [dupes, setDupes] = useState<RecipeSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const timer = useRef<number | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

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
    }, 2500);
  };

  const begin = async (body: object) => {
    const out = await api<ImportStart>("/imports", { method: "POST", body: JSON.stringify({ cbid, ...body }) });
    if (out.status === "duplicate") setDupes(out.existing);
    else { setJob(out.job); poll(out.job.id); }
  };

  const reset = () => { setBusy(true); setError(null); setDupes(null); setJob(null); };

  const submit = async (force = false) => {
    reset();
    const v = value.trim();
    try { await begin(looksLikeUrl(v) ? { url: v, force } : { text: v }); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };

  const onFiles = async (list: FileList | null) => {
    const files = Array.from(list || []);
    if (fileInput.current) fileInput.current.value = "";
    if (!files.length) return;
    reset();
    try {
      setUploading(0);
      const keys = await uploadFiles(files, setUploading);
      setUploading(null);
      await begin({ uploads: keys });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(null);
      setBusy(false);
    }
  };

  const working = !!job && (job.status === "queued" || job.status === "running");
  const locked = busy || working || uploading !== null;
  return (
    <section className="card import">
      <h2>Add a recipe</h2>
      <textarea value={value} onChange={(e) => setValue(e.target.value)} rows={value.includes("\n") ? 8 : 2}
        placeholder="Paste a link (recipe site, Instagram, TikTok, YouTube…) or the recipe text"
        aria-label="Recipe link or text" disabled={locked} />
      <div className="row">
        <button className="primary" disabled={locked || !value.trim()} onClick={() => submit()}>
          {looksLikeUrl(value) ? "Import link" : "Import text"}
        </button>
        <span className="muted small">or</span>
        <button className="secondary" disabled={locked} onClick={() => fileInput.current?.click()}>Photos, PDF or video…</button>
        <input ref={fileInput} type="file" hidden multiple accept="image/*,application/pdf,video/mp4,video/quicktime,video/webm"
          onChange={(e) => onFiles(e.target.files)} />
      </div>
      <p className="muted small hint">Several photos of one recipe are read together. A site that won't load? Print it to PDF and upload that.</p>
      {uploading !== null && <p className="muted small" aria-live="polite"><span className="spinner" aria-hidden /> Uploading… {uploading}%</p>}
      {working && (
        <p className="muted small" aria-live="polite">
          <span className="spinner" aria-hidden /> {STAGE[job!.stage || ""] || "Starting…"} {job!.kind === "social" || job!.stage === "transcribing" ? "Videos take a few minutes." : "This takes about a minute."}
        </p>
      )}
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
