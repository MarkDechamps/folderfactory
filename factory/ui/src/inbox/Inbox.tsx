import { useCallback, useEffect, useState } from "react";
import { getHandled, HandledItem, InboxItem } from "../api";
import { inboxPoller, usePolled } from "../poll";
import { ApprovalBadge } from "../ui/approval";
import { Welcome } from "../ui/Welcome";
import { AskBox } from "./AskBox";
import { GATE_TITLE } from "./choices";
import { storeKey, useCollapsed } from "./collapsed";
import { GateCard } from "./GateCard";
import { Handled } from "./Handled";
import { PlainWords } from "./PlainWords";
import { QuestionCard } from "./QuestionCard";

const itemKey = (it: InboxItem) => it.gateId + it.runId;

type Leaving = { item: InboxItem; phase: "ok" | "out" };

export const titleOf = (it: InboxItem) =>
  it.kind === "input" ? "Questions before work can start" : it.budget ? "This ticket reached a cost cap" : it.blocked ? "The factory is blocked on this ticket" : GATE_TITLE[it.node] ?? it.question ?? "Needs your decision";

/** How long ago, in words a person reads at a glance: "5 minutes", "3 hours", "2 days". */
export function since(iso?: string | null): string {
  if (!iso) return "";
  const min = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (min < 1) return "less than a minute";
  const [n, unit] = min < 60 ? [min, "minute"] : min < 48 * 60 ? [Math.round(min / 60), "hour"] : [Math.round(min / 1440), "day"];
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}

/** The card's header: a button that folds the card open or shut, then the ticket, the step and how long it has waited (or when it was
 *  handled). Folded, this is all a person sees, so it must say enough to decide whether to open the card. */
export function CardHead({ it, open, bodyId, onToggle, when }: { it: InboxItem; open: boolean; bodyId: string; onToggle: () => void; when?: string }) {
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
        {when && <span className="iwhen" data-testid="inbox-when"> · {when}</span>}
      </div>
    </header>
  );
}

function InboxCard({ it, leaving, open, onToggle, done }: { it: InboxItem; leaving?: Leaving; open: boolean; onToggle: () => void; done: () => void }) {
  const bodyId = `inbox-body-${storeKey(it).replace(/[^\w-]/g, "_")}`;
  return (
    <article className={`card ${leaving ? `leaving ${leaving.phase}` : ""} ${open ? "" : "collapsed"}`} data-testid="inbox-item">
      {leaving && <div className="sent" data-testid="inbox-sent" role="status"><span className="tick">✓</span> Sent. The factory carries on.</div>}
      <CardHead it={it} open={open} bodyId={bodyId} onToggle={onToggle} when={it.createdAt ? `waiting ${since(it.createdAt)}` : undefined} />
      {/* Hidden, not removed: a folded card keeps what was typed and does not ask the AI again. */}
      <div id={bodyId} className="ibody" hidden={!open}>
        {!leaving && <PlainWords item={it} />}
        {it.kind === "input" ? <QuestionCard item={it} done={done} /> : <GateCard item={it} done={done} />}
        {!leaving && it.kind === "input" && <AskBox item={it} />}
      </div>
    </article>
  );
}

type View = "open" | "handled";

/** The Inbox: what waits for you ("Open"), and what was already answered or decided ("Handled"). The handled list is not polled: it is
 *  read when the Inbox shows, when that view opens, after an item is answered and after a delete. */
export function Inbox() {
  const [view, setView] = useState<View>("open");
  const [open] = usePolled(inboxPoller, 2000);
  const [handled, setHandled] = useState<HandledItem[] | null>(null);
  const [handledError, setHandledError] = useState<string | null>(null);
  const loadHandled = useCallback(() => {
    getHandled().then((h) => { setHandled(h); setHandledError(null); }, (e: Error) => setHandledError(e.message));
  }, []);
  useEffect(loadHandled, [loadHandled]);
  const show = (v: View) => { setView(v); if (v === "handled") loadHandled(); };
  return (
    <>
      <div className="inboxlayout">
        <div className="inboxviews" role="tablist" aria-label="Inbox views" aria-orientation="vertical">
          <button type="button" role="tab" aria-selected={view === "open"} className={`vtab ${view === "open" ? "active" : ""}`}
            onClick={() => show("open")} data-testid="inbox-view-open">
            <span className="vtabicon" aria-hidden="true">📥</span><span className="vtablabel">Open</span>
            {open && <span className="vtabcount">{open.length}</span>}
          </button>
          <button type="button" role="tab" aria-selected={view === "handled"} className={`vtab ${view === "handled" ? "active" : ""}`}
            onClick={() => show("handled")} data-testid="inbox-view-handled">
            <span className="vtabicon" aria-hidden="true">✅</span><span className="vtablabel">Handled</span>
            {handled && <span className="vtabcount">{handled.length}</span>}
          </button>
        </div>
        <div className="inboxview" role="tabpanel">
          {view === "open" ? <OpenItems onAnswered={() => setTimeout(loadHandled, 1500)} />
            : <Handled items={handled} error={handledError} reload={loadHandled} />}
        </div>
      </div>
    </>
  );
}

function OpenItems({ onAnswered }: { onAnswered: () => void }) {
  const [items, error, refresh] = usePolled(inboxPoller, 2000);
  const folds = useCollapsed(items);
  // A handled item stays visible for a moment: first a confirmation ("Sent"), then it slides away.
  const [leaving, setLeaving] = useState<Record<string, Leaving>>({});
  const handled = (it: InboxItem) => {
    const k = itemKey(it);
    setLeaving((l) => ({ ...l, [k]: { item: it, phase: "ok" } }));
    refresh();
    onAnswered();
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
        <button type="button" className="secondary" onClick={folds.collapseAll} data-testid="inbox-collapse-all">Collapse all</button>
        <button type="button" className="secondary" onClick={() => folds.expandAll(items)} data-testid="inbox-expand-all">Expand all</button>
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
