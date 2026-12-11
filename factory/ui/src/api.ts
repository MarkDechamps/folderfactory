export type InboxItem = {
  ticket: string;
  runId: string;
  gateId: string;
  kind: "input" | "gate";
  node: string;
  question: string | null;
  questions: string[] | null;
  suggestions?: { answer: string; why: string; options?: string[] }[] | null;
  ticketTitle?: string | null;
  ticketUrl?: string | null;
  proof?: { criterion: string; verdict: string; tests: number }[] | null;
  costUsd?: number | null;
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

export type Issue = {
  number: number;
  title: string;
  url: string;
  createdAt: string | null;
  labels: { name: string; color: string }[];
  held: boolean;
  run: { ticket: string; runId: string; status: string } | null;
  runs: { ticket: string; runId: string; status: string }[];
};

export const getIssues = () => fetch("/api/issues").then((r) => json<Issue[]>(r));
export const pickIssue = (n: number) =>
  fetch(`/api/issues/${n}/pick`, { method: "POST" }).then((r) => json<{ ticket: string; runId: string }>(r));
export const scoutTechDebt = () =>
  fetch("/api/tech-debt", { method: "POST" }).then((r) => json<{ ticket: string; runId: string }>(r));
