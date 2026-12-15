import { isUrl } from "../text/Value";

export function findPrUrl(outputs: Record<string, Record<string, unknown>>): string | null {
  for (const out of Object.values(outputs)) {
    const u = out?.prUrl;
    if (typeof u === "string" && isUrl(u)) return u;
  }
  return null;
}

// github.dev opens the same pull request in VS Code for the web: only for PRs hosted on github.com.
export function githubDevUrl(prUrl: string): string | null {
  const u = new URL(prUrl);
  if (u.hostname !== "github.com") return null;
  u.hostname = "github.dev";
  return u.toString();
}

export function findDraft(outputs: Record<string, Record<string, unknown>>): { title: string; body: string; labels: string[] } | null {
  for (const out of Object.values(outputs)) {
    if (typeof out?.title === "string" && typeof out?.body === "string") {
      return { title: out.title, body: out.body, labels: Array.isArray(out.labels) ? (out.labels as string[]) : [] };
    }
  }
  return null;
}
