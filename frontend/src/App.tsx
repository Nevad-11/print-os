import { useEffect, useRef, useState } from "react";
import { get, initBackend, put } from "./lib/api";
import { go, useRoute } from "./lib/router";
import { setDesktopNotifications, startLive, useStore } from "./lib/store";
import { Icon } from "./ui/Icon";
import Dashboard from "./pages/Dashboard";
import Printers from "./pages/Printers";
import Studio from "./pages/Studio";
import Library from "./pages/Library";
import Inventory from "./pages/Inventory";
import Prints from "./pages/Prints";
import Costs from "./pages/Costs";
import Automations from "./pages/Automations";
import Assistant from "./pages/Assistant";
import SearchPage from "./pages/Search";
import Notifications from "./pages/Notifications";
import SettingsPage from "./pages/Settings";
import Queue from "./pages/Queue";
import Plan from "./pages/Plan";
import Maintenance from "./pages/Maintenance";
import PostProcess from "./pages/PostProcess";
import { lang, tr } from "./lib/i18n";

const NAV: { section?: string; items: [string, string, string][] }[] = [
  { items: [["dashboard", tr("Tableau de bord"), "dashboard"], ["assistant", tr("Assistant IA"), "chat"]] },
  { section: tr("Atelier"), items: [["printers", tr("Imprimantes"), "printer"], ["queue", tr("File d'attente"), "queue"], ["plan", tr("Plan de l'atelier"), "calendar"], ["prints", tr("Impressions"), "history"], ["postprocess", tr("Post-traitement"), "timer"], ["maintenance", tr("Entretien"), "wrench"], ["inventory", tr("Matériaux & stock"), "flask"]] },
  { section: "3D", items: [["studio", tr("3D Studio"), "cube"], ["library", tr("Bibliothèque"), "library"]] },
  { section: tr("Gestion"), items: [["costs", tr("Coûts"), "euro"], ["automations", tr("Automatisations"), "zap"], ["notifications", tr("Notifications"), "bell"], ["settings", tr("Paramètres"), "settings"]] },
];

type Theme = "system" | "light" | "dark";

