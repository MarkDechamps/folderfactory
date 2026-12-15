import { useState } from "react";
import { answer, InboxItem } from "../api";
import { ApprovalNote } from "../ui/approval";
import { DiffSize } from "../ui/DiffSize";
import { AskBox } from "./AskBox";
import { CHOICE } from "./choices";
import { MergeSummary } from "./MergeSummary";
import { findDraft, findPrUrl, githubDevUrl } from "./outputs";
import { PlanView, ProofKinds } from "./PlanView";
import { ReviewPack } from "./ReviewPack";
import { StuckHelp } from "./StuckHelp";

export function GateCard({ item, done }: { item: InboxItem; done: () => void }) {
  const ports = Object.entries(item.outputs ?? {});
  const choice = ports.find(([, sch]) => sch.enum) ?? null;
  const hasNote = ports.some(([k]) => k === "note");
  const [raw, setRaw] = useState("{}");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (outputs: Record<string, unknown>) => {
    setBusy(true);
    const text = note.trim();
    // "changes" at the merge gate: the implement step reads the instruction as `reason`.
    const out = text && hasNote ? { ...outputs, note: text, ...(outputs.decision === "changes" ? { reason: text } : {}) } : outputs;
    try { await answer(item, { outputs: out }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  const last = item.context?.lastOutputs ?? {};
  const prUrl = findPrUrl(last);
  const devUrl = prUrl ? githubDevUrl(prUrl) : null;
  const draft = findDraft(last);
  const plan = item.node.includes("plan") && typeof last.plan?.plan === "string" ? (last.plan.plan as string) : null;
  const assumptions = Array.isArray(last.grill?.assumptions) ? (last.grill.assumptions as string[]) : [];
  return (
    <>
      <p className="gate-question">{item.question}</p>
      {(item.node === "escalate" || item.node === "escalate-red") && <StuckHelp item={item} />}
      {item.overlaps && item.overlaps.length > 0 && (
        <div className="warnbox" data-testid="overlap-warning" role="alert">
          <strong>This ticket will probably collide with another one.</strong>
          <ul>
            {item.overlaps.map((o) => (
              <li key={o.runId}>
                <b>{o.ticket}</b> ({o.status.replace(/_/g, " ")}) {o.fromChanges ? "has already changed" : "is expected to change"}: <code>{o.files.join(", ")}</code>
                {o.total > o.files.length ? ` and ${o.total - o.files.length} more` : ""}
              </li>
            ))}
          </ul>
          <span>Two tickets editing the same files end in merge conflicts, which cost more to repair than to avoid. Best: let {item.overlaps.map((o) => o.ticket).join(" and ")} finish first,
            then approve this plan. In Settings you can make tickets wait for each other automatically.</span>
        </div>
      )}
      {item.node.includes("plan") && <ProofKinds kinds={last.plan?.proofKinds} />}
      {plan && <PlanView plan={plan} assumptions={assumptions} />}
      {item.ticketBody && <details className="techplan"><summary>Original ticket text (the plan was written from this: check that they match)</summary><pre className="ticketraw">{item.ticketBody}</pre></details>}
      {draft && (
        <div className="draft" data-testid="issue-draft">
          <h4>{draft.title}</h4>
          {draft.labels.length > 0 && <p>{draft.labels.map((l) => <span key={l} className="label">{l}</span>)}</p>}
          <pre>{draft.body}</pre>
        </div>
      )}
      {item.node.includes("merge") && item.context && <MergeSummary item={item} />}
      {prUrl && (
        <p className="prlinks">
          <a className="btn" href={prUrl + "/files"} target="_blank" rel="noopener noreferrer" data-testid="pr-code-link">View code changes ↗</a>
          <a className="btn secondary" href={prUrl} target="_blank" rel="noopener noreferrer" data-testid="pr-link">View PR on GitHub ↗</a>
          {devUrl && (
            <a className="btn secondary" href={devUrl} target="_blank" rel="noopener noreferrer" data-testid="pr-vscode-link">Open PR in VS Code ↗</a>
          )}
          {item.changes && <DiffSize changes={item.changes} />}
        </p>
      )}
      {item.context && (
        <details>
          <summary>Everything the run did so far ({item.context.completed.length} {item.context.completed.length === 1 ? "step" : "steps"})</summary>
          <ReviewPack completed={item.context.completed} outputs={last} />
        </details>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {choice && <AskBox item={item} onTask={hasNote ? setNote : undefined} />}
      {choice ? (
        <>
          {hasNote && <>
            <label className="fieldlabel" htmlFor="gate-note">Your comment <span className="muted">(sent together with the decision you choose below)</span></label>
            <textarea id="gate-note" className="note" data-testid="gate-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)}
              placeholder="Needed when you ask for changes: say what should be different" />
          </>}
          {item.merge && !item.merge.ok && <p className="error" data-testid="cannot-merge">Cannot merge: {item.merge.reason}</p>}
          {item.approval && <ApprovalNote a={item.approval} />}
          <div className="choices">
            {choice[1].enum!.filter((opt) => opt !== "merge" || !item.merge || item.merge.ok).map((opt) => {
              const c = CHOICE[opt] ?? { label: opt, tone: "secondary" as const };
              const missing = !!c.needsNote && hasNote && note.trim() === "";
              return (
                <button key={opt} data-testid={`choice-${opt}`} className={c.tone === "secondary" ? "secondary" : ""}
                  disabled={busy || missing} title={missing ? "Write what should change first" : undefined}
                  onClick={() => send({ [choice[0]]: opt })}>{c.label}</button>
              );
            })}
          </div>
        </>
      ) : (
        <>
          <textarea data-testid="outputs-json" value={raw} rows={3} onChange={(e) => setRaw(e.target.value)} />
          <button disabled={busy} onClick={() => { try { send(JSON.parse(raw)); } catch { setError("Not valid JSON"); } }}>Submit</button>
        </>
      )}
    </>
  );
}
