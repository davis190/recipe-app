import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Icon from "../components/Icon";
import ImportBox from "../components/ImportBox";
import RecipeCard from "../components/RecipeCard";
import { api } from "../lib/api";
import type { CookbookSummary, Me, RecipeSummary } from "../lib/types";
import { useAction, useLoad } from "../lib/useLoad";

const ROLE_LABEL = { owner: "Shared · you own it", editor: "Shared · you can edit", viewer: "Shared · view only" } as const;
const RECENT = 8;

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Hello" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

export default function Home() {
  const me = useLoad<Me>("/me");
  const cbs = useLoad<{ cookbooks: CookbookSummary[] }>("/cookbooks");
  const all = useLoad<{ recipes: RecipeSummary[] }>("/search");
  const next = useLoad<{ recipes: RecipeSummary[] }>("/search?cook_next=1");
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const act = useAction();
  const nav = useNavigate();

  const create = async (e: React.FormEvent) => {
    e.preventDefault();
    let cbid = "";
    const ok = await act.run(async () => {
      cbid = (await api<{ cbid: string }>("/cookbooks", { method: "POST", body: JSON.stringify({ name }) })).cbid;
    });
    if (ok) nav(`/cookbooks/${cbid}`);
  };

  const error = cbs.error || all.error;
  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!cbs.data || !all.data || !me.data) return <div className="page"><p className="muted">Loading…</p></div>;
  const first = me.data.person.name.split(" ")[0];
  const recipes = all.data.recipes;
  const mine = cbs.data.cookbooks.find((c) => c.default && c.role === "owner") ?? cbs.data.cookbooks.find((c) => c.role !== "viewer");
  const reload = () => { all.reload(); next.reload(); };
  const queued = new Set((next.data?.recipes ?? []).slice(0, 6).map((r) => r.rid));
  const recent = recipes.filter((r) => !queued.has(r.rid)).slice(0, RECENT);

  return (
    <div className="page">
      {me.data.household_invites.length > 0 && (
        <Link to="/household" className="card notice banner">
          <Icon name="people" /> <span><strong>{me.data.household_invites[0].invited_by ?? "Someone"}</strong> invited you to their household. Take a look →</span>
        </Link>
      )}

      {recipes.length === 0 ? (
        <section className="welcome">
          <h1>{greeting()}, {first}</h1>
          <p className="lede">Bring every recipe you love into one place — from websites, Instagram and TikTok, cookbook photos or Grandma's card —
            and cook from a clear, step-by-step table.</p>
          {mine && <ImportBox cbid={mine.cbid} onDone={reload} autoFocus />}
          <ol className="steps3">
            <li><span className="num">1</span><div><strong>Add a recipe</strong><p>Paste a link above, or upload photos of a page or card.</p></div></li>
            <li><span className="num">2</span><div><strong>Check it</strong><p>Anything we couldn't read for sure is flagged for you to confirm.</p></div></li>
            <li><span className="num">3</span><div><strong>Cook &amp; share</strong><p>Scale it, make a grocery list, cook step by step, share it with family.</p></div></li>
          </ol>
        </section>
      ) : (
        <>
          <header className="hello">
            <h1>{greeting()}, {first}</h1>
            <p className="muted">{recipes.length} recipe{recipes.length === 1 ? "" : "s"} in {cbs.data.cookbooks.length} cookbook{cbs.data.cookbooks.length === 1 ? "" : "s"}</p>
          </header>

          {next.data && next.data.recipes.length > 0 && (
            <section>
              <div className="sechead"><h2>📌 Cook next</h2></div>
              <ul className="cards recipes strip">{next.data.recipes.slice(0, 6).map((r) => <li key={r.rid}><RecipeCard r={r} hideNext /></li>)}</ul>
            </section>
          )}

          <section>
            <div className="sechead"><h2>Recently added</h2><Link to="/search">See all {recipes.length} →</Link></div>
            <ul className="cards recipes">{recent.map((r) => <li key={r.rid}><RecipeCard r={r} /></li>)}</ul>
          </section>
        </>
      )}

      <section>
        <div className="sechead"><h2>Cookbooks</h2></div>
        <ul className="cards">
          {cbs.data.cookbooks.map((c) => (
            <li key={c.cbid}>
              <Link to={`/cookbooks/${c.cbid}`} className="card cb">
                <span className="cbicon"><Icon name="book" /></span>
                <span className="cb-name">{c.name}</span>
                <span className="muted small">{c.default ? "Just you" : ROLE_LABEL[c.role]}</span>
              </Link>
            </li>
          ))}
          <li>
            {creating ? (
              <form className="card cb newcb" onSubmit={create}>
                <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Holidays" maxLength={80} autoFocus aria-label="New cookbook name" />
                <div className="row">
                  <button className="primary" disabled={act.busy || !name.trim()}>Create</button>
                  <button type="button" className="link" onClick={() => setCreating(false)}>Cancel</button>
                </div>
              </form>
            ) : (
              <button className="card cb newcb ghost" onClick={() => setCreating(true)}>
                <span className="cbicon"><Icon name="plus" /></span>
                <span className="cb-name">New cookbook</span>
                <span className="muted small">Share one with family or friends</span>
              </button>
            )}
          </li>
        </ul>
        {act.error && <p className="error">{act.error}</p>}
      </section>
    </div>
  );
}
