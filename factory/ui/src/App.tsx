import { useEffect, useState } from "react";
import { useTabAttention } from "./attention";
import { Board } from "./board/Board";
import { Glossary } from "./glossary/Glossary";
import { Brand, Nav, Tab, tabFromHash } from "./header/Header";
import { Inbox } from "./inbox/Inbox";
import { Issues } from "./issues/Issues";
import { Runs } from "./runs/Runs";
import { SettingsPage } from "./settings/Settings";
import { Maintenance } from "./maintenance/Maintenance";
import { Manual } from "./manual/Manual";

const glossaryFocus = () => (location.hash.startsWith("#/glossary/") ? location.hash.split("/")[2] || null : null);

/** The tab and the focused glossary word, both read from the address: "#/<tab>" (TABS), "#/board/<ticket>/<runId>",
 *  "#/glossary/<slug>". The tabs are links to these addresses, so a ctrl-click opens one in a new browser tab. No address: the Inbox. */
function useTabs() {
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [focus, setFocus] = useState<string | null>(glossaryFocus);
  useEffect(() => {
    const on = () => { setTab(tabFromHash()); setFocus(glossaryFocus()); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return { tab, focus };
}

function Page({ tab, focus }: { tab: Tab; focus: string | null }) {
  switch (tab) {
    case "settings": return <SettingsPage />;
    case "glossary": return <Glossary focus={focus} />;
    case "manual": return <Manual />;
    case "inbox": return <Inbox />;
    case "board": return <Board />;
    case "issues": return <Issues />;
    case "maintenance": return <Maintenance />;
    default: return <Runs />;
  }
}

export function App() {
  const { tab, focus } = useTabs();
  useTabAttention();
  return (
    <main className={tab === "board" ? "wide" : undefined}>
      <Brand tab={tab} />
      <Nav tab={tab} />
      <div className={tab === "board" || tab === "issues" || tab === "maintenance" ? "" : "narrow"}>
        <Page tab={tab} focus={focus} />
      </div>
    </main>
  );
}
