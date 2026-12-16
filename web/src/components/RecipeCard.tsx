import { Link } from "react-router-dom";
import type { RecipeSummary } from "../lib/types";
import { RatingChips } from "./Ratings";

export default function RecipeCard({ r, cbid, showCookbook = false }: { r: RecipeSummary; cbid?: string; showCookbook?: boolean }) {
  const cbs = r.cookbooks || [];
  const here = cbid ? cbs.filter((c) => c.cbid === cbid) : cbs;
  const tags = [...new Map(here.flatMap((c) => c.tags).map((t) => [t.slug, t])).values()];
  const next = here.some((c) => c.next != null);
  return (
    <Link to={`/recipes/${r.rid}`} className="card rcard">
      {r.image ? <img src={r.image} alt="" loading="lazy" referrerPolicy="no-referrer" /> : <div className="noimg" aria-hidden />}
      <span className="cb-name">{r.title}</span>
      <span className="muted small">{[r.source.creator?.name || r.source.site, r.total_min ? `${r.total_min} min` : null].filter(Boolean).join(" · ")}</span>
      {showCookbook && cbs.length > 0 && <span className="muted small">In {cbs.map((c) => c.name).join(", ")}</span>}
      {(tags.length > 0 || next) && (
        <span className="tags">
          {next && <span className="tag next">📌 Cook next</span>}
          {tags.slice(0, 4).map((t) => <span key={t.slug} className="tag">{t.name}</span>)}
        </span>
      )}
      {r.ratings && r.ratings.length > 0 && <span className="pad"><RatingChips chips={r.ratings} /></span>}
    </Link>
  );
}
