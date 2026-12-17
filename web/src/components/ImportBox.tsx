import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { ImportJob, ImportStart, RecipeSummary } from "../lib/types";
import { uploadFiles } from "../lib/upload";
import Icon from "./Icon";

const looksLikeUrl = (s: string) => /^(https?:\/\/)?[\w-]+(\.[\w-]+)+(\/\S*)?$/i.test(s.trim());
const STAGE: Record<string, string> = {
  fetching: "Getting the recipe…", transcribing: "Listening to the video…", reading: "Reading the recipe…", tagging: "Adding tags…",
};

/** Paste a link or text, or choose / drop photos, a PDF or a video; polls the import job and opens the recipe. */
export default function ImportBox({ cbid, onDone, initial = "", autoFocus = false, compact = false }: {
  cbid: string; onDone: () => void; initial?: string; autoFocus?: boolean; compact?: boolean;
}) {
  const nav = useNavigate();
  const [value, setValue] = useState(initial);
  const [job, setJob] = useState<ImportJob | null>(null);
  const [dupes, setDupes] = useState<RecipeSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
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
  const isUrl = looksLikeUrl(value);
  return (
    <section className={`card import${drag ? " drag" : ""}${compact ? " compact" : ""}`}
      onDragOver={(e) => { if (!locked && e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDrag(true); } }}
      onDragLeave={() => setDrag(false)}
      onDrop={(e) => { e.preventDefault(); setDrag(false); if (!locked) onFiles(e.dataTransfer.files); }}>
      {compact && <h2>Add a recipe</h2>}
      <textarea value={value} onChange={(e) => setValue(e.target.value)} rows={value.includes("\n") ? 8 : compact ? 2 : 3} autoFocus={autoFocus}
        placeholder="Paste a link or the recipe text…"
        aria-label="Recipe link or text" disabled={locked}
        onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && value.trim() && !locked) submit(); }} />
      <div className="row importrow">
        <button className="primary" disabled={locked || !value.trim()} onClick={() => submit()}>
          {value.trim() ? (isUrl ? "Import link" : "Import text") : "Import"}
        </button>
        <span className="muted small">or</span>
        <button className="secondary" disabled={locked} onClick={() => fileInput.current?.click()}>
          <Icon name="camera" size={18} /> Photos, PDF or video
        </button>
        <input ref={fileInput} type="file" hidden multiple accept="image/*,application/pdf,video/mp4,video/quicktime,video/webm"
          onChange={(e) => onFiles(e.target.files)} />
      </div>
      {!compact && !working && !job && <p className="muted small hint">You can also drop files here. A site that won't load? Print it to PDF and upload that.</p>}
      {uploading !== null && <p className="status" aria-live="polite"><span className="spinner" aria-hidden /> Uploading… {uploading}%</p>}
      {working && (
        <p className="status" aria-live="polite">
          <span className="spinner" aria-hidden /> <strong>{STAGE[job!.stage || ""] || "Starting…"}</strong>{" "}
          <span className="muted">{job!.kind === "social" || job!.stage === "transcribing" ? "Videos take a few minutes — you can leave this page; it'll be in the cookbook." : "This takes about a minute."}</span>
        </p>
      )}
      {job?.status === "failed" && <p className="error">{job.error}</p>}
      {job?.status === "done" && (job.recipes?.length ?? 0) > 1 && (
        <p className="status ok">Imported {job.recipes!.length} recipes: {job.recipes!.map((r, i) => <span key={r.rid}>{i ? ", " : ""}<Link to={`/recipes/${r.rid}`}>{r.title}</Link></span>)}</p>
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
