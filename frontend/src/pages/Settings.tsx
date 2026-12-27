import { useEffect, useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { del, fileUrl, get, isPhone, post, put, upload, waitJob } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { go } from "../lib/router";
import { setDesktopNotifications, toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Field, FilePick, Loading, NumInput, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { FfmpegSettings } from "./Camera";
import { lang, LANGS, setLang, tr, type Lang } from "../lib/i18n";
import { DriversSettings } from "./PrinterConnect";
import { SlicerSettings } from "./SlicerSettings";
import { pick } from "../lib/platform";
import { AccentPicker } from "../ui/AccentPicker";
import { AiSettings } from "./AiSettings";
import { CostSettings } from "./CostSettings";
import { CloudLink } from "./CloudLink";

type Tab = "general" | "ai" | "costs" | "backups" | "simulation" | "slicer" | "drivers" | "security";

export default function SettingsPage({ tab = "general" }: { tab?: string }) {
  const t = (["general", "ai", "costs", "backups", "simulation", "slicer", "drivers", "security"].includes(tab) ? tab : "general") as Tab;
  const { data, loading, reload } = useLoad(() => get("/settings"), [], false);
  if (loading && !data) return <Loading />;
  if (!data) return null;
  return (
    <>
      <div className="page-head"><h1>{tr("Paramètres")}</h1></div>
      <Tabs value={t} onChange={(v) => go(`settings/${v}`)} items={[["general", tr("Général")], ["ai", tr("Intelligence artificielle")], ["costs", tr("Coûts")], ["backups", tr("Sauvegardes")], ["simulation", tr("Simulation & vidéo")], ["slicer", tr("Trancheur")], ["drivers", tr("Pilotes d'imprimantes")], ["security", tr("Sécurité & journal")]]} />
      {t === "general" && <General s={data} reload={reload} />}
      {isPhone() && ["ai", "backups", "simulation", "slicer"].includes(t) && <div className="callout small" style={{ marginBottom: 14 }}>{tr("Depuis un téléphone, ces réglages sont en lecture seule : modifiez-les sur l'ordinateur.")}</div>}
      {t === "ai" && <fieldset className="plain" disabled={isPhone()}><AiSettings s={data} reload={reload} /></fieldset>}
      {t === "costs" && <CostSettings s={data} reload={reload} />}
      {t === "backups" && <Backups s={data} reload={reload} />}
      {t === "simulation" && <fieldset className="plain" disabled={isPhone()}><div className="grid cols-2"><Simulation s={data} reload={reload} /><FfmpegSettings /></div></fieldset>}
      {t === "security" && <Security s={data} />}
      {t === "slicer" && <fieldset className="plain" disabled={isPhone()}><SlicerSettings /></fieldset>}
      {t === "drivers" && <DriversSettings />}
    </>
  );
}

function General({ s, reload }: { s: any; reload: () => void }) {
  // glass effect: the one applied in this interface (kept locally, like the theme)
  const [f, setF] = useState(() => ({ ...s.general, glass: document.documentElement.getAttribute("data-glass") || s.general.glass || "light",
    accent: document.documentElement.getAttribute("data-accent") || "blue" }));
  const { busy, run } = useAsync();
  return (
    <div className="grid cols-2">
      <Card title={tr("Préférences")}>
        <div className="stack">
          <Field label="Langue · Language · Idioma" hint={tr("L'interface se recharge dans la langue choisie. L'assistant IA répond aussi dans cette langue.")}>
            <select value={lang} disabled={busy} onChange={(e) => { const l = e.target.value as Lang; run(async () => { await put("/settings/language", { language: l }); setLang(l); }); }}>
              {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
            </select></Field>
          <label className="check"><input type="checkbox" checked={f.desktop_notifications} onChange={(e) => setF({ ...f, desktop_notifications: e.target.checked })} />{tr("Notifications du système (application de bureau)")}</label>
          <Field label={tr("Thème")} hint={tr("S'applique tout de suite. Le bouton de la barre supérieure change aussi le thème.")}><select value={f.theme} onChange={(e) => { setF({ ...f, theme: e.target.value }); window.dispatchEvent(new CustomEvent("printos:set-theme", { detail: e.target.value })); }}><option value="system">{tr("Système")}</option><option value="light">{tr("Clair")}</option><option value="dark">{tr("Sombre")}</option></select></Field>
          <div className="field"><span>{tr("Couleur principale")}</span>
            <AccentPicker value={f.accent || "blue"} onPick={(a) => setF({ ...f, accent: a })} />
            <span className="hint">{tr("Boutons, sélections, dégradés, fond et logo. S'applique tout de suite.")}</span></div>
          <Field label={tr("Effet verre")} hint={tr("Panneaux translucides qui laissent voir le dégradé du fond. « Fort » : effet verre liquide sur les cartes et les fenêtres. S'applique tout de suite.")}>
            <select value={f.glass || "light"} onChange={(e) => { setF({ ...f, glass: e.target.value }); window.dispatchEvent(new CustomEvent("printos:set-glass", { detail: e.target.value })); }}>
              <option value="off">{tr("Aucun")}</option><option value="light">{tr("Léger")}</option><option value="strong">{tr("Fort")}</option></select></Field>
          <Field label={tr("Épaisseur de paroi minimale par défaut (mm)")}><NumInput value={f.default_min_wall_mm} onChange={(v) => setF({ ...f, default_min_wall_mm: v || 0.8 })} /></Field>
          <button className="btn primary" disabled={busy} onClick={() => run(async () => { await put("/settings/general", f); setDesktopNotifications(f.desktop_notifications); reload(); }, tr("Préférences enregistrées"))}>{tr("Enregistrer")}</button>
        </div>
      </Card>
      <Card title={tr("À propos")}>
        <dl className="kv small">
          <dt>{tr("Version")}</dt><dd>{s.about.version}</dd>
          <dt>{tr("Schéma de données")}</dt><dd>v{s.about.schema}</dd>
          <dt>{tr("Dossier de données")}</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{s.about.data_dir}</dd>
        </dl>
      </Card>
      <PhoneAccess />
      <CloudLink />
    </div>
  );
}

/** QR code (SVG) of a text, drawn with qrcode-generator. */
function QrCode({ text, size = 200 }: { text: string; size?: number }) {
  const svg = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    const n = q.getModuleCount(), m = 4;   // quiet zone of 4 modules
    let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) d += `M${c + m} ${r + m}h1v1h-1z`;
    return { d, n: n + 2 * m };
  }, [text]);
  return (
    <svg width={size} height={size} viewBox={`0 0 ${svg.n} ${svg.n}`} shapeRendering="crispEdges" role="img" aria-label={tr("QR code")}
      style={{ background: "#fff", borderRadius: 10, display: "block" }}>
      <path d={svg.d} fill="#000" />
    </svg>
  );
}

