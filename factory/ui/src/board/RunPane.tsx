import { useEffect, useRef, useState } from "react";
import { InboxItem, RunDetail, RunSummary } from "../api";
import { inboxPoller, runPoller, usePolled } from "../poll";
import { ApprovalNote } from "../ui/approval";
import { StatusPill } from "../ui/status";
import { ago } from "../ui/time";
import { Wrench } from "../ui/Wrench";
import { RunActions, runKey } from "./actions";
import { active, doingText, stopped } from "./BoardCard";
import { History } from "./History";
import { Mascot } from "./Mascot";
import { phaseOf, PHASES, Step } from "./phases";
import { StepBox, testEta, VERDICT } from "./StepBox";
import { Timers } from "./Timers";
import "./pane.css";

/** One try of a step, as the Run's details list it (only what the pane reads). */
type Attempt = { number: number; status: string; startedAt?: string; finishedAt?: string; costUsd?: number; model?: string };
type Detail = RunDetail & { attempts?: Record<string, Attempt[]>; createdAt?: string };

const WIDTH_KEY = "factory.board.paneWidth";
const MIN_W = 380;
const maxW = () => Math.max(MIN_W, Math.round(window.innerWidth * 0.75));
const clampW = (w: number) => Math.min(maxW(), Math.max(MIN_W, Math.round(w)));

