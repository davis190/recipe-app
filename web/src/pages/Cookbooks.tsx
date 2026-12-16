import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../lib/api";
import type { CookbookSummary } from "../lib/types";
import { useAction, useLoad } from "../lib/useLoad";

const ROLE_LABEL = { owner: "Owner", editor: "Editor", viewer: "Viewer" } as const;

export default function Cookbooks() {
  const { data, error } = useLoad<{ cookbooks: CookbookSummary[] }>("/cookbooks");
  const [name, setName] = useState("");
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

  return (
    <div className="page">
      <h1>Cookbooks</h1>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && (
        <ul className="cards">
          {data.cookbooks.map((c) => (
            <li key={c.cbid}>
              <Link to={`/cookbooks/${c.cbid}`} className="card cb">
                <span className="cb-name">{c.name}</span>
                <span className="muted small">{c.default ? "Private" : ROLE_LABEL[c.role]}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <form className="card row" onSubmit={create}>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="New cookbook, e.g. Holidays" maxLength={80}
          aria-label="New cookbook name" />
        <button className="primary" disabled={act.busy || !name.trim()}>Create</button>
      </form>
      {act.error && <p className="error">{act.error}</p>}
    </div>
  );
}