/** Phone access from anywhere through the user's private Tailscale network (built-in helper, no Funnel). */
function Anywhere({ st, setSt }: { st: any; setSt: (s: any) => void }) {
  const ts = st.tailscale || {};
  const { busy, run } = useAsync();
  const [logout, setLogout] = useState(false);
  // follow the sign-in made in the browser, the certificate, the helper starting
  useEffect(() => {
    if (!ts.enabled) return;
    const t = setInterval(() => get("/remote").then(setSt).catch(() => undefined), ts.state === "Running" && ts.https ? 15000 : 2000);
    return () => clearInterval(t);
  }, [ts.enabled, ts.state, ts.https]);
  const set = (on: boolean) => run(async () => setSt(await put("/remote", { enabled: true, port: st.port, tailscale: on })));
  const open = (page: string) => run(() => post(`/remote/tailscale/open/${page}`));
  const waiting = <div className="row muted small"><span className="spinner" /> {tr("Connexion à Tailscale…")}</div>;
  return (
    <div className="stack" style={{ borderTop: "1px solid var(--border)", paddingTop: 14, gap: 10 }}>
      <strong className="row" style={{ gap: 8 }}><Icon name="shield" size={16} />{tr("Depuis n'importe où (Tailscale)")}{ts.state === "Running" && <Badge tone="ok" dot>{tr("connecté")}</Badge>}</strong>
      <div className="muted small">{tr("En 4G/5G ou sur un autre Wi-Fi, par votre réseau privé Tailscale : seuls vos appareils connectés au même compte Tailscale y ont accès, rien n'est ouvert sur internet. Rien à installer sur cet ordinateur.")}</div>
      {!ts.available ? <div className="callout warn small">{tr("Le module Tailscale n'est pas inclus dans cette installation.")}</div> : <>
        <label className="check"><input type="checkbox" checked={!!ts.enabled} disabled={busy} onChange={(e) => set(e.target.checked)} />{tr("Activer l'accès depuis n'importe où")}</label>
        {ts.enabled && (
          ts.state === "NeedsLogin" ? (ts.auth_url ? <div className="row wrap" style={{ gap: 16, alignItems: "flex-start" }}>
            <div className="stack small" style={{ flex: 1, minWidth: 220, gap: 8 }}>
              <strong>{tr("Connectez cet ordinateur à votre compte Tailscale")}</strong>
              <span className="muted">{tr("Gratuit pour un usage personnel : connexion avec un compte Google, Microsoft, Apple ou GitHub. À faire une seule fois.")}</span>
              <button className="btn primary" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={() => open("login")}>{tr("Se connecter à Tailscale")}</button>
              <span className="faint">{tr("La page s'ouvre dans le navigateur. Vous pouvez aussi scanner ce code avec le téléphone pour vous connecter depuis celui-ci.")}</span>
            </div>
            <QrCode text={ts.auth_url} size={130} />
          </div> : waiting)
          : ts.state === "NeedsMachineAuth" ? <div className="callout warn small">{tr("Cet ordinateur attend d'être approuvé dans la console d'administration Tailscale (page Machines).")}</div>
          : ts.state === "Running" ? <>
            {ts.pair_url && <div className="row wrap" style={{ gap: 16, alignItems: "flex-start" }}>
              <QrCode text={ts.pair_url} />
              <div className="stack small" style={{ flex: 1, minWidth: 220, gap: 6 }}>
                <strong>{tr("1. Sur le téléphone, installez l'appli Tailscale (App Store ou Google Play) et connectez-vous avec le même compte.")}</strong>
                <strong>{tr("2. Scannez ce QR code.")}</strong>
                <span className="muted">{tr("Ensuite, PRINT OS est accessible de partout tant que Tailscale est activé sur le téléphone.")}</span>
                <span className="muted">{tr("Adresse : {0}", { 0: ts.url })}</span>
                {ts.key_expiry ? <span className={ts.key_expiry * 1000 - Date.now() < 14 * 86400000 ? "callout warn" : "faint"}>{tr("Connexion Tailscale de cet ordinateur valable jusqu'au {0}. Vous serez prévenu une semaine avant. Pour ne plus avoir à la renouveler : console Tailscale, page Machines, « Disable key expiry ».", { 0: dateTime(ts.key_expiry) })}</span> : null}
                {!ts.https && <span className="faint">{tr("Pour une adresse sécurisée (HTTPS) et l'appli en plein écran sur Android : dans la console Tailscale, page DNS, activez MagicDNS et « HTTPS Certificates ». PRINT OS l'utilise automatiquement ensuite.")}</span>}
              </div>
            </div>}
            <div className="row wrap" style={{ gap: 8 }}>
              <button className="btn" disabled={busy} onClick={() => navigator.clipboard?.writeText(ts.pair_url).then(() => toast("success", tr("Lien copié")))}><Icon name="link" size={14} />{tr("Copier le lien")}</button>
              {!ts.https && <button className="btn" disabled={busy} onClick={() => open("dns")}>{tr("Ouvrir la console Tailscale")}</button>}
              <button className="btn danger" disabled={busy} onClick={() => setLogout(true)}>{tr("Déconnecter de Tailscale")}</button>
            </div>
          </>
          : ts.state === "Stopped" || ts.state === "Error" ? <div className="callout err small row wrap" style={{ gap: 8 }}>
            <span style={{ flex: 1 }}>{tr("Tailscale s'est arrêté.")} {ts.error}</span>
            <button className="btn sm" disabled={busy} onClick={() => set(true)}>{tr("Réessayer")}</button></div>
          : waiting)}
      </>}
      {logout && <Confirm title={tr("Déconnecter de Tailscale")} danger confirmLabel={tr("Déconnecter")} onClose={() => setLogout(false)}
        text={tr("Les téléphones ne pourront plus joindre PRINT OS hors du Wi-Fi. Pour le réactiver, il faudra se reconnecter à Tailscale.")}
        onConfirm={() => run(async () => { setSt(await post("/remote/tailscale/logout")); setLogout(false); })} />}
    </div>
  );
}

