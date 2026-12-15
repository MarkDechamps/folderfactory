import { useCallback, useEffect, useRef, useState } from "react";
import logoTop from "./logo-top.svg";
import logoBottom from "./logo-bottom.svg";
import moodCheer from "./mascot/cheer.png";
import moodIdle from "./mascot/idle.png";
import moodKing from "./mascot/king.png";
import moodSad from "./mascot/sad.png";
import moodThink from "./mascot/think.png";
import moodWave from "./mascot/wave.png";
import waveVideo from "./mascot/wave.mp4";
import { Approval, answer, askAbout, explain, getGlossary, GlossaryEntry, getInbox, getIssues, getRuns, resumeRun, stopRun, getSettings, setMaxWorkers, setAutoMerge, setTestScope, setWaitOnOverlap, setTicketUpdates, HistoryItem, InboxItem, Size, Issue, pickIssue, RunSummary, scoutTechDebt } from "./api";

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

// Glossary terms found in running text become links with a tooltip. The list is loaded once per page.
let glossaryRe: RegExp | null = null;
const glossaryBySurface = new Map<string, GlossaryEntry>();
const glossaryLoaded = getGlossary().then((entries) => {
  const surfaces = entries.map((e) => e.term).sort((a, b) => b.length - a.length);
  for (const e of entries) glossaryBySurface.set(e.term.toLowerCase(), e);
  const esc = (t: string) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  glossaryRe = surfaces.length ? new RegExp(`\\b(${surfaces.map(esc).join("|")})(?:s|es)?\\b`, "gi") : null;
}).catch(() => undefined);

function useGlossaryReady() {
  const [, setN] = useState(0);
  useEffect(() => { void glossaryLoaded.then(() => setN((n) => n + 1)); }, []);
}

export const glossaryHref = (slug: string) => `/#/glossary/${slug}`;

function WithTerms({ text }: { text: string }) {
  if (!glossaryRe) return <>{text}</>;
  const out: React.ReactNode[] = [];
  const seen = new Set<string>();  // link each term once per text, to keep it readable
  let last = 0;
  for (const m of text.matchAll(glossaryRe)) {
    const e = glossaryBySurface.get(m[1].toLowerCase());
    if (!e || seen.has(e.slug)) continue;
    seen.add(e.slug);
    out.push(text.slice(last, m.index));
    out.push(
      <a key={out.length} className="term" href={glossaryHref(e.slug)} target="_blank" rel="noopener noreferrer" data-tip={e.definition}>{m[0]}</a>,
    );
    last = m.index! + m[0].length;
  }
  out.push(text.slice(last));
  return <>{out}</>;
}

