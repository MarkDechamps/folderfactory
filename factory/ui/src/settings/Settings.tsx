import { useState } from "react";
import { setAutoCleanup, setAutoDeleteHandled, setAutoMerge, setCostCaps, setMaxWorkers, setModels, setTestScope, setTicketUpdates, setWaitOnOverlap } from "../api";
import { settingsPoller, usePolled } from "../poll";
import { ExtraRepos } from "./ExtraRepos";

// One AI step per row: its setting key, its name and what it does. "" is the CLI's own default model.
const MODEL_CHOICES = [["claude-haiku-5-5", "Haiku 5.5"], ["claude-sonnet-5-5", "Sonnet 5.5"], ["claude-opus-5-5", "Opus 5.5"], ["", "CLI default"]];
const MODEL_STEPS = [
  ["modelGrill", "Grill", "Asks you the questions that make the ticket clear."],
  ["modelPlan", "Plan", "Writes the plan and the acceptance criteria."],
  ["modelTestFirst", "Test first", "Writes the tests that must fail before the change."],
  ["modelTestReview", "Test review", "Checks that those tests prove the criteria."],
  ["modelImplement", "Implement", "Writes the code that makes the tests pass."],
  ["modelJudge", "Judge", "Decides what to do when a check keeps failing."],
  ["modelReview", "Review", "Reads the whole branch the first time."],
  ["modelReReview", "Re-review", "Reads it again after a fix round."],
  ["modelAnswers", "Answers", "Explains and answers your questions in the Inbox."],
];

