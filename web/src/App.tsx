import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api } from "./lib/api";
import { isLoggedIn, logout } from "./lib/auth";
import type { Me } from "./lib/types";
import Callback from "./pages/Callback";
import Cookbook from "./pages/Cookbook";
import Cookbooks from "./pages/Cookbooks";
import Household from "./pages/Household";
import Inbox from "./pages/Inbox";
import Recipe from "./pages/Recipe";
import RecipeCook from "./pages/RecipeCook";
import Shared from "./pages/Shared";
import ShareTarget from "./pages/ShareTarget";
import Search from "./pages/Search";
import SignIn from "./pages/SignIn";

function Shell({ children }: { children: React.ReactNode }) {
  const [unseen, setUnseen] = useState(0);
  const { pathname } = useLocation();
  useEffect(() => { api<Me>("/me").then((m) => setUnseen(m.inbox_unseen ?? 0)).catch(() => {}); }, [pathname]);
  return (
    <div className="shell">
      <header className="top">
        <NavLink to="/" className="brand" end>Recipes</NavLink>
        <nav>
          <NavLink to="/" end>Cookbooks</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/household">Household</NavLink>
          <NavLink to="/feedback">Feedback{unseen > 0 && <span className="badge" aria-label={`${unseen} new`}>{unseen}</span>}</NavLink>
        </nav>
        <button className="link" onClick={() => logout()}>Sign out</button>
      </header>
      <main>{children}</main>
    </div>
  );
}

function Authed({ children, bare = false }: { children: React.ReactNode; bare?: boolean }) {
  const { pathname, search } = useLocation();
  if (!isLoggedIn()) return <Navigate to={`/signin?next=${encodeURIComponent(pathname + search)}`} replace />;
  return bare ? <>{children}</> : <Shell>{children}</Shell>;
}
const authed = (el: React.ReactNode) => <Authed>{el}</Authed>;

export default function App() {
  return (
    <Routes>
      <Route path="/auth/callback" element={<Callback />} />
      <Route path="/signin" element={<SignIn />} />
      <Route path="/" element={authed(<Cookbooks />)} />
      <Route path="/cookbooks/:cbid" element={authed(<Cookbook />)} />
      <Route path="/household" element={authed(<Household />)} />
      <Route path="/search" element={authed(<Search />)} />
      <Route path="/feedback" element={authed(<Inbox />)} />
      <Route path="/recipes/:rid" element={authed(<Recipe />)} />
      <Route path="/recipes/:rid/cook" element={<Authed bare><RecipeCook /></Authed>} />
      <Route path="/share" element={authed(<ShareTarget />)} />
      <Route path="/s/:token" element={<Shared />} />
      <Route path="/s/:token/cook" element={<Shared cook />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
