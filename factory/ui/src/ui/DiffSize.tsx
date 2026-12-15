import { Size } from "../api";

function Lines({ added, removed }: { added: number; removed: number }) {
  return <><span className="plus">+{added}</span> <span className="minus">−{removed}</span></>;
}

/** How big the change is: production code first, then the tests. */
export function DiffSize({ changes }: { changes: { production?: Size; tests?: Size } }) {
  const { production: p, tests: t } = changes;
  if (!p || !t) return null;
  return (
    <span className="diffsize" data-testid="diff-size" title="Production code: files and lines added and removed. Tests: lines added and removed in test files.">
      <b>{p.files} {p.files === 1 ? "file" : "files"}</b> <Lines added={p.added} removed={p.removed} />
      {" "}<b>Tests</b> <Lines added={t.added} removed={t.removed} />
    </span>
  );
}
