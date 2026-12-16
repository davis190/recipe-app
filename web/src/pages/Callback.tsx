import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { handleCallback } from "../lib/auth";

export default function Callback() {
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const ran = useRef(false);
  useEffect(() => {
    if (ran.current) return;            // StrictMode runs effects twice; the code can only be used once
    ran.current = true;
    handleCallback().then((to) => nav(to, { replace: true })).catch((e) => setErr(e.message));
  }, [nav]);
  return (
    <div className="signin">
      {err ? (<><p className="error">{err}</p><a href="/signin">Back</a></>) : <p className="muted">Signing in…</p>}
    </div>
  );
}
