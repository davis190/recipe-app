import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import Icon from "../components/Icon";
import ListView, { defaultView } from "../components/ListView";
import { RecipeImage } from "../components/RecipeCard";
import { RatingPanel } from "../components/Ratings";
import RecipeTable from "../components/RecipeTable";
import TagEditor from "../components/TagEditor";
import { CookedBadge, CookedPanel } from "../components/Cooked";
import GroceryPanel from "../components/Grocery";
import NutritionPanel from "../components/Nutrition";
import ShareLinks from "../components/ShareLinks";
import SendCard from "../components/SendCard";
import { FeedbackBox, FeedbackList, HousePanel, ProposalCard, VersionBar } from "../components/Variations";
import { api } from "../lib/api";
import type { CookbookSummary, Proposal, RatingValue, RecipeResponse, ReviewItem, TagRef } from "../lib/types";

const SCALES = [0.5, 1, 2, 3];
const SOURCE_LABEL: Record<string, string> = { text: "Pasted text", photo: "From photos", pdf: "From a PDF", video: "From a video", url: "Web", social: "Social" };
const READ_FROM: Record<string, string> = { photo: "photos", pdf: "a scanned PDF", video: "a video", social: "a video" };
const fmtScale = (s: number) => (s === 0.5 ? "½×" : `${s}×`);

function ReviewRow({ item, index, onFix }: { item: ReviewItem; index: number; onFix: (body: object) => Promise<void> }) {
  const [value, setValue] = useState("");
  const f = item.field;
  const numeric = f === "servings" || f.startsWith("times.") || /^ingredients\.[^.]+\.qty$/.test(f);
  const body = () => {
    if (f === "servings" || f.startsWith("times.")) return { field: f, value };
    const id = f.split(".")[1];
    return { field: "ingredient.qty", id, value };
  };
  return (
    <li>
      <span>{item.reason}</span>
      <span className="row fixrow">
        {numeric && (
          <form className="row" onSubmit={(e) => { e.preventDefault(); onFix(body()).then(() => setValue("")); }}>
            <input value={value} onChange={(e) => setValue(e.target.value)} inputMode="decimal" size={6} required
              placeholder={f.startsWith("times.") ? "minutes" : f === "servings" ? "servings" : "amount"} aria-label={item.reason} />
            <button className="link">Save</button>
          </form>
        )}
        <button className="link" onClick={() => onFix({ field: "review.dismiss", id: index })}>Dismiss</button>
      </span>
    </li>
  );
}

