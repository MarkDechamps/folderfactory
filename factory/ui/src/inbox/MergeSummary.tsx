import { InboxItem } from "../api";
import { Inline } from "../text/Inline";
import { Clamp } from "../text/Prose";
import { ID_RE } from "../text/Value";
import { names } from "../ui/approval";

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
export function MergeSummary({ item }: { item: InboxItem }) {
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