function Inline({ text }: { text: string }) {
  useGlossaryReady();
  return <>{text.split(/(`[^`]+`)/g).map((p, i) => (p.startsWith("`") && p.endsWith("`") && p.length > 2 ? <code key={i}>{p.slice(1, -1)}</code> : <span key={i}><WithTerms text={p} /></span>))}</>;
}

// An AI answer: paragraphs, "- " or "1. " bullets and **bold** lead-ins. Everything else stays plain text.
function Prose({ text }: { text: string }) {
  const bold = (line: string) => line.split(/(\*\*[^*]+\*\*)/g).map((p, i) =>
    p.startsWith("**") && p.endsWith("**") && p.length > 4 ? <b key={i}><Inline text={p.slice(2, -2)} /></b> : <Inline key={i} text={p} />);
  const blocks = text.trim().split(/\n\s*\n/);
  return <>{blocks.map((b, i) => {
    const lines = b.split("\n").filter((l) => l.trim());
    const bullet = /^\s*(?:[-*]|\d+\.)\s+/;
    const lead = lines.findIndex((l) => bullet.test(l));
    if (lead === -1) return <p key={i}>{lines.map((l, j) => <span key={j}>{j > 0 && <br />}{bold(l)}</span>)}</p>;
    return <div key={i}>{lead > 0 && <p>{bold(lines.slice(0, lead).join(" "))}</p>}
      <ul>{lines.slice(lead).map((l, j) => <li key={j}>{bold(l.replace(bullet, ""))}</li>)}</ul></div>;
  })}</>;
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

// github.dev opens the same pull request in VS Code for the web: only for PRs hosted on github.com.
function githubDevUrl(prUrl: string): string | null {
  const u = new URL(prUrl);
  if (u.hostname !== "github.com") return null;
  u.hostname = "github.dev";
  return u.toString();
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
  changes: { label: "Send back to the factory to fix", tone: "primary", needsNote: true },
  create: { label: "Create the issue", tone: "primary" },
  another: { label: "Find another one", tone: "secondary" },
  retry: { label: "Try again", tone: "primary" },
  accept: { label: "The tests are fine, carry on", tone: "secondary" },
  abort: { label: "Stop this run", tone: "secondary" },
};

const GATE_TITLE: Record<string, string> = {
  "plan-approval": "Check the plan before any code is written",
  "merge-approval": "Ready to merge?",
  "approve-issue": "Create this ticket?",
  escalate: "The run is stuck. What now?",
  "escalate-red": "The tests will not fail as expected. What now?",
};

// A "stuck" card must say what happened, what the last problem was and what each button does.
function lastProblem(node: string, last: Record<string, Record<string, unknown>>): string | null {
  const names = node === "escalate-red" ? ["red-check"] : ["review", "guard", "verify"];
  for (const n of names) {
    const o = last[n] as { verdict?: string; reason?: string } | undefined;
    if (o && o.verdict && o.verdict !== "pass" && typeof o.reason === "string" && o.reason.trim()) return o.reason.trim();
  }
  return null;
}

function StuckHelp({ item }: { item: InboxItem }) {
  const red = item.node === "escalate-red";
  const problem = lastProblem(item.node, item.context?.lastOutputs ?? {});
  return (
    <div className="stuck" data-testid="stuck-help">
      <h4>What happened</h4>
      <p>{red
        ? "Before it builds anything, the factory checks that every new test fails first. That proves the test really checks something. This check said no three times in a row, so the factory stopped and asks you."
        : "The factory built the change, but the tests, the guard or the review kept finding problems. After three tries it stopped and asks you."}</p>
      {problem && <p><b>The last problem it reported:</b> <Inline text={problem} /></p>}
      <h4>What the buttons do</h4>
      <ul>
        <li><b>Try again</b>: the agent works on it for up to three more tries. This costs credits. It only helps if the agent can fix the cause. If the same message came back every time, another try will probably fail the same way.</li>
        {red && <li><b>The tests are fine, carry on</b>: use this when the tests are meant to pass already, for example when the ticket only adds tests that pin down behaviour that exists. The factory then skips the "must fail first" rule for this run.</li>}
        <li><b>Stop this run</b>: ends this run. Nothing is merged and nothing on GitHub changes. You can start the ticket again later from the Issues tab.</li>
      </ul>
      <p className="muted">Not sure? Look at the steps below. If the last problem is about the setup or the build, and not about the code, stop the run and fix that first.</p>
    </div>
  );
}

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
  const [remarks, setRemarks] = useState("");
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
    try { await answer(item, { answers: values, remarks }); setError(null); done(); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  };
  return (
    <>
      {item.summary && (
        <div className="briefing"><b>What this is about</b><p><Inline text={item.summary} /></p></div>
      )}
      <p className="intro">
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
      <section className="question">
        <div className="qnum">Optional</div>
        <div className="qtext"><span className="qask">Anything else the agent should know?</span></div>
        <textarea data-testid="remarks" value={remarks} rows={3} placeholder="Extra remarks, context or wishes (optional)"
          onChange={(e) => setRemarks(e.target.value)} />
      </section>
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
  const proven = proof.filter((r) => r.verdict === "pass" || r.verdict === "review").length;
  const decisions = item.decisions ?? [];
  const findings = review?.findings ?? [];
  const r = verify?.report;
  // The factory's advice, from the same checks that are listed below. Merge only when none of them is open.
  const problems = [
    verify && verify.verdict !== "pass" && "the tests fail",
    guard && guard.verdict !== "pass" && "the guard objected",
    proof.length > 0 && proven !== proof.length && `${proof.length - proven} of ${proof.length} acceptance criteria are not proven by a test`,
    review && review.verdict !== "pass" && "the AI review found problems",
    follow && follow.state !== "ready" && "the GitHub checks need attention",
    item.merge && !item.merge.ok && `GitHub cannot merge it: ${item.merge.reason}`,
  ].filter(Boolean) as string[];
  const failedOutside = verify?.verdict === "pass" ? (r?.failed ?? 0) + (r?.errors ?? 0) : 0;
  return (
    <div className="mergesum" data-testid="merge-summary">
      <div className={`recommend ${problems.length ? "wait" : "go"}`} data-testid="recommendation">
        {problems.length === 0 && item.approval && item.approval.state !== "approved" && item.approval.state !== "unknown"
          ? <><b>Ready from the factory's side: wait for a colleague's approval, then merge.</b> The tests pass, every acceptance criterion is proven,
              the review found no real problems and the GitHub checks pass. {item.approval.state === "changes_requested"
                ? <>But {names(item.approval.changesBy)} asked for changes on GitHub: read that review first.</>
                : <>Only the team's approval on GitHub is missing. It does not block the merge here.</>}</>
          : problems.length === 0
          ? <><b>We recommend: merge it.</b> The tests pass, every acceptance criterion is proven, the review found no real problems and the GitHub checks pass.
              {failedOutside > 0 && <> One note: {failedOutside} {failedOutside === 1 ? "test" : "tests"} failed that {failedOutside === 1 ? "is" : "are"} not tied to a criterion. Look at it, but it does not block the merge.</>}</>
          : <><b>We recommend: do not merge yet.</b> {problems.join("; ")}.</>}
      </div>
      <ul className="checks">
        {verify && <Check ok={verify.verdict !== "pass" ? false : failedOutside > 0 ? null : true}
          title={verify.verdict !== "pass" ? "Some tests fail" : failedOutside > 0 ? "The acceptance tests pass; other tests failed" : "All tests pass"}>
          {r && `${r.total ?? 0} tests ran, ${r.failed ?? 0} failed${r.errors ? `, ${r.errors} errors` : ""}${r.skipped ? `, ${r.skipped} skipped` : ""}.`}</Check>}
        {proof.length > 0 && <Check ok={proven === proof.length} title={`${proven} of ${proof.length} acceptance criteria are proven`}>
          <details><summary>Show each criterion</summary>
            <ul className="crit">{proof.map((p) => <li key={p.criterion} className={p.verdict === "pass" || p.verdict === "review" ? "ok" : "bad"}>
              <span className="mark">{p.verdict === "pass" || p.verdict === "review" ? "✓" : "✗"}</span> <b>{p.criterion}</b> {text[p.criterion] && <Inline text={text[p.criterion]} />} <span className="muted">({p.verdict === "review" ? "no test can check this: the code review confirmed it" : `${p.tests} ${p.tests === 1 ? "test" : "tests"}`})</span></li>)}</ul></details></Check>}
        {decisions.length > 0 && <Check ok={null} title={`The factory took ${decisions.length === 1 ? "a decision" : `${decisions.length} decisions`} by itself: check that you agree`}>
          <ul className="crit" data-testid="factory-decisions">{decisions.map((d, i) => <li key={i}><Inline text={d} /></li>)}</ul></Check>}
        {guard && <Check ok={guard.verdict === "pass"} title={guard.verdict === "pass" ? "The tests were not weakened to make them pass" : "The tests were changed after they were written"}>
          {guard.verdict !== "pass" && guard.reason}</Check>}
        {review && <Check ok={review.verdict === "pass"} title={review.verdict === "pass" ? "A second AI reviewed the change and found no real problems" : "The second AI review found problems"}>
          {review.reason && <Clamp text={review.reason} />}
          {findings.length > 0 && <details><summary>{findings.length} {findings.length === 1 ? "remark" : "remarks"}</summary>
            <ul className="crit">{findings.map((f, i) => <li key={i}><b>{f.severity ?? "note"}</b> <Inline text={f.summary ?? ""} />{f.file && <span className="muted"> ({f.file}{f.line ? `:${f.line}` : ""})</span>}</li>)}</ul></details>}
        </Check>}
        {follow && <Check ok={follow.state === "ready"} title={follow.state === "ready" ? "GitHub checks on the pull request pass" : "GitHub checks need attention"}>
          {follow.state !== "ready" && follow.reason}</Check>}
        {item.changes && item.changes.total > 0 && (
          <Check ok={null} title={`${item.changes.total} files changed`}>
            <details><summary>Show the changed files</summary>
              <ul className="crit">{item.changes.files.map((f) => (
                <li key={f.file}>{f.url ? <a href={f.url} target="_blank" rel="noreferrer" title="Open this file's changes in the pull request"><code>{f.file}</code></a> : <code>{f.file}</code>} <span className="muted">+{f.added ?? "?"} −{f.removed ?? "?"}</span></li>))}</ul></details>
          </Check>)}
        {item.costUsd != null && <Check ok={null} title={`Cost of this run: $${item.costUsd.toFixed(2)}`} />}
      </ul>
    </div>
  );
}

// The plan agent writes "## In short" for people and "## Details" for engineers.
function PlanView({ plan, assumptions }: { plan: string; assumptions: string[] }) {
  const m = /^([\s\S]*?)\n?##\s*Details\s*\n([\s\S]*)$/i.exec(plan);
  const hasSummary = /^\s*##\s*In short/i.test(plan);
  const short = (m ? m[1] : plan).replace(/^##\s*In short\s*/i, "").trim();
  return (
    <div className="plan" data-testid="plan-view">
      {hasSummary ? (
        <>
          <h4>What I will build</h4>
          <div className="text"><Inline text={short} /></div>
        </>
      ) : (
        <>
          <h4>The plan, in technical words</h4>
          <p className="muted">The agent did not write a plain summary. To approve it anyway, read the text below. Or ask for a plain version in the box.</p>
          <div className="text techplan"><Inline text={short} /></div>
        </>
      )}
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

const KIND_WORDS: Record<string, string> = {
  change: "new behaviour: a test shows it is missing today and works after the change",
  guard: "already works today: a test pins it so it keeps working",
  review: "no test can check this: the code review confirms it",
};

/** How the plan proves each criterion; shown only when something else than "new behaviour" is planned, because that is what a person must agree to. */
function ProofKinds({ kinds }: { kinds: unknown }) {
  const entries = kinds && typeof kinds === "object" ? Object.entries(kinds as Record<string, string>) : [];
  if (!entries.some(([, k]) => k !== "change")) return null;
  return (
    <div className="infobox" data-testid="proof-kinds">
      <strong>How each criterion is proven.</strong> Approving the plan also agrees to this. If one is wrong, ask for changes.
      <ul className="crit">{entries.map(([c, k]) => <li key={c}><b>{c}</b>: {KIND_WORDS[k] ?? k}</li>)}</ul>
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

const itemKey = (it: InboxItem) => it.gateId + it.runId;

// A question box under an Inbox item: the AI explains it in plain words. It only answers; the decision stays with the person.
// Every Inbox item opens with the "wait, what?" explanation: the item in plain words, asked once and kept per item.
function PlainWords({ item }: { item: InboxItem }) {
  const [text, setText] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    explain(item).then((r) => live && setText(r.answer), (e) => live && setErr(String(e instanceof Error ? e.message : e)));
    return () => { live = false; };
  }, [item.ticket, item.runId, item.gateId]);
  return (
    <div className="plainwords" data-testid="plain-words">
      <h4>In plain words <span className="muted">(written by the AI)</span></h4>
      {text ? <Prose text={text} /> : err ? <p className="muted">The AI could not explain this: {err}</p> : <p className="muted">Explaining…</p>}
    </div>
  );
}

function AskBox({ item, onTask }: { item: InboxItem; onTask?: (task: string) => void }) {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [thread, setThread] = useState<{ q: string; a?: string; task?: string | null; err?: string }[]>([]);
  const send = async () => {
    const question = q.trim();
    if (!question || busy) return;
    setBusy(true);
    setQ("");
    setThread((t) => [...t, { q: question }]);
    try {
      const r = await askAbout(item, question);
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, a: r.answer, task: r.task } : x)));
    } catch (e) {
      setThread((t) => t.map((x, i) => (i === t.length - 1 ? { ...x, err: String(e instanceof Error ? e.message : e) } : x)));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="askbox" data-testid="ask">
      {thread.map((m, i) => (
        <div key={i} className="askturn">
          <p className="askq">{m.q}</p>
          {m.a ? <><div className="aska" data-testid="ask-answer"><Prose text={m.a} /></div>
            {m.task && onTask && <button className="secondary" data-testid="ask-use-task" onClick={() => onTask(m.task!)}>Use this as the instruction below</button>}</> : m.err ? <p className="error">{m.err}</p> : <p className="muted">Thinking…</p>}
        </div>
      ))}
      <label className="fieldlabel" htmlFor="ask-input">Ask the AI <span className="muted">(it only explains; it never decides for you)</span></label>
      <div className="askrow">
        <input id="ask-input" value={q} placeholder="Not sure? Ask the AI about this…" data-testid="ask-input" maxLength={2000}
               onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") send(); }} />
        <button className="secondary" disabled={busy || !q.trim()} onClick={send} data-testid="ask-send">{busy ? "…" : "Ask"}</button>
      </div>
    </div>
  );
}

function Inbox() {
  const [items, error, refresh] = usePoll(getInbox);
  // A handled item stays visible for a moment: first a confirmation ("Sent"), then it slides away.
  const [leaving, setLeaving] = useState<Record<string, { item: InboxItem; phase: "ok" | "out" }>>({});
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
    <div className="cards">
      {shown.map((it) => {
        const l = leaving[itemKey(it)];
        return (
        <article key={itemKey(it)} className={`card ${l ? `leaving ${l.phase}` : ""}`} data-testid="inbox-item">
          {l && <div className="sent" data-testid="inbox-sent" role="status"><span className="tick">✓</span> Sent. The factory carries on.</div>}
          <header className="ihead">
            <h3>{it.kind === "input" ? "Questions before work can start" : it.blocked ? "The factory is blocked on this ticket" : GATE_TITLE[it.node] ?? it.question ?? "Needs your decision"}</h3>
            <div className="muted">
              {it.ticketUrl
                ? <a className="ticketlink" href={it.ticketUrl} target="_blank" rel="noopener noreferrer">{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</a>
                : <>{it.ticket}{it.ticketTitle ? `: ${it.ticketTitle}` : ""}</>}
            </div>
          </header>
          {!l && <PlainWords item={it} />}
          {it.kind === "input" ? <QuestionCard item={it} done={() => handled(it)} /> : <GateCard item={it} done={() => handled(it)} />}
          {!l && it.kind === "input" && <AskBox item={it} />}
        </article>
        );
      })}
    </div>
  );
}

// Is the factory actively working on this Run? Waiting for a person, a finished Run and a paused Run are not "working".
const WORKING = new Set(["running", "retrying", "following_up"]);
const NEEDS_YOU = new Set(["waiting_gate", "waiting_input"]);
export const isWorking = (status: string) => WORKING.has(status);

function Spinner({ title = "In progress" }: { title?: string }) {
  return <span className="spinner" role="status" aria-label={title} title={title} />;
}

// The status of a Run: a spinning ring while the factory works, a bell-like dot when it waits for you.
function StatusPill({ status, testid }: { status: string; testid?: string }) {
  const label = status.replace(/_/g, " ");
  return (
    <span className={`pill ${status}`} data-testid={testid} data-working={isWorking(status) ? "true" : undefined}>
      {isWorking(status) && <Spinner title={`${label}: the factory is working on it`} />}
      {NEEDS_YOU.has(status) && <span className="needsdot" title="Waiting for you" />}
      {status === "queued" && <span className="queuedot" title="Queued: waiting for a free worker" />}
      {label}
    </span>
  );
}

const names = (who: string[]) => who.map((w) => "@" + w).join(", ");

/** Whether colleagues approved the pull request: a warning while they have not, never a block. */
function ApprovalNote({ a }: { a: Approval }) {
  if (a.state === "approved") return <p className="approved" data-testid="approval">✓ <b>Approved on GitHub</b> by {names(a.approvedBy)}.</p>;
  if (a.state === "unknown") return <p className="muted" data-testid="approval">Could not check the approval on GitHub. {a.reason}</p>;
  return (
    <div className="warnbox" data-testid="approval" role="alert">
      {a.state === "changes_requested"
        ? <><b>⚠ {names(a.changesBy)} asked for changes on GitHub.</b> Read their review before you merge.</>
        : <><b>⚠ No colleague has approved the pull request yet.</b> It does not block the merge here, but the team usually approves on GitHub first.</>}
    </div>
  );
}

/** What a card at the merge step says: it waits for colleagues until the pull request is approved, then for you. */
function MergeLine({ a }: { a: Approval | null | undefined }) {
  if (a?.state === "approved") return <div className="needs" data-testid="merge-line">Approved by {names(a.approvedBy)}: ready to merge</div>;
  if (a?.state === "changes_requested") return <div className="needs" data-testid="merge-line">{names(a.changesBy)} asked for changes on the PR</div>;
  if (a?.state === "waiting") return <div className="awaiting" data-testid="merge-line">Waiting for a colleague to approve the PR</div>;
  return <div className="needs">Waiting for you</div>;
}

/** The mascot's mood for a Run: what a glance at the board should tell. */
function moodOf(r: RunSummary): [string, string] {
  if (r.status === "succeeded") return [moodKing, "Done"];
  if (["failed", "cancelled", "aborted"].includes(r.status)) return [moodSad, "Stopped"];
  if (r.status === "waiting_gate" && r.progress?.at === "merge-approval") {
    if (r.approval?.state === "waiting") return [moodIdle, "Waiting for a colleague to approve the pull request"];
    if (r.approval?.state === "changes_requested") return [moodWave, "A colleague asked for changes on the pull request"];
    return [moodCheer, r.approval?.state === "approved" ? "Approved: ready to merge" : "Ready to merge: waiting for you"];
  }
  if (r.status === "waiting_gate" || r.status === "waiting_input") return [moodWave, "Waiting for you"];
  if (r.status === "running") return [moodThink, "Working on it"];
  return [moodIdle, "Waiting for its turn"];
}

function Mascot({ r }: { r: RunSummary }) {
  const [src, alt] = moodOf(r);
  return <img className="mascot" src={src} alt={alt} title={alt} data-testid="mascot" />;
}

/** An empty board or inbox: the mascot waves (a still picture when the person asked for less motion). */
function Welcome({ testId = "welcome", children }: { testId?: string; children: React.ReactNode }) {
  const still = typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
  return (
    <div className="welcome" data-testid={testId}>
      {still ? <img src={moodWave} alt="The factory mascot waves hello" />
        : <video src={waveVideo} poster={moodWave} autoPlay loop muted playsInline aria-label="The factory mascot waves hello" />}
      <p>{children}</p>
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

function Lines({ added, removed }: { added: number; removed: number }) {
  return <><span className="plus">+{added}</span> <span className="minus">−{removed}</span></>;
}

/** How big the change is: production code first, then the tests. */
function DiffSize({ changes }: { changes: { production?: Size; tests?: Size } }) {
  const { production: p, tests: t } = changes;
  if (!p || !t) return null;
  return (
    <span className="diffsize" data-testid="diff-size" title="Production code: files and lines added and removed. Tests: lines added and removed in test files.">
      <b>{p.files} {p.files === 1 ? "file" : "files"}</b> <Lines added={p.added} removed={p.removed} />
      {" "}<b>Tests</b> <Lines added={t.added} removed={t.removed} />
    </span>
  );
}

/** How long the ticket is in its step, and how long ago the plan was approved. */
function Timers({ p }: { p: { stepSince?: string | null; planApprovedAt?: string | null } }) {
  if (!p.stepSince && !p.planApprovedAt) return null;
  return (
    <div className="timers muted" data-testid="timers">
      {p.stepSince && <span title="Time in the current step">⏱ {ago(p.stepSince)} in this step</span>}
      {p.stepSince && p.planApprovedAt && " · "}
      {p.planApprovedAt && <span title="Time since the plan was approved">{ago(p.planApprovedAt)} since the plan was approved</span>}
    </div>
  );
}

/** A wrench: shown while a ticket is being fixed because a test, a check or a review sent it back.
 *  Icon: "wrench" from Lucide (https://lucide.dev), ISC licence, see THIRD-PARTY-NOTICES.md. */
function Wrench({ title = "Being fixed: a test, a check or a review sent this ticket back" }: { title?: string }) {
  return (
    <svg className="wrench" data-testid="fixing" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" role="img" aria-label={title}>
      <title>{title}</title>
      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.106-3.105c.32-.322.863-.22.983.218a6 6 0 0 1-8.259 7.057l-7.91 7.91a1 1 0 0 1-2.999-3l7.91-7.91a6 6 0 0 1 7.057-8.259c.438.12.54.662.219.984z" />
    </svg>
  );
}

type TestRun = { startedAt: string; kind: string; estimateSeconds: number | null };

/** How far the running tests are, from earlier runs of the same kind: 0..1, or null without an estimate. Never quite full while running. */
function testShare(t: TestRun): number | null {
  if (!t.estimateSeconds) return null;
  return Math.min(0.97, Math.max(0, (Date.now() - Date.parse(t.startedAt)) / 1000 / t.estimateSeconds));
}

function testEta(t: TestRun): string {
  const mins = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s / 60))} min` : `${Math.round(s / 60)} min`);
  if (!t.estimateSeconds) return "Tests running: the first run of this kind, so no estimate yet";
  const left = t.estimateSeconds - (Date.now() - Date.parse(t.startedAt)) / 1000;
  return left > 30 ? `Tests running: about ${mins(left)} left` : `Tests running: taking longer than usual (usually ${mins(t.estimateSeconds)})`;
}

function StepBox({ st, tests }: { st: Step; tests?: TestRun }) {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  const share = tests ? testShare(tests) : null;
  const [label, tone] = VERDICT[st.state] ?? [st.state, "wait"];
  const detail = st.state === "skipped" ? st.reason : st.state === "succeeded" && st.attempts > 1 ? `after ${st.attempts} attempts`
    : st.state === "running" ? `attempt ${st.attempts}` : null;
  return (
    <span className={`segwrap ${tests ? "testing" : ""}`}
      onMouseEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setAt({ x: r.left + r.width / 2, y: r.bottom }); }}
      onMouseLeave={() => setAt(null)}>
      <span className={`seg ${st.state}`}>
        {tests && <span className={`segfill ${share == null ? "unknown" : ""}`} style={share == null ? undefined : { width: `${share * 100}%` }} />}
      </span>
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
  ["Plan", ["plan", "plan-approval", "plan-loop", "overlap-check"]],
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

// A ticket never moves back on the board: its column is the furthest phase it has reached. A fix round after the pull request is open
// (a review remark, a red build, a merge conflict) runs the implement step again, but the card stays where it was and says what it fixes.
function columnOf(steps: Step[], at: string): string {
  const names = PHASES.map(([n]) => n);
  const reached = [at, ...steps.filter((s) => s.attempts > 0).map((s) => s.id)].filter(Boolean).map((id) => names.indexOf(phaseOf(steps, id)));
  return names[Math.max(0, ...reached)];
}

/** What the ticket did so far, newest first: when, what (in plain words), how it ended and how long it took. */
function History({ items }: { items: HistoryItem[] }) {
  if (items.length === 0) return <div className="muted">Nothing has happened yet.</div>;
  const time = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const day = (iso: string) => new Date(iso).toLocaleDateString();
  const took = (h: HistoryItem) => {
    const s = ((h.endedAt ? Date.parse(h.endedAt) : Date.now()) - Date.parse(h.at)) / 1000;
    return s < 60 ? "<1 min" : s < 3600 ? `${Math.round(s / 60)} min` : `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
  };
  return (
    <ol className="history" data-testid="history">
      {[...items].reverse().map((h, i, all) => (
        <li key={i} className={h.state}>
          <span className="htime" title={day(h.at)}>{time(h.at)}{i + 1 < all.length && day(all[i + 1].at) !== day(h.at) ? ` (${day(h.at)})` : ""}</span>
          <span className="hwhat">{h.what}</span>
          <span className="hresult">{h.result} · {took(h)}</span>
        </li>
      ))}
    </ol>
  );
}

function Ticket({ r }: { r: RunSummary }) {
  const name = `${r.ticketKey || r.ticket}${r.ticketTitle ? `: ${r.ticketTitle}` : ""}`;
  return r.ticketUrl
    ? <a className="ticketlink" href={r.ticketUrl} target="_blank" rel="noopener noreferrer" title="Open the ticket">{name}</a>
    : <>{name}</>;
}

function Issues() {
  // Loaded when the tab opens; the Refresh button reads the tracker again, so Jira is not polled.
  const [issues, setIssues] = useState<Issue[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloading, setReloading] = useState(false);
  const refresh = useCallback(async (fromTracker = false) => {
    if (fromTracker) setReloading(true);
    try { setIssues(await getIssues(fromTracker)); setError(null); }
    catch (e) { setError((e as Error).message); }
    setReloading(false);
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [debtOpen, setDebtOpen] = useState(false);
  const [idea, setIdea] = useState("");
  const scout = async (own?: string) => {
    setBusy("scout"); setMsg(null);
    try {
      await scoutTechDebt(own);
      setMsg(own
        ? "The AI is writing a ticket from your description. If it needs to know more, its questions arrive in your Inbox. The draft arrives there too, for approval. Nothing is created until you approve it."
        : "Scanning the code base for tech debt. This takes a few minutes; the drafted ticket will appear in your Inbox for approval. Nothing is created until you approve it.");
      setDebtOpen(false); setIdea("");
    }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null);
  };
  if (error) return <p className="error">Cannot load tickets: {error}</p>;
  if (!issues) return <p className="muted">Loading…</p>;
  const shown = issues.filter((i) => `${i.key} ${i.title} ${i.status ?? ""} ${i.labels.map((l) => l.name).join(" ")}`.toLowerCase().includes(q.toLowerCase()));
  const withStatus = issues.some((i) => i.status);
  // The main list first, then each extra backlog (project.json "backlogs") in the order the server sends them.
  const groups = ["", ...Array.from(new Set(issues.map((i) => i.group ?? "").filter(Boolean)))];
  const pick = async (i: Issue) => {
    setBusy(i.id); setMsg(null);
    try { const r = await pickIssue(i.id); setMsg(`Picked up ${i.key}: Run ${r.runId} is queued. Watch it on the Board; questions arrive in the Inbox.`); }
    catch (e) { setMsg((e as Error).message); }
    setBusy(null); refresh();
  };
  return (
    <div>
      <div className="toolbar">
        <input className="filter" placeholder="Filter by key, title, status or label" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="secondary" disabled={reloading} onClick={() => refresh(true)} data-testid="issues-refresh" title="Read the tickets from the tracker again">
          {reloading ? "Refreshing…" : "Refresh"}</button>
        <button disabled={busy === "scout"} onClick={() => setDebtOpen((o) => !o)} data-testid="scout-debt" title="Draft a tech-debt ticket for you to approve">
          {busy === "scout" ? "Starting…" : "Create tech debt issue"}</button>
      </div>
      {debtOpen && (
        <div className="card debtchoice" data-testid="debt-choice">
          <div>
            <button disabled={busy === "scout"} onClick={() => scout()} data-testid="debt-ai">Let the AI find one</button>
            <span className="muted"> The AI reads the code base, finds one small piece of tech debt and drafts the ticket.</span>
          </div>
          <div>
            <b>Or describe it yourself.</b> <span className="muted">Write what bothers you, in your own words. The AI finds it in the code, asks you a few
              questions only if it must, and writes the ticket.</span>
            <textarea rows={4} value={idea} onChange={(e) => setIdea(e.target.value)} data-testid="debt-idea"
              placeholder="For example: the date checks in the contracts code are copied in three places." />
            <button disabled={busy === "scout" || !idea.trim()} onClick={() => scout(idea)} data-testid="debt-own">Write the ticket</button>
          </div>
        </div>
      )}
      {msg && <p className="notice" data-testid="issues-msg">{msg}</p>}
      {groups.map((g) => {
        const rows = shown.filter((i) => (i.group ?? "") === g);
        return (
          <section key={g} data-testid={g ? "issue-backlog" : "issue-main"}>
            {g && <h3 className="backlog-title">{g}</h3>}
            <table>
              <thead><tr><th>Key</th><th>Ticket</th>{withStatus && <th>Status</th>}<th>Labels</th><th>Factory</th><th></th></tr></thead>
              <tbody>
                {rows.map((i) => (
                  <tr key={i.id} className={i.held ? "held" : ""} data-testid="issue-row">
                    <td><a className="ticketlink" href={i.url} target="_blank" rel="noopener noreferrer">{i.key}</a></td>
                    <td><a className="ticketlink" href={i.url} target="_blank" rel="noopener noreferrer" title="Open the ticket">{i.title}</a>{i.type && <span className="muted"> ({i.type})</span>}</td>
                    {withStatus && <td>{i.status}</td>}
                    <td>{i.labels.map((l) => <span key={l.name} className="label" style={{ borderColor: `#${l.color}`, background: `#${l.color}33` }}>{l.name}</span>)}</td>
                    <td>{i.run ? <StatusPill status={i.run.status} /> : i.held ? <span className="muted">on hold</span> : <span className="muted">not started</span>}</td>
                    <td>{!i.run && !i.held && <button disabled={busy === i.id} onClick={() => pick(i)} data-testid={`pick-${i.number ?? i.id}`}>
                      {busy === i.id ? "Picking up…" : i.runs.length ? "Pick up again" : "Pick up"}</button>}</td>
                  </tr>
                ))}
                {rows.length === 0 && <tr><td colSpan={withStatus ? 6 : 5} className="muted">{g ? "No open tickets in this backlog match." : "No pickable tickets match."}</td></tr>}
              </tbody>
            </table>
          </section>
        );
      })}
    </div>
  );
}