export default function Recipe() {
  const { rid } = useParams();
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const scale = Number(params.get("scale") || 1);
  const units = params.get("units") || "both";
  const vparam = params.get("v");
  const focus = params.get("proposal");
  const [data, setData] = useState<RecipeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"table" | "list" | null>(null);
  const [mine, setMine] = useState<CookbookSummary[]>([]);
  const [removing, setRemoving] = useState<string | null>(null);    // cookbook whose "Remove" is being confirmed
  const [adding, setAdding] = useState(false);                       // "New cookbook…" form open
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);

  const qs = `scale=${scale}&units=${units}${vparam ? `&v=${vparam}` : ""}`;
  const load = useCallback(() => {
    api<RecipeResponse>(`/recipes/${rid}?${qs}`).then(setData).catch((e) => setError(e.message));
  }, [rid, qs]);
  useEffect(load, [load]);
  const drafting = data?.proposals.some((p) => p.status === "drafting") || data?.nutrition?.status === "estimating";
  useEffect(() => {                                 // a suggestion takes ~10–30 s in the worker: poll until it lands
    if (!drafting) return;
    const t = setTimeout(load, 3000);
    return () => clearTimeout(t);
  }, [drafting, data, load]);
  useEffect(() => {
    if (focus && data) document.getElementById(`proposal-${focus}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [focus, data?.rid]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {                                 // back from the store's sign-in: show the cart step
    if (params.get("shop") === "1" && data) setTimeout(() => document.getElementById("grocery")?.scrollIntoView({ block: "start" }), 50);
  }, [data?.rid]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { api<{ cookbooks: CookbookSummary[] }>("/cookbooks").then((d) => setMine(d.cookbooks)).catch(() => {}); }, []);

  if (error && !data) return <div className="page"><p className="error">{error}</p></div>;
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  const v = data.view;
  const src = data.meta.source;
  const canEdit = (data.role !== "viewer" || data.is_owner) && data.version.main;   // corrections apply to main
  const shown = tab ?? defaultView(v);
  const jump = (id: string, open = false) => {
    const el = document.getElementById(id);
    if (!el) return;
    if (open && el instanceof HTMLDetailsElement) el.open = true;
    el.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const allTags = [...new Map(data.cookbooks.flatMap((c) => c.tags).map((t) => [t.slug, t])).values()];
  const myRating = data.ratings.find((r) => r.you)?.value;
  const set = (k: string, val: string) => { const p = new URLSearchParams(params); p.set(k, val); setParams(p, { replace: true }); };

  const fix = async (body: object) => {
    setBusy(true);
    try {
      setData(await api<RecipeResponse>(`/recipes/${rid}?${qs}`,
        { method: "PATCH", body: JSON.stringify({ ...body, revision: data.version.revision }) }));
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const addTo = async (cbid: string) => {
    if (!cbid) return;
    try {
      setData(await api<RecipeResponse>(`/recipes/${rid}/cookbooks`, { method: "POST", body: JSON.stringify({ cbid }) }));
      setTimeout(load, 6000);                       // its tags for that cookbook arrive a few seconds later
    }
    catch (e) { setError((e as Error).message); }
  };
  const removeFrom = async (cbid: string, moveTo?: string) => {
    const last = data.cookbooks.length === 1;
    try {
      if (moveTo) await api(`/recipes/${rid}/cookbooks`, { method: "POST", body: JSON.stringify({ cbid: moveTo }) });
      const r = await api<{ deleted: boolean }>(`/recipes/${rid}/cookbooks/${cbid}`, { method: "DELETE" });
      setRemoving(null);
      if (!moveTo && (r.deleted || last)) nav(`/cookbooks/${cbid}`); else load();
    } catch (e) { setError((e as Error).message); }
  };
  const createAndAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const { cbid } = await api<{ cbid: string }>("/cookbooks", { method: "POST", body: JSON.stringify({ name: newName }) });
      setAdding(false); setNewName("");
      await addTo(cbid);
      api<{ cookbooks: CookbookSummary[] }>("/cookbooks").then((d) => setMine(d.cookbooks)).catch(() => {});
    } catch (err) { setError((err as Error).message); }
  };
  const rate = async (pid: string, value: RatingValue | null) => {
    setBusy(true);
    try {
      const r = await api<{ ratings: RecipeResponse["ratings"] }>(`/recipes/${rid}/ratings/${pid}`, { method: "PUT", body: JSON.stringify({ value, version: data.version.n }) });
      setData({ ...data, ratings: r.ratings });
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const patchCookbook = (cbid: string, patch: { tags?: TagRef[]; cook_next?: boolean }) =>
    setData({ ...data, cookbooks: data.cookbooks.map((c) => (c.cbid === cbid ? { ...c, ...patch } : c)) });
  const toggleNext = async (cbid: string, on: boolean) => {
    try {
      await api(`/cookbooks/${cbid}/recipes/${rid}/cook-next`, { method: "PUT", body: JSON.stringify({ on }) });
      patchCookbook(cbid, { cook_next: on });
    } catch (e) { setError((e as Error).message); }
  };
  const viewVersion = (n: number | null) => {
    const p = new URLSearchParams(params);
    if (n == null) p.delete("v"); else p.set("v", String(n));
    p.delete("proposal");
    setParams(p);
  };
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try { await fn(); return true; } catch (e) { setError((e as Error).message); return false; } finally { setBusy(false); }
  };
  const post = (path: string, body: object = {}) => api<RecipeResponse>(`/recipes/${rid}${path}?${qs}`, { method: "POST", body: JSON.stringify(body) });
  const sendFeedback = (text: string) => act(async () => {
    const r = await api<{ draft_error?: string | null }>(`/recipes/${rid}/feedback`, { method: "POST", body: JSON.stringify({ text, version: data.version.n }) });
    if (r.draft_error) setError(r.draft_error);
    load();
  });
  const draftFrom = (body: { fbid?: string; prefid?: string }) => act(async () => {
    await api(`/recipes/${rid}/proposals`, { method: "POST", body: JSON.stringify(body) });
    load();
  });
  const accept = (propid: string, skip: number[]) => act(async () => {
    await post(`/proposals/${propid}/accept`, { skip });
    viewVersion(null);
    load();
  });
  const discard = (propid: string) => act(async () => setData(await post(`/proposals/${propid}/discard`)));
  const answerPref = (fbid: string, scope: string) => act(async () => {
    await api(`/recipes/${rid}/feedback/${fbid}/preference`, { method: "POST", body: JSON.stringify({ scope }) });
    load();
  });
  const pin = (n: number) => act(async () => {
    await api(`/recipes/${rid}/main`, { method: "PUT", body: JSON.stringify({ n }) });
    viewVersion(null);
    load();
  });
  const dismissPref = (prefid: string) => act(async () => setData(await post(`/house/${prefid}/dismiss`)));
  const remove = async () => {
    if (!confirm("Delete this recipe from every cookbook? This can't be undone.")) return;
    try { await api(`/recipes/${rid}`, { method: "DELETE" }); nav("/"); } catch (e) { setError((e as Error).message); }
  };

  // A suggestion drafted from feedback shows under that feedback; one from a house preference stays at the top.
  const fromFeedback = (p: Proposal) => !!p.fbid && data.feedback.some((f) => f.fbid === p.fbid);
  const proposalCard = (p: Proposal) => (
    <ProposalCard key={p.propid} p={p} focus={p.propid === focus} busy={busy}
      onAccept={(skip) => accept(p.propid, skip)} onDiscard={() => discard(p.propid)}
      onRetry={() => draftFrom({ fbid: p.fbid! })} />
  );

  const addable = mine.filter((c) => c.role !== "viewer" && !data.cookbooks.some((x) => x.cbid === c.cbid));
  const creator = src.creator?.name || src.creator?.handle;
  const times = (["prep", "cook", "total"] as const).filter((k) => v.times[k].text);

  return (
    <article className="page recipe">
      <header className={`rhead${data.meta.image ? "" : " noimage"}`}>
        {data.meta.image && <RecipeImage src={data.meta.image} title={v.title} className="hero" />}
        <div className="rhead-text">
          <h1>{v.title}</h1>
          <p className="muted small byline">
            {creator && <>By {creator} · </>}
            {src.url ? <a href={src.url} target="_blank" rel="noreferrer noopener">{src.site || "Original recipe"} ↗</a> : SOURCE_LABEL[src.kind || "text"]}
            {src.posted_at && <> · {src.posted_at}</>}
          </p>
          {v.summary && <p>{v.summary}</p>}
          <dl className="facts">
            {v.servings.value != null && <div><dt>Serves</dt><dd>{v.servings.value}{v.servings.text && v.servings.text !== String(v.servings.value) ? <span className="muted small"> ({v.servings.text})</span> : ""}</dd></div>}
            {times.map((k) => <div key={k}><dt>{k[0].toUpperCase() + k.slice(1)}</dt><dd className={v.times[k].prov !== "stated" ? "est" : ""} title={v.times[k].prov === "derived" ? "Calculated" : v.times[k].prov === "inferred" ? "Estimated" : undefined}>{v.times[k].text}</dd></div>)}
            {v.equipment.length > 0 && <div><dt>Equipment</dt><dd>{v.equipment.join(", ")}</dd></div>}
          </dl>
          <CookedBadge c={data.cooked} />
          {allTags.length > 0 && <p className="tags headtags">{allTags.map((t) => <span key={t.slug} className="tag">{t.name}</span>)}</p>}
          <div className="actions">
            <Link className="primary" to={`/recipes/${rid}/cook?${qs}`}><Icon name="pot" size={18} /> Cook</Link>
            <button className="secondary" onClick={() => jump("grocery", true)}><Icon name="cart" size={18} /> Grocery list</button>
            <button className="secondary" onClick={() => jump("rate")}><Icon name="star" size={18} /> {myRating ? "Rated" : "Rate"}</button>
            <button className="secondary" onClick={() => jump("more", true)}><Icon name="share" size={18} /> Share</button>
          </div>
        </div>
      </header>

      <VersionBar data={data} onView={viewVersion} onPin={pin} busy={busy} />

      {data.proposals.filter((p) => !fromFeedback(p)).map(proposalCard)}

      <HousePanel house={data.house} isOwner={data.is_owner} busy={busy}
        onSuggest={(prefid) => draftFrom({ prefid })} onDismiss={dismissPref} />

      {data.similar.length > 0 && (
        <p className="readfrom small">Looks like a recipe you already have: {data.similar.map((s, i) => (
          <span key={s.rid}>{i > 0 && ", "}<Link to={`/recipes/${s.rid}`}>{s.title}</Link></span>
        ))}</p>
      )}

      {v.read_from && (
        <p className="readfrom small">Read from {READ_FROM[v.read_from]} — double-check amounts against the original below.</p>
      )}

      {v.review.length > 0 && (
        <section className="card review" aria-live="polite">
          <h2>Needs review</h2>
          <ul>{v.review.map((r, i) => canEdit
            ? <ReviewRow key={`${r.field}-${i}`} item={r} index={i} onFix={fix} />
            : <li key={`${r.field}-${i}`}>{r.reason}</li>)}</ul>
          {busy && <p className="muted small">Saving…</p>}
        </section>
      )}

      <div className="controls">
        <div className="seg" role="group" aria-label="Scale">
          {SCALES.map((s) => <button key={s} className={s === scale ? "on" : ""} aria-pressed={s === scale} onClick={() => set("scale", String(s))}>{fmtScale(s)}</button>)}
        </div>
        <div className="seg" role="group" aria-label="Units">
          {(["both", "us", "metric"] as const).map((u) => <button key={u} className={u === units ? "on" : ""} aria-pressed={u === units} onClick={() => set("units", u)}>{u === "both" ? "US + metric" : u === "us" ? "US" : "Metric"}</button>)}
        </div>
        {v.table.cells.length > 0 && (
          <div className="seg" role="tablist" aria-label="View">
            <button role="tab" aria-selected={shown === "table"} className={shown === "table" ? "on" : ""} onClick={() => setTab("table")}><Icon name="table" size={16} /> Table</button>
            <button role="tab" aria-selected={shown === "list"} className={shown === "list" ? "on" : ""} onClick={() => setTab("list")}>List</button>
          </div>
        )}
      </div>

      {shown === "table" ? <RecipeTable view={v} /> : <ListView v={v} />}

      <GroceryPanel rid={rid!} qs={qs} open={params.get("grocery") === "1"} shop={params.get("shop") === "1"} />

      {data.nutrition && <NutritionPanel rid={rid!} version={data.version.n} n={data.nutrition} onChange={load} />}

      {v.notes.length > 0 && <section className="card"><h2>Notes</h2><ul>{v.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></section>}

      {data.meta.media.length > 0 && (
        <section className="card">
          <h2>Original</h2>
          <div className="media">
            {data.meta.media.map((m, i) => m.type.startsWith("image/") ? (
              <a key={i} href={m.url} target="_blank" rel="noreferrer noopener"><img src={m.url} alt={`Original photo ${i + 1}`} loading="lazy" /></a>
            ) : m.type.startsWith("video/") ? (
              <video key={i} src={m.url} controls preload="metadata" playsInline />
            ) : (
              <a key={i} href={m.url} target="_blank" rel="noreferrer noopener">Open the original PDF</a>
            ))}
          </div>
        </section>
      )}

      <section className="card" id="rate">
        <h2>How was it?</h2>
        <RatingPanel ratings={data.ratings} raters={data.raters} busy={busy} onRate={rate} />
        <CookedPanel rid={rid!} c={data.cooked} onChange={(c) => setData({ ...data, cooked: c })} />
        {!data.version.main && <p className="muted small">Ratings here are for version {data.version.n}.</p>}
        <FeedbackBox isOwner={data.is_owner} version={data.version.n} busy={busy} onSend={sendFeedback} />
        <FeedbackList items={data.feedback} raters={data.raters} busy={busy} isOwner={data.is_owner}
          onPreference={answerPref} onDraft={(fbid) => draftFrom({ fbid })}
          proposalFor={(f) => data.proposals.filter((p) => p.fbid === f.fbid).map(proposalCard)} />
      </section>
      {error && <p className="error toast" role="alert" onClick={() => setError(null)}>{error} <span className="muted small">(dismiss)</span></p>}

      <details className="card more" id="more">
        <summary><h2 className="inline">Cookbooks, tags &amp; sharing</h2> <span className="muted small">{data.cookbooks.map((c) => c.name).join(", ")}</span></summary>
        <h3>In cookbooks</h3>
        <ul className="list">
          {data.cookbooks.map((c) => (
            <li key={c.cbid} className="member cbentry">
              <Link className="grow" to={`/cookbooks/${c.cbid}`}><strong>{c.name}</strong></Link>
              {c.role !== "viewer" ? (
                <label className="check small"><input type="checkbox" checked={c.cook_next} onChange={(e) => toggleNext(c.cbid, e.target.checked)} /> 📌 Cook next</label>
              ) : c.cook_next && <span className="tag next">📌 Cook next</span>}
              {c.role !== "viewer" && removing !== c.cbid && <button className="link danger" onClick={() => setRemoving(c.cbid)}>Remove</button>}
              {removing === c.cbid && <RemoveConfirm name={c.name} others={data.cookbooks.filter((x) => x.cbid !== c.cbid).map((x) => x.name)}
                hidden={data.other_cookbooks} moveTargets={addable} onCancel={() => setRemoving(null)}
                onRemove={(moveTo) => removeFrom(c.cbid, moveTo)} />}
              <div className="full">
                <TagEditor cbid={c.cbid} rid={rid!} tags={c.tags} editable={c.role !== "viewer"} onChange={(tags) => patchCookbook(c.cbid, { tags })} />
              </div>
            </li>
          ))}
        </ul>
        <p className="muted small">Tags belong to each cookbook. Adding this recipe to another cookbook tags it fresh for that one.</p>
        <div className="addcb">
          {!adding ? (
            <select value="" aria-label="Add to a cookbook"
              onChange={(e) => (e.target.value === "__new" ? setAdding(true) : addTo(e.target.value))}>
              <option value="">＋ Add to {data.cookbooks.length ? "another" : "a"} cookbook…</option>
              {addable.map((c) => <option key={c.cbid} value={c.cbid}>{c.name}</option>)}
              <option value="__new">New cookbook…</option>
            </select>
          ) : (
            <form className="row" onSubmit={createAndAdd}>
              <input autoFocus value={newName} onChange={(e) => setNewName(e.target.value)} placeholder="New cookbook name" maxLength={80} />
              <button className="secondary" disabled={!newName.trim()}>Create &amp; add</button>
              <button type="button" className="link" onClick={() => { setAdding(false); setNewName(""); }}>Cancel</button>
            </form>
          )}
        </div>
        <SendCard path={`/recipes/${rid}/card?${qs}&layout=${shown}`} title={v.title} />
        {(data.is_owner || data.role !== "viewer") && <ShareLinks rid={rid!} version={data.version.n} isMain={data.version.main} />}
        {data.is_owner && <p><button className="link danger" onClick={remove}>Delete this recipe everywhere</button></p>}
      </details>
    </article>
  );
}

/** Says exactly what removing does: stays elsewhere, you lose access, or it's deleted for everyone. */
function RemoveConfirm({ name, others, hidden, moveTargets, onCancel, onRemove }: {
  name: string; others: string[]; hidden: number; moveTargets: CookbookSummary[];
  onCancel: () => void; onRemove: (moveTo?: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const go = (moveTo?: string) => { setBusy(true); onRemove(moveTo); };
  const last = others.length === 0;
  return (
    <div className={`full removeconfirm${last ? " warn" : ""}`} role="alert">
      {!last && <p className="small">Remove from “{name}”? It stays in {others.map((o) => `“${o}”`).join(", ")}.</p>}
      {last && hidden > 0 && <p className="small"><strong>You won’t be able to see this recipe anymore.</strong> “{name}” is the last of
        your cookbooks it’s in. It stays in {hidden === 1 ? "a cookbook" : `${hidden} cookbooks`} you’re not part of.</p>}
      {last && hidden === 0 && <p className="small"><strong>This deletes the recipe.</strong> “{name}” is the only cookbook it’s in, so
        removing it deletes it for everyone — with its versions, ratings and feedback.</p>}
      <div className="row">
        <button className={last ? "danger-btn" : "secondary"} disabled={busy} onClick={() => go()}>
          {last && hidden === 0 ? "Delete recipe" : "Remove"}</button>
        {last && moveTargets.length > 0 && (
          <select value="" disabled={busy} onChange={(e) => e.target.value && go(e.target.value)} aria-label="Move to another cookbook instead">
            <option value="">Move it instead…</option>
            {moveTargets.map((c) => <option key={c.cbid} value={c.cbid}>{c.name}</option>)}
          </select>
        )}
        <button className="link" disabled={busy} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
