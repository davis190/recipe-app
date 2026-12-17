import { useState, type ReactNode } from "react";
import type { Feedback, HouseConflict, Proposal, Rater, RecipeResponse } from "../lib/types";
import { RatingChips } from "./Ratings";

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });

/** Which version is shown; older versions collapsed, with View / Make main (owner). */
export function VersionBar({ data, onView, onPin, busy }: {
  data: RecipeResponse; onView: (n: number | null) => void; onPin: (n: number) => void; busy: boolean;
}) {
  const others = data.versions.filter((x) => x.n !== data.version.n);
  const main = data.meta.main;
  if (data.versions.length < 2) return null;
  return (
    <section className="card versions">
      {!data.version.main ? (
        <p className="notice-line">
          You're looking at <strong>version {data.version.n}</strong>{data.version.summary ? ` — ${data.version.summary}` : ""}.
          {" "}Version {main} is the main one.{" "}
          <button className="link" onClick={() => onView(null)}>Show main</button>
          {data.is_owner && <> · <button className="link" disabled={busy} onClick={() => onPin(data.version.n)}>Make this the main version</button></>}
        </p>
      ) : (
        <p className="small">
          <strong>Version {data.version.n}</strong>{data.version.summary ? ` — ${data.version.summary}` : ""}
          {data.meta.pinned && <span className="muted"> (pinned)</span>}
        </p>
      )}
      {data.version.changes.length > 0 && (
        <ul className="changes small">{data.version.changes.map((c, i) => <li key={i}>{c.label}{c.reason && <span className="muted"> — {c.reason}</span>}</li>)}</ul>
      )}
      <details>
        <summary className="small">Other versions ({others.length})</summary>
        <ul className="list">
          {others.map((x) => (
            <li key={x.n} className="member">
              <div className="grow">
                <strong>v{x.n}</strong> {x.summary}{x.main && <span className="tag">main</span>}
                <div className="muted small">{x.kind === "import" ? "Imported" : `From v${x.based_on}`} by {x.by} · {day(x.created_at)}</div>
                <RatingChips chips={x.ratings} />
              </div>
              <button className="link" onClick={() => onView(x.main ? null : x.n)}>View</button>
              {data.is_owner && !x.main && <button className="link" disabled={busy} onClick={() => onPin(x.n)}>Make main</button>}
            </li>
          ))}
        </ul>
        <p className="muted small">Each version keeps its own ratings. The newest accepted variation is main unless the owner picks another.</p>
      </details>
    </section>
  );
}

/** A suggested variation: tick the changes to keep (that's the edit), then accept or discard. Owner only. */
export function ProposalCard({ p, focus, onAccept, onDiscard, onRetry, busy }: {
  p: Proposal; focus: boolean; busy: boolean;
  onAccept: (skip: number[]) => void; onDiscard: () => void; onRetry: () => void;
}) {
  const [skip, setSkip] = useState<number[]>([]);
  const toggle = (i: number) => setSkip((s) => (s.includes(i) ? s.filter((x) => x !== i) : [...s, i]));
  return (
    <section className={`card proposal${focus ? " focus" : ""}`} id={`proposal-${p.propid}`} aria-live="polite">
      {p.status === "drafting" && <p className="muted">✍️ Working on a suggested variation…</p>}
      {p.status === "failed" && (
        <>
          <p className="error">{p.error || "That suggestion didn't work."}</p>
          <div className="row">
            {p.fbid && <button className="primary" disabled={busy} onClick={onRetry}>Try again</button>}
            <button className="link" disabled={busy} onClick={onDiscard}>Dismiss</button>
          </div>
        </>
      )}
      {p.status === "nothing" && (
        <div className="row">
          <p className="grow">That feedback doesn't call for changing the recipe — it's saved with it.</p>
          <button className="link" disabled={busy} onClick={onDiscard}>OK</button>
        </div>
      )}
      {p.status === "ready" && (
        <>
          <h2>Suggested variation{p.summary ? `: ${p.summary}` : ""}</h2>
          <p className="muted small">Based on version {p.base}. Untick anything you don't want.</p>
          <ul className="changes">
            {p.changes.map((c, i) => (
              <li key={i}>
                <label className="check">
                  <input type="checkbox" checked={!skip.includes(i)} onChange={() => toggle(i)} />
                  <span><strong>{c.label}</strong>{c.reason && <span className="muted small"><br />{c.reason}</span>}</span>
                </label>
              </li>
            ))}
          </ul>
          <div className="row">
            <button className="primary" disabled={busy || skip.length >= p.changes.length} onClick={() => onAccept(skip)}>
              Accept{skip.length ? ` ${p.changes.length - skip.length} change${p.changes.length - skip.length > 1 ? "s" : ""}` : ""}
            </button>
            <button className="link" disabled={busy} onClick={onDiscard}>Discard</button>
          </div>
          <p className="muted small">Accepting saves a new version and makes it the main one. You can still fix details afterwards.</p>
        </>
      )}
    </section>
  );
}

