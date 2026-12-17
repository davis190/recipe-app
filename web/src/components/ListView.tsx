import type { RecipeView } from "../lib/types";

/** Ingredients + method, for recipes without a table or when the table is too wide for the screen. */
export default function ListView({ v }: { v: RecipeView }) {
  return (
    <div className="listview">
      <section className="card">
        <h2>Ingredients</h2>
        <ul className="ings">
          {v.ingredients.map((i, n) => (
            <li key={i.id} className={i.prov === "unverified" ? "unverified" : ""}>
              {i.group && (n === 0 || v.ingredients[n - 1].group !== i.group) && <h3>{i.group}</h3>}
              {i.amount && <strong>{i.amount} </strong>}{i.item}{i.note && <span className="muted">, {i.note}</span>}
            </li>
          ))}
        </ul>
      </section>
      <section className="card">
        <h2>Method</h2>
        <ol className="method">
          {(v.instructions.length ? v.instructions : v.steps.map((s) => s.detail)).map((s, n) => <li key={n}>{s}</li>)}
        </ol>
      </section>
    </div>
  );
}

/** Table when the recipe has one and it fits; on a phone a table wider than 3 columns starts as the list. */
export function defaultView(v: RecipeView): "table" | "list" {
  if (v.table.prefer !== "table" || !v.table.cells.length) return "list";
  const narrow = typeof window !== "undefined" && window.matchMedia("(max-width: 640px)").matches;
  return narrow && v.table.ncols > 3 ? "list" : "table";
}
