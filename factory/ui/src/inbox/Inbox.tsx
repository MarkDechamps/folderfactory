import { useState } from "react";
import { InboxItem } from "../api";
import { inboxPoller, usePolled } from "../poll";
import { ApprovalBadge } from "../ui/approval";
import { Welcome } from "../ui/Welcome";
import { AskBox } from "./AskBox";
import { GATE_TITLE } from "./choices";
import { storeKey, useCollapsed } from "./collapsed";
import { GateCard } from "./GateCard";
import { PlainWords } from "./PlainWords";
import { QuestionCard } from "./QuestionCard";

const itemKey = (it: InboxItem) => it.gateId + it.runId;

type Leaving = { item: InboxItem; phase: "ok" | "out" };

const titleOf = (it: InboxItem) =>
  it.kind === "input" ? "Questions before work can start" : it.blocked ? "The factory is blocked on this ticket" : GATE_TITLE[it.node] ?? it.question ?? "Needs your decision";

/** The card's header: a button that folds the card open or shut, then the ticket and the step. */
function CardHead({ it, open, bodyId, onToggle }: { it: InboxItem; open: boolean; bodyId: string; onToggle: () => void }) {
  return (
    <header className="ihead">
      <button type="button" className="itoggle" aria-expanded={open} aria-controls={bodyId} onClick={onToggle} data-testid="inbox-toggle"
        title={open ? "Fold this card shut" : "Open this card"}>
        <span className={`chevron ${open ? "open" : ""}`} aria-hidden="true">▸</span>
        <h3>{titleOf(it)}</h3>
        {!open && it.node === "merge-approval" && it.approval && <ApprovalBadge a={it.approval} />}
      </button>
      <div className="muted">
        {it.ticketUrl
          ? <a className="ticketlink" href={it.ticketUrl} target="_blank" rel="noopener noreferrer">{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</a>
          : <>{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</>}
        <span className="istep"> · step {it.node}</span>
      </div>
    </header>
  );
}

function InboxCard({ it, leaving, open, onToggle, done }: { it: InboxItem; leaving?: Leaving; open: boolean; onToggle: () => void; done: () => void }) {
  const bodyId = `inbox-body-${storeKey(it).replace(/[^\w-]/g, "_")}`;
  return (
    <article className={`card ${leaving ? `leaving ${leaving.phase}` : ""} ${open ? "" : "collapsed"}`} data-testid="inbox-item">
      {leaving && <div className="sent" data-testid="inbox-sent" role="status"><span className="tick">✓</span> Sent. The factory carries on.</div>}
      <CardHead it={it} open={open} bodyId={bodyId} onToggle={onToggle} />
      {/* Hidden, not removed: a folded card keeps what was typed and does not ask the AI again. */}
      <div id={bodyId} className="ibody" hidden={!open}>
        {!leaving && <PlainWords item={it} />}
        {it.kind === "input" ? <QuestionCard item={it} done={done} /> : <GateCard item={it} done={done} />}
        {!leaving && it.kind === "input" && <AskBox item={it} />}
      </div>
    </article>
  );
}

export function Inbox() {
  const [items, error, refresh] = usePolled(inboxPoller, 2000);
  const folds = useCollapsed(items);
  // A handled item stays visible for a moment: first a confirmation ("Sent"), then it slides away.
  const [leaving, setLeaving] = useState<Record<string, Leaving>>({});
  const handled = (it: InboxItem) => {
    const k = itemKey(it);
    setLeaving((l) => ({ ...l, [k]: { item: it, phase: "ok" } }));
    refresh();
    setTimeout(() => setLeaving((l) => (l[k] ? { ...l, [k]: { ...l[k], phase: "out" } } : l)), 1000);
    setTimeout(() => setLeaving((l) => { const { [k]: _gone, ...rest } = l; return rest; }), 1400);
  };
  if (error) return <p className="error">Cannot load the inbox: {error}</p>;
  if (!items) return <p className="muted">Loading…</p>;
  const ghosts = Object.values(leaving).map((l) => l.item).filter((g) => !items.some((i) => itemKey(i) === itemKey(g)));
  const shown = [...items, ...ghosts];
  if (shown.length === 0) return <Welcome testId="inbox-empty"><b>Nothing needs you right now.</b> Questions and approvals from the factory show up here.</Welcome>;
  return (
    <>
      <div className="toolbar inboxbar">
        <button type="button" className="secondary" onClick={() => folds.collapseAll(items)} data-testid="inbox-collapse-all">Collapse all</button>
        <button type="button" className="secondary" onClick={folds.expandAll} data-testid="inbox-expand-all">Expand all</button>
      </div>
      <div className="cards">
        {shown.map((it) => (
          <InboxCard key={itemKey(it)} it={it} leaving={leaving[itemKey(it)]} open={!folds.isCollapsed(it)}
            onToggle={() => folds.toggle(it)} done={() => handled(it)} />
        ))}
      </div>
    </>
  );
}
