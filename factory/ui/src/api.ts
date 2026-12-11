export type InboxItem = {
  ticket: string;
  runId: string;
  gateId: string;
  kind: "input" | "gate";
  node: string;
  question: string | null;
  questions: string[] | null;
  outputs: Record<string, { enum?: string[]; type?: string }> | null;
  summary: string | null;
  createdAt: string;
  merge: { ok: boolean; reason: string | null } | null;
  context: { completed: string[]; lastOutputs: Record<string, Record<string, unknown>> } | null;
};

export type RunSummary = {
  ticket: string;
  ticketTitle?: string | null;
  ticketUrl?: string | null;
  runId: string;
  status: string;
  completed: string[];
  reason: string | null;
  resumeAt: string | null;
  updatedAt: string;
  progress: {
    steps: { id: string; state: string; attempts: number; reason?: string; title?: string; kind?: string; about?: string }[];
    current: { node: string; attempt: number; implementation: string | null; startedAt: string | null; failedAttempts: number; lastActivityAt?: string } | null;
    at?: string | null;
    costUsd: number;
    lastActivity: string | null;
    stepsDone: number;
    stepsTotal: number;
    stepsSkipped?: number;
  };
};

async function json<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : `HTTP ${res.status}`);
  return body as T;
}

export const getInbox = () => fetch("/api/inbox").then((r) => json<InboxItem[]>(r));
export const getRuns = () => fetch("/api/runs").then((r) => json<RunSummary[]>(r));

export const answer = (item: InboxItem, payload: { answers?: string[]; outputs?: Record<string, unknown> }) =>
  fetch(`/api/inbox/${item.ticket}/${item.runId}/${item.gateId}/answer`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  }).then((r) => json<{ status: string }>(r));
