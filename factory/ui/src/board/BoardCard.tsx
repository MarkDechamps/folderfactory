import { RunSummary } from "../api";
import { MergeLine } from "../ui/approval";
import { StatusPill } from "../ui/status";
import { Ticket } from "../ui/Ticket";
import { Wrench } from "../ui/Wrench";
import { RunActions, runKey } from "./actions";
import { Fireworks } from "./Fireworks";
import { RunHistory } from "./History";
import { Mascot } from "./Mascot";
import { StepBox, testEta } from "./StepBox";
import { Timers } from "./Timers";

export const finished = (r: RunSummary) => ["succeeded", "aborted"].includes(r.status);
export const stopped = (r: RunSummary) => ["failed", "cancelled"].includes(r.status);
const active = (r: RunSummary) => !finished(r) && !stopped(r);
const noBubble = (e: React.MouseEvent) => e.stopPropagation();

type Props = { r: RunSummary; isOpen: boolean; celebrate: boolean; onToggle: () => void; actions: RunActions };

/** What the card is doing now: the step's plain words, or its title. */
function Doing({ r }: { r: RunSummary }) {
  const p = r.progress!;
  const node = p.steps.find((s) => s.id === p.at);
  if (!(p.doing || node) || !active(r)) return null;
  return <div className="bnode" data-testid="doing">{p.doing ?? (node!.title && node!.title !== node!.id ? node!.title : node!.id)}</div>;
}

function StoppedLine({ r, actions }: { r: RunSummary; actions: RunActions }) {
  const key = runKey(r);
  const { note, retrying, act, retry } = actions;
  return (
    <div className="stoppedline" onClick={noBubble}>
      <span>Nothing is running.</span>
      <button disabled={!!note[key]} onClick={() => act(r, "resume")} data-testid="resume"
        title="Run the step that failed again, and carry on from there. Good for a flaky test or a crashed agent.">Retry failed step</button>
      {/^gh-\d+$/.test(r.ticket) && <button className="secondary" disabled={!!retrying[key]} onClick={() => retry(r)} data-testid="retry"
        title="Throw this Run away and start a new one from the beginning.">Start over</button>}
      {(note[key] || retrying[key]) && <small className="muted">{note[key] || retrying[key]}</small>}
    </div>
  );
}

function StopRow({ r, actions }: { r: RunSummary; actions: RunActions }) {
  const key = runKey(r);
  const { confirmStop, setConfirmStop, note, act } = actions;
  return (
    <div className="stoprow" onClick={noBubble}>
      {confirmStop === key ? (
        <div className="confirm" role="alertdialog" aria-label="Confirm stop">
          <span>Stop this ticket? The work so far is kept. You can continue it later.</span>
          <button className="danger" onClick={() => act(r, "stop")} data-testid="stop-yes">Yes, stop</button>
          <button className="secondary" onClick={() => setConfirmStop(null)} data-testid="stop-no">No</button>
        </div>
      ) : note[key] ? <small className="muted">{note[key]}</small>
        : <button className="stopbtn" onClick={() => setConfirmStop(key)} data-testid="stop" title="Stop working on this ticket">■ Stop</button>}
    </div>
  );
}

/** The open card: why it stopped, and what the ticket did so far. */
function Details({ r }: { r: RunSummary }) {
  return (
    <div className="bdetails" data-testid="board-details" onClick={noBubble}>
      {r.status === "failed" && <div>The factory gave up: {r.reason || "unknown reason"}. Nothing is expected from you. Retry starts a fresh Run for the same issue; if it fails the same way again, the issue or the setup needs a look.</div>}
      {r.status === "cancelled" && <div>This Run was cancelled on purpose{r.reason ? `: ${r.reason}` : ""}. Nothing is expected from you. Use Retry if you still want this issue built.</div>}
      <RunHistory r={r} />
    </div>
  );
}

export function BoardCard({ r, isOpen, celebrate, onToggle, actions }: Props) {
  const p = r.progress!;
  return (
    <article className={`bcard ${r.status} ${isOpen ? "open" : ""} ${celebrate ? "celebrate" : ""}`} data-testid="board-card"
      role="button" tabIndex={0} title={isOpen ? "Click to hide the ticket's history" : "Click to see what the ticket did so far"}
      onClick={onToggle}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onToggle(); } }}>
      {celebrate && <Fireworks />}
      <header><Mascot r={r} /><b onClick={noBubble}><Ticket r={r} /></b><span>{p.fixing && <Wrench />} <StatusPill status={r.status} /></span></header>
      <Doing r={r} />
      {active(r) && <Timers p={p} />}
      {r.status === "waiting_gate" && (p.at === "merge-approval" ? <MergeLine a={r.approval} /> : <div className="needs">Waiting for you</div>)}
      {stopped(r) && <StoppedLine r={r} actions={actions} />}
      <div className="phasebar">{p.steps.map((st) => <StepBox key={st.id} st={st} tests={st.state === "running" ? p.current?.tests : undefined} />)}</div>
      {p.current?.tests && active(r) && <div className="testeta muted" data-testid="test-eta">{testEta(p.current.tests)}</div>}
      {active(r) && <StopRow r={r} actions={actions} />}
      {isOpen && <Details r={r} />}
    </article>
  );
}
