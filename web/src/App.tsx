import { useEffect, useState } from "react";
import { Link, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { FeedbackLink } from "./components/FeedbackLink";
import Icon, { Logo } from "./components/Icon";
import { api } from "./lib/api";
import { isLoggedIn } from "./lib/auth";
import type { Me } from "./lib/types";
import AddRecipe from "./pages/AddRecipe";
import Callback from "./pages/Callback";
import ConnectStore from "./pages/ConnectStore";
import Cookbook from "./pages/Cookbook";
import Home from "./pages/Home";
import Household from "./pages/Household";
import Inbox from "./pages/Inbox";
import Recipe from "./pages/Recipe";
import RecipeCook from "./pages/RecipeCook";
import Shared from "./pages/Shared";
import Search from "./pages/Search";
import SignIn from "./pages/SignIn";

const TABS = [
  { to: "/", label: "Home", icon: "home", end: true },
  { to: "/search", label: "Search", icon: "search" },
  { to: "/inbox", label: "Inbox", icon: "inbox" },
  { to: "/household", label: "Household", icon: "people" },
];

function Shell({ children }: { children: React.ReactNode }) {
  const [unseen, setUnseen] = useState(0);
  const { pathname } = useLocation();
  useEffect(() => { api<Me>("/me").then((m) => setUnseen(m.inbox_unseen ?? 0)).catch(() => {}); }, [pathname]);
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);
  const badge = (to: string) => to === "/inbox" && unseen > 0 && <span className="badge" aria-label={`${unseen} new`}>{unseen}</span>;
  return (
    <div className="shell">
      <header className="top">
        <Link to="/" className="brand"><Logo /> <span>Recipes</span></Link>
        <nav className="topnav" aria-label="Main">
          {TABS.map((t) => <NavLink key={t.to} to={t.to} end={t.end}>{t.label}{badge(t.to)}</NavLink>)}
        </nav>
        {pathname !== "/add" && <Link to="/add" className="primary addbtn"><Icon name="plus" size={18} /> Add recipe</Link>}
      </header>
      <main>{children}</main>
      <footer className="foot">
        <FeedbackLink send={(b) => api<{ id: string }>("/feedback", { method: "POST", body: JSON.stringify(b) })} />
      </footer>
      <nav className="tabbar" aria-label="Main">
        {TABS.map((t) => (
          <NavLink key={t.to} to={t.to} end={t.end}><Icon name={t.icon} size={22} /><span>{t.label}</span>{badge(t.to)}</NavLink>
        ))}
      </nav>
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
      <Route path="/" element={authed(<Home />)} />
      <Route path="/add" element={authed(<AddRecipe />)} />
      <Route path="/cookbooks/:cbid" element={authed(<Cookbook />)} />
      <Route path="/household" element={authed(<Household />)} />
      <Route path="/connect/kroger" element={authed(<ConnectStore />)} />
      <Route path="/search" element={authed(<Search />)} />
      <Route path="/inbox" element={authed(<Inbox />)} />
      <Route path="/feedback" element={<Navigate to="/inbox" replace />} />
      <Route path="/recipes/:rid" element={authed(<Recipe />)} />
      <Route path="/recipes/:rid/cook" element={<Authed bare><RecipeCook /></Authed>} />
      <Route path="/share" element={authed(<AddRecipe />)} />
      <Route path="/s/:token" element={<Shared />} />
      <Route path="/s/:token/cook" element={<Shared cook />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
