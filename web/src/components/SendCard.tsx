import { useEffect, useState } from "react";
import { apiFile } from "../lib/api";

type Format = "png" | "pdf";

const canShareFiles = () => {
  try {
    return typeof navigator.canShare === "function" && navigator.canShare({ files: [new File([""], "r.png", { type: "image/png" })] });
  } catch { return false; }
};

/** The recipe card as a picture or a PDF, to text, email or print for people who won't open the site. Same
 *  content as a public link (no ratings, names or notes), at the scale, units and view on screen. */
export default function SendCard({ path, title, auth = true }: { path: string; title: string; auth?: boolean }) {
  const [fmt, setFmt] = useState<Format>("png");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState<File | null>(null);       // fetched, waiting for a second tap to share
  const src = `${path}${path.includes("?") ? "&" : "?"}format=${fmt}`;
  const shareable = canShareFiles();
  useEffect(() => { setReady(null); setError(null); }, [src]);

  const load = async () => {
    setBusy(true); setError(null);
    try { return await apiFile(src, { auth }); }
    catch (e) { setError((e as Error).message); return null; }
    finally { setBusy(false); }
  };

  const share = async () => {
    const file = ready ?? await load();
    if (!file) return;
    try {
      await navigator.share({ files: [file], title });
      setReady(null);
    } catch (e) {
      const name = (e as DOMException).name;
      if (name === "NotAllowedError") setReady(file);          // the wait used up the tap: ask for another
      else if (name !== "AbortError") setError("Couldn't open the share sheet. Try Download instead.");
    }
  };

  const download = async () => {
    const file = await load();
    if (!file) return;
    const url = URL.createObjectURL(file);
    const a = Object.assign(document.createElement("a"), { href: url, download: file.name });
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  };

  return (
    <section className="sharelinks sendcard">
      <h3>Send the recipe card</h3>
      <p className="muted small">A picture or PDF of the recipe as shown — for texting, email or printing.
        It has the recipe and who it's by, never ratings, family names or notes.</p>
      <div className="row">
        <div className="seg" role="group" aria-label="File type">
          {(["png", "pdf"] as const).map((f) => (
            <button key={f} className={f === fmt ? "on" : ""} aria-pressed={f === fmt} onClick={() => setFmt(f)}>
              {f === "png" ? "Picture" : "PDF"}</button>
          ))}
        </div>
        {shareable && <button className="secondary" disabled={busy} onClick={share}>
          {busy ? "Making…" : ready ? "Ready — tap to share" : "Share…"}</button>}
        <button className={shareable ? "link" : "secondary"} disabled={busy} onClick={download}>
          {busy && !shareable ? "Making…" : "Download"}</button>
      </div>
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
