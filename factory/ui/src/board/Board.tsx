import { useEffect } from "react";
import { RunSummary } from "../api";
import { runsPoller, usePolled } from "../poll";
import { Welcome } from "../ui/Welcome";
import { runKey, useRunActions } from "./actions";
import { BoardCard, finished, stopped } from "./BoardCard";
import { useJustDone } from "./Fireworks";
import { columnOf, PHASES } from "./phases";
import { RunPane, usePaneWidth } from "./RunPane";
import { sameRun, useSelection } from "./selection";

const COLUMNS = [...PHASES.map(([n]) => n), "Stopped", "Done"];

// The board shows the latest Run of each ticket; older Runs stay in the Runs tab.
const latestRuns = (runs: RunSummary[]) => runs.filter((r) => runs.every((o) => o.ticket !== r.ticket || o.runId <= r.runId));

function columnName(r: RunSummary): string | null {
  if (!r.progress) return null;
  if (stopped(r)) return "Stopped";
  if (finished(r)) return "Done";
  return columnOf(r.progress.steps, r.progress.at ?? r.progress.steps.find((s) => s.state !== "succeeded" && s.state !== "skipped")?.id ?? "");
}

export function Board() {
  const [runs, error] = usePolled(runsPoller, 2000);
  const party = useJustDone(runs ?? null);
  const [sel, setSel] = useSelection();
  const [paneW, setPaneW] = usePaneWidth();
  const actions = useRunActions();
  const { confirmStop, setConfirmStop } = actions;
  useEffect(() => {
    if (!sel) return;
    // Escape first takes back an open stop question, then closes the pane.
    const on = (e: KeyboardEvent) => { if (e.key === "Escape") { if (confirmStop) setConfirmStop(null); else setSel(null); } };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [sel, confirmStop, setConfirmStop, setSel]);
  if (error && !runs) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  const latest = latestRuns(runs);
  if (latest.length === 0 && !sel) return (
    <Welcome><b>Nothing on the board yet.</b> Pick a ticket on the Issues tab and the factory starts working on it. You will see it move from column to column here.</Welcome>
  );
  const select = (r: RunSummary) => setSel(sameRun(sel, r) ? null : { ticket: r.ticket, runId: r.runId });
  return (
    <div className={`boardarea ${sel ? "withpane" : ""}`}>
      {error && <p className="error">Cannot load runs: {error}</p>}
      <div className="board" data-testid="board">
        {COLUMNS.map((name) => {
          const list = latest.filter((r) => columnName(r) === name);
          return (
            <section key={name} className="col">
              <h3>{name} <span className="count">{list.length}</span></h3>
              {list.map((r) => (
                <BoardCard key={runKey(r) + name} r={r} selected={sameRun(sel, r)} celebrate={party.has(runKey(r))} onSelect={() => select(r)} />
              ))}
            </section>
          );
        })}
      </div>
      {sel && <RunPane key={sel.ticket + "/" + sel.runId} sel={sel} listed={runs.find((r) => sameRun(sel, r))} actions={actions}
        width={paneW} setWidth={setPaneW} onClose={() => setSel(null)} />}
    </div>
  );
}
