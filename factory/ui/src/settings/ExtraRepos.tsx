import { useState } from "react";
import { type ExtraRepo, setExtraRepos } from "../api";

/** The repositories every ticket reads for context: a list with a remove button per row, and a form to add one. */
export function ExtraRepos({ repos, save }: { repos: ExtraRepo[]; save: (write: () => Promise<unknown>) => Promise<void> }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  // A name from the URL ("https://github.com/org/billing.git" gives "billing"), until the person types one.
  const guess = url.trim().replace(/\.git$/, "").split("/").pop() ?? "";
  const add = async () => {
    const repo = { name: (name || guess).trim(), url: url.trim() };
    if (!repo.name || !repo.url) return;
    let added = false;
    await save(async () => { await setExtraRepos([...repos, repo]); added = true; });
    if (added) { setName(""); setUrl(""); }  // a refused one stays in the fields, to correct
  };
  return (
    <>
      {repos.length === 0 ? <p className="muted" data-testid="extra-repos-empty">No other repositories yet.</p> : (
        <ul className="extra-repos" data-testid="extra-repos">
          {repos.map((r) => (
            <li key={r.name}>
              <strong>{r.name}</strong> <span className="muted">{r.url}</span>{" "}
              <button type="button" data-testid={`remove-repo-${r.name}`} aria-label={`Remove ${r.name}`}
                onClick={() => save(() => setExtraRepos(repos.filter((o) => o.name !== r.name)))}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      <form className="field" onSubmit={(e) => { e.preventDefault(); void add(); }}>
        <input type="url" placeholder="https://github.com/org/repository.git" value={url} data-testid="extra-repo-url"
          aria-label="Repository URL" onChange={(e) => setUrl(e.target.value)} />
        <input type="text" placeholder={guess || "name"} value={name} data-testid="extra-repo-name"
          aria-label="Repository name" onChange={(e) => setName(e.target.value)} />
        <button type="submit" disabled={!url.trim()} data-testid="add-repo">Add</button>
      </form>
    </>
  );
}
