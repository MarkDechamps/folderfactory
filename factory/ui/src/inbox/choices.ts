export const CHOICE: Record<string, { label: string; tone: "primary" | "secondary"; needsNote?: boolean }> = {
  approve: { label: "Approve the plan", tone: "primary" },
  revise: { label: "Ask for changes", tone: "secondary", needsNote: true },
  merge: { label: "Merge it", tone: "primary" },
  hold: { label: "Don't merge yet", tone: "secondary" },
  changes: { label: "Send back to the factory to fix", tone: "primary", needsNote: true },
  create: { label: "Create ticket", tone: "primary" },
  "create-and-pick": { label: "Create ticket and pick it up", tone: "primary" },
  another: { label: "Find another one", tone: "secondary" },
  retry: { label: "Try again", tone: "primary" },
  accept: { label: "The tests are fine, carry on", tone: "secondary" },
  abort: { label: "Stop this run", tone: "secondary" },
};

export const GATE_TITLE: Record<string, string> = {
  "plan-approval": "Check the plan before any code is written",
  "merge-approval": "Ready to merge?",
  "approve-issue": "Create this ticket?",
  escalate: "The run is stuck. What now?",
  "escalate-red": "The tests will not fail as expected. What now?",
};
