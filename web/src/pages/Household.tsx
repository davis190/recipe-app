import { useState } from "react";
import { api } from "../lib/api";
import type { HouseholdPerson, Me } from "../lib/types";
import { useAction, useLoad } from "../lib/useLoad";

const json = (method: string, body?: unknown) => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

function PersonRow({ p, onDone }: { p: HouseholdPerson; onDone: () => void }) {
  const act = useAction();
  const [mode, setMode] = useState<"view" | "rename" | "login">("view");
  const [value, setValue] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = mode === "rename"
      ? await act.run(() => api(p.you ? "/me" : `/household/members/${p.pid}`, json("PATCH", { name: value })))
      : await act.run(() => api(`/household/members/${p.pid}/login`, json("POST", { email: value })));
    if (ok) { setMode("view"); onDone(); }
  };
  const call = async (path: string, method: string, ask?: string) => {
    if (ask && !confirm(ask)) return;
    if (await act.run(() => api(path, json(method)))) onDone();
  };
  return (
    <li className="member">
      {mode === "view" ? (
        <>
          <div className="grow">
            <strong>{p.name}</strong>{p.you && <span className="muted"> (you)</span>}
            <div className="muted small">
              {p.has_login ? "Has a login" : p.pending_email ? `Login invite sent to ${p.pending_email}` : "No login — you rate for them"}
            </div>
          </div>
          <button className="link" onClick={() => { setValue(p.name); setMode("rename"); }}>Rename</button>
          {!p.has_login && !p.pending_email && <button className="link" onClick={() => { setValue(""); setMode("login"); }}>Attach login</button>}
          {p.pending_email && <button className="link" disabled={act.busy} onClick={() => call(`/household/members/${p.pid}/login`, "DELETE")}>Cancel invite</button>}
          {!p.has_login && <button className="link danger" disabled={act.busy} onClick={() => call(`/household/members/${p.pid}`, "DELETE", `Remove ${p.name} from your household?`)}>Remove</button>}
        </>
      ) : (
        <form className="row grow" onSubmit={submit}>
          <input autoFocus value={value} onChange={(e) => setValue(e.target.value)} type={mode === "login" ? "email" : "text"}
            placeholder={mode === "login" ? `${p.name}'s Google email` : "Name"} maxLength={mode === "login" ? 254 : 80} required
            aria-label={mode === "login" ? "Email" : "Name"} />
          <button className="primary" disabled={act.busy}>{mode === "login" ? "Invite" : "Save"}</button>
          <button type="button" className="link" onClick={() => setMode("view")}>Cancel</button>
        </form>
      )}
      {act.error && <p className="error small full">{act.error}</p>}
    </li>
  );
}

export default function Household() {
  const { data, error, reload } = useLoad<Me>("/me");
  const act = useAction();
  const [name, setName] = useState("");

  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;

  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    if (await act.run(() => api("/household/members", json("POST", { name })))) { setName(""); reload(); }
  };
  const answer = async (pid: string, verb: "accept" | "decline", ask: string) => {
    if (!confirm(ask)) return;
    if (await act.run(() => api(`/household/invites/${pid}/${verb}`, json("POST")))) location.reload();
  };

  return (
    <div className="page">
      <h1>Household</h1>
      {data.household_invites.map((i) => (
        <section key={i.pid} className="card notice">
          <p><strong>{i.invited_by ?? "Someone"}</strong> invited you to join their household as <strong>{i.as_name}</strong>.
            Ratings they've entered for {i.as_name} become yours, and your cookbooks come with you.</p>
          <div className="row">
            <button className="primary" disabled={act.busy} onClick={() => answer(i.pid, "accept", `Join as ${i.as_name}?`)}>Join household</button>
            <button className="link" disabled={act.busy} onClick={() => answer(i.pid, "decline", "Decline this invite?")}>Decline</button>
          </div>
        </section>
      ))}
      <section className="card">
        <p className="muted small">Everyone here shares house preferences, and you can rate recipes for anyone in your household.
          Attach a login to let someone rate for themselves.</p>
        <ul className="list">
          {data.household.map((p) => <PersonRow key={p.pid} p={p} onDone={reload} />)}
        </ul>
        <form className="row" onSubmit={add}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Add a family member" maxLength={80} aria-label="Family member name" />
          <button className="primary" disabled={act.busy || !name.trim()}>Add</button>
        </form>
        {act.error && <p className="error">{act.error}</p>}
      </section>
      <p className="muted small">Signed in as {data.person.email}</p>
    </div>
  );
}
