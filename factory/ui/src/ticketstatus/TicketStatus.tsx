import { useCallback, useState } from "react";
import { fixTicketStatus, getTicketStatus, TicketStatusList, TicketStatusRow } from "../api";

const PR_STATE: Record<NonNullable<TicketStatusRow["prState"]>, string> = {
  open: "open", draft: "draft", approved: "approved", merged: "merged",
};

const bad = (r: TicketStatusRow) => (r.matches ? 0 : 1) + (r.subtasks ?? []).filter((s) => !s.matches).length;

/** The last list read, kept while the page is open: leaving the tab and coming back shows it again without asking Jira and GitHub. */
let lastList: TicketStatusList | null = null;

/** The sprint's Jira tickets (and those the factory worked on lately) whose status does not match their pull request, or the work left in their subtasks; a parent is shown with
 *  its subtasks under it, folded until the person opens it. Read on Refresh only: opening the tab does not read Jira or GitHub, and nothing is polled. */
export function TicketStatus() {
  const [list, setListState] = useState<TicketStatusList | null>(lastList);
  const setList = useCallback((next: TicketStatusList | null | ((l: TicketStatusList | null) => TicketStatusList | null)) =>
    setListState((l) => (lastList = typeof next === "function" ? next(l) : next)), []);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [opened, setOpened] = useState<Set<string>>(() => new Set()); // the parents whose subtasks are shown; all folded at first
  const toggle = (key: string) => setOpened((o) => { const n = new Set(o); if (n.has(key)) n.delete(key); else n.add(key); return n; });
  const refresh = useCallback(async () => {
    setLoading(true);
    try { setList(await getTicketStatus()); setError(null); }
    catch (e) { setError((e as Error).message); }
    setLoading(false);
  }, [setList]);
  const fix = async (r: TicketStatusRow) => {
    setBusy(r.key); setMsg(null);
    try {
      const group = await fixTicketStatus(r.key); // the row of the ticket's parent (or its own), with the subtasks
      const now = [group, ...(group.subtasks ?? [])].find((x) => x.key === r.key) ?? group;
      setMsg(now.matches ? `${r.key} is now “${now.status}”.` : `${r.key} is “${now.status}”, which still does not match.`);
      setList((l) => l && {
        ...l, rows: bad(group) ? l.rows.map((x) => (x.key === group.key ? group : x)) : l.rows.filter((x) => x.key !== group.key),
        mismatched: l.mismatched - bad(l.rows.find((x) => x.key === group.key) ?? group) + bad(group),
      });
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
      <p className="muted">Every ticket of the sprint, and every ticket the factory worked on in the last 60 days, with its subtasks and the pull requests that name their key in their title or branch. Listed
        when the status in Jira does not match the work left.{list ? ` ${list.rule}` : ""}</p>
      {error && <p className="error" role="alert">Cannot check the ticket status: {error}</p>}
      {msg && <p className="notice" data-testid="ticket-status-msg">{msg}</p>}
      {!list && !error && <p className="muted" data-testid="ticket-status-empty">
        {loading ? "Reading Jira and GitHub…" : "Press “Refresh board status” to read the sprint from Jira and the pull requests from GitHub."}</p>}
      {list && (
        <table data-testid="ticket-status-table">
          <thead><tr><th>Ticket</th><th>Key</th><th>Assignee</th><th>Ticket status</th><th>Pull request</th><th>Why it is listed</th><th></th></tr></thead>
          <tbody>
            {list.rows.flatMap((g) => [g, ...(opened.has(g.key) ? g.subtasks ?? [] : [])].map((r) => (
              <tr key={r.key} data-testid="ticket-status-row" className={r === g ? undefined : "subtask"}>
                <td>{r !== g ? <span className="subtask-title">↳ {r.title}</span>
                  : r.subtasks?.length
                  ? <button className="link fold" onClick={() => toggle(r.key)} aria-expanded={opened.has(r.key)} data-testid={`fold-${r.key}`}
                      title={opened.has(r.key) ? "Hide the subtasks" : "Show the subtasks"}>
                      {opened.has(r.key) ? "▾" : "▸"} {r.title}</button>
                  : r.title}</td>
                <td><a className="ticketlink" href={r.url} target="_blank" rel="noopener noreferrer">{r.key}</a></td>
                <td>{r.assignee ?? <span className="muted">nobody</span>}</td>
                <td>{r.status}</td>
                <td>{r.subtasks
                  ? <span className="muted">follows its {r.subtasks.length} {r.subtasks.length === 1 ? "subtask" : "subtasks"}
                      {!opened.has(r.key) && bad({ ...r, matches: true }) ? ` (${bad({ ...r, matches: true })} not matching)` : ""}</span>
                  : r.prState && r.prUrl
                  ? <a href={r.prUrl} target="_blank" rel="noopener noreferrer">#{r.prNumber} {PR_STATE[r.prState]} ↗</a>
                  : <span className="muted">no pull request</span>}</td>
                <td data-testid={`reason-${r.key}`}>{r.reason ?? (r.matches ? "" : <span className="muted">—</span>)}</td>
                <td>{r.target
                  ? <button disabled={busy === r.key} onClick={() => fix(r)} data-testid={`fix-${r.key}`}>
                      {busy === r.key ? "Moving…" : `Fix: ${r.status} → ${r.target}`}</button>
                  : <span className="muted">{r.note ?? (r.matches ? "✓ matches" : "")}</span>}</td>
              </tr>
            )))}
            {list.rows.length === 0 && <tr><td colSpan={7} className="muted">
              {list.checked === 0 ? "The sprint has no tickets." : `All ${list.checked} tickets match.`}</td></tr>}
          </tbody>
        </table>
      )}
    </div>
  );
}
