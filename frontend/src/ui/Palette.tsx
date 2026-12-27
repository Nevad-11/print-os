import { useEffect, useMemo, useRef, useState } from "react";
import { account, get, post, put } from "../lib/api";
import { LANGS, lang as currentLang, setLang, tr, trn, type Lang } from "../lib/i18n";
import { CMD_ICON, cmdLabel, KIND_LABEL, linkOf, type Cmd } from "../lib/links";
import { can, has, inCloud, type Module } from "../lib/features";
import { stateLabel } from "../lib/format";
import { go, runIntent } from "../lib/router";
import { toast, useStore } from "../lib/store";
import { Confirm } from "./kit";
import { Icon } from "./Icon";

export type Theme = "system" | "light" | "dark";
type Item = { id: string; group: string; label: string; hint?: string; icon: string; keys?: string; run: () => void };

/** Pages that are not in every copy of the interface (lib/features.ts). */
const NEEDS: Record<string, Module> = { control: "machine", queue: "queue", plan: "planner", studio: "library", slicing: "slicing", library: "library",
  automations: "automations", assistant: "assistant" };
const reachable = (page: string) => !NEEDS[page] || has(NEEDS[page]);

/** "g" then a key: go to a page. Kept in one place so the help screen and the palette show the same keys. */
export const GOTO: [string, string, () => string, string][] = [
  ["d", "dashboard", () => tr("Tableau de bord"), "dashboard"],
  ["p", "printers", () => tr("Imprimantes"), "printer"],
  ["c", "control", () => tr("Contrôle"), "activity"],
  ["q", "queue", () => tr("File d'attente"), "queue"],
  ["l", "plan", () => tr("Plan de l'atelier"), "calendar"],
  ["h", "prints", () => tr("Impressions"), "history"],
  ["t", "postprocess", () => tr("Post-traitement"), "timer"],
  ["m", "maintenance", () => tr("Entretien"), "wrench"],
  ["s", "inventory", () => tr("Matériaux & stock"), "flask"],
  ["3", "studio", () => tr("3D Studio"), "cube"],
  ["r", "slicing", () => tr("Tranchage"), "layers"],
  ["b", "library", () => tr("Bibliothèque"), "library"],
  ["e", "costs", () => tr("Coûts"), "euro"],
  ["u", "automations", () => tr("Automatisations"), "zap"],
  ["a", "assistant", () => tr("Assistant IA"), "chat"],
  ["n", "notifications", () => tr("Notifications"), "bell"],
  ["o", "settings", () => tr("Paramètres"), "settings"],
];

const fold = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const typing = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
};

