import { useEffect, useState } from "react";

// Which Inbox cards the person opened, remembered in the browser so polling and reloads keep the choice. Every card starts folded shut:
// the header says enough to decide whether to open it. Open and handled cards each have their own list.
export const OPEN_STORE = "factory.inbox.expanded";
export const HANDLED_STORE = "factory.inbox.handled.expanded";

type Keyed = { ticket: string; runId: string; gateId: string };

export const storeKey = (it: Keyed) => `${it.ticket}/${it.runId}/${it.gateId}`;

function load(store: string): Set<string> {
  try {
    const v = JSON.parse(localStorage.getItem(store) ?? "[]");
    return new Set(Array.isArray(v) ? v.filter((x) => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

function save(store: string, keys: Set<string>): void {
  try { localStorage.setItem(store, JSON.stringify([...keys])); } catch { /* private mode or full: the choice lasts this page only */ }
}

/** The opened cards, and how to change them. Keys of items no longer listed are forgotten. */
export function useCollapsed(items: Keyed[] | null, store: string = OPEN_STORE) {
  const [expanded, setExpanded] = useState<Set<string>>(() => load(store));
  const update = (next: Set<string>) => { setExpanded(next); save(store, next); };
  useEffect(() => {
    if (!items) return;
    const live = new Set(items.map(storeKey));
    const kept = new Set([...expanded].filter((k) => live.has(k)));
    if (kept.size !== expanded.size) update(kept);
  }, [items]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (it: Keyed) => {
    const next = new Set(expanded);
    if (!next.delete(storeKey(it))) next.add(storeKey(it));
    update(next);
  };
  return {
    isCollapsed: (it: Keyed) => !expanded.has(storeKey(it)),
    toggle,
    collapseAll: () => update(new Set()),
    expandAll: (all: Keyed[]) => update(new Set(all.map(storeKey))),
  };
}
