export type Step = { id: string; state: string; attempts: number; reason?: string; title?: string; kind?: string; about?: string };

// Board columns. Nodes the table does not know (a customised flow) join the phase of the node before them.
export const PHASES: [string, string[]][] = [
  ["Clarify", ["setup", "grill", "list-issues", "scout", "approve-issue"]],
  ["Plan", ["plan", "plan-approval", "plan-loop", "overlap-check"]],
  ["Test first", ["test-first", "red-check", "red-loop", "escalate-red"]],
  ["Build", ["implement", "verify", "guard", "fix-loop", "escalate"]],
  ["Review", ["review"]],
  ["Ship", ["open-pr", "follow-up", "followup-loop", "merge-approval", "merge", "retro", "create-issue"]],
];

export function phaseOf(steps: Step[], nodeId: string): string {
  let last = PHASES[0][0];
  for (const st of steps) {
    last = PHASES.find(([, ids]) => ids.includes(st.id))?.[0] ?? last;
    if (st.id === nodeId) return last;
  }
  return last;
}

// A ticket never moves back on the board: its column is the furthest phase it has reached. A fix round after the pull request is open
// (a review remark, a red build, a merge conflict) runs the implement step again, but the card stays where it was and says what it fixes.
export function columnOf(steps: Step[], at: string): string {
  const names = PHASES.map(([n]) => n);
  const reached = [at, ...steps.filter((s) => s.attempts > 0).map((s) => s.id)].filter(Boolean).map((id) => names.indexOf(phaseOf(steps, id)));
  return names[Math.max(0, ...reached)];
}