/** Phone access on the local network: on / off, QR code to pair a phone, revoke. Computer only. */
function PhoneAccess() {
  const [st, setSt] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [port, setPort] = useState<number | null>(null);
  const [which, setWhich] = useState(0);
  const [revoke, setRevoke] = useState(false);
  const { busy, run } = useAsync();
  useEffect(() => {
    get("/remote").then((r) => { setSt(r); setPort(r.port); }).catch((e) => setErr(e.status === 403 ? tr("L'accès depuis le téléphone se règle sur l'ordinateur.") : e.message));
  }, []);
  const save = (enabled: boolean) => run(async () => { const r = await put("/remote", { enabled, port: port || 8770 }); setSt(r); setWhich(0); });
  const url = st?.pair_urls?.[which];
  return (
    <Card title={<span className="row"><Icon name="phone" size={16} />{tr("Téléphone")}{st?.running && <Badge tone="ok" dot>{tr("activé")}</Badge>}</span>}>
      <div className="stack">
        {err ? <div className="muted small">{err}</div> : !st ? <Loading /> : <>
          <div className="muted small">{tr("Pilotez l'atelier depuis le navigateur de votre téléphone ou d'une tablette connectés au même réseau Wi-Fi que cet ordinateur. PRINT OS doit rester ouvert sur l'ordinateur.")}</div>
          <label className="check"><input type="checkbox" checked={st.enabled} disabled={busy} onChange={(e) => save(e.target.checked)} />{tr("Autoriser l'accès depuis le réseau local")}</label>
          {st.error && <div className="callout err small">{st.error}</div>}
          {st.enabled && st.running && <>
            {url ? <div className="row wrap" style={{ gap: 16, alignItems: "flex-start" }}>
              <QrCode text={url} />
              <div className="stack small" style={{ flex: 1, minWidth: 220, gap: 6 }}>
                <strong>{tr("Scannez ce QR code avec l'appareil photo du téléphone.")}</strong>
                <span className="muted">{tr("Le téléphone est ensuite autorisé, même après un redémarrage. Pour l'utiliser comme une application : menu du navigateur › « Ajouter à l'écran d'accueil ».")}</span>
                {st.pair_urls.length > 1 && <Field label={tr("Adresse de l'ordinateur")} hint={tr("Si le téléphone n'y arrive pas, essayez une autre adresse.")}>
                  <select value={which} onChange={(e) => setWhich(Number(e.target.value))}>{st.addresses.map((a: string, i: number) => <option key={a} value={i}>{a}</option>)}</select></Field>}
                <span className="muted">{tr("Adresse : {0}", { 0: st.urls[which] })}</span>
                <span className="faint">{tr("Windows peut demander d'autoriser « printos-backend » dans le pare-feu : acceptez pour les réseaux privés. Le réseau Wi-Fi doit être défini comme privé.")}</span>
              </div>
            </div> : <div className="callout warn small">{tr("Aucune adresse sur un réseau local trouvée : connectez cet ordinateur au Wi-Fi ou au réseau de l'atelier.")}</div>}
            <div className="row wrap" style={{ gap: 8 }}>
              <button className="btn" disabled={busy} onClick={() => url && navigator.clipboard?.writeText(url).then(() => toast("success", tr("Lien copié")))}><Icon name="link" size={14} />{tr("Copier le lien")}</button>
              <button className="btn danger" disabled={busy} onClick={() => setRevoke(true)}>{tr("Révoquer les appareils")}</button>
            </div>
            {revoke && <Confirm title={tr("Révoquer les appareils")} danger confirmLabel={tr("Révoquer")} onClose={() => setRevoke(false)}
              text={tr("Tous les téléphones et tablettes associés perdent l'accès immédiatement. Un nouveau QR code est créé : scannez-le sur chaque appareil à garder.")}
              onConfirm={() => run(async () => { setSt(await post("/remote/revoke")); setRevoke(false); }, tr("Accès révoqué"))} />}
          </>}
          {st.enabled && st.running && <Anywhere st={st} setSt={setSt} />}
          <Field label={tr("Port")} hint={tr("8770 par défaut ; à changer seulement s'il est déjà pris.")}>
            <NumInput value={port ?? 8770} onChange={(v) => setPort(v ?? 8770)} /></Field>
          {st.enabled && port !== st.port && <button className="btn" disabled={busy} onClick={() => save(true)}>{tr("Appliquer le port")}</button>}
          <div className="faint small">{tr("Sécurité : toute personne sur ce réseau qui obtient le lien peut piloter l'atelier. Ne l'activez que sur un réseau de confiance, et n'ouvrez jamais ce port sur la box : depuis l'extérieur, utilisez l'accès Tailscale.")}</div>
        </>}
      </div>
    </Card>
  );
}

