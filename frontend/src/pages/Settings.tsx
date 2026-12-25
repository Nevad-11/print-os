import { useEffect, useMemo, useState } from "react";
import qrcode from "qrcode-generator";
import { del, fileUrl, get, isPhone, post, put, upload, waitJob } from "../lib/api";
import { bytes, dateTime, setCurrency } from "../lib/format";
import { go } from "../lib/router";
import { setDesktopNotifications, toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Field, FilePick, Loading, NumInput, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { FfmpegSettings } from "./Camera";
import { lang, LANGS, setLang, tr, trn, type Lang } from "../lib/i18n";
import { DriversSettings } from "./PrinterConnect";
import { SlicerSettings } from "./SlicerSettings";
import { pick } from "../lib/platform";
import { ACCENTS, type Accent } from "../lib/appearance";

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
      {t === "ai" && <fieldset className="plain" disabled={isPhone()}><AI s={data} reload={reload} /></fieldset>}
      {t === "costs" && <CostSettings s={data} reload={reload} />}
      {t === "backups" && <Backups s={data} reload={reload} />}
      {t === "simulation" && <fieldset className="plain" disabled={isPhone()}><div className="grid cols-2"><Simulation s={data} reload={reload} /><FfmpegSettings /></div></fieldset>}
      {t === "security" && <Security s={data} />}
      {t === "slicer" && <fieldset className="plain" disabled={isPhone()}><SlicerSettings /></fieldset>}
      {t === "drivers" && <DriversSettings />}
    </>
  );
}

const ACCENT_NAME: Record<Accent, string> = {
  blue: tr("Bleu"), violet: tr("Violet"), pink: tr("Rose"), red: tr("Rouge"), orange: tr("Orange"), green: tr("Vert"), teal: tr("Turquoise"),
};
/** Swatch of each main colour: its gradient (same values as --pal-1 / --pal-2 in styles.css). */
const ACCENT_SWATCH: Record<Accent, string> = {
  blue: "linear-gradient(135deg, #7cc0ff, #3b3dff)", violet: "linear-gradient(135deg, #c9a2ff, #7b2ff2)",
  pink: "linear-gradient(135deg, #ffa3d1, #e3247f)", red: "linear-gradient(135deg, #ff9a8a, #e5243b)",
  orange: "linear-gradient(135deg, #ffc477, #f2620f)", green: "linear-gradient(135deg, #7ee0b0, #0f9d6b)",
  teal: "linear-gradient(135deg, #8ce6f0, #0b8fa8)",
};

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
            <div className="swatches" role="radiogroup" aria-label={tr("Couleur principale")}>
              {ACCENTS.map((a) => (
                <button key={a} type="button" role="radio" aria-checked={(f.accent || "blue") === a} title={ACCENT_NAME[a]} aria-label={ACCENT_NAME[a]}
                  className={(f.accent || "blue") === a ? "active" : ""} style={{ background: ACCENT_SWATCH[a] }}
                  onClick={() => { setF({ ...f, accent: a }); window.dispatchEvent(new CustomEvent("printos:set-accent", { detail: a })); }} />))}
            </div>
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

