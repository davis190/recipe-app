import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import CookMode from "../components/CookMode";
import RecipeTable from "../components/RecipeTable";
import type { PublicRecipe } from "../lib/types";

/** /s/<token>: a recipe someone shared. No sign-in; the API returns nothing personal. */
export default function Shared({ cook = false }: { cook?: boolean }) {
  const { token } = useParams();
  const [params, setParams] = useSearchParams();
  const scale = Number(params.get("scale") || 1);
  const [data, setData] = useState<PublicRecipe | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"table" | "list" | null>(null);
  useEffect(() => {
    const m = document.createElement("meta");
    m.name = "robots"; m.content = "noindex, nofollow";
    document.head.appendChild(m);
    return () => { m.remove(); };
  }, []);
  useEffect(() => {
    fetch(`/api/public/shares/${token}?scale=${scale}`)
      .then(async (r) => { const b = await r.json().catch(() => ({})); if (!r.ok) throw new Error(b.error || "This link doesn't work any more."); return b; })
      .then((d: PublicRecipe) => { setData(d); document.title = `${d.title} — Recipes`; })
      .catch((e) => setError(e.message));
  }, [token, scale]);
  if (error) return <div className="page signin"><p className="error">{error}</p><Link to="/">Recipes</Link></div>;
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  const v = data.view;
  if (cook) return <CookMode view={v} storeKey={`s.${token}`} back={`/s/${token}?scale=${scale}`} />;
  const src = data.source;
  const creator = src.creator?.name || src.creator?.handle;
  const shown = tab ?? (v.table.prefer === "table" && v.table.cells.length ? "table" : "list");
  return (
    <article className="page recipe shared">
      <header className="rhead">
        {data.image && <img src={data.image} alt="" className="hero" referrerPolicy="no-referrer" />}
        <div>
          <h1>{v.title}</h1>
          <p className="muted small">
            {creator && <>By {creator} · </>}
            {src.url ? <a href={src.url} target="_blank" rel="noreferrer noopener">{src.site || "Original"}</a> : "Shared recipe"}
          </p>
          {v.summary && <p>{v.summary}</p>}
          {v.servings.value != null && <p className="small">Serves {v.servings.value} · {v.times.total.text && `Total ${v.times.total.text}`}</p>}
        </div>
      </header>
      <div className="controls">
        <div className="seg" role="group" aria-label="Scale">
          {[0.5, 1, 2, 3].map((s) => <button key={s} className={s === scale ? "on" : ""} onClick={() => setParams({ scale: String(s) }, { replace: true })}>{s === 0.5 ? "½×" : `${s}×`}</button>)}
        </div>
        <div className="seg" role="tablist" aria-label="View">
          <button role="tab" aria-selected={shown === "table"} className={shown === "table" ? "on" : ""} onClick={() => setTab("table")} disabled={!v.table.cells.length}>Table</button>
          <button role="tab" aria-selected={shown === "list"} className={shown === "list" ? "on" : ""} onClick={() => setTab("list")}>List</button>
        </div>
        <Link className="button" to={`/s/${token}/cook?scale=${scale}`}>Cook mode</Link>
      </div>
      {shown === "table" ? <RecipeTable view={v} /> : (
        <div className="listview">
          <section><h2>Ingredients</h2><ul className="ings">{v.ingredients.map((i) => <li key={i.id}>{i.amount && <strong>{i.amount} </strong>}{i.item}{i.note && <span className="muted">, {i.note}</span>}</li>)}</ul></section>
          <section><h2>Method</h2><ol className="method">{(v.instructions.length ? v.instructions : v.steps.map((s) => s.detail)).map((s, n) => <li key={n}>{s}</li>)}</ol></section>
        </div>
      )}
      {v.notes.length > 0 && <section className="card"><h2>Notes</h2><ul>{v.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></section>}
      <p className="muted small">Shared from <Link to="/">Recipes</Link>.</p>
    </article>
  );
}
