import { useState } from "react";
import { Link } from "react-router-dom";
import type { RecipeSummary } from "../lib/types";
import { RatingChips } from "./Ratings";

const TINTS = ["#e9d8b8", "#d9e6cf", "#f0d3c4", "#d5e2e6", "#eadcc9", "#e4d6e4", "#dfe3c4"];
const hash = (s: string) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);

/** A recipe's picture, or a warm placeholder with its initial when there's none (or it fails to load). */
export function RecipeImage({ src, title, className }: { src?: string | null; title: string; className: string }) {
  const [broken, setBroken] = useState(false);
  if (src && !broken) return <img src={src} alt="" className={className} loading="lazy" referrerPolicy="no-referrer" onError={() => setBroken(true)} />;
  return (
    <div className={`${className} noimg`} style={{ background: TINTS[hash(title) % TINTS.length] }} aria-hidden>
      <span>{title.trim()[0]?.toUpperCase()}</span>
    </div>
  );
}

export default function RecipeCard({ r, cbid, showCookbook = false, hideNext = false }: { r: RecipeSummary; cbid?: string; showCookbook?: boolean; hideNext?: boolean }) {
  const cbs = r.cookbooks || [];
  const here = cbid ? cbs.filter((c) => c.cbid === cbid) : cbs;
  const tags = [...new Map(here.flatMap((c) => c.tags).map((t) => [t.slug, t])).values()];
  const next = here.some((c) => c.next != null);
  const by = r.source.creator?.name || r.source.site;
  return (
    <Link to={`/recipes/${r.rid}`} className="card rcard">
      <div className="thumb">
        <RecipeImage src={r.image} title={r.title} className="rimg" />
        {next && !hideNext && <span className="tag next onimg">📌 Cook next</span>}
        {r.cooked && <span className="tag cookedtag onimg" title="Your household has cooked this">✓ Cooked</span>}
      </div>
      <div className="rbody">
        <span className="rtitle">{r.title}</span>
        {(by || r.total_min) && <span className="muted small">{[by, r.total_min ? `${r.total_min} min` : null].filter(Boolean).join(" · ")}</span>}
        {showCookbook && cbs.length > 0 && <span className="muted small">In {cbs.map((c) => c.name).join(", ")}</span>}
        {tags.length > 0 && (
          <span className="tags">
            {tags.slice(0, 3).map((t) => <span key={t.slug} className="tag">{t.name}</span>)}
            {tags.length > 3 && <span className="muted small">+{tags.length - 3}</span>}
          </span>
        )}
        {r.ratings && r.ratings.length > 0 && <RatingChips chips={r.ratings} max={3} />}
      </div>
    </Link>
  );
}