/** Leave feedback. The owner's feedback turns into a suggested variation; anyone else's goes to the owner. */
export function FeedbackBox({ isOwner, version, busy, onSend }: {
  isOwner: boolean; version: number; busy: boolean; onSend: (text: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  return (
    <form className="feedback" onSubmit={async (e) => { e.preventDefault(); if (await onSend(text)) setText(""); }}>
      <label htmlFor="fb" className="small"><strong>Anything you'd change?</strong> <span className="muted">{isOwner
        ? "Tell us and we'll suggest a tweaked version — you choose what to keep."
        : "Your note goes to the person who added this recipe."}</span></label>
      <textarea id="fb" value={text} onChange={(e) => setText(e.target.value)} rows={2} maxLength={1000}
        placeholder="e.g. too cinnamon forward, or needed 10 more minutes" />
      <div className="row">
        <button className="primary" disabled={busy || !text.trim()}>{isOwner ? "Suggest a variation" : "Send feedback"}</button>
        {version > 1 && <span className="muted small">About version {version}</span>}
      </div>
    </form>
  );
}

const STATUS: Record<string, string> = {
  open: "Saved", drafting: "Working on a suggestion…", proposed: "Suggested variation below", accepted: "Became a new version",
  discarded: "Suggestion discarded", noted: "No change needed",
};

/** Feedback history (owner: everyone's; others: their own), with the "house preference?" question. */
export function FeedbackList({ items, raters, busy, onPreference, onDraft, isOwner, proposalFor }: {
  items: Feedback[]; raters: Rater[]; busy: boolean; isOwner: boolean;
  onPreference: (fbid: string, scope: string) => void; onDraft: (fbid: string) => void;
  /** The suggested variation drafted from this feedback, shown right under it. */
  proposalFor?: (f: Feedback) => ReactNode;
}) {
  if (!items.length) return null;
  const family = raters.filter((r) => !r.you);
  return (
    <ul className="list fblist">
      {items.map((f) => (
        <li key={f.fbid} className="member">
          <div className="grow">
            “{f.text}”
            <div className="muted small">{f.you ? "You" : f.by} · v{f.n} · {day(f.at)} · {STATUS[f.status] ?? f.status}</div>
            {f.pref && (
              <div className="prefask">
                <span className="small">Save “<strong>{f.pref.statement}</strong>” as a house preference? It's only used to suggest changes.</span>
                <div className="row">
                  <button className="link" disabled={busy} onClick={() => onPreference(f.fbid, "household")}>Household</button>
                  <button className="link" disabled={busy} onClick={() => onPreference(f.fbid, "me")}>Just me</button>
                  {family.map((r) => <button key={r.pid} className="link" disabled={busy} onClick={() => onPreference(f.fbid, r.pid)}>Just {r.name}</button>)}
                  <button className="link" disabled={busy} onClick={() => onPreference(f.fbid, "no")}>No</button>
                </div>
              </div>
            )}
            {proposalFor?.(f)}
          </div>
          {isOwner && ["open", "discarded", "noted"].includes(f.status) && (
            <button className="link" disabled={busy} onClick={() => onDraft(f.fbid)}>Suggest a variation</button>
          )}
        </li>
      ))}
    </ul>
  );
}

/** "Suggested for your house": preferences this version runs into. Suggest only — never applied on its own. */
export function HousePanel({ house, isOwner, busy, onSuggest, onDismiss }: {
  house: HouseConflict[]; isOwner: boolean; busy: boolean; onSuggest: (prefid: string) => void; onDismiss: (prefid: string) => void;
}) {
  if (!house.length) return null;
  return (
    <section className="card house">
      <h2>Suggested for your house</h2>
      <ul className="list">
        {house.map((h) => (
          <li key={h.prefid} className="member">
            <div className="grow">
              🏠 <strong>{h.who === "Household" ? "Your household" : h.who}</strong>: {h.statement}
              <div className="muted small">This has {h.ingredients.join(", ")}.</div>
            </div>
            {isOwner && <button className="link" disabled={busy} onClick={() => onSuggest(h.prefid)}>Suggest a change</button>}
            <button className="link" disabled={busy} onClick={() => onDismiss(h.prefid)}>Not for this recipe</button>
          </li>
        ))}
      </ul>
      {!isOwner && <p className="muted small">Only the person who added this recipe can make variations — leave feedback below to ask.</p>}
    </section>
  );
}
