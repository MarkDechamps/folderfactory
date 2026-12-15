import { useEffect, useRef, useState } from "react";
import { RunSummary } from "../api";

/** Runs that reached Done while the board was open get fireworks for a few seconds; nothing fires on the first load. */
export function useJustDone(runs: RunSummary[] | null): Set<string> {
  const seen = useRef<Map<string, string> | null>(null);
  const [party, setParty] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (!runs) return;
    const before = seen.current;
    seen.current = new Map(runs.map((r) => [r.ticket + r.runId, r.status]));
    if (!before) return;
    const fresh = runs.map((r) => r.ticket + r.runId).filter((k) => seen.current!.get(k) === "succeeded" && before.has(k) && before.get(k) !== "succeeded");
    if (fresh.length === 0) return;
    setParty((p) => new Set([...p, ...fresh]));
    // not cleared when the next poll re-runs this effect (every 1.5 s): the party must end on its own
    setTimeout(() => setParty((p) => new Set([...p].filter((k) => !fresh.includes(k)))), 2600);
  }, [runs]);
  return party;
}

const SPARK_COLORS = ["#facf17", "#3ecf8e", "#f97066", "#53b1fd"];

/** Three small bursts around a card: top left, top right, bottom middle. */
export function Fireworks() {
  const bursts: [string, string, number][] = [["8%", "10%", 0], ["92%", "6%", 0.35], ["50%", "96%", 0.7]];
  return (
    <span className="fireworks" aria-hidden="true" data-testid="fireworks">
      {bursts.map(([left, top, delay], b) => (
        <span key={b} className="burst" style={{ left, top }}>
          {Array.from({ length: 10 }, (_, i) => (
            <span key={i} className="spark" style={{ ["--a" as string]: `${i * 36 + b * 12}deg`, ["--d" as string]: `${delay}s`,
              ["--c" as string]: SPARK_COLORS[(i + b) % SPARK_COLORS.length] }} />
          ))}
        </span>
      ))}
    </span>
  );
}
