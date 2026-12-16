import { useState } from "react";
import { login } from "../lib/auth";

export default function SignIn() {
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="signin">
      <h1>Recipes</h1>
      <p className="muted">Every recipe, from anywhere, in one format.</p>
      <button className="primary" onClick={() => login("/").catch((e) => setErr(e.message))}>Sign in with Google</button>
      {err && <p className="error">{err}</p>}
    </div>
  );
}
