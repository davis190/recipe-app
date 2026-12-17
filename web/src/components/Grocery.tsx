import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Grocery } from "../lib/types";
import { ShopFlow, chainName, useShop } from "./Shop";

/** The grocery list for the version, scale and units being viewed. Check-offs are saved for you only. */
export default function GroceryPanel({ rid, qs, open, shop: startShop = false }: { rid: string; qs: string; open: boolean; shop?: boolean }) {
  const shop = useShop();
  const [shopping, setShopping] = useState(startShop);
  const [g, setG] = useState<Grocery | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const load = useCallback(() => { api<Grocery>(`/recipes/${rid}/grocery?${qs}`).then(setG).catch((e) => setError(e.message)); }, [rid, qs]);
  useEffect(load, [load]);
  const call = (method: string, body?: object) =>
    api<Grocery>(`/recipes/${rid}/grocery?${qs}`, { method, body: body ? JSON.stringify(body) : undefined }).then(setG).catch((e) => setError(e.message));
  const toggle = (key: string, on: boolean) => {
    if (g) setG({ ...g, checked: on ? [...g.checked, key] : g.checked.filter((k) => k !== key) });   // optimistic
    call("PUT", { key, on });
  };
  const copy = async () => {
    if (!g) return;
    try { await navigator.clipboard.writeText(g.text); setCopied(true); setTimeout(() => setCopied(false), 2000); }
    catch { setError("Couldn't copy — select the text instead."); }
  };
  const share = () => g && navigator.share?.({ title: g.text.split("\n")[0], text: g.text }).catch(() => {});
  const left = g ? g.groups.reduce((n, x) => n + x.items.filter((i) => !g.checked.includes(i.key)).length, 0) : 0;

  return (
    <details className="card grocery" id="grocery" open={open}>
      <summary><h2>Grocery list</h2>{g && <span className="muted small"> {left} to get</span>}</summary>
      {error && <p className="error small">{error}</p>}
      {g && g.groups.map((grp) => (
        <section key={grp.aisle}>
          <h3>{grp.label}</h3>
          <ul className="glist">
            {grp.items.map((i) => (
              <li key={i.key} className={g.checked.includes(i.key) ? "got" : ""}>
                <label className="check">
                  <input type="checkbox" checked={g.checked.includes(i.key)} onChange={(e) => toggle(i.key, e.target.checked)} />
                  <span>{i.amount && <strong>{i.amount} </strong>}{i.item}{i.note && <span className="muted">, {i.note}</span>}</span>
                </label>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {shop.status?.available && !shopping && (
        <button className="primary shopbtn" onClick={() => setShopping(true)}>
          🛒 {shop.status.linked && shop.status.store ? `Add to ${chainName(shop.status.store)} cart` : "Order for pickup…"}
        </button>
      )}
      {shop.status?.available && shopping && (
        <ShopFlow rid={rid} qs={qs} status={shop.status} setStatus={shop.setStatus}
          onClose={() => { setShopping(false); load(); }} />
      )}
      <div className="row">
        <button onClick={copy}>{copied ? "Copied" : "Copy list"}</button>
        {"share" in navigator && <button onClick={share}>Send list…</button>}
        <button className="link" onClick={() => call("DELETE")} disabled={!g?.checked.length}>New trip</button>
      </div>
      <p className="muted small">Scaled to the servings above. Copy leaves out what you've checked off.</p>
    </details>
  );
}