function Backups({ s, reload }: { s: any; reload: () => void }) {
  const { data: list, reload: reloadList } = useLoad(() => get("/backups"), [], false);
  const [f, setF] = useState(s.backup);
  const [restore, setRestore] = useState<string | null>(null);
  const [verify, setVerify] = useState<Record<string, any>>({});
  const [prog, setProg] = useState(false);
  const { busy, run } = useAsync();
  return (
    <div className="grid cols-3">
      <Card title={tr("Sauvegarde")}>
        <div className="stack">
          <div className="muted small">{tr("Base de données (instantané cohérent), fichiers 3D, miniatures, photos, pièces jointes, rapports et compétences. Les clés API ne sont jamais incluses.")}</div>
          <button className="btn primary" disabled={prog} onClick={() => run(async () => { setProg(true); try { const j = await post("/backups"); await waitJob(j.id); reloadList(); } finally { setProg(false); } }, tr("Sauvegarde créée"))}>{prog ? <span className="spinner" /> : <Icon name="database" />}{tr("Sauvegarder maintenant")}</button>
          <fieldset className="plain stack" disabled={isPhone()}>
          <Field label={tr("Sauvegardes automatiques conservées")}><NumInput value={f.keep} onChange={(v) => setF({ ...f, keep: Math.max(1, v || 10) })} /></Field>
          <label className="check small"><input type="checkbox" checked={f.include_simulations} onChange={(e) => setF({ ...f, include_simulations: e.target.checked })} />{tr("Inclure les résultats de simulation")}</label>
          <label className="check small"><input type="checkbox" checked={!!f.include_timelapses} onChange={(e) => setF({ ...f, include_timelapses: e.target.checked })} />{tr("Inclure les vidéos de timelapse (volumineux)")}</label>
          <button className="btn" disabled={busy} onClick={() => run(async () => { await put("/settings/backup", f); reload(); }, tr("Enregistré"))}>{tr("Enregistrer")}</button>
          <div className="faint small">{tr("Planification : activez le scénario « Sauvegarde quotidienne » dans")} <a href="#/automations">{tr("Automatisations")}</a>.</div>
          <FilePick accept=".zip" onFiles={(fs) => run(async () => { await upload("/backups/import", fs[0]); reloadList(); }, tr("Archive importée et vérifiée"))}><Icon name="upload" />{tr("Importer une archive")}</FilePick>
          </fieldset>
        </div>
      </Card>
      <Card title={tr("Archives")} pad={false} className="span-2">
        {list?.length === 0 ? <div className="card-body faint">{tr("Aucune sauvegarde.")}</div> : list?.map((b: any) => (
          <div key={b.name} className="list-item">
            <Icon name="database" />
            <div style={{ flex: 1, minWidth: 0 }}><div className="truncate mono small">{b.name}</div><div className="faint small">{dateTime(b.created_at)} · {bytes(b.size)}{verify[b.name] && (verify[b.name].ok ? tr(" · intègre ({0} fichiers)", { 0: verify[b.name].entries }) : ` · ${verify[b.name].error}`)}</div></div>
            {!isPhone() && <>
            <button className="btn sm" onClick={() => run(async () => setVerify({ ...verify, [b.name]: await post(`/backups/${b.name}/verify`) }))}>{tr("Vérifier")}</button>
            <a className="btn sm" href={fileUrl(`/backups/${b.name}/download`)} download><Icon name="download" size={14} /></a>
            <button className="btn sm" onClick={() => setRestore(b.name)}>{tr("Restaurer")}</button>
            <button className="btn ghost sm" onClick={() => run(async () => { await del(`/backups/${b.name}`); reloadList(); })}><Icon name="trash" size={14} /></button></>}
          </div>
        ))}
      </Card>
      {restore && <Confirm title={tr("Restaurer la sauvegarde")} danger confirmLabel={tr("Restaurer")} text={<>{tr("Toutes les données actuelles seront remplacées par")} <code>{restore}</code>{tr(". Une sauvegarde de sécurité de l'état actuel est créée automatiquement avant la restauration.")} <strong>{tr("Tous les départs programmés seront annulés et les machines repasseront en lancement manuel.")}</strong></>}
        onConfirm={async () => { const r = await post(`/backups/${restore}/restore`); toast("success", tr("Restauration terminée"), tr("Sauvegarde de sécurité : {0}", { 0: r.safety_backup })); setTimeout(() => window.location.reload(), 800); }} onClose={() => setRestore(null)} />}
    </div>
  );
}

