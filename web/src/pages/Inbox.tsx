import { Link } from "react-router-dom";
import type { InboxItem } from "../lib/types";
import { useLoad } from "../lib/useLoad";

/** Feedback other people left on recipes you added. Opening a recipe marks its feedback seen. */
export default function Inbox() {
  const { data, error } = useLoad<{ inbox: InboxItem[] }>("/inbox");
  if (error) return <div className="page"><p className="error">{error}</p></div>;
  if (!data) return <div className="page"><p className="muted">Loading…</p></div>;
  return (
    <div className="page">
      <h1>Feedback</h1>
      <p className="muted small">What other people said about recipes you added. Open one to turn it into a variation.</p>
      {data.inbox.length === 0 ? <p className="muted">Nothing yet.</p> : (
        <ul className="list card">
          {data.inbox.map((f) => (
            <li key={f.fbid} className="member">
              <div className="grow">
                {!f.seen && <span className="badge" aria-label="new">new</span>}{" "}
                <Link to={`/recipes/${f.rid}`}><strong>{f.title}</strong></Link>
                <div>“{f.text}”</div>
                <div className="muted small">{f.by} · {new Date(f.at).toLocaleDateString()}</div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
