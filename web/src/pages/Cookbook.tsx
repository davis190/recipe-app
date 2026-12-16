import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import ImportBox from "../components/ImportBox";
import { api } from "../lib/api";
import type { CookbookDetail, Me, RecipeSummary, Role } from "../lib/types";
import { useAction, useLoad } from "../lib/useLoad";

const json = (method: string, body?: unknown) => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export default function Cookbook() {
  const { cbid } = useParams();
  const nav = useNavigate();
  const { data, error, reload, setData } = useLoad<CookbookDetail>(`/cookbooks/${cbid}`);
  const me = useLoad<Me>("/me");
  const list = useLoad<{ recipes: RecipeSummary[] }>(`/cookbooks/${cbid}/recipes`);
  const act = useAction();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [showFamily, setShowFamily] = useState(false);
  const [renaming, setRenaming] = useState<string | null>(null);

  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!data || !me.data) return <div className="page"><p className="muted">Loading…</p></div>;
  const { cookbook, members, invites } = data;
  const isOwner = cookbook.role === "owner";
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
          {isOwner && <button className="link" onClick={() => setRenaming(cookbook.name)}>Rename</button>}
        </div>
      ) : (
        <form className="row" onSubmit={rename}>
          <input value={renaming} onChange={(e) => setRenaming(e.target.value)} maxLength={80} autoFocus aria-label="Cookbook name" />
          <button className="primary" disabled={act.busy}>Save</button>
          <button type="button" className="link" onClick={() => setRenaming(null)}>Cancel</button>
        </form>
      )}

      {cookbook.role !== "viewer" && <ImportBox cbid={cbid!} onDone={list.reload} />}

      {list.data && list.data.recipes.length === 0 && (
        <section className="card empty"><p className="muted">No recipes yet{cookbook.role !== "viewer" ? " — paste a link or recipe text above" : ""}.</p></section>
      )}
      {list.data && list.data.recipes.length > 0 && (
        <ul className="cards recipes">
          {list.data.recipes.map((r) => (
            <li key={r.rid}>
              <Link to={`/recipes/${r.rid}`} className="card rcard">
                {r.image ? <img src={r.image} alt="" loading="lazy" referrerPolicy="no-referrer" /> : <div className="noimg" aria-hidden />}
                <span className="cb-name">{r.title}</span>
                <span className="muted small">{[r.source.creator?.name || r.source.site, r.total_min ? `${r.total_min} min` : null].filter(Boolean).join(" · ")}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}

      {cookbook.default ? (
        <p className="muted small">This is your private cookbook. Create another cookbook to share recipes with people.</p>
      ) : (
        <section className="card">
          <h2>People</h2>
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
              <p className="muted small">Editors can add recipes, fix mistakes and manage tags. Viewers can browse, rate and leave feedback.</p>
            </form>
          )}
        </section>
      )}

      {act.error && <p className="error">{act.error}</p>}
      {isOwner && !cookbook.default && <button className="link danger" onClick={remove}>Delete cookbook</button>}
    </div>
  );
}
