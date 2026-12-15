import { HistoryItem, RunSummary } from "../api";
import { runPoller, usePolled } from "../poll";

/** What the ticket did so far, newest first: when, what (in plain words), how it ended and how long it took. */
function History({ items }: { items: HistoryItem[] }) {
  if (items.length === 0) return <div className="muted">Nothing has happened yet.</div>;
  const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (iso: string) => new Date(iso).toLocaleDateString();
  const took = (h: HistoryItem) => {
    const s = ((h.endedAt ? Date.parse(h.endedAt) : Date.now()) - Date.parse(h.at)) / 1000;
    return s < 60 ? "<1 min" : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  };
  return (
    <ol className="history" data-testid="history">
      {[...items].reverse().map((h, i, all) => (
        <li key={i} className={h.state}>
          <span className="htime" title={day(h.at)}>{time(h.at)}{i + 1 < all.length && day(all[i + 1].at) !== day(h.at) ? ` (${day(h.at)})` : ""}</span>
          <span className="hwhat">{h.what}</span>
          <span className="hresult">{h.result} · {took(h)}</span>
        </li>
      ))}
    </ol>
  );
}

/** An open card's history. Older servers send it with the list of Runs; newer ones only with the Run's details, asked for while the card is open. */
export function RunHistory({ r }: { r: RunSummary }) {
  const [detail, error] = usePolled(r.history ? null : runPoller(r.ticket, r.runId), 3000);
  const items = r.history ?? detail?.history;
  if (items) return <History items={items} />;
  if (error) return <div className="error">Cannot load the history: {error}</div>;
  return <div className="muted" data-testid="history-loading">Loading the history…</div>;
}