/** Runs that reached Done while the board was open get fireworks for a few seconds; nothing fires on the first load. */
function useJustDone(runs: RunSummary[] | null): Set<string> {
  const seen = useRef<Map<string, string> | null>(null);
  const [party, setParty] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (!runs) return;
    const before = seen.current;
    seen.current = new Map(runs.map((r) => [r.ticket + r.runId, r.status]));
    if (!before) return;
    const fresh = runs.map((r) => r.ticket + r.runId).filter((k) => seen.current!.get(k) === "succeeded" && before.has(k) && before.get(k) !== "succeeded");
    if (fresh.length === 0) return;
    setParty((p) => new Set([...p, ...fresh]));
    // not cleared when the next poll re-runs this effect (every 1.5 s): the party must end on its own
    setTimeout(() => setParty((p) => new Set([...p].filter((k) => !fresh.includes(k)))), 2600);
  }, [runs]);
  return party;
}

const SPARK_COLORS = ["#facf17", "#3ecf8e", "#f97066", "#53b1fd"];

/** Three small bursts around a card: top left, top right, bottom middle. */
function Fireworks() {
  const bursts: [string, string, number][] = [["8%", "10%", 0], ["92%", "6%", 0.35], ["50%", "96%", 0.7]];
  return (
    <span className="fireworks" aria-hidden="true" data-testid="fireworks">
      {bursts.map(([left, top, delay], b) => (
        <span key={b} className="burst" style={{ left, top }}>
          {Array.from({ length: 10 }, (_, i) => (
            <span key={i} className="spark" style={{ ["--a" as string]: `${i * 36 + b * 12}deg`, ["--d" as string]: `${delay}s`,
              ["--c" as string]: SPARK_COLORS[(i + b) % SPARK_COLORS.length] }} />
          ))}
        </span>
      ))}
    </span>
  );
}

