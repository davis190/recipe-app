import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import ImportBox from "../components/ImportBox";
import { api } from "../lib/api";
import type { CookbookSummary } from "../lib/types";

/** PWA share target: Instagram / TikTok / a browser "Share → Recipes" lands here with ?url / ?text / ?title. */
export default function ShareTarget() {
  const [params] = useSearchParams();
  const raw = [params.get("url"), params.get("text"), params.get("title")].filter(Boolean).join(" ");
  const shared = raw.match(/https?:\/\/\S+/)?.[0] ?? raw.trim();
  const [cbs, setCbs] = useState<CookbookSummary[]>([]);
  const [cbid, setCbid] = useState("");
  useEffect(() => {
    api<{ cookbooks: CookbookSummary[] }>("/cookbooks").then((d) => {
      const editable = d.cookbooks.filter((c) => c.role !== "viewer");
      setCbs(editable);
      setCbid((editable.find((c) => c.default && c.role === "owner") ?? editable[0])?.cbid ?? "");
    }).catch(() => {});
  }, []);
  return (
    <div className="page">
      <h1>Add a recipe</h1>
      {!shared ? <p className="muted">Nothing was shared. Paste a link below.</p> : <p className="muted small">Shared: {shared.slice(0, 200)}</p>}
      {cbs.length > 1 && (
        <select value={cbid} onChange={(e) => setCbid(e.target.value)} aria-label="Cookbook">
          {cbs.map((c) => <option key={c.cbid} value={c.cbid}>{c.name}</option>)}
        </select>
      )}
      {cbid && <ImportBox key={cbid} cbid={cbid} initial={shared} onDone={() => {}} />}
    </div>
  );
}
