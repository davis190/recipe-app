import { useState } from "react";
import { api } from "../lib/api";
import type { Tag, TagRef } from "../lib/types";

/** A recipe's tags in one cookbook: chips (× to remove) plus an input that suggests the cookbook's tags. */
export default function TagEditor({ cbid, rid, tags, editable, onChange }: {
  cbid: string; rid: string; tags: TagRef[]; editable: boolean; onChange: (t: TagRef[]) => void;
}) {
  const [all, setAll] = useState<Tag[] | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async (names: string[]) => {
    setBusy(true); setError(null);
    try { onChange((await api<{ tags: TagRef[] }>(`/cookbooks/${cbid}/recipes/${rid}/tags`, { method: "PUT", body: JSON.stringify({ tags: names }) })).tags); }
    catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const load = () => { if (!all) api<{ tags: Tag[] }>(`/cookbooks/${cbid}/tags`).then((d) => setAll(d.tags)).catch(() => setAll([])); };
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    const name = text.trim();
    if (!name) return;
    setText("");
    save([...tags.map((t) => t.name), name]);
  };
  const listId = `tags-${cbid}`;
  return (
    <div className="tageditor">
      <span className="tags">
        {tags.length === 0 && <span className="muted small">No tags</span>}
        {tags.map((t) => (
          <span key={t.slug} className="tag">
            {t.name}
            {editable && <button className="x" disabled={busy} aria-label={`Remove tag ${t.name}`} onClick={() => save(tags.filter((x) => x.slug !== t.slug).map((x) => x.name))}>×</button>}
          </span>
        ))}
      </span>
      {editable && (
        <form className="row" onSubmit={add}>
          <input value={text} onChange={(e) => setText(e.target.value)} onFocus={load} list={listId} placeholder="Add a tag" maxLength={40} aria-label="Add a tag" />
          <datalist id={listId}>{(all || []).filter((t) => !tags.some((x) => x.slug === t.slug)).map((t) => <option key={t.slug} value={t.name} />)}</datalist>
          <button className="link" disabled={busy || !text.trim()}>Add</button>
        </form>
      )}
      {error && <p className="error small">{error}</p>}
    </div>
  );
}
