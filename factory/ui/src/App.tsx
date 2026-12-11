import { useCallback, useEffect, useState } from "react";
import { answer, getInbox, getIssues, getRuns, InboxItem, Issue, pickIssue, RunSummary, scoutTechDebt } from "./api";

function usePoll<T>(load: () => Promise<T>, ms = 2000): [T | null, string | null, () => void] {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(() => {
    load().then((d) => { setData(d); setError(null); }).catch((e: Error) => setError(e.message));
  }, [load]);
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, ms);
    return () => clearInterval(t);
  }, [refresh, ms]);
  return [data, error, refresh];
}

function Inline({ text }: { text: string }) {
  return <>{text.split(/(`[^`]+`)/g).map((p, i) => (p.startsWith("`") && p.endsWith("`") && p.length > 2 ? <code key={i}>{p.slice(1, -1)}</code> : <span key={i}>{p}</span>))}</>;
}

const ID_RE = /^([A-Z]{1,6}-\d+)[:.]\s+([\s\S]*)$/;
const isScalar = (v: unknown) => v === null || typeof v !== "object";
const isUrl = (v: string) => /^https?:\/\/\S+$/.test(v);
const isPath = (v: string) => /^(\/|~\/|\.\/)[^\s]*$/.test(v);

function digest(v: unknown): string {
  if (Array.isArray(v)) return `${v.length} ${v.length === 1 ? "item" : "items"}`;
  if (v && typeof v === "object") return Object.keys(v).join(", ");
  if (typeof v === "string") return v.length > 60 ? v.slice(0, 57) + "…" : v;
  return String(v);
}

function Value({ v }: { v: unknown }) {
  if (v === null || v === undefined) return <span className="muted">—</span>;
  if (typeof v === "boolean" || typeof v === "number") return <code>{String(v)}</code>;
  if (typeof v === "string") {
    if (isUrl(v)) return <a href={v} target="_blank" rel="noopener noreferrer">{v} ↗</a>;
    if (isPath(v)) return <code className="path">{v}</code>;
    const m = ID_RE.exec(v);
    if (m) return <div className="idrow"><span className="chip">{m[1]}</span><span className="idtext"><Inline text={m[2]} /></span></div>;
    return v.includes("\n") || v.length > 120 ? <div className="text"><Inline text={v} /></div> : <Inline text={v} />;
  }
  if (Array.isArray(v)) {
    if (v.length === 0) return <span className="muted">none</span>;
    if (v.every((x) => typeof x === "string" && ID_RE.test(x))) return <div className="idlist">{v.map((x, i) => <Value key={i} v={x} />)}</div>;
    return <ul className="vlist">{v.map((x, i) => <li key={i}><Value v={x} /></li>)}</ul>;
  }
  const entries = Object.entries(v as Record<string, unknown>);
  if (entries.length === 0) return <span className="muted">empty</span>;
  return (
    <div className="vobj">
      {entries.map(([k, x]) => isScalar(x)
        ? <div key={k} className="row"><span className="key">{k}</span><span className="val"><Value v={x} /></span></div>
        : <div key={k} className="block"><span className="key">{k}</span><div className="nest"><Value v={x} /></div></div>)}
    </div>
  );
}

function findPrUrl(outputs: Record<string, Record<string, unknown>>): string | null {
  for (const out of Object.values(outputs)) {
    const u = out?.prUrl;
    if (typeof u === "string" && isUrl(u)) return u;
  }
  return null;
}

function findDraft(outputs: Record<string, Record<string, unknown>>): { title: string; body: string; labels: string[] } | null {
  for (const out of Object.values(outputs)) {
    if (typeof out?.title === "string" && typeof out?.body === "string") {
      return { title: out.title, body: out.body, labels: Array.isArray(out.labels) ? (out.labels as string[]) : [] };
    }
  }
  return null;
}

function ReviewPack({ completed, outputs }: { completed: string[]; outputs: Record<string, Record<string, unknown>> }) {
  const [open, setOpen] = useState<boolean | null>(null);
  return (
    <div className="pack">
      <div className="packbar">
        <button className="link" onClick={() => setOpen(true)}>Expand all</button>
        <button className="link" onClick={() => setOpen(false)}>Collapse all</button>
      </div>
      {completed.map((n) => {
        const out = outputs[n] ?? {};
        const ports = Object.entries(out);
        return (
          <details key={n + String(open)} className="step" data-testid="pack-step" open={open ?? false}>
            <summary>
              <span className="stepname">{n}</span>
              <span className="muted digest">{ports.map(([k, x]) => `${k}: ${digest(x)}`).join(" · ") || "no outputs"}</span>
            </summary>
            <Value v={out} />
          </details>
        );
      })}
    </div>
  );
}

const CHOICE: Record<string, { label: string; tone: "primary" | "secondary"; needsNote?: boolean }> = {
  approve: { label: "Approve the plan", tone: "primary" },
  revise: { label: "Ask for changes", tone: "secondary", needsNote: true },
  merge: { label: "Merge it", tone: "primary" },
  hold: { label: "Don't merge yet", tone: "secondary" },
  create: { label: "Create the issue", tone: "primary" },
  another: { label: "Find another one", tone: "secondary" },
  retry: { label: "Try again", tone: "primary" },
  abort: { label: "Stop this run", tone: "secondary" },
};

const GATE_TITLE: Record<string, string> = {
  "plan-approval": "Check the plan before any code is written",
  "merge-approval": "Ready to merge?",
  "approve-issue": "Create this GitHub issue?",
  escalate: "The run is stuck. What now?",
  "escalate-red": "The tests will not fail as expected. What now?",
};

// A question is written as "context line(s)" then the question on the last line.
function QuestionText({ q }: { q: string }) {
  const lines = q.split("\n").map((l) => l.trim()).filter(Boolean);
  const ask = lines[lines.length - 1] ?? q;
  return (
    <>
      {lines.slice(0, -1).map((l, i) => <span key={i} className="qctx"><Inline text={l} /></span>)}
      <span className="qask"><Inline text={ask} /></span>
    </>
  );
}

// Older questions carry the agent's own proposal inside the text ("... Proposal: yes. Confirm or correct.").
// Lift a single, clear proposal out so it becomes a recommended answer.
function liftProposal(q: string): { ask: string; proposal: string } | null {
  const parts = q.split(/\bProposals?:\s*/i);
  if (parts.length !== 2) return null;
  const proposal = parts[1].replace(/\s*(Confirm or correct( these limits)?|Confirm|Is that right)\W*$/i, "").trim();
  if (!proposal || proposal.includes("?")) return null;
  return { ask: parts[0].trim(), proposal: proposal.replace(/\.$/, "") };
}

function QuestionCard({ item, done }: { item: InboxItem; done: () => void }) {
  const questions = item.questions ?? [];
  const [values, setValues] = useState<string[]>(questions.map(() => ""));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const answered = values.filter((v) => v.trim() !== "").length;
  const ready = answered === questions.length;
  const lifted = questions.map(liftProposal);
  const sug = (i: number): { answer: string; why?: string } | null =>
    item.suggestions?.[i]?.answer ? item.suggestions[i] : lifted[i] ? { answer: lifted[i]!.proposal } : null;
  const text = (i: number) => (!item.suggestions?.[i]?.answer && lifted[i] ? lifted[i]!.ask : questions[i]);
  const set = (i: number, text: string) => setValues((vs) => vs.map((v, j) => (j === i ? text : v)));
  const anySuggestion = questions.some((_, i) => sug(i));
  const send = async () => {
    setBusy(true);
    try { await answer(item, { answers: values }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <>
      <p className="intro">
        {item.summary ? <>{item.summary} </> : null}
        {questions.length === 1 ? "I have 1 question." : `I have ${questions.length} questions.`}
        {anySuggestion && " I added my recommended answer to each. Accept it or change it."}
      </p>
      {questions.map((q, i) => {
        const s = sug(i);
        const opts = Array.from(new Set([...(s ? [s.answer] : []), ...(item.suggestions?.[i]?.options ?? [])]));
        void q;
        return (
          <section key={i} className={`question ${values[i].trim() ? "answered" : ""}`}>
            <div className="qnum">Question {i + 1} of {questions.length}</div>
            <div className="qtext"><QuestionText q={text(i)} /></div>
            {opts.length > 0 && (
              <div className="opts" data-testid={`suggestion-${i}`}>
                {opts.map((o, k) => (
                  <button key={o} type="button" className={`opt ${values[i] === o ? "chosen" : ""} ${k === 0 && s ? "recommended" : ""}`}
                    onClick={() => set(i, o)} data-testid={k === 0 && s ? `use-suggestion-${i}` : `option-${i}-${k}`}>
                    {k === 0 && s && <small>Recommended</small>}{o}
                  </button>
                ))}
              </div>
            )}
            {s?.why && <p className="why">Why: {s.why}</p>}
            <textarea data-testid={`answer-${i}`} value={values[i]} rows={2} placeholder="Or type your own answer"
              onChange={(e) => set(i, e.target.value)} />
          </section>
        );
      })}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="choices sticky">
        <span className="muted">{answered} of {questions.length} answered</span>
        {anySuggestion && <button type="button" className="secondary" disabled={busy} data-testid="accept-all"
          onClick={() => setValues((vs) => vs.map((v, i) => (sug(i) && v.trim() === "" ? sug(i)!.answer : v)))}>Accept all recommendations</button>}
        <button data-testid="send-answers" disabled={!ready || busy} onClick={send}>Send answers</button>
      </div>
    </>
  );
}

// First two sentences, the rest behind "Read more".
function Clamp({ text }: { text: string }) {
  const m = /^((?:[^.!?]+[.!?]+\s+){2})([\s\S]+)$/.exec(text);
  return m ? <><Inline text={m[1].trim()} /><details><summary>Read more</summary><Inline text={m[2]} /></details></> : <Inline text={text} />;
}

type Findings = { severity?: string; summary?: string; file?: string; line?: number }[];

function Check({ ok, title, children }: { ok: boolean | null; title: string; children?: React.ReactNode }) {
  return (
    <li className={`check ${ok === null ? "info" : ok ? "ok" : "bad"}`}>
      <span className="mark">{ok === null ? "•" : ok ? "✓" : "✗"}</span>
      <div><b>{title}</b>{children && <div className="detail">{children}</div>}</div>
    </li>
  );
}

// "Ready to merge?": what was checked, in plain words. Everything comes from outputs the run already has.
function MergeSummary({ item }: { item: InboxItem }) {
  const last = item.context?.lastOutputs ?? {};
  const verify = last.verify as { verdict?: string; report?: { total?: number; failed?: number; errors?: number; skipped?: number } } | undefined;
  const review = last.review as { verdict?: string; reason?: string; findings?: Findings } | undefined;
  const guard = last.guard as { verdict?: string; reason?: string } | undefined;
  const follow = last["follow-up"] as { state?: string; reason?: string } | undefined;
  const text: Record<string, string> = {};
  for (const a of ((last.grill?.acceptanceCriteria as string[] | undefined) ?? [])) { const m = ID_RE.exec(a); if (m) text[m[1]] = m[2]; }
  const proof = item.proof ?? [];
  const proven = proof.filter((r) => r.verdict === "pass").length;
  const findings = review?.findings ?? [];
  const r = verify?.report;
  return (
    <div className="mergesum" data-testid="merge-summary">
      <ul className="checks">
        {verify && <Check ok={verify.verdict === "pass"} title={verify.verdict === "pass" ? "All tests pass" : "Some tests fail"}>
          {r && `${r.total ?? 0} tests ran, ${r.failed ?? 0} failed${r.errors ? `, ${r.errors} errors` : ""}${r.skipped ? `, ${r.skipped} skipped` : ""}.`}</Check>}
        {proof.length > 0 && <Check ok={proven === proof.length} title={`${proven} of ${proof.length} acceptance criteria are proven by a test`}>
          <details><summary>Show each criterion</summary>
            <ul className="crit">{proof.map((p) => <li key={p.criterion} className={p.verdict === "pass" ? "ok" : "bad"}>
              <span className="mark">{p.verdict === "pass" ? "✓" : "✗"}</span> <b>{p.criterion}</b> {text[p.criterion] && <Inline text={text[p.criterion]} />} <span className="muted">({p.tests} {p.tests === 1 ? "test" : "tests"})</span></li>)}</ul></details></Check>}
        {guard && <Check ok={guard.verdict === "pass"} title={guard.verdict === "pass" ? "The tests were not weakened to make them pass" : "The tests were changed after they were written"}>
          {guard.verdict !== "pass" && guard.reason}</Check>}
        {review && <Check ok={review.verdict === "pass"} title={review.verdict === "pass" ? "A second AI reviewed the change and found no real problems" : "The second AI review found problems"}>
          {review.reason && <Clamp text={review.reason} />}
          {findings.length > 0 && <details><summary>{findings.length} {findings.length === 1 ? "remark" : "remarks"}</summary>
            <ul className="crit">{findings.map((f, i) => <li key={i}><b>{f.severity ?? "note"}</b> <Inline text={f.summary ?? ""} />{f.file && <span className="muted"> ({f.file}{f.line ? `:${f.line}` : ""})</span>}</li>)}</ul></details>}
        </Check>}
        {follow && <Check ok={follow.state === "ready"} title={follow.state === "ready" ? "GitHub checks on the pull request pass" : "GitHub checks need attention"}>
          {follow.state !== "ready" && follow.reason}</Check>}
        {item.costUsd != null && <Check ok={null} title={`Cost of this run: $${item.costUsd.toFixed(2)}`} />}
      </ul>
    </div>
  );
}

// The plan agent writes "## In short" for people and "## Details" for engineers.
function PlanView({ plan, assumptions }: { plan: string; assumptions: string[] }) {
  const m = /^([\s\S]*?)\n?##\s*Details\s*\n([\s\S]*)$/i.exec(plan) ?? /^([^\n]+(?:\n(?!\n)[^\n]+)*)\n\n([\s\S]+)$/.exec(plan);
  const short = (m ? m[1] : plan).replace(/^##\s*In short\s*/i, "").trim();
  return (
    <div className="plan" data-testid="plan-view">
      <h4>What I will build</h4>
      <div className="text"><Inline text={short} /></div>
      {assumptions.length > 0 && (
        <>
          <h4>What I decided myself</h4>
          <p className="muted">Tell me if one of these is wrong.</p>
          <ul>{assumptions.map((a, i) => <li key={i}><Inline text={a} /></li>)}</ul>
        </>
      )}
      {m && <details><summary>Technical details</summary><div className="text"><Inline text={m[2].trim()} /></div></details>}
    </div>
  );
}

function GateCard({ item, done }: { item: InboxItem; done: () => void }) {
  const ports = Object.entries(item.outputs ?? {});
  const choice = ports.find(([, sch]) => sch.enum) ?? null;
  const hasNote = ports.some(([k]) => k === "note");
  const [raw, setRaw] = useState("{}");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async (outputs: Record<string, unknown>) => {
    setBusy(true);
    try { await answer(item, { outputs: note.trim() && hasNote ? { ...outputs, note: note.trim() } : outputs }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  const last = item.context?.lastOutputs ?? {};
  const prUrl = findPrUrl(last);
  const draft = findDraft(last);
  const plan = item.node.includes("plan") && typeof last.plan?.plan === "string" ? (last.plan.plan as string) : null;
  const assumptions = Array.isArray(last.grill?.assumptions) ? (last.grill.assumptions as string[]) : [];
  return (
    <>
      <p className="gate-question">{item.question}</p>
      {plan && <PlanView plan={plan} assumptions={assumptions} />}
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
        </p>
      )}
      {item.context && (
        <details>
          <summary>Everything the run did so far ({item.context.completed.length} {item.context.completed.length === 1 ? "step" : "steps"})</summary>
          <ReviewPack completed={item.context.completed} outputs={last} />
        </details>
      )}
      {error && <p className="error" role="alert">{error}</p>}
      {choice ? (
        <>
          {hasNote && <textarea className="note" data-testid="gate-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)}
            placeholder="Comment (needed when you ask for changes: say what should be different)" />}
          {item.merge && !item.merge.ok && <p className="error" data-testid="cannot-merge">Cannot merge: {item.merge.reason}</p>}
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

function Inbox() {
  const [items, error, refresh] = usePoll(getInbox);
  if (error) return <p className="error">Cannot load the inbox: {error}</p>;
  if (!items) return <p className="muted">Loading…</p>;
  if (items.length === 0) return <p className="muted" data-testid="inbox-empty">Nothing needs you right now.</p>;
  return (
    <div className="cards">
      {items.map((it) => (
        <article key={it.gateId + it.runId} className="card" data-testid="inbox-item">
          <header className="ihead">
            <h3>{it.kind === "input" ? "Questions before work can start" : GATE_TITLE[it.node] ?? it.question ?? "Needs your decision"}</h3>
            <div className="muted">
              {it.ticketUrl
                ? <a className="ticketlink" href={it.ticketUrl} target="_blank" rel="noopener noreferrer">{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</a>
                : <>{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</>}
            </div>
          </header>
          {it.kind === "input" ? <QuestionCard item={it} done={refresh} /> : <GateCard item={it} done={refresh} />}
        </article>
      ))}
    </div>
  );
}

function ago(iso?: string | null): string {
  if (!iso) return "";
  const sec = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 1000));
  return sec < 90 ? `${sec}s` : sec < 5400 ? `${Math.round(sec / 60)}m` : `${(sec / 3600).toFixed(1)}h`;
}

type Step = { id: string; state: string; attempts: number; reason?: string; title?: string; kind?: string; about?: string };

const VERDICT: Record<string, [string, string]> = {
  succeeded: ["Success", "ok"], running: ["Running now", "run"], failed: ["Failed", "bad"], interrupted: ["Interrupted", "bad"],
  pending: ["Not reached yet", "wait"], skipped: ["Not necessary here", "skip"],
};

function StepBox({ st }: { st: Step }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const [label, tone] = VERDICT[st.state] ?? [st.state, "wait"];
  const detail = st.state === "skipped" ? st.reason : st.state === "succeeded" && st.attempts > 1 ? `after ${st.attempts} attempts`
    : st.state === "running" ? `attempt ${st.attempts}` : null;
  return (
    <span className="segwrap"
      onMouseEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setAt({ x: r.left + r.width / 2, y: r.bottom }); }}
      onMouseLeave={() => setAt(null)}>
      <span className={`seg ${st.state}`} />
      {at && (
        <div className="tip" style={{ left: Math.min(Math.max(at.x, 150), window.innerWidth - 150), top: at.y + 8 }}>
          <b>{st.title ?? st.id}</b>{st.kind && <span className="muted"> · {st.kind}</span>}
          {st.about && <div className="tipabout">{st.about}</div>}
          <div className={`tipstatus ${tone}`}>{label}{detail ? `: ${detail}` : ""}</div>
        </div>
      )}
    </span>
  );
}

// Board columns. Nodes the table does not know (a customised flow) join the phase of the node before them.
const PHASES: [string, string[]][] = [
  ["Clarify", ["setup", "grill", "list-issues", "scout", "approve-issue"]],
  ["Plan", ["plan", "plan-approval", "plan-loop"]],
  ["Test first", ["test-first", "red-check", "red-loop", "escalate-red"]],
  ["Build", ["implement", "verify", "guard", "fix-loop", "escalate"]],
  ["Review", ["review"]],
  ["Ship", ["open-pr", "follow-up", "followup-loop", "merge-approval", "merge", "retro", "create-issue"]],
];

function phaseOf(steps: Step[], nodeId: string): string {
  let last = PHASES[0][0];
  for (const st of steps) {
    last = PHASES.find(([, ids]) => ids.includes(st.id))?.[0] ?? last;
    if (st.id === nodeId) return last;
  }
  return last;
}

function Ticket({ r }: { r: RunSummary }) {
  return r.ticketUrl
    ? <a className="ticketlink" href={r.ticketUrl} target="_blank" rel="noopener noreferrer" title="Open the ticket on GitHub">{r.ticket}{r.ticketTitle ? `: ${r.ticketTitle}` : ""}</a>
    : <>{r.ticket}{r.ticketTitle ? `: ${r.ticketTitle}` : ""}</>;
}

function Issues() {
  const [issues, error, refresh] = usePoll<Issue[]>(getIssues, 15000);
  const [busy, setBusy] = useState<number | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const scout = async () => {
    setBusy(-1); setMsg(null);
    try { await scoutTechDebt(); setMsg("Scanning the code base for tech debt. This takes a few minutes; the drafted issue will appear in your Inbox for approval. Nothing is created on GitHub until you approve it."); }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };
  if (error) return <p className="error">Cannot load issues: {error}</p>;
  if (!issues) return <p className="muted">Loading…</p>;
  const shown = issues.filter((i) => `${i.number} ${i.title} ${i.labels.map((l) => l.name).join(" ")}`.toLowerCase().includes(q.toLowerCase()));
  const pick = async (i: Issue) => {
    setBusy(i.number); setMsg(null);
    try { const r = await pickIssue(i.number); setMsg(`Picked up #${i.number}: Run ${r.runId} is queued. Watch it on the Board; questions arrive in the Inbox.`); }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null); refresh();
  };
  return (
    <div>
      <div className="toolbar">
        <input className="filter" placeholder="Filter by number, title or label" value={q} onChange={(e) => setQ(e.target.value)} />
        <button disabled={busy === -1} onClick={scout} data-testid="scout-debt" title="An agent reads the code base, finds one small piece of tech debt and drafts an issue for you to approve">
          {busy === -1 ? "Starting…" : "Create tech debt issue"}</button>
      </div>
      {msg && <p className="notice" data-testid="issues-msg">{msg}</p>}
      <table>
        <thead><tr><th>#</th><th>Issue</th><th>Labels</th><th>Factory</th><th></th></tr></thead>
        <tbody>
          {shown.map((i) => (
            <tr key={i.number} className={i.held ? "held" : ""} data-testid="issue-row">
              <td><a className="ticketlink" href={i.url} target="_blank" rel="noopener noreferrer">#{i.number}</a></td>
              <td>{i.title}</td>
              <td>{i.labels.map((l) => <span key={l.name} className="label" style={{ borderColor: `#${l.color}`, background: `#${l.color}33` }}>{l.name}</span>)}</td>
              <td>{i.run ? <span className={`pill ${i.run.status}`}>{i.run.status}</span> : i.held ? <span className="muted">on hold</span> : <span className="muted">not started</span>}</td>
              <td>{!i.run && !i.held && <button disabled={busy === i.number} onClick={() => pick(i)} data-testid={`pick-${i.number}`}>
                {busy === i.number ? "Picking up…" : i.runs.length ? "Pick up again" : "Pick up"}</button>}</td>
            </tr>
          ))}
          {shown.length === 0 && <tr><td colSpan={5} className="muted">No open issues match.</td></tr>}
        </tbody>
      </table>
    </div>
  );
}

function Board() {
  const [runs, error] = usePoll<RunSummary[]>(getRuns, 1500);
  if (error) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  const finished = (r: RunSummary) => ["succeeded", "aborted"].includes(r.status);
  const cols: [string, RunSummary[]][] = [...PHASES.map(([n]) => n), "Done"].map((name) => [name, runs.filter((r) => {
    if (!r.progress) return false;
    if (finished(r)) return name === "Done";
    return name === phaseOf(r.progress.steps, r.progress.at ?? r.progress.steps.find((s) => s.state !== "succeeded" && s.state !== "skipped")?.id ?? "")
  })]);
  return (
    <div className="board" data-testid="board">
      {cols.map(([name, list]) => (
        <section key={name} className="col">
          <h3>{name} <span className="count">{list.length}</span></h3>
          {list.map((r) => {
            const p = r.progress!;
            const node = p.steps.find((s) => s.id === p.at);
            return (
              <article key={r.ticket + r.runId + name} className={`bcard ${r.status}`} data-testid="board-card">
                <header><b><Ticket r={r} /></b><span className={`pill ${r.status}`}>{r.status}</span></header>
                {node && !finished(r) && <div className="bnode">{node.title && node.title !== node.id ? `${node.title} · ${node.id}` : node.id}{p.current && <span className="muted"> #{p.current.attempt}</span>}</div>}
                {r.status === "waiting_gate" && <div className="needs">Waiting for you</div>}
                {r.reason && r.status !== "running" && <small className="muted">{r.reason}</small>}
                <div className="phasebar">{p.steps.map((st) => <StepBox key={st.id} st={st} />)}</div>
                <small className="muted">${p.costUsd.toFixed(2)} · {ago(r.updatedAt)} ago{p.lastActivity ? ` · ${p.lastActivity}` : ""}</small>
              </article>
            );
          })}
        </section>
      ))}
    </div>
  );
}

function Runs() {
  const [runs, error] = usePoll<RunSummary[]>(getRuns);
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
            <td><span className={`pill ${r.status}`} data-testid="run-status">{r.status}</span>{r.reason && <small className="muted"> {r.reason}</small>}</td>
            <td data-testid="run-progress">
              <div className="phasebar">{r.progress.steps.map((st) => <StepBox key={st.id} st={st} />)}</div>
              <small>step {Math.min(r.progress.stepsDone + 1, r.progress.stepsTotal)} of {r.progress.stepsTotal}
                {!!r.progress.stepsSkipped && <> · {r.progress.stepsSkipped} not needed (hover the boxes)</>}
                {r.progress.current && <> · <b>{r.progress.current.node}</b> #{r.progress.current.attempt}{r.progress.current.failedAttempts > 0 && ` (${r.progress.current.failedAttempts} failed)`} · on node {ago(r.progress.current.startedAt)}{r.progress.current.lastActivityAt && ` · active ${ago(r.progress.current.lastActivityAt)} ago`}</>}</small>
              {r.progress.lastActivity && <small className="muted"> · {r.progress.lastActivity}</small>}
            </td>
            <td>${r.progress.costUsd.toFixed(2)}</td><td className="muted">{ago(r.updatedAt)} ago</td>
          </tr>
        ) : (
          <tr key={r.ticket + r.runId} data-testid="run-row">
            <td>{r.ticket}</td><td>{r.runId}</td>
            <td><span className={`pill ${r.status}`} data-testid="run-status">{r.status}</span></td>
            <td colSpan={3} className="muted">Restart the factory server to see progress.</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function App() {
  const [tab, setTab] = useState<"inbox" | "runs" | "board" | "issues">("inbox");
  const [inbox] = usePoll(getInbox, 3000);
  return (
    <main className={tab === "board" || tab === "issues" ? "wide" : ""}>
      <h1>Factory</h1>
      <nav>
        <button className={tab === "inbox" ? "active" : ""} onClick={() => setTab("inbox")} data-testid="tab-inbox">
          Inbox{inbox && inbox.length > 0 ? <span className="badge" data-testid="inbox-count">{inbox.length}</span> : null}
        </button>
        <button className={tab === "runs" ? "active" : ""} onClick={() => setTab("runs")} data-testid="tab-runs">Runs</button>
        <button className={tab === "board" ? "active" : ""} onClick={() => setTab("board")} data-testid="tab-board">Board</button>
        <button className={tab === "issues" ? "active" : ""} onClick={() => setTab("issues")} data-testid="tab-issues">Issues</button>
      </nav>
      {tab === "inbox" ? <Inbox /> : tab === "board" ? <Board /> : tab === "issues" ? <Issues /> : <Runs />}
    </main>
  );
}
