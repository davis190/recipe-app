import type { RatingChip, RatingValue, Rater } from "../lib/types";

export const RATINGS: { value: RatingValue; label: string; icon: string }[] = [
  { value: "awesome", label: "Awesome", icon: "🤩" },
  { value: "good", label: "Good", icon: "🙂" },
  { value: "meh", label: "Meh", icon: "😐" },
  { value: "bad", label: "Bad", icon: "🙁" },
];
const BY = Object.fromEntries(RATINGS.map((r) => [r.value, r]));

/** Compact chips: "You 🤩", "Mia 😐" (hover shows the word). */
export function RatingChips({ chips, max = 4 }: { chips: RatingChip[]; max?: number }) {
  if (!chips.length) return null;
  const shown = chips.slice(0, max);
  return (
    <span className="rchips">
      {shown.map((c) => (
        <span key={c.pid} className={`rchip r-${c.value}`} title={`${c.you ? "You" : c.name}: ${BY[c.value].label}${c.rated_by ? ` (rated by ${c.rated_by})` : ""}`}>
          <span aria-hidden>{BY[c.value].icon}</span> {c.you ? "You" : c.name}
          <span className="sr-only"> rated it {BY[c.value].label}</span>
        </span>
      ))}
      {chips.length > max && <span className="muted small">+{chips.length - max}</span>}
    </span>
  );
}

/** One row per person the viewer can rate for; others' visible ratings listed below. */
export function RatingPanel({ ratings, raters, busy, onRate }: {
  ratings: RatingChip[]; raters: Rater[]; busy: boolean; onRate: (pid: string, value: RatingValue | null) => void;
}) {
  const current = Object.fromEntries(ratings.map((r) => [r.pid, r.value]));
  const raterIds = new Set(raters.map((r) => r.pid));
  const others = ratings.filter((r) => !raterIds.has(r.pid));
  return (
    <section className="card">
      <h2>Ratings</h2>
      <ul className="list">
        {raters.map((p) => (
          <li key={p.pid} className="member">
            <span className="grow"><strong>{p.you ? "You" : p.name}</strong></span>
            <span className="seg" role="group" aria-label={`Rating for ${p.you ? "you" : p.name}`}>
              {RATINGS.map((r) => (
                <button key={r.value} disabled={busy} className={current[p.pid] === r.value ? "on" : ""} aria-pressed={current[p.pid] === r.value}
                  onClick={() => onRate(p.pid, current[p.pid] === r.value ? null : r.value)} title={current[p.pid] === r.value ? "Click again to clear" : r.label}>
                  <span aria-hidden>{r.icon}</span> {r.label}
                </button>
              ))}
            </span>
          </li>
        ))}
      </ul>
      {others.length > 0 && <p className="small">Others: <RatingChips chips={others} max={20} /></p>}
      <p className="muted small">You rate for yourself and your household. Other cookbook members see your ratings; your family's only where you've turned on “Show my family's ratings”.</p>
    </section>
  );
}
