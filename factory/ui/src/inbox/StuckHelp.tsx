import { InboxItem } from "../api";
import { Inline } from "../text/Inline";

type Outputs = Record<string, Record<string, unknown>>;
type Problem = { check: string; reason: string };

// Which checks can send a Run to each "stuck" card, with the words a person reads for them.
const CHECKS: Record<string, Record<string, string>> = {
  "escalate-red": { "test-review": "Check the tests", "red-check": "The tests must fail first" },
  escalate: { review: "Code review", guard: "Guard", verify: "Tests" },
};

function failure(last: Outputs, check: string): string | null {
  const o = last[check] as { verdict?: string; reason?: string } | undefined;
  return o && o.verdict && o.verdict !== "pass" && typeof o.reason === "string" && o.reason.trim() ? o.reason.trim() : null;
}

/** The tests card: "Check the tests" runs before the red check, so a failed red check is newer than a passed test review.
 *  When both failed, the Inbox item does not say which came last, so both are shown. */
function testProblems(last: Outputs): Problem[] {
  const names = CHECKS["escalate-red"];
  const review = failure(last, "test-review");
  const red = failure(last, "red-check");
  return [review && { check: names["test-review"], reason: review }, red && { check: names["red-check"], reason: red }].filter(Boolean) as Problem[];
}

// A "stuck" card must say what happened, what the last problem was and what each button does.
function lastProblems(node: string, last: Outputs): Problem[] {
  if (node === "escalate-red") return testProblems(last);
  for (const [check, label] of Object.entries(CHECKS.escalate)) {
    const reason = failure(last, check);
    if (reason) return [{ check: label, reason }];
  }
  return [];
}

export function StuckHelp({ item }: { item: InboxItem }) {
  const red = item.node === "escalate-red";
  const problems = lastProblems(item.node, item.context?.lastOutputs ?? {});
  return (
    <div className="stuck" data-testid="stuck-help">
      <h4>What happened</h4>
      <p>{red
        ? "Before it builds anything, the factory checks the new tests twice: an AI reviews the tests (\"Check the tests\"), then every new test must fail first, which proves it really checks something. These checks kept saying no, so the factory stopped and asks you."
        : "The factory built the change, but the tests, the guard or the review kept finding problems. After three tries it stopped and asks you."}</p>
      {problems.length === 1 && <p data-testid="last-problem"><b>The last problem it reported</b> ({problems[0].check}): <Inline text={problems[0].reason} /></p>}
      {problems.length > 1 && (
        <div data-testid="last-problem"><b>The last problems it reported:</b>
          <ul>{problems.map((p) => <li key={p.check}><b>{p.check}:</b> <Inline text={p.reason} /></li>)}</ul></div>
      )}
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
