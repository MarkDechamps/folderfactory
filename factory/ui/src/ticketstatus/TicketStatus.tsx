import { useCallback, useEffect, useState } from "react";
import { fixTicketStatus, getTicketStatus, TicketStatusList, TicketStatusRow } from "../api";

const PR_STATE: Record<NonNullable<TicketStatusRow["prState"]>, string> = {
  open: "open", draft: "draft", approved: "approved", merged: "merged", closed: "closed without merging",
};

/** The sprint's Jira tickets whose status does not match their pull request. Read when the tab opens and on Refresh only: Jira is not polled. */
export function TicketStatus() {
  const [list, setList] = useState<TicketStatusList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    setLoading(true);
    try { setList(await getTicketStatus()); setError(null); }
    catch (e) { setError((e as Error).message); }
    setLoading(false);
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  const fix = async (r: TicketStatusRow) => {
    setBusy(r.key); setMsg(null);
    try {
      const now = await fixTicketStatus(r.key);
      setMsg(now.matches ? `${r.key} is now “${now.status}”.` : `${r.key} is “${now.status}”, which still does not match its pull request.`);
      setList((l) => l && { ...l, rows: now.matches ? l.rows.filter((x) => x.key !== r.key) : l.rows.map((x) => (x.key === r.key ? now : x)) });
    } catch (e) { setMsg(`Could not fix ${r.key}: ${(e as Error).message}`); }
    setBusy(null);
  };
  return (
    <div>
      <div className="toolbar">
        <button className="secondary" disabled={loading} onClick={refresh} data-testid="ticket-status-refresh" title="Read the tickets from Jira and the pull requests from GitHub again">
          {loading ? "Refreshing…" : "Refresh board status"}</button>
      </div>
      {list && <p data-testid="ticket-status-summary"><b>{list.sprint ?? "The open sprint"}: {list.checked} {list.checked === 1 ? "ticket" : "tickets"} checked,
        {" "}{list.mismatched} {list.mismatched === 1 ? "doesn't" : "don't"} match.</b></p>}
      <p className="muted">Every ticket of the sprint, with the pull request that names its key in its title or branch. Listed when the status in Jira
        does not match that pull request, or when a ticket in review or done has no pull request.{list ? ` ${list.mergedRule}` : ""}</p>
      {error && <p className="error" role="alert">Cannot check the ticket status: {error}</p>}
      {msg && <p className="notice" data-testid="ticket-status-msg">{msg}</p>}
      {!list && !error && <p className="muted">Loading…</p>}
      {list && (
        <table data-testid="ticket-status-table">
          <thead><tr><th>Ticket</th><th>Key</th><th>Assignee</th><th>Ticket status</th><th>Pull request</th><th></th></tr></thead>
          <tbody>
            {list.rows.map((r) => (
              <tr key={r.key} data-testid="ticket-status-row">
                <td>{r.title}</td>
                <td><a className="ticketlink" href={r.url} target="_blank" rel="noopener noreferrer">{r.key}</a></td>
                <td>{r.assignee ?? <span className="muted">nobody</span>}</td>
                <td>{r.status}</td>
                <td>{r.prState && r.prUrl
                  ? <a href={r.prUrl} target="_blank" rel="noopener noreferrer">#{r.prNumber} {PR_STATE[r.prState]} ↗</a>
                  : <span className="muted">no pull request</span>}</td>
                <td>{r.target
                  ? <button disabled={busy === r.key} onClick={() => fix(r)} data-testid={`fix-${r.key}`}>
                      {busy === r.key ? "Moving…" : `Fix: ${r.status} → ${r.target}`}</button>
                  : <span className="muted">{r.note}</span>}</td>
              </tr>
            ))}
            {list.rows.length === 0 && <tr><td colSpan={6} className="muted">
              {list.checked === 0 ? "The sprint has no tickets." : `All ${list.checked} tickets match their pull request.`}</td></tr>}
          </tbody>
        </table>
      )}
    </div>
  );
}
