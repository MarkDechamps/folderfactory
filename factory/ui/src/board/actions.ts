import { useState } from "react";
import { pickIssue, resumeRun, RunSummary, stopRun } from "../api";

export const runKey = (r: RunSummary) => r.ticket + r.runId;

/** Stop, resume and start over on board cards, with the short note each card shows afterwards. One stop confirmation at a time. */
export function useRunActions() {
  const [retrying, setRetrying] = useState<Record<string, string>>({});
  const [confirmStop, setConfirmStop] = useState<string | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const act = async (r: RunSummary, what: "stop" | "resume") => {
    const k = runKey(r);
    setNote((m) => ({ ...m, [k]: what === "stop" ? "Stopping…" : "Continuing…" }));
    setConfirmStop(null);
    try { await (what === "stop" ? stopRun : resumeRun)(r.ticket, r.runId); setNote((m) => ({ ...m, [k]: what === "stop" ? "Stopped." : "Queued: it continues from the failed step." })); }
    catch (e) { setNote((m) => ({ ...m, [k]: `Could not ${what}: ${e instanceof Error ? e.message : e}` })); }
  };
  const retry = async (r: RunSummary) => {
    const k = runKey(r);
    setRetrying((m) => ({ ...m, [k]: "Starting…" }));
    try { await pickIssue(r.ticket); setRetrying((m) => ({ ...m, [k]: "A new Run is queued." })); }
    catch (e) { setRetrying((m) => ({ ...m, [k]: `Could not retry: ${e instanceof Error ? e.message : e}` })); }
  };
  return { retrying, confirmStop, setConfirmStop, note, act, retry };
}

export type RunActions = ReturnType<typeof useRunActions>;