function Simulation({ s, reload }: { s: any; reload: () => void }) {
  const [path, setPath] = useState(s.simulation.ccx_path || "");
  const st = s.simulation.tools;
  const { busy, run } = useAsync();
  return (
    <Card title={tr("Outils de simulation mécanique")}>
      <div className="stack">
        <dl className="kv">
          <dt>{tr("gmsh (maillage)")}</dt><dd>{st.gmsh.available ? <Badge tone="ok">{tr("disponible {0}", { 0: st.gmsh.version })}</Badge> : <Badge tone="err">{tr("absent")}</Badge>} {st.gmsh.error && <span className="faint small">{st.gmsh.error}</span>}</dd>
          <dt>{tr("CalculiX ccx (solveur)")}</dt><dd>{st.ccx.available ? <Badge tone="ok">{st.ccx.path}</Badge> : <Badge tone="err">{tr("introuvable")}</Badge>}</dd>
        </dl>
        <div className="callout small">{pick({ windows: <>{tr("CalculiX est un logiciel libre externe. Sous Windows, installez-le (par exemple via PrePoMax ou les binaires de calculix.de) puis indiquez le chemin de")} <code>ccx.exe</code></>, mac: <>{tr("CalculiX est un logiciel libre externe. Sur Mac, installez-le avec Homebrew :")} <code>brew install calculix-ccx</code>{tr(" (trouvé automatiquement), ou indiquez le chemin de")} <code>ccx</code></>, linux: <>{tr("CalculiX est un logiciel libre externe. Sous Linux, installez le paquet")} <code>calculix-ccx</code> {tr("de votre distribution (trouvé automatiquement), ou indiquez le chemin de")} <code>ccx</code></> })}{tr(". Sans lui, la simulation reste désactivée : aucun résultat n'est estimé.")}</div>
        <Field label={tr("Chemin de ccx (optionnel si dans le PATH)")}><input value={path} onChange={(e) => setPath(e.target.value)} placeholder={pick({ windows: tr("C:\\\\Program Files\\\\PrePoMax\\\\Solver\\\\ccx_dynamic.exe"), mac: "/opt/homebrew/bin/ccx", linux: "/usr/bin/ccx" })} /></Field>
        <button className="btn primary" disabled={busy} style={{ alignSelf: "flex-start" }} onClick={() => run(async () => { await put("/settings/simulation", { ccx_path: path || null }); reload(); }, tr("Enregistré"))}>{tr("Enregistrer")}</button>
      </div>
    </Card>
  );
}

