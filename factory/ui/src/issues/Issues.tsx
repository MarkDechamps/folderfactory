import { useCallback, useEffect, useState } from "react";
import { getIssues, Issue, pickIssue, scoutTechDebt } from "../api";
import { StatusPill } from "../ui/status";

export function Issues() {
  // Loaded when the tab opens; the Refresh button reads the tracker again, so Jira is not polled.
  const [issues, setIssues] = useState<Issue[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloading, setReloading] = useState(false);
  const refresh = useCallback(async (fromTracker = false) => {
    if (fromTracker) setReloading(true);
    try { setIssues(await getIssues(fromTracker)); setError(null); }
    catch (e) { setError((e as Error).message); }
    setReloading(false);
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [debtOpen, setDebtOpen] = useState(false);
  const [idea, setIdea] = useState("");
  const scout = async (own?: string) => {
    setBusy("scout"); setMsg(null);
    try {
      await scoutTechDebt(own);
      setMsg(own
        ? "The AI is writing a ticket from your description. If it needs to know more, its questions arrive in your Inbox. The draft arrives there too, for approval. Nothing is created until you approve it."
        : "Scanning the code base for tech debt. This takes a few minutes; the drafted ticket will appear in your Inbox for approval. Nothing is created until you approve it.");
      setDebtOpen(false); setIdea("");
    }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };
  if (error) return <p className="error">Cannot load tickets: {error}</p>;
  if (!issues) return <p className="muted">Loading…</p>;
  const shown = issues.filter((i) => `${i.key} ${i.title} ${i.status ?? ""} ${i.labels.map((l) => l.name).join(" ")}`.toLowerCase().includes(q.toLowerCase()));
  const withStatus = issues.some((i) => i.status);
  // The main list first, then each extra backlog (project.json "backlogs") in the order the server sends them.
  const groups = ["", ...Array.from(new Set(issues.map((i) => i.group ?? "").filter(Boolean)))];
  const pick = async (i: Issue) => {
    setBusy(i.id); setMsg(null);
    try {
      const r = await pickIssue(i.id);
      const warn = r.warnings?.length ? ` But: ${r.warnings.join("; ")}.` : "";
      setMsg(`Picked up ${i.key}: Run ${r.runId} is queued. Watch it on the Board; questions arrive in the Inbox.${warn}`);
    }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null); refresh();
  };
  return (
    <div>
      <div className="toolbar">
        <input className="filter" placeholder="Filter by key, title, status or label" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="secondary" disabled={reloading} onClick={() => refresh(true)} data-testid="issues-refresh" title="Read the tickets from the tracker again">
          {reloading ? "Refreshing…" : "Refresh"}</button>
        <button disabled={busy === "scout"} onClick={() => setDebtOpen((o) => !o)} data-testid="scout-debt" title="Draft a tech-debt ticket for you to approve">
          {busy === "scout" ? "Starting…" : "Create tech debt issue"}</button>
      </div>
      {debtOpen && (
        <div className="card debtchoice" data-testid="debt-choice">
          <div>
            <button disabled={busy === "scout"} onClick={() => scout()} data-testid="debt-ai">Let the AI find one</button>
            <span className="muted"> The AI reads the code base, finds one small piece of tech debt and drafts the ticket.</span>
          </div>
          <div>
            <b>Or describe it yourself.</b> <span className="muted">Write what bothers you, in your own words. The AI finds it in the code, asks you a few
              questions only if it must, and writes the ticket.</span>
            <textarea rows={4} value={idea} onChange={(e) => setIdea(e.target.value)} data-testid="debt-idea"
              placeholder="For example: the date checks in the contracts code are copied in three places." />
            <button disabled={busy === "scout" || !idea.trim()} onClick={() => scout(idea)} data-testid="debt-own">Write the ticket</button>
          </div>
        </div>
      )}
      {msg && <p className="notice" data-testid="issues-msg">{msg}</p>}
      {groups.map((g) => {
        const rows = shown.filter((i) => (i.group ?? "") === g);
        return (
          <section key={g} data-testid={g ? "issue-backlog" : "issue-main"}>
            {g && <h3 className="backlog-title">{g}</h3>}
            <table>
              <thead><tr><th>Key</th><th>Ticket</th>{withStatus && <th>Status</th>}<th>Labels</th><th>Factory</th><th></th></tr></thead>
              <tbody>
                {rows.map((i) => (
                  <tr key={i.id} className={i.held ? "held" : ""} data-testid="issue-row">
                    <td><a className="ticketlink" href={i.url} target="_blank" rel="noopener noreferrer">{i.key}</a></td>
                    <td><a className="ticketlink" href={i.url} target="_blank" rel="noopener noreferrer" title="Open the ticket">{i.title}</a>{i.type && <span className="muted"> ({i.type})</span>}</td>
                    {withStatus && <td>{i.status}</td>}
                    <td>{i.labels.map((l) => <span key={l.name} className="label" style={{ borderColor: `#${l.color}`, background: `#${l.color}33` }}>{l.name}</span>)}</td>
                    <td>{i.run ? <StatusPill status={i.run.status} /> : i.held ? <span className="muted">on hold</span> : <span className="muted">not started</span>}</td>
                    <td>{!i.run && !i.held && <button disabled={busy === i.id} onClick={() => pick(i)} data-testid={`pick-${i.number ?? i.id}`}>
                      {busy === i.id ? "Picking up…" : i.runs.length ? "Pick up again" : "Pick up"}</button>}</td>
                  </tr>
                ))}
                {rows.length === 0 && <tr><td colSpan={withStatus ? 6 : 5} className="muted">{g ? "No open tickets in this backlog match." : "No pickable tickets match."}</td></tr>}
              </tbody>
            </table>
          </section>
        );
      })}
    </div>
  );
}
