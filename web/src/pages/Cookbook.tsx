import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import Filters, { NO_FILTERS, isFiltered, toQuery, type FilterState } from "../components/Filters";
import ImportBox from "../components/ImportBox";
import RecipeCard from "../components/RecipeCard";
import { api } from "../lib/api";
import type { CookbookDetail, Me, RecipeSummary, Role, Tag } from "../lib/types";
import { useAction, useLoad } from "../lib/useLoad";

const json = (method: string, body?: unknown) => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export default function Cookbook() {
  const { cbid } = useParams();
  const nav = useNavigate();
  const { data, error, reload, setData } = useLoad<CookbookDetail>(`/cookbooks/${cbid}`);
  const me = useLoad<Me>("/me");
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS);
  const list = useLoad<{ recipes: RecipeSummary[] }>(`/cookbooks/${cbid}/recipes${toQuery(filters)}`);
  const tagList = useLoad<{ tags: Tag[] }>(`/cookbooks/${cbid}/tags`);
  const next = useLoad<{ recipes: RecipeSummary[] }>(`/cookbooks/${cbid}/cook-next`);
  const act = useAction();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [showFamily, setShowFamily] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);

  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!data || !me.data) return <div className="page"><p className="muted">Loading…</p></div>;
  const { cookbook, members, invites } = data;
  const isOwner = cookbook.role === "owner";
  const canEdit = cookbook.role !== "viewer";
  const refresh = () => { list.reload(); tagList.reload(); next.reload(); };
  const move = (rid: string, by: number) => {
    const order = (next.data?.recipes || []).map((r) => r.rid);
    const i = order.indexOf(rid);
    const j = i + by;
    if (i < 0 || j < 0 || j >= order.length) return;
    [order[i], order[j]] = [order[j], order[i]];
    act.run(async () => { next.setData(await api(`/cookbooks/${cbid}/cook-next`, json("PUT", { order }))); });
  };
  const unqueue = (rid: string) => act.run(async () => {
    await api(`/cookbooks/${cbid}/recipes/${rid}/cook-next`, json("PUT", { on: false }));
    refresh();
  });
  const renameTag = (slug: string, old: string) => {
    const name = prompt(`Rename “${old}” to (an existing tag's name merges them):`, old);
    if (name && name.trim() && name.trim() !== old) act.run(async () => { await api(`/cookbooks/${cbid}/tags/${slug}`, json("PATCH", { name })); refresh(); });
  };
  const deleteTag = (slug: string, name: string) => {
    if (confirm(`Delete the tag “${name}” from every recipe in this cookbook?`)) act.run(async () => { await api(`/cookbooks/${cbid}/tags/${slug}`, json("DELETE")); refresh(); });
  };
  const myPid = me.data.person.pid;

  const share = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await act.run(() => api(`/cookbooks/${cbid}/members`, json("POST", { email, role, show_family_ratings: showFamily })))) {
      setEmail(""); setShowFamily(false); reload();
    }
  };
  const patchMember = (pid: string, body: object) =>
    act.run(async () => setData(await api<CookbookDetail>(`/cookbooks/${cbid}/members/${pid}`, json("PATCH", body))));
  const removeMember = async (pid: string, leaving: boolean) => {
    if (!confirm(leaving ? `Leave “${cookbook.name}”?` : "Remove this member?")) return;
    if (await act.run(() => api(`/cookbooks/${cbid}/members/${pid}`, json("DELETE")))) leaving ? nav("/") : reload();
  };
  const cancelInvite = async (inviteEmail: string) => {
    if (await act.run(() => api(`/cookbooks/${cbid}/invites/${encodeURIComponent(inviteEmail)}`, json("DELETE")))) reload();
  };
  const rename = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await act.run(async () => setData(await api<CookbookDetail>(`/cookbooks/${cbid}`, json("PATCH", { name: renaming }))))) setRenaming(null);
  };
  const remove = async () => {
    if (!confirm(`Delete “${cookbook.name}” for everyone? This can't be undone.`)) return;
    if (await act.run(() => api(`/cookbooks/${cbid}`, json("DELETE")))) nav("/");
  };

  return (
    <div className="page">
      {renaming === null ? (
        <div className="title-row">
          <h1>{cookbook.name}</h1>
          {isOwner && !cookbook.default && <button className="link" onClick={() => setRenaming(cookbook.name)}>Rename</button>}
          <span className="muted small grow right">{cookbook.default ? "Just you" : `${members.length} ${members.length === 1 ? "person" : "people"}`}{list.data && !isFiltered(filters) ? ` · ${list.data.recipes.length} recipe${list.data.recipes.length === 1 ? "" : "s"}` : ""}</span>
        </div>
      ) : (
        <form className="row" onSubmit={rename}>
          <input value={renaming} onChange={(e) => setRenaming(e.target.value)} maxLength={80} autoFocus aria-label="Cookbook name" />
          <button className="primary" disabled={act.busy}>Save</button>
          <button type="button" className="link" onClick={() => setRenaming(null)}>Cancel</button>
        </form>
      )}

      {canEdit && <ImportBox cbid={cbid!} onDone={refresh} compact />}

      {!isFiltered(filters) && next.data && next.data.recipes.length > 0 && (
        <section className="card">
          <h2>📌 Cook next</h2>
          <ol className="nextlist" aria-label="Cook next, in order">
            {next.data.recipes.map((r, i, all) => (
              <li key={r.rid} className="nextitem">
                <span className="num">{i + 1}</span>
                <Link className="grow" to={`/recipes/${r.rid}`}>{r.title}</Link>
                {r.total_min ? <span className="muted small">{r.total_min} min</span> : null}
                {canEdit && <>
                  <button className="link" disabled={act.busy || i === 0} onClick={() => move(r.rid, -1)} aria-label={`Move ${r.title} up`}>↑</button>
                  <button className="link" disabled={act.busy || i === all.length - 1} onClick={() => move(r.rid, 1)} aria-label={`Move ${r.title} down`}>↓</button>
                  <button className="link" disabled={act.busy} onClick={() => unqueue(r.rid)} aria-label={`Remove ${r.title} from cook next`}>✕</button>
                </>}
              </li>
            ))}
          </ol>
        </section>
      )}

      {(isFiltered(filters) || (list.data && list.data.recipes.length > 0)) && (
        <Filters value={filters} onChange={setFilters} tags={tagList.data?.tags} myPid={myPid} />
      )}
      {list.error && <p className="error">{list.error}</p>}
      {list.data && list.data.recipes.length === 0 && (
        <section className="card empty">{isFiltered(filters) ? <p className="muted">No recipes match. <button className="link" onClick={() => setFilters(NO_FILTERS)}>Clear filters</button></p> : (
          <><p><strong>No recipes here yet.</strong></p><p className="muted">{canEdit ? "Paste a link or upload a photo above to add the first one." : "Recipes the owner adds will show up here."}</p></>)}</section>
      )}
      {list.data && list.data.recipes.length > 0 && (
        <ul className="cards recipes">
          {list.data.recipes.map((r) => <li key={r.rid}><RecipeCard r={r} cbid={cbid} /></li>)}
        </ul>
      )}

      {canEdit && tagList.data && tagList.data.tags.length > 0 && (
        <details className="card">
          <summary><h2 className="inline">Tags</h2> <span className="muted small">{tagList.data.tags.length} in this cookbook</span></summary>
          <ul className="list">
            {tagList.data.tags.map((t) => (
              <li key={t.slug} className="member">
                <button className="link grow left" onClick={() => setFilters({ ...NO_FILTERS, tag: t.slug })}>{t.name}</button>
                <span className="muted small">{t.count} · {t.source === "ai" ? "added by AI" : "added by a person"}</span>
                <button className="link" disabled={act.busy} onClick={() => renameTag(t.slug, t.name)}>Rename</button>
                <button className="link danger" disabled={act.busy} onClick={() => deleteTag(t.slug, t.name)}>Delete</button>
              </li>
            ))}
          </ul>
          <p className="muted small">Renaming a tag to another tag's name merges them. New recipes are tagged automatically using these tags.</p>
        </details>
      )}

      {cookbook.default ? (
        <p className="muted small">This is your private cookbook. To share recipes, create a cookbook from Home and invite people to it.</p>
      ) : (
        <details className="card" open={members.length + invites.length < 2}>
          <summary><h2 className="inline">Sharing</h2> <span className="muted small">{members.map((m) => m.name.split(" ")[0]).join(", ")}{invites.length ? ` + ${invites.length} invited` : ""}</span></summary>
          <ul className="list">
            {members.map((m) => {
              const self = m.pid === myPid;
              return (
                <li key={m.pid} className="member">
                  <div className="grow">
                    <strong>{m.name}</strong>{self && <span className="muted"> (you)</span>}
                    <label className="check small">
                      <input type="checkbox" checked={m.show_family_ratings} disabled={act.busy || !(isOwner || self) || m.role === "owner" && !self}
                        onChange={(e) => patchMember(m.pid, { show_family_ratings: e.target.checked })} />
                      Show {self ? "my" : "their"} family's ratings here
                    </label>
                  </div>
                  {isOwner && m.role !== "owner" ? (
                    <select value={m.role} disabled={act.busy} onChange={(e) => patchMember(m.pid, { role: e.target.value })} aria-label={`Role for ${m.name}`}>
                      <option value="viewer">Viewer</option>
                      <option value="editor">Editor</option>
                    </select>
                  ) : <span className="pill">{m.role[0].toUpperCase() + m.role.slice(1)}</span>}
                  {m.role !== "owner" && (isOwner || self) && (
                    <button className="link danger" disabled={act.busy} onClick={() => removeMember(m.pid, self)}>{self ? "Leave" : "Remove"}</button>
                  )}
                </li>
              );
            })}
            {invites.map((i) => (
              <li key={i.email} className="member">
                <div className="grow"><span>{i.email}</span> <span className="muted small">invited — joins when they sign in</span></div>
                <span className="pill">{i.role[0].toUpperCase() + i.role.slice(1)}</span>
                <button className="link danger" disabled={act.busy} onClick={() => cancelInvite(i.email)}>Cancel</button>
              </li>
            ))}
          </ul>

          {isOwner && (
            <form className="share" onSubmit={share}>
              <h3>Share</h3>
              <div className="row">
                <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" required aria-label="Email to share with" />
                <select value={role} onChange={(e) => setRole(e.target.value as Role)} aria-label="Role">
                  <option value="viewer">Viewer</option>
                  <option value="editor">Editor</option>
                </select>
              </div>
              <label className="check">
                <input type="checkbox" checked={showFamily} onChange={(e) => setShowFamily(e.target.checked)} />
                Show their family's ratings in this cookbook
              </label>
              <button className="primary" disabled={act.busy || !email}>Share</button>
              <p className="muted small">Editors can add recipes, fix mistakes and manage tags. Viewers can browse, rate and leave feedback. They'll get access when they sign in with that Google email.</p>
            </form>
          )}
        </details>
      )}

      {act.error && <p className="error">{act.error}</p>}
      {isOwner && !cookbook.default && <button className="link danger" onClick={remove}>Delete cookbook</button>}
    </div>
  );
}
