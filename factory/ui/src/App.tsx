import { useEffect, useState } from "react";
import { useTabAttention } from "./attention";
import { Board } from "./board/Board";
import { Glossary } from "./glossary/Glossary";
import { Brand, Nav, Tab } from "./header/Header";
import { Inbox } from "./inbox/Inbox";
import { Issues } from "./issues/Issues";
import { Runs } from "./runs/Runs";
import { SettingsPage } from "./settings/Settings";
import { Maintenance } from "./maintenance/Maintenance";
import { Manual } from "./manual/Manual";

const glossaryFocus = () => location.hash.split("/")[2] ?? null;

/** The tab and the focused glossary word; a "#/glossary/<slug>" link opens the Glossary tab on that word. */
function useTabs() {
  const [tab, setTab] = useState<Tab>(() => (location.hash.startsWith("#/glossary") ? "glossary" : location.hash.startsWith("#/board") ? "board" : location.hash.startsWith("#/manual") ? "manual" : "inbox"));
  const [focus, setFocus] = useState<string | null>(glossaryFocus);
  useEffect(() => {
    const on = () => { if (location.hash.startsWith("#/glossary")) { setTab("glossary"); setFocus(glossaryFocus()); } };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const openGlossary = () => { setTab("glossary"); setFocus(null); history.replaceState(null, "", "#/glossary"); };
  return { tab, setTab, focus, openGlossary };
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
  const { tab, setTab, focus, openGlossary } = useTabs();
  useTabAttention();
  return (
    <main className={tab === "board" ? "wide" : undefined}>
      <Brand tab={tab} setTab={setTab} />
      <Nav tab={tab} setTab={setTab} openGlossary={openGlossary} />
      <div className={tab === "board" || tab === "issues" || tab === "maintenance" ? "" : "narrow"}>
        <Page tab={tab} focus={focus} />
      </div>
    </main>
  );
}
