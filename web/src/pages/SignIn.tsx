import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import Icon, { Logo } from "../components/Icon";
import { login } from "../lib/auth";

const G = (
  <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
    <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
    <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
    <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2c-2 1.5-4.5 2.4-7.2 2.4-5.2 0-9.6-3.3-11.3-8l-6.5 5C9.5 39.6 16.2 44 24 44z" />
    <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
  </svg>
);

/** A tiny example of the table format, so people see what they get before signing in. */
function Sample() {
  const ing = (r: number, amt: string, item: string) => <div className="rcell ing" style={{ gridRow: r, gridColumn: 1 }}><span className="amt">{amt}</span> {item}</div>;
  const step = (rows: string, col: number, label: string, note?: string) => (
    <div className="rcell step" style={{ gridRow: rows, gridColumn: col }}><span>{label}</span>{note && <span className="small">{note}</span>}</div>
  );
  return (
    <figure className="sample" aria-label="Example: a recipe as a table">
      <div className="rtable" style={{ gridTemplateColumns: "minmax(9rem, 2fr) 1fr 1fr" }}>
        <div className="rcell prep" style={{ gridRow: 1, gridColumn: "1 / span 3" }}>Preheat · 350°F (175°C)</div>
        {ing(2, "1 cup", "butter")}
        {ing(3, "1 cup", "brown sugar")}
        {ing(4, "1½ cups", "flour")}
        {ing(5, "2 cups", "oats")}
        {step("2 / span 2", 2, "Cream")}
        {step("4 / span 2", 2, "Fold in")}
        {step("2 / span 4", 3, "Bake", "12 min")}
      </div>
      <figcaption className="muted small">Every recipe, as a table: what goes in, and when.</figcaption>
    </figure>
  );
}

export default function SignIn() {
  const [err, setErr] = useState<string | null>(null);
  const next = useSearchParams()[0].get("next");
  const to = next && next.startsWith("/") && !next.startsWith("//") ? next : "/";     // same-site paths only
  return (
    <div className="landing">
      <div className="landing-copy">
        <div className="brand big"><Logo size={40} /> <span>Recipes</span></div>
        <h1>Every recipe you love, in one tidy place.</h1>
        <p className="lede">Save recipes from any website, Instagram, TikTok, a cookbook photo or a handwritten card. They all come out the same clear way — ready to scale, shop for and cook.</p>
        <ul className="features">
          <li><Icon name="link" /> Paste a link — no ads, no life story</li>
          <li><Icon name="camera" /> Snap a page or a recipe card</li>
          <li><Icon name="cart" /> Grocery lists and step-by-step cook mode</li>
          <li><Icon name="people" /> Share cookbooks and ratings with family</li>
        </ul>
        <button className="gbtn" onClick={() => login(to).catch((e) => setErr(e.message))}>{G} Continue with Google</button>
        {err && <p className="error">{err}</p>}
        <p className="muted small">Free. Your recipes are private unless you share them.</p>
      </div>
      <Sample />
    </div>
  );
}
