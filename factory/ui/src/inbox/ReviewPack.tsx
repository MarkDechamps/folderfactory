import { useState } from "react";
import { digest, Value } from "../text/Value";

export function ReviewPack({ completed, outputs }: { completed: string[]; outputs: Record<string, Record<string, unknown>> }) {
  const [open, setOpen] = useState<boolean | null>(null);
  return (
    <div className="pack">
      <div className="packbar">
        <button className="link" onClick={() => setOpen(true)}>Expand all</button>
        <button className="link" onClick={() => setOpen(false)}>Collapse all</button>
      </div>
      {completed.map((n) => {
        const out = outputs[n] ?? {};
        const ports = Object.entries(out);
        return (
          <details key={n + String(open)} className="step" data-testid="pack-step" open={open ?? false}>
            <summary>
              <span className="stepname">{n}</span>
              <span className="muted digest">{ports.map(([k, x]) => `${k}: ${digest(x)}`).join(" · ") || "no outputs"}</span>
            </summary>
            <Value v={out} />
          </details>
        );
      })}
    </div>
  );
}
