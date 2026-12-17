import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import Icon from "../components/Icon";
import ImportBox from "../components/ImportBox";
import { api } from "../lib/api";
import type { CookbookSummary } from "../lib/types";

/** Add a recipe to any cookbook you can edit. Also the PWA share target: "Share → Recipes" lands here with
 *  ?url / ?text / ?title, and /add?cb=<id> preselects a cookbook. */
export default function AddRecipe() {
  const [params] = useSearchParams();
  const raw = [params.get("url"), params.get("text"), params.get("title")].filter(Boolean).join(" ");
  const shared = raw.match(/https?:\/\/\S+/)?.[0] ?? raw.trim();
  const [cbs, setCbs] = useState<CookbookSummary[] | null>(null);
  const [cbid, setCbid] = useState(params.get("cb") || "");
  useEffect(() => {
    api<{ cookbooks: CookbookSummary[] }>("/cookbooks").then((d) => {
      const editable = d.cookbooks.filter((c) => c.role !== "viewer");
      setCbs(editable);
      setCbid((cur) => (editable.some((c) => c.cbid === cur) ? cur : (editable.find((c) => c.default) ?? editable[0])?.cbid ?? ""));
    }).catch(() => setCbs([]));
  }, []);
  return (
    <div className="page narrow">
      <h1>Add a recipe</h1>
      <p className="lede">Paste a link or the recipe itself, or upload photos, a PDF or a video. We'll turn it into a clean recipe you can scale, shop from and cook from.</p>
      {cbs && cbs.length > 1 && (
        <div className="pickrow" role="radiogroup" aria-label="Save to cookbook">
          <span className="muted small">Save to</span>
          {cbs.map((c) => (
            <button key={c.cbid} role="radio" aria-checked={c.cbid === cbid} className={`chip${c.cbid === cbid ? " on" : ""}`} onClick={() => setCbid(c.cbid)}>
              <Icon name="book" size={15} /> {c.name}
            </button>
          ))}
        </div>
      )}
      {cbid && <ImportBox key={cbid} cbid={cbid} initial={shared} onDone={() => {}} autoFocus />}
      <section className="ways">
        <div><Icon name="link" /><div><strong>Links</strong><p>Recipe sites, Instagram, TikTok, YouTube and Facebook posts.</p></div></div>
        <div><Icon name="camera" /><div><strong>Photos</strong><p>Cookbook pages, recipe cards, screenshots — several photos of one recipe are read together.</p></div></div>
        <div><Icon name="phone" /><div><strong>From your phone</strong><p>Install this site to your home screen and use <em>Share → Recipes</em> (Android), or send the link to the Recipes bot in Slack.</p></div></div>
      </section>
      {cbs && cbs.length === 0 && <p className="muted">You can only view the cookbooks you're in. <Link to="/">Back home</Link></p>}
    </div>
  );
}
