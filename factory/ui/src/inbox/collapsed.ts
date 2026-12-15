import { useEffect, useState } from "react";
import { InboxItem } from "../api";

// Which Inbox cards the person folded shut, remembered in the browser so polling and reloads keep the choice. New cards start open.
const STORE = "factory.inbox.collapsed";

export const storeKey = (it: InboxItem) => `${it.ticket}/${it.runId}/${it.gateId}`;

function load(): Set<string> {
  try {
    const v = JSON.parse(localStorage.getItem(STORE) ?? "[]");
    return new Set(Array.isArray(v) ? v.filter((x) => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

function save(keys: Set<string>): void {
  try { localStorage.setItem(STORE, JSON.stringify([...keys])); } catch { /* private mode or full: the choice lasts this page only */ }
}

/** The collapsed cards, and how to change them. Keys of items no longer in the Inbox are forgotten. */
export function useCollapsed(items: InboxItem[] | null) {
  const [collapsed, setCollapsed] = useState<Set<string>>(load);
  const update = (next: Set<string>) => { setCollapsed(next); save(next); };
  useEffect(() => {
    if (!items) return;
    const live = new Set(items.map(storeKey));
    const kept = new Set([...collapsed].filter((k) => live.has(k)));
    if (kept.size !== collapsed.size) update(kept);
  }, [items]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (it: InboxItem) => {
    const next = new Set(collapsed);
    if (!next.delete(storeKey(it))) next.add(storeKey(it));
    update(next);
  };
  return {
    isCollapsed: (it: InboxItem) => collapsed.has(storeKey(it)),
    toggle,
    collapseAll: (all: InboxItem[]) => update(new Set(all.map(storeKey))),
    expandAll: () => update(new Set()),
  };
}
