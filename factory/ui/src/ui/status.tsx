// Is the factory actively working on this Run? Waiting for a person, a finished Run and a paused Run are not "working".
const WORKING = new Set(["running", "retrying", "following_up"]);
const NEEDS_YOU = new Set(["waiting_gate", "waiting_input"]);
export const isWorking = (status: string) => WORKING.has(status);

export function Spinner({ title = "In progress" }: { title?: string }) {
  return <span className="spinner" role="status" aria-label={title} title={title} />;
}

// The status of a Run: a spinning ring while the factory works, a bell-like dot when it waits for you.
export function StatusPill({ status, testid }: { status: string; testid?: string }) {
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
