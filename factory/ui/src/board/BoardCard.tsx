import { RunSummary } from "../api";
import { MergeLine } from "../ui/approval";
import { StatusPill } from "../ui/status";
import { Ticket } from "../ui/Ticket";
import { Wrench } from "../ui/Wrench";
import { Fireworks } from "./Fireworks";
import { Mascot } from "./Mascot";
import { isStuck } from "./stuck";
import { StepBox, testEta } from "./StepBox";
import { Timers } from "./Timers";

export const finished = (r: RunSummary) => ["succeeded", "aborted"].includes(r.status);
export const stopped = (r: RunSummary) => ["failed", "cancelled"].includes(r.status);
export const active = (r: RunSummary) => !finished(r) && !stopped(r);
// The ticket link opens the ticket, not the pane.
const linkOnly = (e: React.MouseEvent) => { if ((e.target as HTMLElement).closest("a")) e.stopPropagation(); };

type Props = { r: RunSummary; selected: boolean; celebrate: boolean; onSelect: () => void };

/** What the ticket is doing now: the step's plain words, or its title. */
export function doingText(r: RunSummary): string | null {
  const p = r.progress;
  if (!p || !active(r)) return null;
  const node = p.steps.find((s) => s.id === p.at);
  if (p.doing) return p.doing;
  if (!node) return null;
  return node.title && node.title !== node.id ? node.title : node.id;
}

/** A card on the board: a glance at the ticket. Clicking it opens the details pane on the right; clicking it again closes the pane. */
export function BoardCard({ r, selected, celebrate, onSelect }: Props) {
  const p = r.progress!;
  const doing = doingText(r);
  return (
    <article className={`bcard ${r.status} ${isStuck(r) ? "stuck" : ""} ${selected ? "selected" : ""} ${celebrate ? "celebrate" : ""}`} data-testid="board-card"
      data-ticket={r.ticket} data-run={r.runId} aria-pressed={selected}
      role="button" tabIndex={0} title={selected ? "Click to close the details" : "Click to see the details on the right"}
      onClick={onSelect}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(); } }}>
      {celebrate && <Fireworks />}
      <header><Mascot r={r} /><b onClick={linkOnly}><Ticket r={r} /></b><span>{p.fixing && <Wrench />} <StatusPill status={r.status} /></span></header>
      {doing && <div className="bnode" data-testid="doing">{doing}</div>}
      {active(r) && <Timers p={p} />}
      {r.status === "waiting_gate" && (p.at === "merge-approval" ? <MergeLine a={r.approval} /> : <div className="needs">Waiting for you</div>)}
      {stopped(r) && <div className="stoppedline muted">Nothing is running. Open the card to retry.</div>}
      <div className="phasebar">{p.steps.map((st) => <StepBox key={st.id} st={st} tests={st.state === "running" ? p.current?.tests : undefined} />)}</div>
      {p.current?.tests && active(r) && <div className="testeta muted" data-testid="test-eta">{testEta(p.current.tests)}</div>}
    </article>
  );
}