/** Ctrl+K palette (pages, actions, printers, search) and the global keyboard shortcuts. */
export function Palette({ setTheme }: { setTheme: (t: Theme) => void }) {
  const [open, setOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const [found, setFound] = useState<any[]>([]);
  const [confirm, setConfirm] = useState<{ title: string; text: string; danger?: boolean; run: () => Promise<unknown> } | null>(null);
  const [printers, setPrinters] = useState<any[]>([]);
  const live = useStore((s) => s.printers);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);

  // global shortcuts
  useEffect(() => {
    let g = 0;
    const on = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); return; }
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || document.querySelector(".modal-back")) return;
      if (e.key === "?") { e.preventDefault(); setHelp(true); return; }
      if (e.key === "/") { e.preventDefault(); setOpen(true); return; }
      if (e.key === "g") { g = Date.now(); return; }
      if (Date.now() - g < 1200) {
        const hit = GOTO.find(([k, page]) => k === e.key.toLowerCase() && reachable(page));
        if (hit) { e.preventDefault(); go(hit[1]); }
        g = 0;
      }
    };
    window.addEventListener("keydown", on);
    const openEvt = () => setOpen(true);
    window.addEventListener("printos:palette", openEvt);
    return () => { window.removeEventListener("keydown", on); window.removeEventListener("printos:palette", openEvt); };
  }, []);

  useEffect(() => {
    if (!open) return;
    setQ(""); setIdx(0); setFound([]);
    get("/printers").then(setPrinters).catch(() => setPrinters([]));
    setTimeout(() => input.current?.focus(), 0);
  }, [open]);

  useEffect(() => {
    if (!open || q.trim().length < 2) { setFound([]); return; }
    const t = setTimeout(() => get(`/search?q=${encodeURIComponent(q)}&limit=8`).then(setFound).catch(() => setFound([])), 160);
    return () => clearTimeout(t);
  }, [q, open]);

  const close = () => setOpen(false);
  const command = (p: any, cmd: string, label: string) => setConfirm({
    title: label, danger: cmd === "stop",
    text: trn("Envoyer « {1} » à {0} machine ? Chaque imprimante exécute la commande elle-même ; tout est enregistré dans le journal d'audit.", "Envoyer « {1} » à {0} machines ? Chaque imprimante exécute la commande elle-même ; tout est enregistré dans le journal d'audit.", 1, { 1: label }) + ` (${p.name})`,
    run: async () => { await post(`/printers/${p.id}/command/${cmd}`); toast("success", label, p.name); },
  });

  const items: Item[] = useMemo(() => {
    const A = tr("Actions"), P = tr("Pages"), M = tr("Imprimantes");
    const only = (yes: boolean, ...items: Item[]) => (yes ? items : []);
    const out: Item[] = [
      ...only(has("files"), { id: "a-send", group: A, label: tr("Envoyer une impression"), icon: "upload", run: () => runIntent("dashboard", "print.send") }),
      ...only(has("queue") && can("workshop.write"), { id: "a-queue", group: A, label: tr("Ajouter une pièce à la file d'attente"), icon: "queue", run: () => runIntent("queue", "queue.new") }),
      ...only(can("workshop.write"), { id: "a-timer", group: A, label: tr("Démarrer un minuteur de post-traitement"), icon: "timer", run: () => runIntent("postprocess", "timer.new") }),
      ...only(can("printers.manage"), { id: "a-printer", group: A, label: tr("Ajouter une imprimante"), icon: "plus", run: () => go("printers?new=1") },
        { id: "a-find", group: A, label: tr("Rechercher des imprimantes"), icon: "search", run: () => go(inCloud() ? "bridges" : "printers?find=1") }),
      ...only(has("machine"), { id: "a-pause", group: A, label: tr("Mettre en pause toutes les impressions…"), hint: tr("Contrôle des machines"), icon: "pause", run: () => go("control") }),
      ...only(!inCloud(), { id: "a-backup", group: A, label: tr("Sauvegarder maintenant"), icon: "database", run: () => setConfirm({ title: tr("Sauvegarder maintenant"), text: tr("Crée une sauvegarde complète (rotation selon Paramètres › Sauvegardes)."), run: async () => { await post("/backups", {}); toast("success", tr("Sauvegarde lancée")); } }) }),
      { id: "a-theme-l", group: A, label: tr("Thème clair"), icon: "sun", run: () => setTheme("light") },
      { id: "a-theme-d", group: A, label: tr("Thème sombre"), icon: "moon", run: () => setTheme("dark") },
      { id: "a-theme-s", group: A, label: tr("Thème du système"), icon: "eye", run: () => setTheme("system") },
      ...LANGS.filter((l) => l.id !== currentLang).map((l) => ({ id: `a-lang-${l.id}`, group: A, label: `${tr("Langue")} : ${l.label}`, icon: "chat",
        run: () => { (inCloud() ? account("/me", { method: "PATCH", body: { lang: l.id } }) : put("/settings/language", { language: l.id })).catch(() => undefined).finally(() => setLang(l.id as Lang)); } })),
      { id: "a-help", group: A, label: tr("Raccourcis clavier"), keys: "?", icon: "info", run: () => setHelp(true) },
      ...GOTO.filter(([, page]) => reachable(page)).map(([k, page, label, icon]) => ({ id: `p-${page}`, group: P, label: label(), keys: `g ${k}`, icon, run: () => go(page) })),
    ];
    for (const p of printers) {
      const s = live[p.id] || p.live || {};
      out.push({ id: `m-${p.id}`, group: M, label: p.name, hint: s.state ? stateLabel(s) : "", icon: "printer", run: () => go(`printers/${p.id}`) });
      for (const c of (s.commands || []).filter((c: string) => ["pause", "resume", "stop"].includes(c) && can("printers.command")))
        out.push({ id: `m-${p.id}-${c}`, group: M, label: `${cmdLabel(c)} · ${p.name}`, icon: CMD_ICON[c as Cmd], run: () => command(p, c, cmdLabel(c)) });
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printers, live]);

  const words = fold(q).split(/\s+/).filter(Boolean);
  const shown: Item[] = [
    ...items.filter((it) => words.every((w) => fold(`${it.label} ${it.hint || ""} ${it.group}`).includes(w))),
    ...found.map((r: any) => ({ id: `r-${r.kind}-${r.id}`, group: tr("Résultats"), label: r.title, hint: KIND_LABEL[r.kind] || r.kind, icon: "search", run: () => go(linkOf(r)) })),
  ].slice(0, 60);
  useEffect(() => { setIdx(0); }, [q]);
  useEffect(() => { list.current?.querySelector(`[data-i="${idx}"]`)?.scrollIntoView({ block: "nearest" }); }, [idx]);

  const choose = (it: Item | undefined) => { if (!it) return; close(); it.run(); };
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(shown.length - 1, i + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(0, i - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); if (shown[idx]) choose(shown[idx]); else if (q.trim()) { close(); go(`search?q=${encodeURIComponent(q)}`); } }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  };

  let lastGroup = "";
  return (
    <>
      {open && (
        <div className="modal-back palette-back" onMouseDown={(e) => { if (e.target === e.currentTarget) close(); }}>
          <div className="palette" role="dialog" aria-label={tr("Palette de commandes")}>
            <div className="palette-input"><Icon name="search" size={16} />
              <input ref={input} value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey}
                placeholder={tr("Aller à, lancer une action, chercher… (↑↓ puis Entrée)")} aria-label={tr("Palette de commandes")} />
              <kbd>Esc</kbd>
            </div>
            <div className="palette-list" ref={list}>
              {shown.length === 0 && <div className="faint small" style={{ padding: 14 }}>{q.trim().length >= 2 ? tr("Aucun résultat — Entrée pour une recherche complète") : tr("Aucun résultat")}</div>}
              {shown.map((it, i) => {
                const head = it.group !== lastGroup ? <div className="palette-group">{it.group}</div> : null;
                lastGroup = it.group;
                return (
                  <div key={it.id}>
                    {head}
                    <div data-i={i} className={`palette-item ${i === idx ? "on" : ""}`} onMouseMove={() => setIdx(i)} onClick={() => choose(it)}>
                      <Icon name={it.icon} size={16} />
                      <span className="truncate" style={{ flex: 1 }}>{it.label}</span>
                      {it.hint && <span className="faint small truncate" style={{ maxWidth: 180 }}>{it.hint}</span>}
                      {it.keys && <kbd>{it.keys}</kbd>}
                    </div>
                  </div>);
              })}
            </div>
          </div>
        </div>
      )}
      {help && <ShortcutHelp onClose={() => setHelp(false)} />}
      {confirm && <Confirm title={confirm.title} danger={confirm.danger} confirmLabel={confirm.title} text={confirm.text} onConfirm={confirm.run} onClose={() => setConfirm(null)} />}
    </>
  );
}

