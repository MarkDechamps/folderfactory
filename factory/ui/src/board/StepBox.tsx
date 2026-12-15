import { useState } from "react";
import { Step } from "./phases";

export const VERDICT: Record<string, [string, string]> = {
  succeeded: ["Success", "ok"], running: ["Running now", "run"], failed: ["Failed", "bad"], interrupted: ["Interrupted", "bad"],
  pending: ["Not reached yet", "wait"], skipped: ["Not necessary here", "skip"],
};

export type TestRun = { startedAt: string; kind: string; estimateSeconds: number | null };

/** How far the running tests are, from earlier runs of the same kind: 0..1, or null without an estimate. Never quite full while running. */
function testShare(t: TestRun): number | null {
  if (!t.estimateSeconds) return null;
  return Math.min(0.97, Math.max(0, (Date.now() - Date.parse(t.startedAt)) / 1000 / t.estimateSeconds));
}

export function testEta(t: TestRun): string {
  const mins = (s: number) => (s < 90 ? `${Math.max(1, Math.round(s / 60))} min` : `${Math.round(s / 60)} min`);
  if (!t.estimateSeconds) return "Tests running: the first run of this kind, so no estimate yet";
  const left = t.estimateSeconds - (Date.now() - Date.parse(t.startedAt)) / 1000;
  return left > 30 ? `Tests running: about ${mins(left)} left` : `Tests running: taking longer than usual (usually ${mins(t.estimateSeconds)})`;
}

export function StepBox({ st, tests }: { st: Step; tests?: TestRun }) {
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
