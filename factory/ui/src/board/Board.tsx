import { useState } from "react";
import { RunSummary } from "../api";
import { runsPoller, usePolled } from "../poll";
import { Welcome } from "../ui/Welcome";
import { runKey, useRunActions } from "./actions";
import { BoardCard, finished, stopped } from "./BoardCard";
import { useJustDone } from "./Fireworks";
import { columnOf, PHASES } from "./phases";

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
  const [open, setOpen] = useState<Set<string>>(new Set());
  const actions = useRunActions();
  const toggle = (k: string) => setOpen((o) => { const n = new Set(o); if (!n.delete(k)) n.add(k); return n; });
  if (error) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  const latest = latestRuns(runs);
  if (latest.length === 0) return (
    <Welcome><b>Nothing on the board yet.</b> Pick a ticket on the Issues tab and the factory starts working on it. You will see it move from column to column here.</Welcome>
  );
  return (
    <div className="board" data-testid="board">
      {COLUMNS.map((name) => {
        const list = latest.filter((r) => columnName(r) === name);
        return (
          <section key={name} className="col">
            <h3>{name} <span className="count">{list.length}</span></h3>
            {list.map((r) => (
              <BoardCard key={runKey(r) + name} r={r} isOpen={open.has(runKey(r))} celebrate={party.has(runKey(r))}
                onToggle={() => toggle(runKey(r))} actions={actions} />
            ))}
          </section>
        );
      })}
    </div>
  );
}
