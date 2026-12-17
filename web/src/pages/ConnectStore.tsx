import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../lib/api";

/** Kroger's sign-in sends people back here with a one-time code; the API swaps it for their cart access. */
export default function ConnectStore() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const [err, setErr] = useState<string | null>(null);
  const ran = useRef(false);
  useEffect(() => {
    if (ran.current) return;                 // the code works once
    ran.current = true;
    const back = sessionStorage.getItem("shop.return") || "/household";
    sessionStorage.removeItem("shop.return");
    if (params.get("error") || !params.get("code")) {
      setErr(params.get("error") === "access_denied" ? "You didn’t allow access, so nothing was connected." : "That sign-in didn’t finish.");
      return;
    }
    api("/shop/finish", { method: "POST", body: JSON.stringify({ code: params.get("code"), state: params.get("state") }) })
      .then(() => nav(back, { replace: true }))
      .catch((e) => setErr(e.message));
  }, [nav, params]);
  return (
    <div className="page">
      {err ? (<><h1>Store not connected</h1><p className="error">{err}</p><p><Link to="/household">Try again from Household</Link></p></>)
        : <p className="muted">Connecting your store account…</p>}
    </div>
  );
}
