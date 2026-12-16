import { useEffect, useState } from "react";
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

// The board shows the latest Run of each ticket, unless it was taken off the board (cleaned up); older Runs stay in the Runs tab.
const latestRuns = (runs: RunSummary[]) =>
  runs.filter((r) => runs.every((o) => o.ticket !== r.ticket || o.runId <= r.runId)).filter((r) => r.onBoard !== false);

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
  const [shown, closing] = usePaneExit(sel);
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
    <div className={`boardarea ${sel ? "withpane" : ""}`} style={{ "--pane": `${paneW}px` } as React.CSSProperties}>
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
      <div className="panecell">
        {shown && <RunPane key={shown.ticket + "/" + shown.runId} sel={shown} listed={runs.find((r) => sameRun(shown, r))} actions={actions}
          width={paneW} setWidth={setPaneW} onClose={() => setSel(null)} closing={closing} />}
      </div>
    </div>
  );
}

/** How long the details pane takes to slide out; keep in step with the `.boardarea` transition in pane.css. */
const PANE_OUT_MS = 550;

/** The pane to show, and whether it is on its way out: after it is closed, it stays a moment so it can slide away to the right. */
function usePaneExit<T>(sel: T | null): [T | null, boolean] {
  const [shown, setShown] = useState<T | null>(sel);
  const [closing, setClosing] = useState(false);
  useEffect(() => {
    if (sel) { setShown(sel); setClosing(false); return; }
    setClosing(true);
    const t = setTimeout(() => { setShown(null); setClosing(false); }, PANE_OUT_MS);
    return () => clearTimeout(t);
  }, [sel]);
  return [sel ?? shown, closing && !sel];
}
