// PRINT OS Cloud: the pages of the desktop application, for one workspace at a time, around an account.
import { lazy, memo, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { account, ApiError, get, openWorkspace, SIGNED_OUT } from "../lib/api";
import { PageActive } from "../lib/active";
import { has, setFeatures } from "../lib/features";
import { setCurrency } from "../lib/format";
import { lang, tr } from "../lib/i18n";
import { go, useRoute, type Route } from "../lib/router";
import { startLive, useStore } from "../lib/store";
import { Icon } from "../ui/Icon";
import { Menu } from "../ui/kit";
import { Palette } from "../ui/Palette";
import { Logo, Toasts, useAppearance } from "../ui/Shell";
import Dashboard from "../pages/Dashboard";
import { inTrouble, payer } from "./Billing";
import { Contract, CONTRACT_PAGES } from "./Contract";
import { Invitation, Locked, Lost, NewSpace, Refuse, Restore, SignedOut, Verify } from "./Gate";
import { keepPush, OnThisDevice, useOpened } from "./Push";
import { lastSpace, openSpace, Session, useSession, type Me, type OpenSpace, type Space } from "./session";

const Assistant = lazy(() => import("../pages/Assistant"));
const Printers = lazy(() => import("../pages/Printers"));
const Inventory = lazy(() => import("../pages/Inventory"));
const Queue = lazy(() => import("../pages/Queue"));
const Plan = lazy(() => import("../pages/Plan"));
const Prints = lazy(() => import("../pages/Prints"));
const Studio = lazy(() => import("../pages/Studio"));
const Control = lazy(() => import("../pages/Control"));
const Library = lazy(() => import("../pages/Library"));
const Costs = lazy(() => import("../pages/Costs"));
const Maintenance = lazy(() => import("../pages/Maintenance"));
const PostProcess = lazy(() => import("../pages/PostProcess"));
const Automations = lazy(() => import("../pages/Automations"));
const SearchPage = lazy(() => import("../pages/Search"));
const Notifications = lazy(() => import("../pages/Notifications"));
const Welcome = lazy(() => import("./Welcome").then((m) => ({ default: m.Welcome })));
const Bridges = lazy(() => import("./Bridges"));
const Members = lazy(() => import("./Members"));
const SettingsPage = lazy(() => import("./Settings"));

// [page, label, icon, module of the server that must be open]
const NAV: { section?: string; items: [string, string, string, string?][] }[] = [
  { items: [["dashboard", tr("Tableau de bord"), "dashboard"], ["assistant", tr("Assistant IA"), "chat", "assistant"]] },
  { section: tr("Atelier"), items: [["printers", tr("Imprimantes"), "printer", "printers"], ["control", tr("Contrôle"), "activity", "machine"], ["queue", tr("File d'attente"), "queue", "queue"],
    ["plan", tr("Plan de l'atelier"), "calendar", "planner"], ["prints", tr("Impressions"), "history", "prints"],
    ["postprocess", tr("Post-traitement"), "timer", "postprocess"], ["maintenance", tr("Entretien"), "wrench", "maintenance"],
    ["inventory", tr("Matériaux & stock"), "flask", "inventory"]] },
  { section: "3D", items: [["studio", tr("3D Studio"), "cube", "library"], ["library", tr("Bibliothèque"), "library", "library"]] },
  { section: tr("Gestion"), items: [["costs", tr("Coûts"), "euro", "costs"], ["automations", tr("Automatisations"), "zap", "automations"], ["notifications", tr("Notifications"), "bell", "notifications"], ["bridges", tr("Bridges"), "link"],
    ["members", tr("Membres"), "shield"], ["settings", tr("Paramètres"), "settings"]] },
];
const PAGES = new Set([...NAV.flatMap((g) => g.items.map((i) => i[0])), "search"]);

type Stage = { at: "wait" } | { at: "out" } | { at: "lost"; message: string } | { at: "in"; me: Me; space: OpenSpace | null; locked?: Space };

export default function App() {
  const route = useRoute();
  const [stage, setStage] = useState<Stage>({ at: "wait" });

  const enter = useCallback(async () => {
    try {
      const me = await account<Me>("/me");
      const chosen = lastSpace(me);
      let space: OpenSpace | null = null;
      if (chosen && !chosen.locked) {
        openWorkspace(chosen.id);
        space = await get<OpenSpace>("/cloud");
        setFeatures(space);
        setCurrency((await get("/settings")).costs?.currency);
      }
      if (me.user.lang !== lang) account("/me", { method: "PATCH", body: { lang } }).catch(() => undefined);   // language of the e-mails
      setStage({ at: "in", me, space, locked: chosen?.locked ? chosen : undefined });
    } catch (e) {
      setStage(e instanceof ApiError && e.status === 401 ? { at: "out" } : { at: "lost", message: (e as Error).message });
    }
  }, []);
  useEffect(() => { enter(); }, [enter]);
  useEffect(() => {
    // one page load per session: nothing of the previous person or workspace stays in memory
    const on = () => window.location.reload();
    window.addEventListener(SIGNED_OUT, on);
    return () => window.removeEventListener(SIGNED_OUT, on);
  }, []);
  const signOut = async () => { await account("/auth/logout", { method: "POST" }).catch(() => undefined); history.replaceState(null, "", "/#/login"); window.location.reload(); };

  const token = route.query.get("token") || "";
  let body: React.ReactNode;
  if (stage.at === "wait") body = <div className="gate"><span className="spinner" /></div>;
  else if (stage.at === "lost") body = <Lost message={stage.message} />;
  else if (route.path[0] === "restore" && token) body = <Restore token={token} />;
  else if (route.path[0] === "refuse" && token) body = <Refuse token={token} onDone={enter} />;
  else if (route.path[0] in CONTRACT_PAGES && (token || stage.at === "in" || !route.query.has("login")))
    body = <Contract kind={CONTRACT_PAGES[route.path[0]]} token={token} signedIn={stage.at === "in"} />;
  else if (stage.at === "out" && (route.path[0] === "welcome" || !window.location.hash.replace(/^#\/?/, ""))) body = <Welcome />;
  else if (stage.at === "out" || (route.path[0] === "reset" && token)) body = <SignedOut onDone={enter} />;
  else if (["verify", "email"].includes(route.path[0]) && token) body = <Verify token={token} change={route.path[0] === "email"} onDone={enter} />;
  else if (route.path[0] === "invitation" && token) body = <Invitation token={token} me={stage.me} onSignOut={signOut} />;
  else if (stage.locked && route.path[0] !== "new-space") body = <Session.Provider value={{ me: stage.me, space: null as never, reload: enter }}><Locked space={stage.locked} onSignOut={signOut} /></Session.Provider>;
  else if (!stage.space || route.path[0] === "new-space") body = <NewSpace me={stage.me} onCancel={stage.space || stage.locked ? () => go("dashboard") : undefined} onSignOut={signOut} />;
  else return <Session.Provider value={{ me: stage.me, space: stage.space, reload: enter }}><Shell route={route} signOut={signOut} /></Session.Provider>;
  return <><Suspense fallback={null}>{body}</Suspense><Toasts /></>;
}

function Shell({ route, signOut }: { route: Route; signOut: () => void }) {
  const { me, space } = useSession();
  // slicing is a tab of the 3D Studio, as on the desktop (#/slicing[/<job>])
  const page = route.path[0] === "slicing" ? "studio" : PAGES.has(route.path[0]) ? route.path[0] : "dashboard";
  const kept = useRef<Record<string, Route>>({});
  const { setTheme } = useAppearance();
  const [navOpen, setNavOpen] = useState(false);
  const unread = useStore((s) => s.unread);
  const org = payer(me, space.organization.id);
  const connected = useStore((s) => s.connected);
  useEffect(() => setNavOpen(false), [route.path.join("/")]);
  useOpened(route.path);
  useEffect(() => { keepPush().catch(() => undefined); }, []);
  useEffect(() => {
    let stop: (() => void) | undefined, gone = false;
    startLive().then((f) => (gone ? f() : (stop = f)));
    return () => { gone = true; stop?.(); };
  }, []);
  kept.current[page] = route;       // like the desktop: a visited page stays as it was left
  return (
    <div className={`app ${navOpen ? "nav-open" : ""}`} onClick={(e) => { if (navOpen && (e.target as HTMLElement).classList.contains("app")) setNavOpen(false); }}>
      <aside className="sidebar">
        <div className="brand"><Logo /> <span>PRINT <span className="os">OS</span></span></div>
        <div className="space-pick"><Menu label={space.name} title={tr("Changer d'espace")} items={[
          ...me.workspaces.filter((w) => w.id !== space.id).map((w) => ({ label: w.name, icon: "right", hint: w.organization.name, onClick: () => openSpace(w.id) })),
          { label: tr("Nouvel espace…"), icon: "plus", onClick: () => go("new-space") },
        ]} /></div>
        <nav className="nav">
          {NAV.map((g, i) => (
            <div key={i}>
              {g.section && <div className="nav-section">{g.section}</div>}
              {g.items.filter(([, , , m]) => !m || (m === "assistant" ? has(m) : space.modules.includes(m))).map(([k, label, icon]) => (
                <a key={k} href={`#/${k}`} className={page === k ? "active" : ""}>
                  <Icon name={icon} /> <span className="label">{label}</span>
                  {k === "notifications" && unread > 0 && <span className="count">{unread > 99 ? "99+" : unread}</span>}
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot"><span className={`dot ${connected ? "ok" : "err"}`} /><span className="label">{connected ? tr("En direct") : tr("Reconnexion…")}</span></div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="btn ghost icon menu-btn" aria-label={tr("Menu")} onClick={() => setNavOpen(!navOpen)}><Icon name="menu" /></button>
          <button className="search" onClick={() => window.dispatchEvent(new Event("printos:palette"))} aria-label={tr("Palette de commandes")}>
            <Icon name="search" size={16} /><span className="faint">{tr("Rechercher, aller à, lancer une action…")}</span><kbd>Ctrl K</kbd></button>
          <div className="spacer" />
          <Menu label={me.user.name} title={me.user.email} items={[
            { label: tr("Mon compte"), icon: "settings", onClick: () => go("settings/account") },
            { label: tr("Se déconnecter"), icon: "right", onClick: signOut },
          ]} />
        </header>
        <main className={`content ${page === "studio" || page === "assistant" ? "flush" : ""}`}>
          {inTrouble(org) && page !== "settings" && <div className="callout warn unpaid"><span>{tr("Le paiement de l'abonnement de « {0} » a échoué.", { 0: org!.name })}</span>
            <button className="btn sm" onClick={() => go("settings/billing")}>{tr("Voir l'abonnement")}</button></div>}
          {Object.entries(kept.current).map(([name, r]) => (
            <div key={name} className="page-slot" hidden={name !== page}>
              <PageActive.Provider value={name === page}><Suspense fallback={<div className="row muted" style={{ padding: 24 }}><span className="spinner" /></div>}><Page name={name} route={r} /></Suspense></PageActive.Provider>
            </div>
          ))}
        </main>
      </div>
      <Toasts />
      <Palette setTheme={setTheme} />
    </div>
  );
}

const Page = memo(function Page({ name, route }: { name: string; route: Route }) {
  const id = route.path[1] ? Number(route.path[1]) : undefined;
  switch (name) {
    case "assistant": return has("assistant") ? <Assistant id={id} /> : <Dashboard />;
    case "printers": return <Printers id={id} />;
    case "inventory": return <Inventory tab={route.path[1]} />;
    case "control": return has("machine") ? <Control /> : <Dashboard />;
    case "queue": return <Queue />;
    case "plan": return <Plan />;
    case "prints": return <Prints id={id} />;
    case "maintenance": return <Maintenance />;
    case "postprocess": return <PostProcess />;
    case "studio": return <Studio path={route.path} query={route.query} />;
    case "library": return <Library />;
    case "costs": return <Costs />;
    case "search": return <SearchPage q={route.query.get("q") || ""} />;
    case "automations": return <Automations />;
    case "notifications": return <Notifications extra={<OnThisDevice />} />;
    case "bridges": return <Bridges />;
    case "members": return <Members />;
    case "settings": return <SettingsPage tab={route.path[1]} />;
    default: return <Dashboard />;
  }
});
