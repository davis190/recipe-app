import { useEffect, useState } from "react";
import type { Tag } from "../lib/types";

export interface FilterState { q: string; tag: string; rated: string; cook_next: boolean; max_min: string; cooked: string }
export const NO_FILTERS: FilterState = { q: "", tag: "", rated: "", cook_next: false, max_min: "", cooked: "" };
export const isFiltered = (f: FilterState) => !!(f.q || f.tag || f.rated || f.cook_next || f.max_min || f.cooked);

export function toQuery(f: FilterState): string {
  const p = new URLSearchParams();
  if (f.q.trim()) p.set("q", f.q.trim());
  if (f.tag) p.set("tag", f.tag);
  if (f.rated) p.set("rated", f.rated);
  if (f.cook_next) p.set("cook_next", "1");
  if (f.max_min) p.set("max_min", f.max_min);
  if (f.cooked) p.set("cooked", f.cooked);
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** Search box + filters. The text box is debounced; the rest apply at once. */
export default function Filters({ value, onChange, tags, myPid, cookNext = true, autoFocus = false }: {
  value: FilterState; onChange: (f: FilterState) => void; tags?: Tag[]; myPid?: string; cookNext?: boolean; autoFocus?: boolean;
}) {
  const [q, setQ] = useState(value.q);
  useEffect(() => {
    const t = setTimeout(() => { if (q !== value.q) onChange({ ...value, q }); }, 250);
    return () => clearTimeout(t);
  }, [q]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="filters">
      <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search titles, ingredients, tags, creators…" aria-label="Search recipes" autoFocus={autoFocus} />
      <div className="row filterrow">
        {tags && tags.length > 0 && (
          <select value={value.tag} onChange={(e) => onChange({ ...value, tag: e.target.value })} aria-label="Tag">
            <option value="">All tags</option>
            {tags.map((t) => <option key={t.slug} value={t.slug}>{t.name}{t.count != null ? ` (${t.count})` : ""}</option>)}
          </select>
        )}
        <select value={value.rated} onChange={(e) => onChange({ ...value, rated: e.target.value })} aria-label="Rating">
          <option value="">Any rating</option>
          <option value="any:awesome">Someone said Awesome</option>
          <option value="any:awesome,good">Good or better</option>
          {myPid && <option value={`${myPid}:awesome`}>I said Awesome</option>}
        </select>
        <select value={value.cooked} onChange={(e) => onChange({ ...value, cooked: e.target.value })} aria-label="Cooked">
          <option value="">Cooked or not</option>
          <option value="yes">Cooked before</option>
          <option value="no">Not cooked yet</option>
        </select>
        <select value={value.max_min} onChange={(e) => onChange({ ...value, max_min: e.target.value })} aria-label="Total time">
          <option value="">Any time</option>
          <option value="30">≤ 30 min</option>
          <option value="60">≤ 1 hour</option>
        </select>
        {cookNext && (
          <button className={`chip${value.cook_next ? " on" : ""}`} aria-pressed={value.cook_next} onClick={() => onChange({ ...value, cook_next: !value.cook_next })}>📌 Cook next</button>
        )}
        {isFiltered(value) && <button className="link" onClick={() => { setQ(""); onChange(NO_FILTERS); }}>Clear</button>}
      </div>
    </div>
  );
}
