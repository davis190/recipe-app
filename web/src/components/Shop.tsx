import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import type { ShopItem, ShopMatch, ShopStatus, Store } from "../lib/types";

const CHAIN: Record<string, string> = { "METRO MARKET": "Metro Market", "PICK N SAVE": "Pick ’n Save", MARIANOS: "Mariano’s",
  KROGER: "Kroger", KINGSOOPERS: "King Soopers", FRYS: "Fry’s", RALPHS: "Ralphs", QFC: "QFC", SMITHS: "Smith’s" };
export const chainName = (s?: Store | null) =>
  !s ? "Metro Market" : CHAIN[s.chain] ?? s.chain.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
const money = (n: number) => `$${n.toFixed(2)}`;

export function useShop() {
  const [status, setStatus] = useState<ShopStatus | null>(null);
  const reload = () => api<ShopStatus>("/shop").then(setStatus).catch(() => setStatus(null));
  useEffect(() => { reload(); }, []);
  return { status, setStatus, reload };
}

/** Kroger's sign-in page, then back to `back` (the page that started it). */
export async function connect(back: string) {
  const { url } = await api<{ url: string }>("/shop/connect", { method: "POST" });
  sessionStorage.setItem("shop.return", back);
  window.location.href = url;
}

export function StorePicker({ onPicked }: { onPicked: (s: ShopStatus) => void }) {
  const [zip, setZip] = useState("");
  const [stores, setStores] = useState<Store[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const find = async (e: React.FormEvent) => {
    e.preventDefault(); setBusy(true); setError(null);
    try { setStores((await api<{ stores: Store[] }>(`/shop/stores?zip=${encodeURIComponent(zip)}`)).stores); }
    catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  };
  const choose = async (id: string) => {
    setBusy(true); setError(null);
    try { onPicked(await api<ShopStatus>("/shop/store", { method: "PUT", body: JSON.stringify({ id }) })); }
    catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="storepick">
      <form className="row" onSubmit={find}>
        <input inputMode="numeric" pattern="\d{5}" maxLength={5} placeholder="ZIP code" value={zip} aria-label="ZIP code"
          onChange={(e) => setZip(e.target.value.replace(/\D/g, ""))} />
        <button className="secondary" disabled={busy || zip.length !== 5}>Find stores</button>
      </form>
      {error && <p className="error small">{error}</p>}
      {stores && (stores.length ? (
        <ul className="list">
          {stores.map((s) => (
            <li key={s.id} className="member">
              <div className="grow"><strong>{s.name}</strong><div className="muted small">{chainName(s)} · {s.address}</div></div>
              <button className="link" disabled={busy} onClick={() => choose(s.id)}>Use this store</button>
            </li>
          ))}
        </ul>
      ) : <p className="muted small">No stores near that ZIP code.</p>)}
    </div>
  );
}

/** Grocery list → products at your store → your cart for pickup. You check every pick before anything is added. */
export function ShopFlow({ rid, qs, status, setStatus, onClose }: {
  rid: string; qs: string; status: ShopStatus; setStatus: (s: ShopStatus) => void; onClose: () => void;
}) {
  const [m, setM] = useState<ShopMatch | null>(null);
  const [sel, setSel] = useState<Record<string, { on: boolean; pick: number; qty: number }>>({});
  const [open, setOpen] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<{ added: number; units: number; cart_url: string } | null>(null);
  const store = status.store;

  useEffect(() => {
    if (!status.linked || !store) return;
    setM(null); setError(null);
    api<ShopMatch>(`/recipes/${rid}/shop?${qs}`, { method: "POST" }).then((r) => {
      setM(r);
      setSel(Object.fromEntries(r.items.map((i) => [i.key, {
        on: i.pick >= 0 && !i.have, pick: i.pick, qty: i.pick >= 0 ? i.products[i.pick].quantity : 1 }])));
    }).catch((e) => { setError(e.message); if (e.status === 403) setStatus({ ...status, linked: false }); });
  }, [rid, qs, status.linked, store?.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  const chosen = useMemo(() => (m?.items ?? []).filter((i) => sel[i.key]?.on && sel[i.key].pick >= 0), [m, sel]);
  const total = chosen.reduce((n, i) => {
    const p = i.products[sel[i.key].pick];
    return n + (p.promo ?? p.price ?? 0) * sel[i.key].qty;
  }, 0);
  const set = (key: string, patch: Partial<{ on: boolean; pick: number; qty: number }>) =>
    setSel((s) => ({ ...s, [key]: { ...s[key], ...patch } }));

  const add = async () => {
    setBusy(true); setError(null);
    try {
      const items = chosen.map((i) => {
        const p = i.products[sel[i.key].pick];
        return { key: i.key, upc: p.upc, quantity: sel[i.key].qty, description: p.description, size: p.size };
      });
      setDone(await api("/shop/cart", { method: "POST", body: JSON.stringify({ items }) }));
    } catch (e) {
      setError((e as Error).message);
      if ((e as { status?: number }).status === 403) setStatus({ ...status, linked: false });
    } finally { setBusy(false); }
  };

  const name = chainName(store);
  if (!status.linked) return (
    <div className="shop">
      <h3>Send this list to your {name} cart</h3>
      <p className="small">Connect your {name} account once, and we’ll find each item at your store and add it to your cart for
        pickup. You check out on {name}’s site as usual — we never order or pay.</p>
      {error && <p className="error small">{error}</p>}
      <div className="row">
        <button className="primary" onClick={() => connect(`${location.pathname}?${qs}&grocery=1&shop=1`).catch((e) => setError(e.message))}>
          Connect {name}</button>
        <button className="link" onClick={onClose}>Not now</button>
      </div>
      <p className="muted small">You’ll sign in on Kroger’s site — {name} uses Kroger accounts.</p>
    </div>
  );
  if (!store) return (
    <div className="shop">
      <h3>Which store do you shop at?</h3>
      <StorePicker onPicked={setStatus} />
    </div>
  );
  if (done) return (
    <div className="shop done">
      <h3>Added {done.added} item{done.added === 1 ? "" : "s"} to your {name} cart</h3>
      <p className="small">Pick a pickup time and check out on {name}’s site. Prices and stock are checked again there.</p>
      <div className="row">
        <a className="primary" href={done.cart_url} target="_blank" rel="noreferrer noopener">Open cart &amp; check out ↗</a>
        <button className="link" onClick={onClose}>Done</button>
      </div>
    </div>
  );
  return (
    <div className="shop">
      <div className="shophead">
        <h3>Pick products at {store.name}</h3>
        <button className="link small" onClick={() => setStatus({ ...status, store: null })}>Change store</button>
      </div>
      {error && <p className="error small">{error}</p>}
      {!m && !error && <p className="muted">Finding your items at {name}…</p>}
      {m && (
        <>
          <p className="muted small">Untick what you already have. “Change” shows other products. Nothing’s added until you press the button.</p>
          <ul className="shoplist">
            {m.items.map((i) => <ShopRow key={i.key} i={i} s={sel[i.key]} open={open === i.key}
              onOpen={() => setOpen(open === i.key ? null : i.key)} onSet={(patch) => set(i.key, patch)} />)}
          </ul>
          <div className="shopfoot">
            <span className="small"><strong>{chosen.length}</strong> item{chosen.length === 1 ? "" : "s"} · about <strong>{money(total)}</strong></span>
            <button className="primary" disabled={busy || !chosen.length} onClick={add}>
              {busy ? "Adding…" : `Add ${chosen.length} to ${name} cart`}</button>
          </div>
        </>
      )}
    </div>
  );
}

function ShopRow({ i, s, open, onOpen, onSet }: {
  i: ShopItem; s?: { on: boolean; pick: number; qty: number }; open: boolean; onOpen: () => void;
  onSet: (p: Partial<{ on: boolean; pick: number; qty: number }>) => void;
}) {
  if (!s) return null;
  const p = s.pick >= 0 ? i.products[s.pick] : null;
  const need = <span className="need">{i.amount && <strong>{i.amount} </strong>}{i.item}</span>;
  return (
    <li className={s.on && p ? "" : "off"}>
      <label className="check">
        <input type="checkbox" checked={s.on && !!p} disabled={!p} onChange={(e) => onSet({ on: e.target.checked })}
          aria-label={`Add ${i.item}`} />
        {need}
        {i.remembered && <span className="tag">your usual</span>}
        {i.have && <span className="muted small">— you probably have this</span>}
      </label>
      {p ? (
        <div className="prod">
          {p.image ? <img src={p.image} alt="" loading="lazy" /> : <span className="pnoimg" />}
          <div className="grow">
            <div>{p.description}</div>
            <div className="muted small">{[p.size, p.price != null && (p.promo && p.promo < p.price
              ? `${money(p.promo)} (was ${money(p.price)})` : money(p.price))].filter(Boolean).join(" · ")}
              {!p.in_stock && " · out of stock"}</div>
          </div>
          <div className="qty" aria-label="Quantity">
            <button className="link" disabled={s.qty <= 1} onClick={() => onSet({ qty: s.qty - 1 })} aria-label="One fewer">−</button>
            <span>{s.qty}</span>
            <button className="link" disabled={s.qty >= 24} onClick={() => onSet({ qty: s.qty + 1 })} aria-label="One more">+</button>
          </div>
        </div>
      ) : (
        <p className="muted small prod">{i.error ?? (i.products.length ? "No clear match — choose one below." : "Not found at this store.")}</p>
      )}
      {i.products.length > 0 && <button className="link small" onClick={onOpen}>{open ? "Close" : p ? "Change" : "Choose"}</button>}
      {open && (
        <ul className="alts">
          {i.products.map((c, k) => (
            <li key={c.upc}>
              <button className={`alt${k === s.pick ? " on" : ""}`} disabled={!c.pickup}
                onClick={() => { onSet({ pick: k, qty: c.quantity, on: true }); onOpen(); }}>
                {c.image ? <img src={c.image} alt="" loading="lazy" /> : <span className="pnoimg" />}
                <span className="grow">{c.description}<span className="muted small"> · {c.size}{c.price != null && ` · ${money(c.promo ?? c.price)}`}
                  {!c.in_stock && " · out of stock"}{!c.pickup && " · not for pickup"}</span></span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}
