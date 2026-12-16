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
  runKind?: "ticket" | "tech-debt";
  proof?: { criterion: string; verdict: string; tests: number }[] | null;
  decisions?: string[] | null;
  costUsd?: number | null;
  outputs: Record<string, { enum?: string[]; type?: string }> | null;
  summary: string | null;
  createdAt: string;
  merge: { ok: boolean; reason: string | null } | null;
  approval?: Approval | null;
  blocked?: boolean;
  budget?: boolean;
  ticketBody?: string | null;
  overlaps?: { ticket: string; runId: string; status: string; files: string[]; total: number; fromChanges: boolean }[] | null;
  changes?: { total: number; flagged: number; production?: Size; tests?: Size; files: { file: string; added: number | null; removed: number | null; flags: string[]; url?: string }[] } | null;
  context: { completed: string[]; lastOutputs: Record<string, Record<string, unknown>> } | null;
};

/** An answered question or decision, read back for the Inbox's Handled view. */
export type HandledItem = InboxItem & {
  answeredAt: string | null;
  answer?: Record<string, unknown> | null; // a decision: the chosen option and the note given with it
  answers?: string[] | null;               // answers to questions
  remarks?: string | null;
  byFactory?: boolean;                     // the factory decided this by itself
  explanation?: string | null;             // the AI's plain-words explanation, when it was written while the item was open
  thread?: AskTurn[] | null;               // the person's questions to the AI about the item, and its answers
};

/** One question the person asked the AI about an Inbox item, and its answer; kept beside the gate file. */
export type AskTurn = { question: string; answer: string; task?: string | null; at?: string | null };

export const getHandled = () => fetch("/api/inbox/handled").then((r) => json<HandledItem[]>(r));
export const deleteHandled = (it: HandledItem) =>
  fetch(`/api/inbox/handled/${encodeURIComponent(it.ticket)}/${encodeURIComponent(it.runId)}/${encodeURIComponent(it.gateId)}`, { method: "DELETE" })
    .then((r) => json<{ deleted: number }>(r));
export const deleteHandledOlderThan = (days: number) =>
  fetch("/api/inbox/handled/clean", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ olderThanDays: days }) })
    .then((r) => json<{ deleted: number }>(r));

export type HistoryItem = { at: string; endedAt: string | null; what: string; result: string; state: string };
/** Did colleagues approve the pull request on GitHub? Shown, never a condition for merging here. */
export type Approval = { state: "approved" | "waiting" | "changes_requested" | "unknown"; approvedBy: string[]; approvedAt?: string | null; changesBy: string[]; reason?: string };

