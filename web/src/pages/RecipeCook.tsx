import { useParams, useSearchParams } from "react-router-dom";
import CookMode from "../components/CookMode";
import type { RecipeResponse } from "../lib/types";
import { useLoad } from "../lib/useLoad";

export default function RecipeCook() {
  const { rid } = useParams();
  const [params] = useSearchParams();
  const { data, error } = useLoad<RecipeResponse>(`/recipes/${rid}?${params}`);
  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  return <CookMode view={data.view} storeKey={`${rid}.v${data.version.n}`} back={`/recipes/${rid}?${params}`} />;
}
