import { Navigate, NavLink, Route, Routes } from "react-router-dom";
import { isLoggedIn, logout } from "./lib/auth";
import Callback from "./pages/Callback";
import Cookbook from "./pages/Cookbook";
import Cookbooks from "./pages/Cookbooks";
import Household from "./pages/Household";
import Recipe from "./pages/Recipe";
import Search from "./pages/Search";
import SignIn from "./pages/SignIn";

function Shell({ children }: { children: React.ReactNode }) {
  return (
    <div className="shell">
      <header className="top">
        <NavLink to="/" className="brand" end>Recipes</NavLink>
        <nav>
          <NavLink to="/" end>Cookbooks</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/household">Household</NavLink>
        </nav>
        <button className="link" onClick={() => logout()}>Sign out</button>
      </header>
      <main>{children}</main>
    </div>
  );
}

const authed = (el: React.ReactNode) => (isLoggedIn() ? <Shell>{el}</Shell> : <Navigate to="/signin" replace />);

export default function App() {
  return (
    <Routes>
      <Route path="/auth/callback" element={<Callback />} />
      <Route path="/signin" element={<SignIn />} />
      <Route path="/" element={authed(<Cookbooks />)} />
      <Route path="/cookbooks/:cbid" element={authed(<Cookbook />)} />
      <Route path="/household" element={authed(<Household />)} />
      <Route path="/search" element={authed(<Search />)} />
      <Route path="/recipes/:rid" element={authed(<Recipe />)} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
