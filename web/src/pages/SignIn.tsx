import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { login } from "../lib/auth";

export default function SignIn() {
  const [err, setErr] = useState<string | null>(null);
  const next = useSearchParams()[0].get("next");
  const to = next && next.startsWith("/") && !next.startsWith("//") ? next : "/";     // same-site paths only
  return (
    <div className="signin">
      <h1>Recipes</h1>
      <p className="muted">Every recipe, from anywhere, in one format.</p>
      <button className="primary" onClick={() => login(to).catch((e) => setErr(e.message))}>Sign in with Google</button>
      {err && <p className="error">{err}</p>}
    </div>
  );
}
