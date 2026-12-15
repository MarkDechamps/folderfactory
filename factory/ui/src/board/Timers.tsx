import { ago } from "../ui/time";

/** How long the ticket is in its step, and how long ago the plan was approved. */
export function Timers({ p }: { p: { stepSince?: string | null; planApprovedAt?: string | null } }) {
  if (!p.stepSince && !p.planApprovedAt) return null;
  return (
    <div className="timers muted" data-testid="timers">
      {p.stepSince && <span title="Time in the current step">⏱ {ago(p.stepSince)} in this step</span>}
      {p.stepSince && p.planApprovedAt && " · "}
      {p.planApprovedAt && <span title="Time since the plan was approved">{ago(p.planApprovedAt)} since the plan was approved</span>}
    </div>
  );
}
