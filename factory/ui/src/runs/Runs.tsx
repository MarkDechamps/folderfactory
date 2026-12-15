import { StepBox } from "../board/StepBox";
import { runsPoller, usePolled } from "../poll";
import { StatusPill } from "../ui/status";
import { Ticket } from "../ui/Ticket";
import { ago } from "../ui/time";
import { Wrench } from "../ui/Wrench";

export function Runs() {
  const [runs, error] = usePolled(runsPoller, 2000);
  if (error) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  if (runs.length === 0) return <p className="muted">No runs yet.</p>;
  return (
    <table>
      <thead><tr><th>Ticket</th><th>Run</th><th>Status</th><th>Progress</th><th>Cost</th><th>Updated</th></tr></thead>
      <tbody>
        {runs.map((r) => r.progress ? (
          <tr key={r.ticket + r.runId} data-testid="run-row">
            <td><Ticket r={r} /></td><td>{r.runId}</td>
            <td>{r.progress.fixing && <Wrench />} <StatusPill status={r.status} testid="run-status" />{r.reason && <small className="muted"> {r.reason}</small>}</td>
            <td data-testid="run-progress">
              <div className="phasebar">{r.progress.steps.map((st) => <StepBox key={st.id} st={st} />)}</div>
              <small>step {Math.min(r.progress.stepsDone + 1, r.progress.stepsTotal)} of {r.progress.stepsTotal}
                {!!r.progress.stepsSkipped && <> · {r.progress.stepsSkipped} not needed (hover the boxes)</>}
                {r.progress.current && <> · <b>{r.progress.current.node}</b> #{r.progress.current.attempt}{r.progress.current.failedAttempts > 0 && ` (${r.progress.current.failedAttempts} failed)`} · on node {ago(r.progress.current.startedAt)}{r.progress.planApprovedAt && ` · plan approved ${ago(r.progress.planApprovedAt)} ago`}{r.progress.current.lastActivityAt && ` · active ${ago(r.progress.current.lastActivityAt)} ago`}</>}</small>
              {r.progress.lastActivity && <small className="muted"> · {r.progress.lastActivity}</small>}
            </td>
            <td>${r.progress.costUsd.toFixed(2)}</td><td className="muted">{ago(r.updatedAt)} ago</td>
          </tr>
        ) : (
          <tr key={r.ticket + r.runId} data-testid="run-row">
            <td>{r.ticket}</td><td>{r.runId}</td>
            <td><StatusPill status={r.status} testid="run-status" /></td>
            <td colSpan={3} className="muted">Restart the factory server to see progress.</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
