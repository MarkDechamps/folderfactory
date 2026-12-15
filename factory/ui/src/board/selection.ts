import { useEffect, useState } from "react";

/** The Run shown in the details pane. Kept in the address ("#/board/<ticket>/<runId>"), so a reload or a shared link opens it again. */
export type Selection = { ticket: string; runId: string };

const PREFIX = "#/board";

function fromHash(): Selection | null {
  const m = location.hash.match(/^#\/board\/([^/]+)\/([^/]+)$/);
  return m ? { ticket: decodeURIComponent(m[1]), runId: decodeURIComponent(m[2]) } : null;
}

const toHash = (s: Selection | null) => (s ? `${PREFIX}/${encodeURIComponent(s.ticket)}/${encodeURIComponent(s.runId)}` : PREFIX);

export const sameRun = (a: Selection | null, b: Selection) => !!a && a.ticket === b.ticket && a.runId === b.runId;

export function useSelection(): [Selection | null, (s: Selection | null) => void] {
  const [sel, setSel] = useState<Selection | null>(fromHash);
  useEffect(() => {
    if (location.hash !== toHash(sel)) history.replaceState(null, "", toHash(sel));
  }, [sel]);
  useEffect(() => {
    const on = () => { if (location.hash.startsWith(PREFIX)) setSel(fromHash()); };
    window.addEventListener("hashchange", on);
    // Leaving the Board forgets the address, so a reload opens the default tab again.
    return () => {
      window.removeEventListener("hashchange", on);
      if (location.hash.startsWith(PREFIX)) history.replaceState(null, "", location.pathname + location.search);
    };
  }, []);
  return [sel, setSel];
}