export type RunSummary = {
  onBoard?: boolean; // false: taken off the board (Maintenance, Clean up); the Runs tab still lists it
  approval?: Approval | null;
  pr?: { number: number; url: string } | null; // the pull request this Run opened, whatever it is doing now
  history?: HistoryItem[]; // older servers send it in the list; newer ones only in the Run's details (getRun)
  ticket: string;
  ticketTitle?: string | null;
  ticketUrl?: string | null;
  ticketKey?: string | null; // the ticket a tech-debt Run created (e.g. a Jira key): shown instead of the Run's own id
  runKind?: "ticket" | "tech-debt"; // a tech-debt Run writes a ticket; its ticketTitle says what it does ("Created PROJ-1: ...")
  runId: string;
  status: string;
  completed: string[];
  reason: string | null;
  resumeAt: string | null;
  updatedAt: string;
  progress: {
    steps: { id: string; state: string; attempts: number; reason?: string; title?: string; kind?: string; about?: string }[];
    current: { node: string; attempt: number; implementation: string | null; startedAt: string | null; failedAttempts: number; lastActivityAt?: string;
      tests?: { startedAt: string; kind: string; estimateSeconds: number | null } } | null;
    at?: string | null;
    fixing?: boolean;
    doing?: string | null;
    stepSince?: string | null;
    planApprovedAt?: string | null;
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
/** One Run's summary with its history. */
export type RunDetail = RunSummary & { history?: HistoryItem[] };
export const getRun = (ticket: string, runId: string) =>
  fetch(`/api/runs/${encodeURIComponent(ticket)}/${encodeURIComponent(runId)}`).then((r) => json<RunDetail>(r));

export const answer = (item: InboxItem, payload: { answers?: string[]; remarks?: string; outputs?: Record<string, unknown> }) =>
  fetch(`/api/inbox/${item.ticket}/${item.runId}/${item.gateId}/answer`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  }).then((r) => json<{ status: string }>(r));

export type Issue = {
  id: string;            // the Run-record id: "gh-12" or "PROJ-123"
  key: string;           // what a person reads: "#12" or "PROJ-123"
  number?: number;       // GitHub only
  status?: string;       // Jira only
  type?: string;         // Jira only
  group?: string;        // an extra backlog from project.json (Jira only): shown as its own list
  outside?: boolean;     // found by the search, not in the sprint list or a backlog (Jira only)
  title: string;
  url: string;
  createdAt: string | null;
  labels: { name: string; color: string }[];
  held: boolean;
  run: { ticket: string; runId: string; status: string } | null;
  runs: { ticket: string; runId: string; status: string }[];
};

export const getIssues = (refresh = false) => fetch(refresh ? "/api/issues?refresh=true" : "/api/issues").then((r) => json<Issue[]>(r));
export const searchIssues = (q: string) => fetch(`/api/issues/search?q=${encodeURIComponent(q)}`).then((r) => json<Issue[]>(r));
export const pickIssue = (id: string | number) =>
  fetch(`/api/issues/${encodeURIComponent(String(id))}/pick`, { method: "POST" }).then((r) => json<{ ticket: string; runId: string; warnings?: string[] }>(r));
export const scoutTechDebt = (idea?: string) =>
  fetch("/api/tech-debt", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(idea ? { idea } : {}) })
    .then((r) => json<{ ticket: string; runId: string }>(r));

export type GlossaryEntry = { slug: string; term: string; definition: string; avoid: string[]; context: string };
export const getGlossary = () => fetch("/api/glossary").then((r) => json<GlossaryEntry[]>(r));
export const getProject = (): Promise<{ name: string | null }> => fetch("/api/project").then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))));
export const getManual = () => fetch("/api/manual").then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))));

export type Settings = { maxWorkers: number; limit: number; working: number; queued: number; autoMerge: boolean; waitOnOverlap: boolean;
  updateTicketComments: boolean; updateTicketStatus: boolean; assignOnPickup: boolean; startedStatus: string | null; runFullTestSuite: boolean;
  runModuleTests: boolean; tracker: "github" | "jira" | null; autoDeleteHandled?: boolean; autoDeleteHandledWeeks?: number;
  autoCleanupDone?: boolean; autoCleanupDoneDays?: number;
  runCostCapUsd?: number; dailyCostCapUsd?: number; models?: Record<string, string>; extraRepos?: ExtraRepo[] };
/** A repository every ticket gets to read for context (Settings). */
export type ExtraRepo = { name: string; url: string };
export const getSettings = () => fetch("/api/settings").then((r) => json<Settings>(r));
export const setMaxWorkers = (maxWorkers: number) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ maxWorkers }) }).then((r) => json<Settings>(r));

const post = (url: string) => fetch(url, { method: "POST" }).then(async (r) => { if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail ?? `HTTP ${r.status}`); return r.json(); });
export const stopRun = (ticket: string, runId: string) => post(`/api/runs/${ticket}/${runId}/stop`);
export const resumeRun = (ticket: string, runId: string) => post(`/api/runs/${ticket}/${runId}/resume`);