function Security({ s }: { s: any }) {
  const [audit, setAudit] = useState<any[]>([]);
  useEffect(() => { get("/audit?limit=300").then(setAudit).catch(() => {}); }, []);
  const ss = s.security.secret_store;
  return (
    <div className="grid cols-3">
      <Card title={tr("Protection des données")}>
        <dl className="kv small">
          <dt>{tr("Stockage des secrets")}</dt><dd>{ss.secure ? <Badge tone="ok">{tr("Trousseau système")}</Badge> : <Badge tone="warn">{tr("Fichier chiffré local")}</Badge>}</dd>
          <dt>{tr("Détail")}</dt><dd>{ss.detail}</dd>
          <dt>{tr("API locale")}</dt><dd className="mono">{s.security.api_bind}</dd>
          <dt>{tr("Authentification")}</dt><dd>{s.security.auth}</dd>
          <dt>{tr("Données")}</dt><dd>{tr("Stockées localement (SQLite + fichiers). Seules les requêtes vers un fournisseur d'IA en ligne, un webhook configuré ou vos imprimantes sortent de la machine.")}</dd>
        </dl>
      </Card>
      <Card title={tr("Journal d'audit")} pad={false} className="span-2">
        <div style={{ maxHeight: 520, overflowY: "auto" }}>
          {audit.length === 0 ? <div className="card-body faint">{tr("Vide.")}</div> : audit.map((a) => (
            <div key={a.id} className="list-item small"><span className="faint nowrap">{dateTime(a.ts)}</span><Badge tone={a.actor === "assistant" ? "info" : ""}>{a.actor}</Badge><span className="mono">{a.action}</span><span className="faint truncate">{JSON.stringify(a.details)}</span></div>
          ))}
        </div>
      </Card>
    </div>
  );
}