function ShortcutHelp({ onClose }: { onClose: () => void }) {
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if (e.key === "Escape" || e.key === "?") onClose(); };
    window.addEventListener("keydown", on);
    return () => window.removeEventListener("keydown", on);
  }, [onClose]);
  const rows: [string, string][] = [
    ["Ctrl+K", tr("Palette de commandes : pages, actions, imprimantes, recherche")],
    ["/", tr("Ouvrir la palette")],
    ["?", tr("Afficher cette aide")],
    ["Esc", tr("Fermer une fenêtre")],
    ["[", tr("Réduire / agrandir le menu")],
    ...GOTO.filter(([, page]) => reachable(page)).map(([k, , label]) => [`g ${k}`, tr("Aller à : {0}", { 0: label() })] as [string, string]),
  ];
  return (
    <div className="modal-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal" role="dialog" aria-label={tr("Raccourcis clavier")}>
        <div className="modal-head"><h2>{tr("Raccourcis clavier")}</h2><button className="btn ghost icon" aria-label={tr("Fermer")} onClick={onClose}><Icon name="x" /></button></div>
        <div className="modal-body">
          <div className="shortcut-grid">{rows.map(([k, d]) => <div key={k} className="row" style={{ gap: 10 }}><kbd>{k}</kbd><span className="small">{d}</span></div>)}</div>
          <p className="faint small" style={{ marginTop: 12 }}>{tr("Les raccourcis à une touche sont ignorés pendant la saisie dans un champ.")}</p>
        </div>
      </div>
    </div>
  );
}
