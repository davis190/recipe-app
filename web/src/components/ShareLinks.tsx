import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { ShareLink } from "../lib/types";

/** Public links: anyone with one sees the recipe and its credit — no ratings, names or notes. Revocable. */
export default function ShareLinks({ rid, version, isMain }: { rid: string; version: number; isMain: boolean }) {
  const [links, setLinks] = useState<ShareLink[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  useEffect(() => { api<{ shares: ShareLink[] }>(`/recipes/${rid}/shares`).then((d) => setLinks(d.shares)).catch(() => setLinks([])); }, [rid]);
  const url = (l: ShareLink) => `${location.origin}${l.path}`;
  const create = async () => {
    try {
      const d = await api<{ share: ShareLink; shares: ShareLink[] }>(`/recipes/${rid}/shares`, { method: "POST", body: JSON.stringify(isMain ? {} : { version }) });
      setLinks(d.shares);
      try { await navigator.clipboard.writeText(url(d.share)); setCopied(d.share.token); } catch { /* shown below anyway */ }
    } catch (e) { setError((e as Error).message); }
  };
  const revoke = async (l: ShareLink) => {
    if (!confirm("Turn off this link? Anyone who has it will see “not found”.")) return;
    try { setLinks((await api<{ shares: ShareLink[] }>(`/recipes/${rid}/shares/${l.token}`, { method: "DELETE" })).shares); }
    catch (e) { setError((e as Error).message); }
  };
  const copy = async (l: ShareLink) => { try { await navigator.clipboard.writeText(url(l)); setCopied(l.token); } catch { /* ignore */ } };
  return (
    <section className="sharelinks">
      <h3>Public link</h3>
      <p className="muted small">Anyone with the link sees the recipe, the table and who it's by — never ratings, family names or notes.
        Search engines are asked not to list it.</p>
      <ul className="list">
        {(links ?? []).map((l) => (
          <li key={l.token} className="member">
            <input className="grow" readOnly value={url(l)} onFocus={(e) => e.target.select()} aria-label="Share link" />
            <span className="muted small">{l.n ? `v${l.n}` : "follows main"}</span>
            <button className="link" onClick={() => copy(l)}>{copied === l.token ? "Copied" : "Copy"}</button>
            {l.yours && <button className="link danger" onClick={() => revoke(l)}>Turn off</button>}
          </li>
        ))}
      </ul>
      <button className="secondary" onClick={create}>{isMain ? "Make a public link" : `Make a public link to version ${version}`}</button>
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
