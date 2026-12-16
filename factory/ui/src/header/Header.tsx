import logoTop from "../logo-top.svg";
import logoBottom from "../logo-bottom.svg";
import { type AnchorHTMLAttributes, type ReactNode, useEffect, useState } from "react";
import { getProject } from "../api";
import { inboxPoller, runsPoller, usePolled } from "../poll";
import { isWorking, Spinner } from "../ui/status";

export const TABS = ["inbox", "runs", "board", "issues", "maintenance", "glossary", "settings", "manual"] as const;
export type Tab = (typeof TABS)[number];

/** The tab the address names ("#/runs", "#/board/<ticket>/<runId>", ...); the Inbox when it names none. */
export function tabFromHash(): Tab {
  const name = location.hash.split("/")[1] ?? "";
  return (TABS as readonly string[]).includes(name) ? (name as Tab) : "inbox";
}

/** The address of a tab: a real link, so ctrl-click, middle-click and "open in new tab" work. */
export const tabHref = (t: Tab) => `#/${t}`;

type TabProps = { tab: Tab };

/** A tab's link; ``aria-current`` marks the one shown. */
function TabLink({ to, tab, className = "", children, ...rest }: { to: Tab; tab: Tab; className?: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) {
  return (
    <a href={tabHref(to)} className={`${className} ${tab === to ? "active" : ""}`.trim()} aria-current={tab === to ? "page" : undefined} {...rest}>{children}</a>
  );
}

function GearIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" /></svg>
  );
}

function HelpIcon() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10" /><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3" /><path d="M12 17h.01" /></svg>
  );
}

/** The project this server runs (project.json "name"), also in the browser tab's title; null without a project. */
function useProjectName(): string | null {
  const [name, setName] = useState<string | null>(null);
  useEffect(() => {
    getProject().then((p) => setName(p.name), () => setName(null));
  }, []);
  useEffect(() => {
    document.title = name ? `${name} · Factory` : "Factory";
  }, [name]);
  return name;
}

/** The logo, the name, the project, the manual ("?") and the Settings gear. */
export function Brand({ tab }: TabProps) {
  const project = useProjectName();
  return (
    <h1 className="brand"><span className="logostack" role="img" aria-label="Sweet Mustard"><img src={logoTop} alt="" className="logo-top" /><img src={logoBottom} alt="" className="logo-bottom" /></span><span>Factory</span>
      {project && <span className="project" title="The project this server runs (name in project.json)" data-testid="project-name">{project}</span>}
      {/* Pressed again, the manual and the gear go back to the Inbox */}
      <a href={tabHref(tab === "manual" ? "inbox" : "manual")} className={`gear help ${tab === "manual" ? "active" : ""}`} title="Manual" aria-label="Manual" data-testid="open-manual">
        <HelpIcon />
      </a>
      <a href={tabHref(tab === "settings" ? "inbox" : "settings")} className={`gear ${tab === "settings" ? "active" : ""}`} title="Settings" aria-label="Settings" data-testid="open-settings">
        <GearIcon />
      </a></h1>
  );
}

/** The tabs, with the Inbox count and a spinner while the factory works. Shares the pollers of the Inbox and the Board. */
export function Nav({ tab }: TabProps) {
  const [inbox] = usePolled(inboxPoller, 3000);
  const [allRuns] = usePolled(runsPoller, 4000);
  const working = (allRuns ?? []).filter((r) => isWorking(r.status)).length;
  const spinner = <span className="navslot">{working > 0 && <Spinner title={`${working} running`} />}</span>;
  return (
    <nav>
      <TabLink to="inbox" tab={tab} data-testid="tab-inbox">
        Inbox<span className="navslot badgeslot">{inbox && inbox.length > 0 ? <span className="badge" data-testid="inbox-count">{inbox.length}</span> : null}</span>
      </TabLink>
      <TabLink to="runs" tab={tab} data-testid="tab-runs">Runs{spinner}</TabLink>
      <TabLink to="board" tab={tab} data-testid="tab-board">Board{spinner}</TabLink>
      <TabLink to="issues" tab={tab} data-testid="tab-issues">Pick up ticket</TabLink>
      <TabLink to="maintenance" tab={tab} data-testid="tab-maintenance">Maintenance</TabLink>
      <TabLink to="glossary" tab={tab} data-testid="tab-glossary">Glossary</TabLink>
    </nav>
  );
}
