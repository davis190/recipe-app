import type { RecipeView } from "../lib/types";

/** The tabular recipe: ingredients down the left, each step spanning the rows it combines (SPEC §4).
 *  Layout coordinates come from the server (domain/table.py); this only draws them on a CSS grid. */
export default function RecipeTable({ view }: { view: RecipeView }) {
  const t = view.table;
  const ing = Object.fromEntries(view.ingredients.map((i) => [i.id, i]));
  const step = Object.fromEntries(view.steps.map((s) => [s.id, s]));
  const prep = t.prep.map((id) => step[id]).filter(Boolean);
  const cols = `minmax(11rem, 2.4fr) repeat(${t.ncols - 1}, minmax(4.5rem, 1fr))`;

  return (
    <div className="rtable-wrap">
      <div className="rtable" style={{ gridTemplateColumns: cols }} role="table" aria-label={`${view.title} as a table`}>
        {prep.map((s, i) => (
          <div key={s.id} className="rcell prep" style={{ gridRow: i + 1, gridColumn: `1 / span ${t.ncols}` }} role="row">
            {s.action}{s.temp ? ` · ${s.temp}` : ""}{s.time ? ` · ${s.time}` : ""}
          </div>
        ))}
        {t.cells.map((c) => {
          const style = { gridRow: `${c.row + 1 + prep.length} / span ${c.rowspan}`, gridColumn: `${c.col + 1} / span ${c.colspan}` };
          if (c.kind === "ingredient") {
            const i = ing[c.id!];
            return (
              <div key={`i-${c.id}`} className={`rcell ing${i.prov === "unverified" ? " unverified" : ""}`} style={style} title={i.text}>
                {i.amount && <span className="amt">{i.amount} </span>}{i.item}{i.note && <span className="muted">, {i.note}</span>}
              </div>
            );
          }
          if (c.kind === "filler") return <div key={`f-${c.row}-${c.col}`} className="rcell filler" style={style} aria-hidden />;
          const s = step[c.id!];
          return (
            <div key={`s-${c.id}`} className="rcell step" style={style} title={s.detail}>
              <span>{s.action}</span>
              {(s.temp || s.time) && <span className="small">{[s.temp, s.time].filter(Boolean).join(" ")}</span>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