export const askAbout = (item: InboxItem, question: string) =>
  fetch(`/api/inbox/${item.ticket}/${item.runId}/${item.gateId}/ask`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ question }),
  }).then((r) => json<{ answer: string; task: string | null }>(r));
export const getThread = (item: InboxItem) =>
  fetch(`/api/inbox/${item.ticket}/${item.runId}/${item.gateId}/thread`).then((r) => json<{ turns: AskTurn[] }>(r));
export const explain = (item: InboxItem) =>
  fetch(`/api/inbox/${item.ticket}/${item.runId}/${item.gateId}/explain`, { method: "POST" })
    .then((r) => json<{ answer: string; task: string | null }>(r));
export const setAutoMerge = (autoMerge: boolean) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ autoMerge }) }).then((r) => json<Settings>(r));
export const setTicketUpdates = (change: { updateTicketComments?: boolean; updateTicketStatus?: boolean; assignOnPickup?: boolean }) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }).then((r) => json<Settings>(r));
export const setTestScope = (change: { runFullTestSuite?: boolean; runModuleTests?: boolean }) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }).then((r) => json<Settings>(r));
export const setWaitOnOverlap = (waitOnOverlap: boolean) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ waitOnOverlap }) }).then((r) => json<Settings>(r));

export const setAutoDeleteHandled = (change: { autoDeleteHandled?: boolean; autoDeleteHandledWeeks?: number }) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }).then((r) => json<Settings>(r));

export const setAutoCleanup = (change: { autoCleanupDone?: boolean; autoCleanupDoneDays?: number }) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }).then((r) => json<Settings>(r));

/** A ticket the Clean up page lists: done and still on the board, or with clones on disk. ``blocked`` says why it cannot be cleaned up. */
export type CleanupRow = { ticket: string; ticketTitle: string | null; ticketUrl: string | null; runId: string | null; status: string | null;
  updatedAt: string | null; onBoard: boolean; workspaceBytes: number | null; blocked: string | null };
export const getCleanup = () => fetch("/api/cleanup").then((r) => json<CleanupRow[]>(r));
export const cleanupTicket = (ticket: string) => post(`/api/cleanup/${encodeURIComponent(ticket)}`) as Promise<{ ticket: string; workspaceDeleted: boolean }>;
export const cleanupAll = () => post("/api/cleanup/all") as Promise<{ cleaned: number; workspacesDeleted: number }>;

export const setCostCaps = (change: { runCostCapUsd?: number; dailyCostCapUsd?: number }) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) }).then((r) => json<Settings>(r));

export const setModels = (models: Record<string, string>) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ models }) }).then((r) => json<Settings>(r));

/** The whole list, as it should be after the change (add and remove both send it). */
export const setExtraRepos = (extraRepos: ExtraRepo[]) =>
  fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ extraRepos }) }).then((r) => json<Settings>(r));

export type Size = { files: number; added: number; removed: number };

/** A Jira ticket whose status does not match its pull request, or with subtasks, the work left in them (Ticket status tab). A parent carries
 *  its subtasks' rows; a ticket without subtasks has null. */
export type TicketStatusRow = {
  key: string; title: string; url: string; assignee: string | null; status: string;
  prState: "open" | "draft" | "approved" | "merged" | null; prNumber: number | null; prUrl: string | null; runId: string | null;
  matches: boolean; target: string | null; note: string | null;
  /** Why the row does not match: the subtasks with work left, or the state of its pull request. */
  reason: string | null; subtasks: TicketStatusRow[] | null;
};
export type TicketStatusList = { rows: TicketStatusRow[]; sprint: string | null; checked: number; mismatched: number; rule: string; githubCalls: number };
export const getTicketStatus = () => fetch("/api/ticket-status").then((r) => json<TicketStatusList>(r));
export const fixTicketStatus = (key: string) =>
  fetch(`/api/ticket-status/${encodeURIComponent(key)}/fix`, { method: "POST" }).then((r) => json<TicketStatusRow>(r));