/** The pane's width: 45% of the window at first, then what the person dragged it to (kept between visits). */
export function usePaneWidth(): [number, (w: number) => void] {
  const [w, setW] = useState(() => clampW(Number(localStorage.getItem(WIDTH_KEY)) || window.innerWidth * 0.45));
  useEffect(() => {
    const on = () => setW((x) => clampW(x));
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  const set = (x: number) => { const c = clampW(x); setW(c); localStorage.setItem(WIDTH_KEY, String(c)); };
  return [w, set];
}

const money = (usd: number) => `$${usd.toFixed(2)}`;
const dur = (ms: number) => {
  const s = ms / 1000;
  return s < 60 ? `${Math.max(1, Math.round(s))} s` : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
};
const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "");

function Section({ title, testid, children }: { title: string; testid?: string; children: React.ReactNode }) {
  return <section className="panesec" data-testid={testid}><h4>{title}</h4>{children}</section>;
}

/** Each step of the flow, grouped by board column: its state, tries, time and cost. */
function Steps({ r, attempts }: { r: RunSummary; attempts?: Record<string, Attempt[]> }) {
  const p = r.progress!;
  const groups: [string, Step[]][] = [];
  for (const st of p.steps) {
    const phase = phaseOf(p.steps, st.id);
    const g = groups.find(([n]) => n === phase);
    if (g) g[1].push(st); else groups.push([phase, [st]]);
  }
  groups.sort(([a], [b]) => PHASES.findIndex(([n]) => n === a) - PHASES.findIndex(([n]) => n === b));
  return (
    <div className="panesteps" data-testid="pane-steps">
      {groups.map(([phase, steps]) => (
        <div key={phase} className="panephase">
          <div className="panephasename">{phase}</div>
          <ol>
            {steps.map((st) => {
              const tries = attempts?.[st.id] ?? [];
              const cost = tries.reduce((s, a) => s + (a.costUsd ?? 0), 0);
              const took = tries.reduce((s, a) => s + (a.startedAt ? (a.finishedAt ? Date.parse(a.finishedAt) : Date.now()) - Date.parse(a.startedAt) : 0), 0);
              const [label, tone] = VERDICT[st.state] ?? [st.state, "wait"];
              const now = st.id === p.at && active(r);
              return (
                <li key={st.id} className={`panestep ${st.state} ${now ? "now" : ""}`} data-testid="pane-step" data-step={st.id} data-state={st.state}>
                  <span className={`dot ${st.state}`} aria-hidden="true" />
                  <div className="stepmain">
                    <div className="steptitle"><b>{st.title ?? st.id}</b>{st.kind && <span className="muted"> · {st.kind}</span>}{now && <span className="nowtag">now</span>}</div>
                    {st.about && <div className="stepabout muted">{st.about}</div>}
                    {st.state === "skipped" && st.reason && <div className="stepabout muted">{st.reason}</div>}
                    {st.state === "running" && p.current?.tests && <div className="stepabout">{testEta(p.current.tests)}</div>}
                  </div>
                  <div className="stepfacts">
                    <span className={`steplabel ${tone}`}>{label}</span>
                    <span className="muted">
                      {st.attempts > 1 ? `${st.attempts} tries` : st.attempts === 1 ? "1 try" : ""}
                      {took > 0 ? ` · ${dur(took)}` : ""}{cost > 0 ? ` · ${money(cost)}` : ""}
                    </span>
                  </div>
                </li>
              );
            })}
          </ol>
        </div>
      ))}
    </div>
  );
}

function StopControls({ r, actions }: { r: RunSummary; actions: RunActions }) {
  const key = runKey(r);
  const { confirmStop, setConfirmStop, note, act, retrying, retry } = actions;
  if (stopped(r)) return (
    <div className="stoppedline" data-testid="pane-actions">
      <span>Nothing is running.</span>
      <button disabled={!!note[key]} onClick={() => act(r, "resume")} data-testid="resume"
        title="Run the step that failed again, and carry on from there. Good for a flaky test or a crashed agent.">Retry failed step</button>
      {/^gh-\d+$/.test(r.ticket) && <button className="secondary" disabled={!!retrying[key]} onClick={() => retry(r)} data-testid="retry"
        title="Throw this Run away and start a new one from the beginning.">Start over</button>}
      {(note[key] || retrying[key]) && <small className="muted">{note[key] || retrying[key]}</small>}
    </div>
  );
  if (!active(r)) return null;
  return (
    <div className="stoprow" data-testid="pane-actions">
      {confirmStop === key ? (
        <div className="confirm" role="alertdialog" aria-label="Confirm stop">
          <span>Stop this ticket? The work so far is kept. You can continue it later.</span>
          <span className="confirmbtns">
            <button className="danger" onClick={() => act(r, "stop")} data-testid="stop-yes">Yes, stop</button>
            <button className="secondary" onClick={() => setConfirmStop(null)} data-testid="stop-no">No</button>
          </span>
        </div>
      ) : note[key] ? <small className="muted">{note[key]}</small>
        : <button className="stopbtn" onClick={() => setConfirmStop(key)} data-testid="stop" title="Stop working on this ticket">■ Stop</button>}
    </div>
  );
}

/** The pull request (whenever the Run opened one) and the decisions the factory took, as far as the Inbox knows them (only while the Run waits there). */
function PullRequest({ r, item }: { r: RunSummary; item?: InboxItem }) {
  const fromInbox = item?.context?.lastOutputs?.["open-pr"] as { prUrl?: string; prNumber?: number } | undefined;
  const pr = r.pr ? { prUrl: r.pr.url, prNumber: r.pr.number } : fromInbox;
  const plan = item?.context?.lastOutputs?.["plan-approval"] as { decision?: string } | undefined;
  if (!pr?.prUrl && !r.approval && !item?.decisions?.length && !plan?.decision && !item?.merge) return null;
  return (
    <Section title="Pull request" testid="pane-pr">
      {pr?.prUrl && <p><a href={pr.prUrl} target="_blank" rel="noopener noreferrer" data-testid="pane-pr-link">Pull request{pr.prNumber ? ` #${pr.prNumber}` : ""}</a></p>}
      {r.approval && <ApprovalNote a={r.approval} />}
      {item?.merge && <p className={item.merge.ok ? "muted" : "error"}>{item.merge.ok ? "GitHub says it can merge." : `It cannot merge yet: ${item.merge.reason ?? "unknown reason"}.`}</p>}
      {plan?.decision && <p className="muted" data-testid="pane-plan-decision">The plan was {plan.decision === "approve" ? "approved" : plan.decision}{r.progress?.planApprovedAt ? ` ${ago(r.progress.planApprovedAt)} ago` : ""}.</p>}
      {!!item?.decisions?.length && (
        <div data-testid="pane-decisions"><b>Decisions the factory took</b><ul>{item.decisions.map((d, i) => <li key={i}>{d}</li>)}</ul></div>
      )}
    </Section>
  );
}

type Props = { sel: { ticket: string; runId: string }; listed?: RunSummary; actions: RunActions; width: number; setWidth: (w: number) => void; onClose: () => void; closing?: boolean };

/** The details pane on the right: everything about one Run, its history refreshed from the Run's details while the pane is open. */
export function RunPane({ sel, listed, actions, width, setWidth, onClose, closing = false }: Props) {
  const [polled, error] = usePolled(runPoller(sel.ticket, sel.runId), 3000);
  const detail = polled as Detail | null;
  const [inbox] = usePolled(inboxPoller, 3000);
  const ref = useRef<HTMLElement>(null);
  // The board's list is fresher; the Run's details stand in when the Run left the board (an older Run of the ticket).
  const r: RunSummary | null = listed ?? detail ?? null;
  const item = inbox?.find((i) => i.ticket === sel.ticket && i.runId === sel.runId);
  const startDrag = (e: React.PointerEvent) => {
    e.preventDefault();
    const move = (m: PointerEvent) => setWidth(window.innerWidth - m.clientX);
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); document.body.classList.remove("resizing"); };
    document.body.classList.add("resizing");
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  useEffect(() => { ref.current?.focus({ preventScroll: true }); }, [sel.ticket, sel.runId]);
  const history = detail?.history ?? listed?.history;
  const p = r?.progress;
  return (
    <aside className={`runpane ${closing ? "closing" : ""}`} style={{ width }} data-testid={closing ? "run-pane-closing" : "run-pane"}
      aria-label="Ticket details" aria-hidden={closing} tabIndex={-1} ref={ref}>
      <div className="paneresize" onPointerDown={startDrag} data-testid="pane-resize" title="Drag to make the pane wider or narrower"
        role="separator" aria-orientation="vertical" aria-valuenow={width}
        onKeyDown={(e) => { if (e.key === "ArrowLeft") setWidth(width + 40); if (e.key === "ArrowRight") setWidth(width - 40); }} tabIndex={0} />
      <header className="panehead">
        {r && <Mascot r={r} />}
        <div className="panetitle">
          <div className="muted paneid">{r?.ticketKey || sel.ticket} · {sel.runId}</div>
          <h3 data-testid="pane-title">
            {r?.ticketUrl ? <a href={r.ticketUrl} target="_blank" rel="noopener noreferrer" title="Open the ticket" data-testid="pane-ticket-link">{r.ticketTitle || r.ticketKey || r.ticket}</a>
              : (r?.ticketTitle || r?.ticketKey || sel.ticket)}
          </h3>
        </div>
        <button className="paneclose secondary" onClick={onClose} aria-label="Close the details" title="Close (Esc)" data-testid="pane-close">✕</button>
      </header>
      {!r ? (error ? <p className="error">Cannot load this Run: {error}</p> : <p className="muted">Loading…</p>) : (
        <div className="panebody">
          <div className="panestatus">
            <StatusPill status={r.status} testid="pane-status" />
            {p?.fixing && <Wrench />}
            {p && <span className="muted" data-testid="pane-progress">{p.stepsDone} of {p.stepsTotal} steps done{p.stepsSkipped ? `, ${p.stepsSkipped} not needed` : ""}</span>}
            {p && <span className="panecost" data-testid="pane-cost" title="What the AI work on this Run cost so far">{money(p.costUsd)}</span>}
          </div>
          {doingText(r) && <div className="panedoing" data-testid="pane-doing">{doingText(r)}</div>}
          {p && active(r) && <Timers p={p} />}
          {item && <p className="needs">Waiting for you in the Inbox</p>}
          {r.status === "failed" && <div className="panewhy" data-testid="board-details">The factory gave up: {r.reason || "unknown reason"}. Retry failed step carries on from the step that failed; the work before it is kept. If it fails the same way again, the ticket or the setup needs a look.</div>}
          {r.status === "cancelled" && <div className="panewhy" data-testid="board-details">This Run was cancelled on purpose{r.reason ? `: ${r.reason}` : ""}. Nothing is expected from you. Use Retry if you still want this issue built.</div>}
          <StopControls r={r} actions={actions} />
          {p && <div className="phasebar big" data-testid="pane-bar">{p.steps.map((st) => <StepBox key={st.id} st={st} tests={st.state === "running" ? p.current?.tests : undefined} />)}</div>}
          <PullRequest r={r} item={item} />
          {p && <Section title="Steps"><Steps r={r} attempts={detail?.attempts} /></Section>}
          <Section title="History" testid="pane-history">
            {history ? <History items={history} /> : error ? <div className="error">Cannot load the history: {error}</div> : <div className="muted" data-testid="history-loading">Loading the history…</div>}
          </Section>
          <p className="muted panefoot">Started {when(detail?.createdAt)}{detail?.createdAt ? " · " : ""}last change {ago(r.updatedAt)} ago</p>
        </div>
      )}
    </aside>
  );
}
