import { useCallback, useEffect, useState } from "react";
import { cleanupAll, cleanupTicket, CleanupRow, getCleanup } from "../api";

export function size(bytes: number | null): string {
  if (bytes === null) return "—";
  const units = ["B", "KB", "MB", "GB"];
  let n = bytes, i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n < 10 && i > 0 ? n.toFixed(1) : Math.round(n)} ${units[i]}`;
}

const STATUS: Record<string, string> = { succeeded: "Done", aborted: "Done (aborted)", failed: "Stopped (failed)", cancelled: "Stopped" };

/** Done tickets still on the board, and every ticket that has clones on disk. Cleaning one up takes it off the board (its Run stays in the
 *  Runs tab) and deletes its clones. Read when the view opens and after each clean-up; not polled (sizing the folders reads the disk). */
export function Cleanup() {
  const [rows, setRows] = useState<CleanupRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => { getCleanup().then((r) => { setRows(r); setError(null); }, (e: Error) => setError(e.message)); }, []);
  useEffect(load, [load]);
  const one = async (r: CleanupRow) => {
    setBusy(r.ticket); setMsg(null);
    try { const out = await cleanupTicket(r.ticket); setMsg(`${r.ticket} is cleaned up${out.workspaceDeleted ? ": its clones are deleted" : ""}.`); }
    catch (e) { setMsg(`Could not clean up ${r.ticket}: ${(e as Error).message}`); }
    setBusy(null); load();
  };
  const all = async () => {
    setBusy("*"); setMsg(null);
    try { const out = await cleanupAll(); setMsg(`${out.cleaned} ${out.cleaned === 1 ? "ticket" : "tickets"} cleaned up, ${out.workspacesDeleted} with clones deleted.`); }
    catch (e) { setMsg(`Could not clean up: ${(e as Error).message}`); }
    setBusy(null); load();
  };
  const ready = (rows ?? []).filter((r) => !r.blocked);
  const total = (rows ?? []).reduce((n, r) => n + (r.workspaceBytes ?? 0), 0);
  return (
    <div>
      <div className="toolbar">
        <button disabled={!!busy || ready.length === 0} onClick={all} data-testid="cleanup-all"
          title="Clean up every ticket in the list that can be cleaned up">{busy === "*" ? "Cleaning up…" : `Clean up all done (${ready.length})`}</button>
        <button className="secondary" disabled={!!busy} onClick={load} data-testid="cleanup-refresh">Refresh</button>
      </div>
      <p className="muted">Cleaning up a ticket takes it off the board and deletes the copies of the repositories it worked in. The pull request and
        its branch stay on GitHub, and the Runs tab still lists its run. A ticket whose run stopped keeps its copies, because retrying it needs them.
        {(rows ?? []).some((r) => r.workspaceBytes !== null) ? ` The copies use ${size(total)} in all.` : ""}</p>
      {error && <p className="error" role="alert">Cannot read what can be cleaned up: {error}</p>}
      {msg && <p className="notice" data-testid="cleanup-msg">{msg}</p>}
      {rows && rows.length === 0 && <p className="muted" data-testid="cleanup-empty">Nothing to clean up.</p>}
      {rows && rows.length > 0 && (
        <table data-testid="cleanup-table">
          <thead><tr><th>Ticket</th><th>Status</th><th>On the board</th><th>Copies on disk</th><th></th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.ticket} data-testid="cleanup-row" data-ticket={r.ticket}>
                <td>{r.ticketUrl ? <a href={r.ticketUrl} target="_blank" rel="noopener noreferrer">{r.ticket}</a> : r.ticket}
                  {r.ticketTitle && <div className="muted">{r.ticketTitle}</div>}</td>
                <td>{r.status ? STATUS[r.status] ?? "Working" : "No run"}</td>
                <td>{r.onBoard ? "Yes" : "No"}</td>
                <td>{size(r.workspaceBytes)}</td>
                <td>{r.blocked ? <small className="muted">{r.blocked}</small>
                  : <button className="secondary" disabled={!!busy} onClick={() => one(r)} data-testid="cleanup-one">
                    {busy === r.ticket ? "Cleaning up…" : "Clean up"}</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
