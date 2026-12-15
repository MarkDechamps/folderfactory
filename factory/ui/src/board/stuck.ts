import { RunSummary } from "../api";

/** Stuck: the factory cannot go on by itself. It failed, it waits at an escalation (its own checks and the senior check gave up),
 *  or a step reported itself blocked. A run a person stopped, and an agent's ordinary question, are not stuck. */
export function isStuck(r: RunSummary): boolean {
  if (r.status === "failed") return true;
  if (r.status !== "waiting_gate" && r.status !== "waiting_input") return false;
  const at = r.progress?.at ?? "";
  const doing = r.progress?.doing ?? "";
  return at.startsWith("escalate") || /\bblocked\b/i.test(doing) || doing.startsWith("Stuck");
}