export function SettingsPage() {
  const [s, error, refresh] = usePolled(settingsPoller, 3000);
  const [msg, setMsg] = useState<string | null>(null);
  if (error) return <p className="error">Cannot load the settings: {error}</p>;
  if (!s) return <p className="muted">Loading…</p>;
  // Every change: save it, say so, and read the settings again.
  const save = async (write: () => Promise<unknown>) => {
    try { await write(); setMsg("Saved."); refresh(); } catch (e) { setMsg(`Could not save: ${e instanceof Error ? e.message : e}`); }
  };
  const change = (n: number) => { if (Number.isInteger(n) && n >= 1 && n <= s.limit) void save(() => setMaxWorkers(n)); };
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
          onChange={(e) => save(() => setAutoMerge(e.target.checked))} />
        <span>Merge pull requests without asking me</span>
      </label>
      <p className="muted">Off by default. When on, the factory merges a pull request by itself only if the tests, the guard and the review passed,
        the checks on GitHub are green, GitHub says it merges cleanly onto the exact commit that was reviewed, and no CI, credential or build file
        was changed. Anything else still waits for you in the Inbox.</p>
      <label className="field check">
        <input type="checkbox" checked={s.waitOnOverlap} data-testid="wait-on-overlap"
          onChange={(e) => save(() => setWaitOnOverlap(e.target.checked))} />
        <span>Make a ticket wait while an earlier ticket changes the same files</span>
      </label>
      <p className="muted">Off by default. When on, after you approve a plan the ticket pauses (it shows why) until the earlier ticket that touches the same files is
        finished, then carries on from the fresh main branch. This avoids most merge conflicts. Waiting tickets use no AI budget.</p>
      <h3>AI cost</h3>
      <label className="field">
        <span>Pause a ticket and ask me when its AI work has cost ($)</span>
        <input type="number" min={0} step={1} key={`run-${s.runCostCapUsd}`} defaultValue={s.runCostCapUsd ?? 5} data-testid="run-cost-cap"
          onBlur={(e) => { const n = Number(e.target.value); if (n >= 0 && n !== s.runCostCapUsd) void save(() => setCostCaps({ runCostCapUsd: n })); }} />
      </label>
      <label className="field">
        <span>Pause tickets and ask me when today's AI work has cost ($)</span>
        <input type="number" min={0} step={1} key={`day-${s.dailyCostCapUsd}`} defaultValue={s.dailyCostCapUsd ?? 20} data-testid="daily-cost-cap"
          onBlur={(e) => { const n = Number(e.target.value); if (n >= 0 && n !== s.dailyCostCapUsd) void save(() => setCostCaps({ dailyCostCapUsd: n })); }} />
      </label>
      <p className="muted">$5 per ticket and $20 per day by default; 0 switches a cap off. Before each AI step the factory adds up what the ticket
        (and every ticket today, UTC) has cost. At the cap it pauses the ticket, the board says so, and the Inbox asks you: go on (the cap counts
        again from there) or stop the ticket. A step that is already working is never cut off.</p>
      <h3>Models</h3>
      {MODEL_STEPS.map(([key, name, hint]) => (
        <label className="field" key={key}>
          <span>{name}: {hint}</span>
          <select value={s.models?.[key] ?? ""} data-testid={`model-${key}`} onChange={(e) => save(() => setModels({ [key]: e.target.value }))}>
            {MODEL_CHOICES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>
      ))}
      <p className="muted">A cheaper model costs less; a stronger one catches more. The choice replaces the model the flow names for that step and counts
        from the step's next start. "CLI default" lets Claude Code choose (the flow's own model, when it names one, is used instead).</p>
      <h3>Tests</h3>
      <label className="field check">
        <input type="checkbox" checked={s.runModuleTests} data-testid="run-module-tests"
          onChange={(e) => save(() => setTestScope({ runModuleTests: e.target.checked }))} />
        <span>Run the tests of the touched modules</span>
      </label>
      <label className="field check">
        <input type="checkbox" checked={s.runFullTestSuite} data-testid="run-full-test-suite"
          onChange={(e) => save(() => setTestScope({ runFullTestSuite: e.target.checked }))} />
        <span>Run the full test suite</span>
      </label>
      <p className="muted">Both off by default: the factory and its agents run only the tests that the ticket adds or changes, because the checks on
        the pull request run all tests anyway, and a failure there goes back to the agent. The first switch also runs every test of each application
        module (Spring Modulith) that the ticket changes. The second runs all tests, as before. A change counts from the next test run.</p>
      <h3>Other repositories</h3>
      <ExtraRepos repos={s.extraRepos ?? []} save={save} />
      <p className="muted">Empty by default. Every new ticket gets a fresh copy of each repository here, as it is on its main branch at
        pick-up, so the AI can read how the code there works. It can only read them: the ticket still changes only its own repository. The
        factory fetches them with its own GitHub access. A change counts from the next ticket that is picked up.</p>
            <h3>The ticket{s.tracker === "jira" ? " in Jira" : s.tracker === "github" ? " on GitHub" : ""}</h3>
      <label className="field check">
        <input type="checkbox" checked={s.updateTicketComments} data-testid="update-ticket-comments"
          onChange={(e) => save(() => setTicketUpdates({ updateTicketComments: e.target.checked }))} />
        <span>Update ticket comments</span>
      </label>
      <p className="muted">Off by default. When on, the factory posts one comment per Run on the ticket, with the pull request and a table of the
        acceptance criteria and the tests that prove them, and keeps it up to date. When off, nothing is posted: the comment it would have posted is
        kept with the Run's evidence, so you can show it to the team first.</p>
      <label className="field check">
        <input type="checkbox" checked={s.assignOnPickup} data-testid="assign-on-pickup"
          onChange={(e) => save(() => setTicketUpdates({ assignOnPickup: e.target.checked }))} />
        <span>{s.tracker === "github" ? "On pick-up, assign the issue to me"
          : `On pick-up, assign the ticket to me and move it to “${s.startedStatus ?? "In Progress"}”`}</span>
      </label>
      <p className="muted">On by default. "Me" is the account whose credentials the factory uses. If the ticket cannot be assigned or moved, the
        ticket is still picked up and you see a warning.</p>
      <label className="field check">
        <input type="checkbox" checked={s.updateTicketStatus} data-testid="update-ticket-status"
          onChange={(e) => save(() => setTicketUpdates({ updateTicketStatus: e.target.checked }))} />
        <span>Update ticket status</span>
      </label>
      <p className="muted">Off by default. When on, a ticket moves to its review status when the pull request opens. The move at pick-up has
        its own switch above. Pull requests are never merged by this switch.</p>
      <h3>The Inbox</h3>
      <label className="field check">
        <input type="checkbox" checked={!!s.autoDeleteHandled} data-testid="auto-delete-handled"
          onChange={(e) => save(() => setAutoDeleteHandled({ autoDeleteHandled: e.target.checked }))} />
        <span>Automatically delete handled items older than</span>
        <input type="number" min={1} max={520} value={s.autoDeleteHandledWeeks ?? 4} data-testid="auto-delete-handled-weeks"
          aria-label="Number of weeks" className="weeks"
          onChange={(e) => { const n = Number(e.target.value); if (Number.isInteger(n) && n >= 1 && n <= 520) void save(() => setAutoDeleteHandled({ autoDeleteHandledWeeks: n })); }} />
        <span>weeks</span>
      </label>
      <p className="muted">Off by default. When on, answered questions and decisions older than this disappear from the Inbox's Handled list.
        Only the list changes: the tickets, their runs and their history stay as they are.</p>
      <h3>Clean up</h3>
      <label className="field check">
        <input type="checkbox" checked={!!s.autoCleanupDone} data-testid="auto-cleanup-done"
          onChange={(e) => save(() => setAutoCleanup({ autoCleanupDone: e.target.checked }))} />
        <span>Automatically clean up done tickets after</span>
        <input type="number" min={1} max={365} value={s.autoCleanupDoneDays ?? 7} data-testid="auto-cleanup-done-days"
          aria-label="Number of days" className="weeks"
          onChange={(e) => { const n = Number(e.target.value); if (Number.isInteger(n) && n >= 1 && n <= 365) void save(() => setAutoCleanup({ autoCleanupDoneDays: n })); }} />
        <span>days</span>
      </label>
      <p className="muted">Off by default. When on, a ticket that has been done this long leaves the board and its copies of the repositories
        are deleted, as with “Clean up” on the Maintenance tab. A ticket whose run stopped is never cleaned up automatically. The pull request and
        the run's history stay.</p>
      {msg && <small className="muted" data-testid="settings-msg">{msg}</small>}
    </div>
  );
}
