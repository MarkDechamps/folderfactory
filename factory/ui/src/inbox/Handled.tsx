import { useState } from "react";
import { deleteHandled, deleteHandledOlderThan, HandledItem } from "../api";
import { Inline } from "../text/Inline";
import { Prose } from "../text/Prose";
import { Welcome } from "../ui/Welcome";
import { CHOICE } from "./choices";
import { HANDLED_STORE, storeKey, useCollapsed } from "./collapsed";
import { CardHead, since } from "./Inbox";
import { MergeSummary } from "./MergeSummary";
import { findDraft, findPrUrl } from "./outputs";
import { PlanView, ProofKinds } from "./PlanView";
import { ReviewPack } from "./ReviewPack";

const MONTH_DAYS = 30;

const fullTime = (iso?: string | null) => (iso ? new Date(iso).toLocaleString() : "an unknown time");

/** What was decided or answered, and the note that went with it. */
function Decision({ it }: { it: HandledItem }) {
  const who = it.byFactory ? "The factory decided this by itself" : "Answered";
  if (it.kind === "input") {
    const qs = it.questions ?? [];
    return (
      <div className="decision" data-testid="handled-decision">
        <h4>{who} on {fullTime(it.answeredAt)}</h4>
        <ol>{qs.map((q, i) => <li key={i}><Inline text={q} /><div className="answer"><b>Answer:</b> {it.answers?.[i] ?? "(none)"}</div></li>)}</ol>
        {it.remarks && <p><b>Extra remarks:</b> {it.remarks}</p>}
      </div>
    );
  }
  const answer = it.answer ?? {};
  const choice = typeof answer.decision === "string" ? answer.decision : null;
  const note = typeof answer.note === "string" ? answer.note : typeof answer.reason === "string" ? answer.reason : null;
  const rest = Object.entries(answer).filter(([k]) => !["decision", "note", "reason", "reviewRemarks", "seenRemarks"].includes(k));
  return (
    <div className="decision" data-testid="handled-decision">
      <h4>{who} on {fullTime(it.answeredAt)}</h4>
      {choice && <p><b>Decision:</b> {CHOICE[choice]?.label ?? choice}</p>}
      {note && <p><b>Comment:</b> {note}</p>}
      {rest.length > 0 && <pre>{JSON.stringify(Object.fromEntries(rest), null, 1)}</pre>}
    </div>
  );
}

/** A handled card: read-only. It shows what was asked, the context the card showed then (as the run stands now), and what was decided. */
function HandledCard({ it, open, onToggle, onDelete }: { it: HandledItem; open: boolean; onToggle: () => void; onDelete: () => void }) {
  const bodyId = `handled-body-${storeKey(it).replace(/[^\w-]/g, "_")}`;
  const last = it.context?.lastOutputs ?? {};
  const prUrl = findPrUrl(last);
  const draft = findDraft(last);
  const plan = it.node.includes("plan") && typeof last.plan?.plan === "string" ? (last.plan.plan as string) : null;
  const assumptions = Array.isArray(last.grill?.assumptions) ? (last.grill.assumptions as string[]) : [];
  return (
    <article className={`card handled ${open ? "" : "collapsed"}`} data-testid="handled-item">
      <CardHead it={it} open={open} bodyId={bodyId} onToggle={onToggle} when={it.answeredAt ? `handled ${since(it.answeredAt)} ago` : undefined} />
      <div id={bodyId} className="ibody" hidden={!open}>
        {open && <>
          <Decision it={it} />
          {it.explanation && (
            <div className="plainwords"><h4>In plain words <span className="muted">(written by the AI while it waited)</span></h4><Prose text={it.explanation} /></div>
          )}
          {it.thread && it.thread.length > 0 && (
            <details className="askbox" data-testid="handled-thread">
              <summary>Your questions to the AI ({it.thread.length})</summary>
              {it.thread.map((t, i) => (
                <div key={i} className="askturn"><p className="askq">{t.question}</p><div className="aska"><Prose text={t.answer} /></div></div>
              ))}
            </details>
          )}
          {it.summary && <div className="briefing"><b>What this was about</b><p><Inline text={it.summary} /></p></div>}
          {it.question && <p className="gate-question">{it.question}</p>}
          {it.node.includes("plan") && <ProofKinds kinds={last.plan?.proofKinds} />}
          {plan && <PlanView plan={plan} assumptions={assumptions} />}
          {it.ticketBody && <details className="techplan"><summary>Original ticket text</summary><pre className="ticketraw">{it.ticketBody}</pre></details>}
          {draft && <div className="draft"><h4>{draft.title}</h4><pre>{draft.body}</pre></div>}
          {it.node.includes("merge") && it.context && <MergeSummary item={it} />}
          {prUrl && (
            <p className="prlinks">
              <a className="btn secondary" href={prUrl} target="_blank" rel="noopener noreferrer" data-testid="handled-pr-link">View PR on GitHub ↗</a>
            </p>
          )}
          {it.context && (
            <details>
              <summary>Everything the run did ({it.context.completed.length} {it.context.completed.length === 1 ? "step" : "steps"}, as it stands now)</summary>
              <ReviewPack completed={it.context.completed} outputs={last} />
            </details>
          )}
          <div className="choices">
            <button type="button" className="secondary" onClick={onDelete} data-testid="handled-delete">Delete from this list</button>
          </div>
        </>}
      </div>
    </article>
  );
}

/** The Handled view: every answered question and decision, newest first. Deleting only takes an item off this list; the ticket's run keeps
 *  everything. */
export function Handled({ items, error, reload }: { items: HandledItem[] | null; error: string | null; reload: () => void }) {
  const folds = useCollapsed(items, HANDLED_STORE);
  const [msg, setMsg] = useState<string | null>(null);
  const act = async (question: string, run: () => Promise<{ deleted: number }>) => {
    if (!window.confirm(question)) return;
    try { const r = await run(); setMsg(r.deleted === 1 ? "1 item deleted." : `${r.deleted} items deleted.`); }
    catch (e) { setMsg(`Could not delete: ${e instanceof Error ? e.message : e}`); }
    reload();
  };
  if (error && !items) return <p className="error">Cannot load the handled items: {error}</p>;
  if (!items) return <p className="muted">Loading…</p>;
  return (
    <>
      <div className="toolbar inboxbar">
        {msg && <small className="muted" role="status" data-testid="handled-msg">{msg}</small>}
        <button type="button" className="secondary" onClick={folds.collapseAll} data-testid="handled-collapse-all">Collapse all</button>
        <button type="button" className="secondary" onClick={() => folds.expandAll(items)} data-testid="handled-expand-all">Expand all</button>
        <button type="button" className="secondary" data-testid="handled-delete-old" disabled={items.length === 0}
          onClick={() => act("Delete every handled item older than a month from this list? The tickets and their runs are not changed.",
            () => deleteHandledOlderThan(MONTH_DAYS))}>Delete handled items older than a month</button>
      </div>
      {items.length === 0
        ? <Welcome testId="handled-empty"><b>Nothing handled yet.</b> Questions you answered and decisions you took show up here.</Welcome>
        : <div className="cards">
            {items.map((it) => (
              <HandledCard key={storeKey(it)} it={it} open={!folds.isCollapsed(it)} onToggle={() => folds.toggle(it)}
                onDelete={() => act("Delete this item from the Handled list? The ticket and its run are not changed.", () => deleteHandled(it))} />
            ))}
          </div>}
    </>
  );
}
