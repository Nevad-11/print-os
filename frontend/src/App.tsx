import { applyDensity, applyHex, preference } from "./lib/preferences";
import { ACCENTS, type Accent, type Glass } from "./lib/appearance";
import { lazy, memo, Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import { get, initBackend, isTauri, put } from "./lib/api";
import { setCurrency } from "./lib/format";
import { go, useRoute, type Route } from "./lib/router";
import { PageActive } from "./lib/active";
import { setDesktopNotifications, startLive, toast, useStore } from "./lib/store";
import { Icon } from "./ui/Icon";
import Dashboard from "./pages/Dashboard";
const Printers = lazy(() => import("./pages/Printers"));
const Studio = lazy(() => import("./pages/Studio"));
const Library = lazy(() => import("./pages/Library"));
const Inventory = lazy(() => import("./pages/Inventory"));
const Prints = lazy(() => import("./pages/Prints"));
const Costs = lazy(() => import("./pages/Costs"));
const Automations = lazy(() => import("./pages/Automations"));
const Assistant = lazy(() => import("./pages/Assistant"));
const SearchPage = lazy(() => import("./pages/Search"));
const Notifications = lazy(() => import("./pages/Notifications"));
const SettingsPage = lazy(() => import("./pages/Settings"));
const Queue = lazy(() => import("./pages/Queue"));
const Plan = lazy(() => import("./pages/Plan"));
const Control = lazy(() => import("./pages/Control"));
const Maintenance = lazy(() => import("./pages/Maintenance"));
const PostProcess = lazy(() => import("./pages/PostProcess"));
import { lang, tr } from "./lib/i18n";
import { Palette, type Theme } from "./ui/Palette";

const mobileOrder = ["dashboard", "control", "queue", "assistant"];
const NAV: { section?: string; items: [string, string, string][] }[] = [
  { items: [["dashboard", tr("Tableau de bord"), "dashboard"], ["assistant", tr("Assistant IA"), "chat"]] },
  { section: tr("Atelier"), items: [["printers", tr("Imprimantes"), "printer"], ["control", tr("Contrôle"), "activity"], ["queue", tr("File d'attente"), "queue"], ["plan", tr("Plan de l'atelier"), "calendar"], ["prints", tr("Impressions"), "history"], ["postprocess", tr("Post-traitement"), "timer"], ["maintenance", tr("Entretien"), "wrench"], ["inventory", tr("Matériaux & stock"), "flask"]] },
  { section: "3D", items: [["studio", tr("3D Studio"), "cube"], ["library", tr("Bibliothèque"), "library"]] },
  { section: tr("Gestion"), items: [["costs", tr("Coûts"), "euro"], ["automations", tr("Automatisations"), "zap"], ["notifications", tr("Notifications"), "bell"], ["settings", tr("Paramètres"), "settings"]] },
];


/** The logo (public/logo.svg) drawn inline, so that its gradient follows the main colour. */
function Logo() {
  return (
    <svg viewBox="18 13 28 38" width="20" height="26" aria-hidden="true">
      <defs>
        <linearGradient id="brand-logo-g" gradientUnits="userSpaceOnUse" x1="0" y1="14" x2="0" y2="50">
          <stop offset="0" style={{ stopColor: "var(--brand-1)" }} /><stop offset="1" style={{ stopColor: "var(--brand-2)" }} />
        </linearGradient>
        <mask id="brand-logo-k" maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
          <rect width="64" height="64" fill="#fff" /><circle cx="32" cy="27" r="4.6" fill="#000" />
        </mask>
      </defs>
      <g fill="url(#brand-logo-g)" mask="url(#brand-logo-k)">
        <path d="M19 14H29V45a5 5 0 0 1-10 0Z" />
        <path d="M19 14H32A13 13 0 0 1 45 27A13 13 0 0 1 32 40A13 13 0 0 1 19 27Z" />
      </g>
    </svg>
  );
}


/** Main colour (Settings › General): accents, gradients, background tint and logo. */
function applyAccent(a: Accent) {
  applyHex(preference("hex") || "");
  if (a === "blue") document.documentElement.removeAttribute("data-accent");
  else document.documentElement.setAttribute("data-accent", a);
  window.dispatchEvent(new Event("printos-theme"));   // 3D views read the accent colour
}

/** Glass effect of the panels (Settings › General): none, light (default) or strong. */
function applyGlass(g: Glass) {
  document.documentElement.setAttribute("data-glass", g);
}

function applyTheme(t: Theme) {
  if (t === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
  window.dispatchEvent(new Event("printos-theme"));
}

export default function App() {
  const route = useRoute();
  const kept = useRef<Record<string, Route>>({});
  const scrolls = useRef<Record<string, number>>({});
  const content = useRef<HTMLElement>(null);
  // slicing is a tab of the 3D Studio (#/slicing[/<job>] keeps working)
  const shown = route.path[0] === "slicing" ? "studio" : PAGES.has(route.path[0]) ? route.path[0] : "dashboard";
  const [ready, setReady] = useState<"wait" | "ok" | string>("wait");
  const [unpaired, setUnpaired] = useState(false);
  // each tab keeps its own scroll position
  useLayoutEffect(() => { if (content.current) content.current.scrollTop = scrolls.current[shown] || 0; }, [shown, ready]);
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("printos.theme") as Theme) || "system"; } catch { return "system"; }
  });
  const [glass, setGlass] = useState<Glass>(() => {
    try { return (localStorage.getItem("printos.glass") as Glass) || "light"; } catch { return "light"; }
  });
  const [accent, setAccent] = useState<Accent>(() => {
    try { const a = localStorage.getItem("printos.accent") as Accent; return ACCENTS.includes(a) ? a : "blue"; } catch { return "blue"; }
  });
  const unread = useStore((s) => s.unread);
  const [navOpen, setNavOpen] = useState(false);
  const [compact, setCompact] = useState(() => { try { return localStorage.getItem("printos.nav") === "compact"; } catch { return false; } });
  useEffect(() => { try { localStorage.setItem("printos.nav", compact ? "compact" : "full"); } catch { /* ignore */ } }, [compact]);
  useEffect(() => {
    const on = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      if (e.key === "[" && !e.ctrlKey && !e.metaKey && !(el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName)))) setCompact((c) => !c);
    };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, []);
  useEffect(() => setNavOpen(false), [route.path.join("/")]);
  const connected = useStore((s) => s.connected);
  const version = useStore((s) => s.version);
  const [badges, setBadges] = useState({ timers: 0, due: 0, queue: 0 });
  const printing = useStore((s) => Object.values(s.printers).filter((x: any) => x?.state === "printing" || x?.state === "paused").length);
  useEffect(() => {
    if (ready !== "ok") return;
    const t = setTimeout(() => {
      Promise.all([get("/postprocess/timers?active=true"), get("/maintenance/tasks"), get("/queue")])
        .then(([tm, mt, q]) => setBadges({
          timers: tm.filter((x: any) => x.status === "running" || x.status === "paused").length,
          due: mt.filter((x: any) => x.state === "due").length,
          queue: q.filter((x: any) => x.status === "queued").reduce((n: number, x: any) => n + Math.max(0, x.quantity - x.done_count), 0),
        }))
        .catch(() => undefined);
    }, 300);
    return () => clearTimeout(t);
  }, [version, ready]);

  useEffect(() => { applyTheme(theme); try { localStorage.setItem("printos.theme", theme); } catch { /* ignore */ } }, [theme]);
  useEffect(() => { applyAccent(accent); try { localStorage.setItem("printos.accent", accent); } catch { /* ignore */ } }, [accent]);
  useEffect(() => { applyGlass(glass); try { localStorage.setItem("printos.glass", glass); } catch { /* ignore */ } }, [glass]);
  useEffect(() => applyDensity(preference("dense") === "1"), []);
  // theme and glass effect chosen in Settings › General: applied at once
  useEffect(() => {
    const on = (e: Event) => setTheme((e as CustomEvent<Theme>).detail);
    const onGlass = (e: Event) => setGlass((e as CustomEvent<Glass>).detail);
    const onAccent = (e: Event) => setAccent((e as CustomEvent<Accent>).detail);
    window.addEventListener("printos:set-theme", on);
    window.addEventListener("printos:set-glass", onGlass);
    window.addEventListener("printos:set-accent", onAccent);
    return () => {
      window.removeEventListener("printos:set-theme", on); window.removeEventListener("printos:set-glass", onGlass);
      window.removeEventListener("printos:set-accent", onAccent);
    };
  }, []);

  useEffect(() => {
    let stop: (() => void) | undefined;
    (async () => {
      try {
        await initBackend();
        void get("/diagnostics").then(d => { if (!d.ok) toast("warning", tr("Diagnostic au démarrage"), tr("Vérifiez les paramètres généraux.")); }).catch(() => {});
        // the engine writes its messages (errors, notifications, plan, reports) in the interface's language;
        // independent start-up requests go out together
        const [, s] = await Promise.all([put("/settings/language", { language: lang }).catch(() => undefined), get("/settings")]);
        setDesktopNotifications(s.general?.desktop_notifications !== false);
        setCurrency(s.costs?.currency);
        if (s.general?.theme && !localStorage.getItem("printos.theme")) setTheme(s.general.theme);
        if (s.general?.glass && !localStorage.getItem("printos.glass")) setGlass(s.general.glass);
        if (s.general?.accent && !localStorage.getItem("printos.accent")) setAccent(s.general.accent);
        stop = await startLive();
        setReady("ok");
      } catch (e: any) {
        // phone not (or no longer) paired: say how to pair it
        if (e?.status === 401 && !isTauri()) { setUnpaired(true); setReady(tr("Ce téléphone n'est pas autorisé : sur l'ordinateur, ouvrez PRINT OS › Paramètres › Général › Téléphone et scannez le QR code.")); }
        else setReady(e.message || tr("Connexion impossible"));
      }
    })();
    return () => stop?.();
  }, []);

  if (ready !== "ok") {
    return (
      <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
        <div className="stack" style={{ alignItems: "center", maxWidth: 460, textAlign: "center", padding: 16 }}>
          <img src="/icon.svg" width={56} height={56} alt="" />
          {ready === "wait" ? <div className="row muted"><span className="spinner" /> {tr("Démarrage du moteur PRINT OS…")}</div> : <>
            <strong>{unpaired ? tr("Appareil non associé") : tr("Moteur PRINT OS injoignable")}</strong>
            <div className="muted small">{ready}</div>
            {unpaired ? null : !isTauri() && !import.meta.env.DEV
              // a phone or tablet (phone access): the computer is off, asleep or on another network
              ? <div className="faint small">{tr("Vérifiez que l'ordinateur est allumé, que PRINT OS y est ouvert avec l'accès téléphone activé, et que cet appareil est sur le même réseau Wi-Fi.")}</div>
              : <div className="faint small">{tr("En mode navigateur, démarrez le backend puis ouvrez l'interface avec")} <code>?token=…</code> {tr("(voir README).")}</div>}
            <button className="btn" onClick={() => window.location.reload()}>{tr("Réessayer")}</button>
          </>}
        </div>
      </div>
    );
  }

  const page = shown;
  // every page visited stays mounted, hidden, with the last route it was shown with
  kept.current[page] = route;
  const flush = page === "studio" || page === "assistant";
  return (
    <div className={`app ${navOpen ? "nav-open" : ""} ${compact ? "nav-compact" : ""}`} onClick={(e) => { if (navOpen && (e.target as HTMLElement).classList.contains("app")) setNavOpen(false); }}>
      <aside className="sidebar">
        <div className="brand"><Logo /> <span>PRINT <span className="os">OS</span></span></div>
        <nav className="nav">
          {NAV.map((g, i) => (
            <div key={i}>
              {g.section && <div className="nav-section">{g.section}</div>}
              {g.items.map(([k, label, icon]) => (
                <a key={k} href={`#/${k}`} className={page === k ? "active" : ""} title={compact ? label : undefined}>
                  <Icon name={icon} /> <span className="label">{label}</span>
                  {k === "notifications" && unread > 0 && <span className="count">{unread > 99 ? "99+" : unread}</span>}
                  {k === "postprocess" && badges.timers > 0 && <span className="count info">{badges.timers}</span>}
                  {k === "maintenance" && badges.due > 0 && <span className="count">{badges.due}</span>}
                  {k === "control" && printing > 0 && <span className="count info" title={tr("Impressions en cours")}>{printing}</span>}
                  {k === "queue" && badges.queue > 0 && <span className="count muted" title={tr("Pièces à imprimer")}>{badges.queue}</span>}
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot"><span className={`dot ${connected ? "ok" : "err"}`} title={connected ? tr("Moteur connecté") : tr("Reconnexion…")} />
          <span className="label">{connected ? tr("Moteur connecté") : tr("Reconnexion…")}</span>
          <button className="btn ghost icon sm collapse-btn" onClick={() => setCompact(!compact)} title={compact ? tr("Agrandir le menu ( [ )") : tr("Réduire le menu ( [ )")} aria-label={compact ? tr("Agrandir le menu ( [ )") : tr("Réduire le menu ( [ )")}>
            <Icon name={compact ? "right" : "left"} size={14} /></button></div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="btn ghost icon menu-btn" aria-label={tr("Menu")} onClick={() => setNavOpen(!navOpen)}><Icon name="menu" /></button>
          <SearchLauncher />
          <div className="spacer" />
          <button className="btn ghost icon" title={tr("Notifications")} onClick={() => go("notifications")} aria-label={tr("Notifications")}>
            <Icon name="bell" />
          </button>
          <button className="btn ghost icon" aria-label={tr("Thème")} title={tr("Thème : {0}", { 0: theme === "system" ? tr("système") : theme === "dark" ? tr("sombre") : tr("clair") })}
            onClick={() => setTheme(theme === "system" ? "dark" : theme === "dark" ? "light" : "system")}>
            <Icon name={theme === "dark" ? "moon" : theme === "light" ? "sun" : "eye"} />
          </button>
        </header>
        <main ref={content} className={`content ${flush ? "flush" : ""}`} onScroll={(e) => { scrolls.current[page] = e.currentTarget.scrollTop; }}>
          {Object.entries(kept.current).map(([name, r]) => (
            <div key={name} className="page-slot" hidden={name !== page}>
              <PageActive.Provider value={name === page}><Suspense fallback={<div className="row muted" style={{ padding: 24 }}><span className="spinner" /></div>}><Page name={name} route={r} /></Suspense></PageActive.Provider>
            </div>
          ))}
        </main>
        <nav className="mobile-tabs">
          {NAV.flatMap(g => g.items).filter(([k]) => mobileOrder.includes(k)).sort(([a],[b]) => mobileOrder.indexOf(a) - mobileOrder.indexOf(b)).map(([k,label,icon]) =>
            <a key={k} href={`#/${k}`} aria-current={page===k?"page":undefined}><Icon name={icon}/><span>{label}</span></a>)}
          <button onClick={() => setNavOpen(true)}><Icon name="menu"/>{tr("Menu")}</button>
        </nav>
      </div>
      <Toasts />
      <Palette setTheme={setTheme} />
    </div>
  );
}

const PAGES = new Set(["dashboard", "printers", "studio", "library", "inventory", "prints", "queue", "plan", "control",
  "maintenance", "postprocess", "costs", "automations", "assistant", "search", "notifications", "settings"]);

// memo: a hidden page keeps the same route object, so it does not re-render with the shell
const Page = memo(function Page({ name, route }: { name: string; route: Route }) {
  switch (name) {
    case "dashboard": return <Dashboard />;
    case "printers": return <Printers id={route.path[1] ? Number(route.path[1]) : undefined} />;
    case "studio": return <Studio path={route.path} query={route.query} />;
    case "library": return <Library />;
    case "inventory": return <Inventory tab={route.path[1]} />;
    case "prints": return <Prints id={route.path[1] ? Number(route.path[1]) : undefined} />;
    case "queue": return <Queue />;
    case "plan": return <Plan />;
    case "control": return <Control />;
    case "maintenance": return <Maintenance />;
    case "postprocess": return <PostProcess />;
    case "costs": return <Costs />;
    case "automations": return <Automations />;
    case "assistant": return <Assistant id={route.path[1] ? Number(route.path[1]) : undefined} />;
    case "search": return <SearchPage q={route.query.get("q") || ""} />;
    case "notifications": return <Notifications />;
    case "settings": return <SettingsPage tab={route.path[1]} />;
    default: return <Dashboard />;
  }
});

function SearchLauncher() {
  return (
    <button className="search" onClick={() => window.dispatchEvent(new Event("printos:palette"))} aria-label={tr("Palette de commandes")}>
      <Icon name="search" size={16} />
      <span className="faint">{tr("Rechercher, aller à, lancer une action…")}</span>
      <kbd>Ctrl K</kbd>
    </button>
  );
}

function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return <div className="toasts" aria-live="polite">{toasts.map((t) => <div key={t.id} className={`toast ${t.level}`}><div className="t">{t.title}</div>{t.body && <div className="b">{t.body}</div>}</div>)}</div>;
}
