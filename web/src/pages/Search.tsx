import { useState } from "react";
import Filters, { NO_FILTERS, isFiltered, toQuery, type FilterState } from "../components/Filters";
import RecipeCard from "../components/RecipeCard";
import type { Me, RecipeSummary } from "../lib/types";
import { useLoad } from "../lib/useLoad";

/** Every recipe in every cookbook you're in. Tag filters match a tag of that name in any cookbook. */
export default function Search() {
  const [filters, setFilters] = useState<FilterState>(NO_FILTERS);
  const me = useLoad<Me>("/me");
  const list = useLoad<{ recipes: RecipeSummary[] }>(`/search${toQuery(filters)}`);
  return (
    <div className="page">
      <h1>Search</h1>
      <Filters value={filters} onChange={setFilters} myPid={me.data?.person.pid} autoFocus />
      {list.error && <p className="error">{list.error}</p>}
      {list.data && list.data.recipes.length === 0 && (
        <section className="card empty"><p className="muted">{isFiltered(filters) ? "No recipes match — try fewer words or clear a filter." : "No recipes yet. Add one with the Add recipe button."}</p></section>
      )}
      {list.data && list.data.recipes.length > 0 && (
        <ul className="cards recipes">
          {list.data.recipes.map((r) => <li key={r.rid}><RecipeCard r={r} showCookbook /></li>)}
        </ul>
      )}
    </div>
  );
}