function applyTheme(t: Theme) {
  if (t === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
  window.dispatchEvent(new Event("printos-theme"));
}

export default function App() {
  const route = useRoute();
  const [ready, setReady] = useState<"wait" | "ok" | string>("wait");
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("printos.theme") as Theme) || "system"; } catch { return "system"; }
  });
  const unread = useStore((s) => s.unread);
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => setNavOpen(false), [route.path.join("/")]);
  const connected = useStore((s) => s.connected);
  const version = useStore((s) => s.version);
  const [badges, setBadges] = useState({ timers: 0, due: 0 });
  useEffect(() => {
    if (ready !== "ok") return;
    const t = setTimeout(() => {
      Promise.all([get("/postprocess/timers?active=true"), get("/maintenance/tasks")])
        .then(([tm, mt]) => setBadges({ timers: tm.filter((x: any) => x.status === "running" || x.status === "paused").length, due: mt.filter((x: any) => x.state === "due").length }))
        .catch(() => undefined);
    }, 300);
    return () => clearTimeout(t);
  }, [version, ready]);

  useEffect(() => { applyTheme(theme); try { localStorage.setItem("printos.theme", theme); } catch { /* ignore */ } }, [theme]);

  useEffect(() => {
    let stop: (() => void) | undefined;
    (async () => {
      try {
        await initBackend();
        // the engine writes its messages (errors, notifications, plan, reports) in the interface's language
        await put("/settings/language", { language: lang }).catch(() => undefined);
        const s = await get("/settings");
        setDesktopNotifications(s.general?.desktop_notifications !== false);
        if (s.general?.theme && !localStorage.getItem("printos.theme")) setTheme(s.general.theme);
        stop = await startLive();
        setReady("ok");
      } catch (e: any) {
        setReady(e.message || tr("Connexion impossible"));
      }
    })();
    return () => stop?.();
  }, []);

  if (ready !== "ok") {
    return (
      <div style={{ display: "grid", placeItems: "center", height: "100vh" }}>
        <div className="stack" style={{ alignItems: "center", maxWidth: 460, textAlign: "center", padding: 16 }}>
          <img src="/icon.svg" width={48} height={48} alt="" />
          {ready === "wait" ? <div className="row muted"><span className="spinner" /> {tr("Démarrage du moteur PRINT OS…")}</div> : <>
            <strong>{tr("Moteur PRINT OS injoignable")}</strong>
            <div className="muted small">{ready}</div>
            <div className="faint small">{tr("En mode navigateur, démarrez le backend puis ouvrez l'interface avec")} <code>?token=…</code> {tr("(voir README).")}</div>
            <button className="btn" onClick={() => window.location.reload()}>{tr("Réessayer")}</button>
          </>}
        </div>
      </div>
    );
  }

  const page = route.path[0];
  const flush = page === "studio" || page === "assistant";
  return (
    <div className={`app ${navOpen ? "nav-open" : ""}`} onClick={(e) => { if (navOpen && (e.target as HTMLElement).classList.contains("app")) setNavOpen(false); }}>
      <aside className="sidebar">
        <div className="brand"><img src="/icon.svg" alt="" /> {tr("PRINT OS")}</div>
        <nav className="nav">
          {NAV.map((g, i) => (
            <div key={i}>
              {g.section && <div className="nav-section">{g.section}</div>}
              {g.items.map(([k, label, icon]) => (
                <a key={k} href={`#/${k}`} className={page === k ? "active" : ""}>
                  <Icon name={icon} /> {label}
                  {k === "notifications" && unread > 0 && <span className="count">{unread > 99 ? "99+" : unread}</span>}
                  {k === "postprocess" && badges.timers > 0 && <span className="count info">{badges.timers}</span>}
                  {k === "maintenance" && badges.due > 0 && <span className="count">{badges.due}</span>}
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="sidebar-foot"><span className={`dot ${connected ? "ok" : "err"}`} />{connected ? tr("Moteur connecté") : tr("Reconnexion…")}</div>
      </aside>
      <div className="main">
        <header className="topbar">
          <button className="btn ghost icon menu-btn" aria-label={tr("Menu")} onClick={() => setNavOpen(!navOpen)}><Icon name="layers" /></button>
          <GlobalSearch />
          <div className="spacer" />
          <button className="btn ghost icon" title={tr("Notifications")} onClick={() => go("notifications")} aria-label={tr("Notifications")}>
            <Icon name="bell" />
          </button>
          <button className="btn ghost icon" aria-label={tr("Thème")} title={tr("Thème : {0}", { 0: theme === "system" ? tr("système") : theme === "dark" ? tr("sombre") : tr("clair") })}
            onClick={() => setTheme(theme === "system" ? "dark" : theme === "dark" ? "light" : "system")}>
            <Icon name={theme === "dark" ? "moon" : theme === "light" ? "sun" : "eye"} />
          </button>
        </header>
        <main className={`content ${flush ? "flush" : ""}`}>
          <Page name={page} route={route} />
        </main>
      </div>
      <Toasts />
    </div>
  );
}

function Page({ name, route }: { name: string; route: ReturnType<typeof useRoute> }) {
  switch (name) {
    case "dashboard": return <Dashboard />;
    case "printers": return <Printers id={route.path[1] ? Number(route.path[1]) : undefined} />;
    case "studio": return <Studio query={route.query} />;
    case "library": return <Library />;
    case "inventory": return <Inventory tab={route.path[1]} />;
    case "prints": return <Prints id={route.path[1] ? Number(route.path[1]) : undefined} />;
    case "queue": return <Queue />;
    case "plan": return <Plan />;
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
}

export const KIND_LINK: Record<string, (id: number) => string> = {
  printer: (id) => `printers/${id}`,
  material: () => "inventory/materials",
  consumable: () => "inventory/consumables",
  profile: () => "inventory/profiles",
  print: (id) => `prints/${id}`,
  model: (id) => `studio?model=${id}`,
  conversation: (id) => `assistant/${id}`,
  memory: () => "assistant?memory=1",
  queue: () => "queue",
};
export const KIND_LABEL: Record<string, string> = {
  printer: tr("Imprimante"), material: tr("Matériau"), consumable: tr("Consommable"), profile: tr("Profil"), print: tr("Impression"),
  model: tr("Modèle 3D"), conversation: tr("Conversation"), memory: tr("Mémoire"), queue: tr("File d'attente"),
};

function GlobalSearch() {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (q.trim().length < 2) { setRes([]); return; }
    const t = setTimeout(() => get(`/search?q=${encodeURIComponent(q)}&limit=12`).then(setRes).catch(() => setRes([])), 180);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    const on = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", on);
    return () => document.removeEventListener("mousedown", on);
  }, []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key === "k") { e.preventDefault(); ref.current?.querySelector("input")?.focus(); } };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  return (
    <div className="search" ref={ref}>
      <Icon name="search" size={16} />
      <input placeholder={tr("Rechercher partout…  (Ctrl+K)")} value={q} onFocus={() => setOpen(true)} onChange={(e) => { setQ(e.target.value); setOpen(true); }}
        onKeyDown={(e) => { if (e.key === "Enter" && q.trim()) { setOpen(false); go(`search?q=${encodeURIComponent(q)}`); } }} aria-label={tr("Recherche globale")} />
      {open && res.length > 0 && (
        <div className="card" style={{ position: "absolute", top: 38, left: 0, right: 0, zIndex: 40, maxHeight: 420, overflowY: "auto" }}>
          {res.map((r) => (
            <a key={`${r.kind}-${r.id}`} className="list-item" href={`#/${KIND_LINK[r.kind]?.(r.id) || "dashboard"}`} onClick={() => setOpen(false)} style={{ color: "inherit", textDecoration: "none" }}>
              <span className="badge">{KIND_LABEL[r.kind] || r.kind}</span>
              <div style={{ minWidth: 0 }}><div className="truncate">{r.title}</div>{r.snippet && <div className="faint small truncate"><Snippet text={r.snippet} /></div>}</div>
            </a>
          ))}
          <a className="list-item small" href={`#/search?q=${encodeURIComponent(q)}`} onClick={() => setOpen(false)}>{tr("Tous les résultats →")}</a>
        </div>
      )}
    </div>
  );
}

function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return <div className="toasts" aria-live="polite">{toasts.map((t) => <div key={t.id} className={`toast ${t.level}`}><div className="t">{t.title}</div>{t.body && <div className="b">{t.body}</div>}</div>)}</div>;
}

export function Snippet({ text }: { text: string }) {
  // FTS5 snippet() marks matches with [ ]; render them as <mark> (no raw HTML).
  const parts = text.split(/(\[[^\]]*\])/g);
  return <>{parts.map((p, i) => (p.startsWith("[") && p.endsWith("]") ? <mark key={i}>{p.slice(1, -1)}</mark> : p))}</>;
}
