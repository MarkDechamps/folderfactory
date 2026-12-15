import { useCallback, useSyncExternalStore } from "react";
import { getGlossary, getInbox, getRuns, getRun, getSettings, GlossaryEntry, InboxItem, RunDetail, RunSummary, Settings } from "./api";

// One shared poller per endpoint: every component that shows the same data subscribes to the same poller,
// so the page asks the server once per interval, however many places show it.
// While the browser tab is hidden it asks only every HIDDEN_MS; when the tab shows again it asks at once.

const HIDDEN_MS = 30_000;

export type Snapshot<T> = { data: T | null; error: string | null };

const isHidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";

export class Poller<T> {
  private snapshot: Snapshot<T> = { data: null, error: null };
  private subs = new Map<symbol, { listener: () => void; ms: number }>(); // each subscriber and the interval it wants
  private timer: ReturnType<typeof setTimeout> | null = null;
  private loading = false;
  private again = false;
  private loadedAt = 0;

  constructor(private load: () => Promise<T>) {}

  get = (): Snapshot<T> => this.snapshot;

  /** Listen for new data; asks the server every `ms` (the fastest subscriber wins). Returns the unsubscribe function. */
  subscribe(listener: () => void, ms: number): () => void {
    const id = Symbol();
    this.subs.set(id, { listener, ms });
    // While a request is in flight the next round is planned when it lands.
    if (!this.loading) { if (Date.now() - this.loadedAt >= ms) this.refresh(); else this.schedule(); }
    return () => {
      this.subs.delete(id);
      this.schedule();
    };
  }

  /** Ask the server now (an in-flight request is followed by one more, so the answer is never older than this call). */
  refresh = (): void => {
    if (this.loading) { this.again = true; return; }
    this.loading = true;
    this.load()
      .then((data) => this.publish({ data, error: null }), (e: Error) => this.publish({ ...this.snapshot, error: e.message }))
      .finally(() => {
        this.loading = false;
        this.loadedAt = Date.now();
        if (this.again) { this.again = false; this.refresh(); } else this.schedule();
      });
  };

  /** The tab became visible again: ask at once if anyone is watching. */
  wake(): void {
    if (this.subs.size > 0) this.refresh();
  }

  private publish(s: Snapshot<T>): void {
    this.snapshot = s;
    this.subs.forEach((sub) => sub.listener());
  }

  private interval(): number | null {
    if (this.subs.size === 0) return null;
    const visible = Math.min(...[...this.subs.values()].map((s) => s.ms));
    return isHidden() ? Math.max(visible, HIDDEN_MS) : visible;
  }

  private schedule(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const ms = this.interval();
    if (ms === null || this.loading) return;
    this.timer = setTimeout(this.refresh, Math.max(0, this.loadedAt + ms - Date.now()));
  }
}

const all = new Set<Poller<unknown>>();

function poller<T>(load: () => Promise<T>): Poller<T> {
  const p = new Poller(load);
  all.add(p as Poller<unknown>);
  return p;
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (!isHidden()) all.forEach((p) => p.wake());
  });
}

export const runsPoller = poller<RunSummary[]>(getRuns);
export const inboxPoller = poller<InboxItem[]>(getInbox);
export const settingsPoller = poller<Settings>(getSettings);
export const glossaryPoller = poller<GlossaryEntry[]>(getGlossary);

const runPollers = new Map<string, Poller<RunDetail>>();

/** The poller for one Run's details (its history among them): made on first use and shared from then on. */
export function runPoller(ticket: string, runId: string): Poller<RunDetail> {
  const key = `${ticket}/${runId}`;
  let p = runPollers.get(key);
  if (!p) {
    p = poller(() => getRun(ticket, runId));
    runPollers.set(key, p);
  }
  return p;
}

/** Subscribe a component to a poller: [data, error, refresh]. Pass null to subscribe to nothing. */
export function usePolled<T>(p: Poller<T> | null, ms: number): [T | null, string | null, () => void] {
  const subscribe = useCallback((listener: () => void) => (p ? p.subscribe(listener, ms) : () => undefined), [p, ms]);
  const snap = useSyncExternalStore(subscribe, p ? p.get : emptySnapshot);
  const refresh = useCallback(() => p?.refresh(), [p]);
  return [snap.data as T | null, snap.error, refresh];
}

const EMPTY: Snapshot<never> = { data: null, error: null };
const emptySnapshot = () => EMPTY;