function AI({ s, reload }: { s: any; reload: () => void }) {
  const [cfg, setCfg] = useState<any>({ default_provider: s.ai.default_provider, max_steps: s.ai.max_steps, providers: s.ai.providers.map(({ api_key, ...p }: any) => p) });
  const keys: Record<string, any> = Object.fromEntries(s.ai.providers.map((p: any) => [p.id, p.api_key]));
  const [keyInput, setKeyInput] = useState<Record<string, string>>({});
  const [models, setModels] = useState<Record<string, string[]>>({});
  const [test, setTest] = useState<Record<string, any>>({});
  const { busy, run } = useAsync();
  const setP = (i: number, patch_: any) => setCfg((c: any) => ({ ...c, providers: c.providers.map((p: any, j: number) => (j === i ? { ...p, ...patch_ } : p)) }));
  const save = () => run(async () => { await put("/settings/ai", cfg); reload(); }, tr("Configuration IA enregistrée"));
  return (
    <div className="stack">
      <div className="callout small">{tr("Les clés API sont stockées dans le trousseau du système (Gestionnaire d'identification Windows, Trousseau macOS, trousseau de la session Linux), jamais dans la base de données ni dans les sauvegardes. Les modèles locaux (Ollama, LM Studio…) n'ont pas besoin de clé et les données ne quittent pas la machine.")}</div>
      <Card title={tr("Général")}>
        <div className="form-grid">
          <Field label={tr("Fournisseur par défaut")}><select value={cfg.default_provider} onChange={(e) => setCfg({ ...cfg, default_provider: e.target.value })}>{cfg.providers.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label={tr("Étapes d'outils max. par réponse")}><NumInput value={cfg.max_steps} onChange={(v) => setCfg({ ...cfg, max_steps: Math.max(1, Math.min(30, v || 10)) })} /></Field>
        </div>
      </Card>
      {cfg.providers.map((p: any, i: number) => (
        <Card key={p.id} title={<span className="row">{p.name}<Badge tone={p.enabled ? "ok" : ""}>{p.enabled ? tr("activé") : tr("désactivé")}</Badge>{p.type !== "openai_compatible" && <Badge tone={keys[p.id]?.configured ? "ok" : "warn"}>{keys[p.id]?.configured ? tr("clé {0}", { 0: keys[p.id].hint }) : tr("clé manquante")}</Badge>}</span>}
          actions={cfg.providers.length > 1 && !["anthropic", "openai", "ollama"].includes(p.id) ? <button className="btn ghost sm" onClick={() => setCfg({ ...cfg, providers: cfg.providers.filter((_: any, j: number) => j !== i) })}><Icon name="trash" size={14} /></button> : undefined}>
          <div className="form-grid">
            <label className="check full"><input type="checkbox" checked={p.enabled} onChange={(e) => setP(i, { enabled: e.target.checked })} />{tr("Activer ce fournisseur")}</label>
            <Field label={tr("Nom affiché")}><input value={p.name} onChange={(e) => setP(i, { name: e.target.value })} /></Field>
            <Field label={tr("Type")}><select value={p.type} onChange={(e) => setP(i, { type: e.target.value })}><option value="anthropic">{tr("Anthropic (Claude)")}</option><option value="openai">OpenAI</option><option value="openai_compatible">{tr("Compatible OpenAI (local / auto-hébergé)")}</option></select></Field>
            <Field label={tr("Modèle")} hint={p.type === "anthropic" ? tr("Par défaut : claude-opus-5-5") : tr("Choisissez dans la liste ou saisissez l'identifiant exact")}>
              <div className="row"><input value={p.model} onChange={(e) => setP(i, { model: e.target.value })} list={`models-${p.id}`} />
                <button className="btn sm" disabled={busy} onClick={() => run(async () => { const m = await get(`/settings/ai/${p.id}/models`); setModels({ ...models, [p.id]: m }); toast("info", trn("{0} modèle disponible", "{0} modèles disponibles", m.length)); })}>{tr("Lister")}</button></div>
              <datalist id={`models-${p.id}`}>{(models[p.id] || []).map((m) => <option key={m} value={m} />)}</datalist>
            </Field>
            {p.type !== "anthropic" && <Field label={tr("URL de base")} hint={p.type === "openai_compatible" ? tr("Ollama : http://localhost:11434/v1 · LM Studio : http://localhost:1234/v1") : tr("Vide = api.openai.com")}><input value={p.base_url || ""} onChange={(e) => setP(i, { base_url: e.target.value || null })} /></Field>}
            {p.type === "anthropic" && <Field label={tr("Effort de raisonnement")} hint={tr("Plus élevé = plus approfondi mais plus lent et coûteux")}><select value={p.effort || "medium"} onChange={(e) => setP(i, { effort: e.target.value })}><option value="low">{tr("Faible")}</option><option value="medium">{tr("Moyen")}</option><option value="high">{tr("Élevé")}</option><option value="xhigh">{tr("Très élevé")}</option><option value="max">{tr("Maximal")}</option></select></Field>}
            <Field label={tr("Clé API")} hint={keys[p.id]?.configured ? tr("Une clé est enregistrée. Saisir une nouvelle valeur pour la remplacer.") : p.type === "openai_compatible" ? tr("Optionnelle pour un serveur local") : tr("Requise")}>
              <div className="row"><input type="password" autoComplete="off" value={keyInput[p.id] || ""} onChange={(e) => setKeyInput({ ...keyInput, [p.id]: e.target.value })} />
                <button className="btn sm" disabled={!keyInput[p.id]} onClick={() => run(async () => { await put(`/settings/ai/${p.id}/api-key`, { value: keyInput[p.id] }); setKeyInput({ ...keyInput, [p.id]: "" }); reload(); }, tr("Clé enregistrée dans le trousseau"))}>{tr("Enregistrer")}</button>
                {keys[p.id]?.configured && <button className="btn sm danger" onClick={() => run(async () => { await del(`/settings/ai/${p.id}/api-key`); reload(); }, tr("Clé supprimée"))}><Icon name="trash" size={14} /></button>}</div>
            </Field>
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn sm" disabled={busy} onClick={() => run(async () => { await put("/settings/ai", cfg); const r = await post(`/settings/ai/${p.id}/test`); setTest({ ...test, [p.id]: r }); })}><Icon name="activity" size={14} />{tr("Tester la connexion")}</button>
            {test[p.id] && (test[p.id].ok ? <Badge tone="ok">{tr("OK — {0} ({1} s)", { 0: test[p.id].model, 1: test[p.id].latency_s })}</Badge> : <span className="small" style={{ color: "var(--err)" }}>{test[p.id].error}</span>)}
          </div>
        </Card>
      ))}
      <div className="row wrap">
        <button className="btn" onClick={() => { const n = cfg.providers.length + 1; setCfg({ ...cfg, providers: [...cfg.providers, { id: `local${n}`, type: "openai_compatible", name: tr("Serveur local {0}", { 0: n }), model: "", base_url: "http://localhost:1234/v1", enabled: true }] }); }}><Icon name="plus" />{tr("Ajouter un fournisseur")}</button>
        <span className="spacer" /><button className="btn primary" disabled={busy} onClick={save}>{tr("Enregistrer la configuration")}</button>
      </div>
    </div>
  );
}

function CostSettings({ s, reload }: { s: any; reload: () => void }) {
  const [f, setF] = useState(s.costs);
  const { busy, run } = useAsync();
  return (
    <Card title={tr("Tarifs par défaut")}>
      <div className="form-grid">
        <Field label={tr("Devise (code ISO)")}><input value={f.currency} onChange={(e) => setF({ ...f, currency: e.target.value.toUpperCase().slice(0, 3) })} /></Field>
        <Field label={tr("Prix du kWh")} hint={tr("Voir votre facture d'électricité")}><NumInput value={f.electricity_price_kwh} onChange={(v) => setF({ ...f, electricity_price_kwh: v })} /></Field>
        <Field label={tr("Taux horaire main-d'œuvre")}><NumInput value={f.labor_rate_hour} onChange={(v) => setF({ ...f, labor_rate_hour: v })} /></Field>
        <Field label={tr("Provision pour échecs (%)")} hint={tr("Majoration couvrant les impressions ratées")}><NumInput value={f.failure_rate_pct} onChange={(v) => setF({ ...f, failure_rate_pct: v ?? 0 })} /></Field>
        <Field label={tr("Marge commerciale (%)")}><NumInput value={f.margin_pct} onChange={(v) => setF({ ...f, margin_pct: v ?? 0 })} /></Field>
      </div>
      <button className="btn primary" style={{ marginTop: 14 }} disabled={busy} onClick={() => run(async () => { await put("/settings/costs", f); setCurrency(f.currency); reload(); }, tr("Tarifs enregistrés"))}>{tr("Enregistrer")}</button>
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
