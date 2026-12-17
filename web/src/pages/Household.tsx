import { useState } from "react";
import { api } from "../lib/api";
import { logout } from "../lib/auth";
import { StorePicker, chainName, connect, useShop } from "../components/Shop";
import type { HouseholdPerson, Me, Preference, ShopStatus } from "../lib/types";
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
              {p.you ? "That’s you" : p.has_login ? "Signs in themselves" : p.pending_email ? `Invite sent to ${p.pending_email}` : "You rate for them"}
            </div>
          </div>
          <button className="link" onClick={() => { setValue(p.name); setMode("rename"); }}>Rename</button>
          {!p.has_login && !p.pending_email && <button className="link" onClick={() => { setValue(""); setMode("login"); }}>Invite to sign in</button>}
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

function Preferences({ people }: { people: HouseholdPerson[] }) {
  const { data, error, setData } = useLoad<{ preferences: Preference[] }>("/preferences");
  const act = useAction();
  const [statement, setStatement] = useState("");
  const [items, setItems] = useState("");
  const [scope, setScope] = useState("household");
  const add = async (e: React.FormEvent) => {
    e.preventDefault();
    const ok = await act.run(async () => setData(await api<{ preferences: Preference[] }>("/preferences",
      json("POST", { statement, items: items.split(","), scope }))));
    if (ok) { setStatement(""); setItems(""); }
  };
  const del = (p: Preference) => confirm(`Forget “${p.statement}”?`) &&
    act.run(async () => setData(await api<{ preferences: Preference[] }>(`/preferences/${p.prefid}`, json("DELETE"))));
  return (
    <section className="card">
      <h2>House preferences</h2>
      <p className="muted small">Things like “dislikes broccoli” or “finds cinnamon strong”. When a recipe runs into one, you'll see a
        suggestion on it — nothing is ever changed on its own. Only your household sees these, even in shared cookbooks.</p>
      {error && <p className="error">{error}</p>}
      <ul className="list prefs">
        {(data?.preferences ?? []).map((p) => (
          <li key={p.prefid} className="member">
            <div className="grow"><strong>{p.who === "Household" ? "Everyone" : p.who}</strong>: {p.statement}
              <div className="muted small">Matches {p.items.join(", ")}</div></div>
            <button className="link danger" disabled={act.busy} onClick={() => del(p)}>Forget</button>
          </li>
        ))}
        {data && data.preferences.length === 0 && <li className="muted small">None yet. They're also offered after you give feedback on a recipe.</li>}
      </ul>
      <form className="prefform" onSubmit={add}>
        <input value={statement} onChange={(e) => setStatement(e.target.value)} placeholder="e.g. dislikes broccoli" maxLength={120} aria-label="Preference" required />
        <input value={items} onChange={(e) => setItems(e.target.value)} placeholder="ingredients, e.g. broccoli" aria-label="Ingredients it's about" required />
        <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Who it's for">
          <option value="household">Everyone</option>
          {people.map((p) => <option key={p.pid} value={p.pid}>{p.you ? "Just me" : `Just ${p.name}`}</option>)}
        </select>
        <button className="primary" disabled={act.busy}>Add</button>
      </form>
      {act.error && <p className="error small">{act.error}</p>}
    </section>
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
      <p className="lede">The people you cook for. You can rate recipes for each of them, and their likes and dislikes shape suggestions.</p>
      <section className="card">
        <h2>People</h2>
        <ul className="list">
          {data.household.map((p) => <PersonRow key={p.pid} p={p} onDone={reload} />)}
        </ul>
        <form className="row" onSubmit={add}>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Add a family member" maxLength={80} aria-label="Family member name" />
          <button className="primary" disabled={act.busy || !name.trim()}>Add</button>
        </form>
        {act.error && <p className="error">{act.error}</p>}
      </section>
      <Preferences people={data.household} />
      <StoreCard />
      <section className="card account">
        <div className="grow"><strong>{data.person.name}</strong><div className="muted small">Signed in as {data.person.email}</div></div>
        <button className="secondary" onClick={() => logout()}>Sign out</button>
      </section>
    </div>
  );
}

/** Online grocery cart: which store, connected or not. Each person connects their own store account. */
function StoreCard() {
  const { status, setStatus } = useShop();
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!status?.available) return null;
  const name = chainName(status.store);
  return (
    <section className="card">
      <h2>Grocery pickup</h2>
      {!status.linked ? (
        <>
          <p className="small">Connect your {name} account to send a recipe’s grocery list to your cart. You check out on {name}’s site.</p>
          <button className="primary" onClick={() => connect("/household").catch((e) => setError(e.message))}>Connect {name}</button>
        </>
      ) : (
        <>
          <p className="small">Connected. {status.store ? <>Your store: <strong>{status.store.name}</strong> <span className="muted">({status.store.address})</span></> : "Pick your store:"}</p>
          {(picking || !status.store) && <StorePicker onPicked={(s) => { setStatus(s); setPicking(false); }} />}
          <div className="row">
            {status.store && !picking && <button className="secondary" onClick={() => setPicking(true)}>Change store</button>}
            <button className="link" onClick={() => api<ShopStatus>("/shop", { method: "DELETE" }).then(setStatus).catch((e) => setError(e.message))}>Disconnect</button>
          </div>
        </>
      )}
      {error && <p className="error small">{error}</p>}
    </section>
  );
}