function Board() {
  const [runs, error] = usePoll<RunSummary[]>(getRuns, 1500);
  const party = useJustDone(runs ?? null);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [retrying, setRetrying] = useState<Record<string, string>>({});
  const [confirmStop, setConfirmStop] = useState<string | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const act = async (r: RunSummary, what: "stop" | "resume") => {
    const k = r.ticket + r.runId;
    setNote((m) => ({ ...m, [k]: what === "stop" ? "Stopping…" : "Continuing…" }));
    setConfirmStop(null);
    try { await (what === "stop" ? stopRun : resumeRun)(r.ticket, r.runId); setNote((m) => ({ ...m, [k]: what === "stop" ? "Stopped." : "Queued: it continues from the failed step." })); }
    catch (e) { setNote((m) => ({ ...m, [k]: `Could not ${what}: ${e instanceof Error ? e.message : e}` })); }
  };
  const retry = async (r: RunSummary) => {
    const k = r.ticket + r.runId;
    setRetrying((m) => ({ ...m, [k]: "Starting…" }));
    try { await pickIssue(r.ticket); setRetrying((m) => ({ ...m, [k]: "A new Run is queued." })); }
    catch (e) { setRetrying((m) => ({ ...m, [k]: `Could not retry: ${e instanceof Error ? e.message : e}` })); }
  };
  const toggle = (k: string) => setOpen((o) => { const n = new Set(o); if (!n.delete(k)) n.add(k); return n; });
  if (error) return <p className="error">Cannot load runs: {error}</p>;
  if (!runs) return <p className="muted">Loading…</p>;
  const finished = (r: RunSummary) => ["succeeded", "aborted"].includes(r.status);
  const stopped = (r: RunSummary) => ["failed", "cancelled"].includes(r.status);
  // The board shows the latest Run of each ticket; older Runs stay in the Runs tab.
  const latest = runs.filter((r) => runs.every((o) => o.ticket !== r.ticket || o.runId <= r.runId));
  const cols: [string, RunSummary[]][] = [...PHASES.map(([n]) => n), "Stopped", "Done"].map((name) => [name, latest.filter((r) => {
    if (!r.progress) return false;
    if (stopped(r)) return name === "Stopped";
    if (finished(r)) return name === "Done";
    return name === columnOf(r.progress.steps, r.progress.at ?? r.progress.steps.find((s) => s.state !== "succeeded" && s.state !== "skipped")?.id ?? "")
  })]);
  if (latest.length === 0) return (
    <Welcome><b>Nothing on the board yet.</b> Pick a ticket on the Issues tab and the factory starts working on it. You will see it move from column to column here.</Welcome>
  );
  return (
    <div className="board" data-testid="board">
      {cols.map(([name, list]) => (
        <section key={name} className="col">
          <h3>{name} <span className="count">{list.length}</span></h3>
          {list.map((r) => {
            const p = r.progress!;
            const node = p.steps.find((s) => s.id === p.at);
            const key = r.ticket + r.runId;
            const isOpen = open.has(key);
            return (
              <article key={key + name} className={`bcard ${r.status} ${isOpen ? "open" : ""} ${party.has(key) ? "celebrate" : ""}`} data-testid="board-card"
                role="button" tabIndex={0} title={isOpen ? "Click to hide the ticket's history" : "Click to see what the ticket did so far"}
                onClick={() => toggle(key)}
                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(key); } }}>
                {party.has(key) && <Fireworks />}
                <header><Mascot r={r} /><b onClick={(e) => e.stopPropagation()}><Ticket r={r} /></b><span>{p.fixing && <Wrench />} <StatusPill status={r.status} /></span></header>
                {(p.doing || node) && !finished(r) && !stopped(r) && <div className="bnode" data-testid="doing">{p.doing ?? (node!.title && node!.title !== node!.id ? node!.title : node!.id)}</div>}
                {!finished(r) && !stopped(r) && <Timers p={p} />}
                {r.status === "waiting_gate" && (p.at === "merge-approval" ? <MergeLine a={r.approval} /> : <div className="needs">Waiting for you</div>)}
                {stopped(r) && (
                  <div className="stoppedline" onClick={(e) => e.stopPropagation()}>
                    <span>Nothing is running.</span>
                    <button disabled={!!note[key]} onClick={() => act(r, "resume")} data-testid="resume"
                      title="Run the step that failed again, and carry on from there. Good for a flaky test or a crashed agent.">Retry failed step</button>
                    {/^gh-\d+$/.test(r.ticket) && <button className="secondary" disabled={!!retrying[key]} onClick={() => retry(r)} data-testid="retry"
                      title="Throw this Run away and start a new one from the beginning.">Start over</button>}
                    {(note[key] || retrying[key]) && <small className="muted">{note[key] || retrying[key]}</small>}
                  </div>
                )}
                <div className="phasebar">{p.steps.map((st) => <StepBox key={st.id} st={st} tests={st.state === "running" ? p.current?.tests : undefined} />)}</div>
                {p.current?.tests && !finished(r) && !stopped(r) && <div className="testeta muted" data-testid="test-eta">{testEta(p.current.tests)}</div>}
                {!stopped(r) && !finished(r) && (
                  <div className="stoprow" onClick={(e) => e.stopPropagation()}>
                    {confirmStop === key ? (
                      <div className="confirm" role="alertdialog" aria-label="Confirm stop">
                        <span>Stop this ticket? The work so far is kept. You can continue it later.</span>
                        <button className="danger" onClick={() => act(r, "stop")} data-testid="stop-yes">Yes, stop</button>
                        <button className="secondary" onClick={() => setConfirmStop(null)} data-testid="stop-no">No</button>
                      </div>
                    ) : note[key] ? <small className="muted">{note[key]}</small>
                      : <button className="stopbtn" onClick={() => setConfirmStop(key)} data-testid="stop" title="Stop working on this ticket">■ Stop</button>}
                  </div>
                )}
                {isOpen && (
                  <div className="bdetails" data-testid="board-details" onClick={(e) => e.stopPropagation()}>
                    {r.status === "failed" && <div>The factory gave up: {r.reason || "unknown reason"}. Nothing is expected from you. Retry starts a fresh Run for the same issue; if it fails the same way again, the issue or the setup needs a look.</div>}
                    {r.status === "cancelled" && <div>This Run was cancelled on purpose{r.reason ? `: ${r.reason}` : ""}. Nothing is expected from you. Use Retry if you still want this issue built.</div>}
                    <History items={r.history ?? []} />
                  </div>
                )}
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

function SettingsPage() {
  const [s, error, refresh] = usePoll(getSettings, 3000);
  const [msg, setMsg] = useState<string | null>(null);
  if (error) return <p className="error">Cannot load the settings: {error}</p>;
  if (!s) return <p className="muted">Loading…</p>;
  const change = async (n: number) => {
    if (!Number.isInteger(n) || n < 1 || n > s.limit) return;
    try { await setMaxWorkers(n); setMsg("Saved."); refresh(); } catch (e) { setMsg(`Could not save: ${e instanceof Error ? e.message : e}`); }
  };
  return (
    <div className="card settings">
      <label className="field">
        <span>Tickets worked on at the same time</span>
        <input type="number" min={1} max={s.limit} value={s.maxWorkers} data-testid="max-workers" onChange={(e) => change(Number(e.target.value))} />
      </label>
      <p className="muted">Right now {s.working} working, {s.queued} waiting for a free place. Each extra ticket uses AI budget and computer power at the same time.
        Lowering the number never stops a ticket that is already working; it only holds back new ones. Allowed: 1 to {s.limit}. The choice is remembered.</p>
      <label className="field check">
        <input type="checkbox" checked={s.autoMerge} data-testid="auto-merge"
          onChange={async (e) => { try { await setAutoMerge(e.target.checked); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Merge pull requests without asking me</span>
      </label>
      <p className="muted">Off by default. When on, the factory merges a pull request by itself only if the tests, the guard and the review passed,
        the checks on GitHub are green, GitHub says it merges cleanly onto the exact commit that was reviewed, and no CI, credential or build file
        was changed. Anything else still waits for you in the Inbox.</p>
      <label className="field check">
        <input type="checkbox" checked={s.waitOnOverlap} data-testid="wait-on-overlap"
          onChange={async (e) => { try { await setWaitOnOverlap(e.target.checked); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Make a ticket wait while an earlier ticket changes the same files</span>
      </label>
      <p className="muted">Off by default. When on, after you approve a plan the ticket pauses (it shows why) until the earlier ticket that touches the same files is
        finished, then carries on from the fresh main branch. This avoids most merge conflicts. Waiting tickets use no AI budget.</p>
      <h3>Tests</h3>
      <label className="field check">
        <input type="checkbox" checked={s.runModuleTests} data-testid="run-module-tests"
          onChange={async (e) => { try { await setTestScope({ runModuleTests: e.target.checked }); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Run the tests of the touched modules</span>
      </label>
      <label className="field check">
        <input type="checkbox" checked={s.runFullTestSuite} data-testid="run-full-test-suite"
          onChange={async (e) => { try { await setTestScope({ runFullTestSuite: e.target.checked }); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Run the full test suite</span>
      </label>
      <p className="muted">Both off by default: the factory and its agents run only the tests that the ticket adds or changes, because the checks on
        the pull request run all tests anyway, and a failure there goes back to the agent. The first switch also runs every test of each application
        module (Spring Modulith) that the ticket changes. The second runs all tests, as before. A change counts from the next test run.</p>
      <h3>The ticket{s.tracker === "jira" ? " in Jira" : s.tracker === "github" ? " on GitHub" : ""}</h3>
      <label className="field check">
        <input type="checkbox" checked={s.updateTicketComments} data-testid="update-ticket-comments"
          onChange={async (e) => { try { await setTicketUpdates({ updateTicketComments: e.target.checked }); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Update ticket comments</span>
      </label>
      <p className="muted">Off by default. When on, the factory posts one comment per Run on the ticket, with the pull request and a table of the
        acceptance criteria and the tests that prove them, and keeps it up to date. When off, nothing is posted: the comment it would have posted is
        kept with the Run's evidence, so you can show it to the team first.</p>
      <label className="field check">
        <input type="checkbox" checked={s.updateTicketStatus} data-testid="update-ticket-status"
          onChange={async (e) => { try { await setTicketUpdates({ updateTicketStatus: e.target.checked }); setMsg("Saved."); refresh(); } catch (er) { setMsg(`Could not save: ${er instanceof Error ? er.message : er}`); } }} />
        <span>Update ticket status</span>
      </label>
      <p className="muted">Off by default. When on, a ticket you pick up moves to its working status, and to its review status when the pull request
        opens. Pull requests are never merged by this switch.</p>
      {msg && <small className="muted" data-testid="settings-msg">{msg}</small>}
    </div>
  );
}

function Glossary({ focus }: { focus: string | null }) {
  const [entries, error] = usePoll(getGlossary, 30000);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    if (focus && entries) document.getElementById(`term-${focus}`)?.scrollIntoView({ block: "center" });
  }, [focus, entries]);
  if (error) return <p className="error">Cannot load the glossary: {error}</p>;
  if (!entries) return <p className="muted">Loading…</p>;
  const q = filter.trim().toLowerCase();
  const sorted = [...entries].sort((a, b) => a.term.localeCompare(b.term, undefined, { sensitivity: "base" }) || a.context.localeCompare(b.context));
  const shown = sorted.filter((e) => !q || [e.term, e.definition, e.context, ...e.avoid].some((t) => t.toLowerCase().includes(q)));
  return (
    <>
      <input className="filter" type="search" placeholder={`Filter ${entries.length} words`} value={filter} data-testid="glossary-filter"
        onChange={(e) => setFilter(e.target.value)} />
      {shown.length === 0 && <p className="muted">No word matches “{filter}”.</p>}
      <dl className="glossary">
        {shown.map((e) => (
          <div key={e.slug} id={`term-${e.slug}`} className={`entry ${e.slug === focus ? "focus" : ""}`} data-testid="glossary-entry">
            <dt><a href={`#/glossary/${e.slug}`}>{e.term}</a>{e.context && <small className="ctx">{e.context}</small>}</dt>
            <dd>{e.definition}{e.avoid.length > 0 && <span className="muted"> Do not say: {e.avoid.join(", ")}.</span>}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

export function App() {
  const [tab, setTab] = useState<"inbox" | "runs" | "board" | "issues" | "glossary" | "settings">(() => (location.hash.startsWith("#/glossary") ? "glossary" : "inbox"));
  const [focus, setFocus] = useState<string | null>(() => location.hash.split("/")[2] ?? null);
  useEffect(() => {
    const on = () => { if (location.hash.startsWith("#/glossary")) { setTab("glossary"); setFocus(location.hash.split("/")[2] ?? null); } };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const [inbox] = usePoll(getInbox, 3000);
  const [allRuns] = usePoll<RunSummary[]>(getRuns, 4000);
  const working = (allRuns ?? []).filter((r) => isWorking(r.status)).length;
  return (
    <main className={tab === "board" ? "wide" : undefined}>
      <h1 className="brand"><span className="logostack" role="img" aria-label="Sweet Mustard"><img src={logoTop} alt="" className="logo-top" /><img src={logoBottom} alt="" className="logo-bottom" /></span><span>Factory</span>
        <button className={`gear ${tab === "settings" ? "active" : ""}`} onClick={() => setTab(tab === "settings" ? "inbox" : "settings")} title="Settings" aria-label="Settings" data-testid="open-settings">
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></svg>
        </button></h1>
      <nav>
        <button className={tab === "inbox" ? "active" : ""} onClick={() => setTab("inbox")} data-testid="tab-inbox">
          Inbox<span className="navslot badgeslot">{inbox && inbox.length > 0 ? <span className="badge" data-testid="inbox-count">{inbox.length}</span> : null}</span>
        </button>
        <button className={tab === "runs" ? "active" : ""} onClick={() => setTab("runs")} data-testid="tab-runs">Runs<span className="navslot">{working > 0 && <Spinner title={`${working} running`} />}</span></button>
        <button className={tab === "board" ? "active" : ""} onClick={() => setTab("board")} data-testid="tab-board">Board<span className="navslot">{working > 0 && <Spinner title={`${working} running`} />}</span></button>
        <button className={tab === "issues" ? "active" : ""} onClick={() => setTab("issues")} data-testid="tab-issues">Pick up ticket</button>
        <button className={tab === "glossary" ? "active" : ""} onClick={() => { setTab("glossary"); setFocus(null); history.replaceState(null, "", "#/glossary"); }} data-testid="tab-glossary">Glossary</button>
      </nav>
      <div className={tab === "board" || tab === "issues" ? "" : "narrow"}>
      {tab === "settings" ? <SettingsPage /> : tab === "glossary" ? <Glossary focus={focus} /> : tab === "inbox" ? <Inbox /> : tab === "board" ? <Board /> : tab === "issues" ? <Issues /> : <Runs />}
      </div>
    </main>
  );
}
