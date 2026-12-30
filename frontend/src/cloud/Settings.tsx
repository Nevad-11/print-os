// Settings of the workspace and of the signed-in person.
import { useState } from "react";
import { account, fileUrl, get, patch, post, put } from "../lib/api";
import type { Accent, Glass } from "../lib/appearance";
import { can, has } from "../lib/features";
import { ago, bytes } from "../lib/format";
import { lang, LANGS, setLang, tr, type Lang } from "../lib/i18n";
import { go } from "../lib/router";
import { useLoad } from "../lib/store";
import { AiSettings } from "../pages/AiSettings";
import { CostSettings } from "../pages/CostSettings";
import { SlicerSettings } from "../pages/SlicerSettings";
import { AccentPicker } from "../ui/AccentPicker";
import { Badge, Card, Empty, Field, Loading, Modal, Progress, Tabs, useAsync } from "../ui/kit";
import { Billing, payer } from "./Billing";
import { CopyLibrary } from "./Copy";
import { ImportWorkshop } from "./Import";
import { ChangeEmail, Prove, SecondFactor } from "./Protection";
import { openSpace, useSession, type OpenSpace } from "./session";

type Tab = "space" | "billing" | "ai" | "costs" | "slicer" | "security" | "account";

export default function CloudSettings({ tab }: { tab?: string }) {
  const { me, space } = useSession();
  const org = payer(me, space.organization.id);
  const tabs: [Tab, string][] = [["space", tr("Espace")], ...(org ? [["billing", tr("Abonnement")] as [Tab, string]] : []), ...(has("assistant") && can("workspace.manage") ? [["ai", tr("Intelligence artificielle")] as [Tab, string]] : []), ...(can("workshop.write") ? [["costs", tr("Coûts")] as [Tab, string]] : []), ...(has("slicing") && can("workshop.write") ? [["slicer", tr("Trancheur")] as [Tab, string]] : []),
    ...(can("devices.manage") ? [["security", tr("Journal de sécurité")] as [Tab, string]] : []), ["account", tr("Mon compte")]];
  const t = tabs.some(([k]) => k === tab) ? (tab as Tab) : "space";
  return (
    <>
      <div className="page-head"><h1>{tr("Paramètres")}</h1></div>
      <Tabs value={t} onChange={(v) => go(`settings/${v}`)} items={tabs} />
      {t === "space" && <SpaceSettings />}
      {t === "billing" && org && <Billing org={org} />}
      {t === "ai" && <Ai />}
      {t === "costs" && <Costs />}
      {t === "slicer" && <SlicerSettings />}
      {t === "security" && <SecurityLog />}
      {t === "account" && <Account />}
    </>
  );
}

function save(name: string, data: unknown) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 1)], { type: "application/json" }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
}
const today = () => new Date().toISOString().slice(0, 10);

const LIMIT: Record<string, string> = { printers: tr("Imprimantes de cet espace"), bridges: tr("Bridges de cet espace"), members: tr("Membres de l'organisation"), storage_mb: tr("Fichiers de cet espace"), assistant_messages: tr("Messages à l'assistant ce mois-ci"), workspaces: tr("Espaces de l'organisation") };

const amount = (k: string, n: number) => (k === "storage_mb" ? bytes(Math.round(n * 1024 * 1024)) : n);

function SpaceSettings() {
  const { me, space, reload } = useSession();
  const { data, loading, reload: again } = useLoad(() => get<OpenSpace>("/cloud"));
  const s = data || space;
  const [f, setF] = useState({ name: space.name, timezone: space.timezone });
  const [deleting, setDeleting] = useState(false);
  const [importing, setImporting] = useState(false);
  const { busy, run } = useAsync();
  const manage = can("workspace.manage");
  const pays = payer(me, space.organization.id);
  const zones: string[] = (Intl as any).supportedValuesOf?.("timeZone") || [f.timezone];
  return (
    <div className="grid cols-2">
      <Card title={tr("Espace de travail")}>
        <div className="stack" style={{ gap: 14 }}>
          <Field label={tr("Nom")}><input value={f.name} maxLength={120} disabled={!manage} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label={tr("Fuseau horaire")} hint={tr("Sert aux statistiques par jour, au plan de l'atelier et aux automatisations.")}><select value={f.timezone} disabled={!manage} onChange={(e) => setF({ ...f, timezone: e.target.value })}>
            {[...new Set([f.timezone, "UTC", ...zones])].map((z) => <option key={z}>{z}</option>)}</select></Field>
          {manage && <div><button className="btn primary" disabled={busy || !f.name.trim()} onClick={() => run(async () => { await patch("/cloud", { name: f.name.trim(), timezone: f.timezone }); await reload(); }, tr("Espace mis à jour"))}>{tr("Enregistrer")}</button></div>}
          <label className="check"><input type="checkbox" checked={s.emails} disabled={busy} onChange={(e) => { const receive = e.target.checked; run(async () => { await put("/cloud/emails", { receive }); again(); }, receive ? tr("Vous recevrez les e-mails de cet espace") : tr("Vous ne recevrez plus les e-mails de cet espace")); }} />
            <span>{tr("Recevoir les e-mails des automatisations de cet espace")}</span></label>
          {s.emails && !me.user.verified && <span className="faint small">{tr("Confirmez d'abord votre adresse, dans « Mon compte ».")}</span>}
        </div>
      </Card>
      <Card title={tr("Formule « {0} »", { 0: s.plan.name })}>
        <div className="stack" style={{ gap: 14 }}>
          {loading && !data ? <Loading /> : (["printers", "storage_mb", "assistant_messages", "bridges", "members", "workspaces"] as const).filter((k) => k !== "assistant_messages" || has("assistant")).map((k) => (
            <div key={k} className="meter small"><span>{LIMIT[k]}</span><span className="num muted">{amount(k, s.usage[k])} / {s.plan.limits[k] != null ? amount(k, s.plan.limits[k]!) : tr("illimité")}</span>
              {s.plan.limits[k] != null && <Progress value={s.usage[k] / Math.max(1, s.plan.limits[k]!)} tone={s.usage[k] >= s.plan.limits[k]! ? "warn" : ""} />}</div>
          ))}
          <div className="faint small">{tr("Une limite atteinte empêche d'ajouter, jamais d'accéder à ce qui existe.")}</div>
          {pays && <div><button className="btn" onClick={() => go("settings/billing")}>{pays.subscription ? tr("Gérer l'abonnement") : tr("Changer de formule…")}</button></div>}
        </div>
      </Card>
      {manage && <Card title={tr("Données de l'espace")}>
        <div className="stack"><span className="muted small">{tr("Reprenez l'atelier de l'application : imprimantes, stocks, impressions, entretien.")}</span>
          <div><button className="btn" onClick={() => setImporting(true)}>{tr("Importer depuis l'application…")}</button></div>
          {has("library") && <><span className="muted small" style={{ marginTop: 8 }}>{tr("Puis ses modèles 3D, les photos des impressions et les notes de l'assistant, copiés par le Bridge.")}</span>
            <CopyLibrary /></>}
          <span className="muted small" style={{ marginTop: 8 }}>{tr("Toutes les données de l'espace dans un fichier JSON lisible sans PRINT OS, et ses modèles, photos et timelapses dans une archive ZIP.")}</span>
          <div className="row wrap"><button className="btn" disabled={busy} onClick={() => run(async () => save(`printos-${today()}.json`, await get("/cloud/export")), tr("Export terminé"))}>{tr("Exporter les données")}</button>
            {s.usage.storage_mb > 0 && <a className="btn" href={fileUrl("/cloud/export/files")} download>{tr("Exporter les fichiers")}</a>}
            <button className="btn danger" onClick={() => setDeleting(true)}>{tr("Supprimer l'espace…")}</button></div></div>
      </Card>}
      {importing && <ImportWorkshop onDone={again} onClose={() => setImporting(false)} />}
      {deleting && <TypeToConfirm title={tr("Supprimer l'espace")} label={tr("Pour confirmer, saisissez le nom de l'espace : {0}", { 0: space.name })} button={tr("Supprimer définitivement")}
        text={<>{tr("Imprimantes, stocks, impressions, modèles, photos, timelapses, membres et Bridges de cet espace sont supprimés tout de suite et pour de bon. Exportez d'abord ce que vous voulez garder. Les données locales des Bridges ne changent pas.")}
          {pays?.subscription && <p>{tr("L'abonnement est celui de l'organisation : il continue. Pour l'arrêter, résiliez-le dans l'onglet « Abonnement ».")}</p>}</>}
        onConfirm={async (v) => { await post("/cloud/delete", { name: v }); openSpace(""); }} onClose={() => setDeleting(false)} />}
    </div>
  );
}

function TypeToConfirm({ title, text, label, button, onConfirm, onClose }: { title: string; text: React.ReactNode; label: string; button: string; onConfirm: (v: string) => Promise<unknown>; onClose: () => void }) {
  const [v, setV] = useState("");
  const { busy, run } = useAsync();
  return (
    <Modal title={title} onClose={onClose} footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn danger" disabled={busy || !v} onClick={() => run(() => onConfirm(v))}>{button}</button></>}>
      <div className="stack" style={{ gap: 14 }}><div>{text}</div><Field label={label}><input autoFocus value={v} onChange={(e) => setV(e.target.value)} autoComplete="off" /></Field></div>
    </Modal>
  );
}

function Ai() {
  const { data, reload } = useLoad(() => get("/settings"), [], false);
  return data ? <AiSettings s={data} reload={reload} /> : <Loading />;
}

function Costs() {
  const { data, reload } = useLoad(() => get("/settings"), [], false);
  return data ? <CostSettings s={data} reload={reload} /> : <Loading />;
}

const ACTION: Record<string, string> = {
  "workspace.create": tr("Espace créé"), "workspace.update": tr("Espace modifié"), "workspace.export": tr("Données exportées"), "workspace.import": tr("Atelier importé"),
  "member.invite": tr("Invitation envoyée"), "member.join": tr("Invitation acceptée"), "member.role": tr("Rôle changé"), "member.remove": tr("Membre retiré"),
  "bridge.pair": tr("Demande d'association d'un Bridge"), "bridge.approve": tr("Bridge approuvé"), "bridge.revoke": tr("Bridge révoqué"),
  "automation.create": tr("Automatisation créée"), "automation.update": tr("Automatisation modifiée"), "automation.delete": tr("Automatisation supprimée"),
  "organization.create": tr("Organisation créée"), "organization.rename": tr("Organisation renommée"), "organization.role": tr("Rôle dans l'organisation changé"), "organization.remove": tr("Membre retiré de l'organisation"), "factor.required": tr("Double authentification exigée des membres"), "factor.optional": tr("Double authentification rendue facultative"), "contract.termination": tr("Résiliation demandée"), "contract.withdrawal": tr("Rétractation demandée"), "billing.plan": tr("Formule changée"), "billing.checkout": tr("Page de paiement ouverte"), "billing.portal": tr("Page de l'abonnement ouverte"),
  "ai.settings": tr("Réglages de l'assistant modifiés"), "ai.key": tr("Clé d'IA enregistrée"), "ai.key.delete": tr("Clé d'IA supprimée"),
};

function SecurityLog() {
  const { data, loading } = useLoad(() => get<any[]>("/cloud/security-log"), [], false);
  if (loading && !data) return <Loading />;
  return <Card pad={false}>{data?.length === 0 ? <Empty icon="shield" title={tr("Rien pour l'instant")} /> : data?.map((l, i) => (
    <div key={i} className="list-item"><span className="faint small nowrap">{ago(new Date(l.at).getTime() / 1000)}</span><span style={{ flex: 1 }}>{ACTION[l.action] || l.action}{l.details?.sends?.length > 0 && <span className="faint small"> → {l.details.sends.join(", ")}</span>}</span><span className="muted small">{l.person || "—"}</span></div>))}</Card>;
}

function Account() {
  const { me, reload } = useSession();
  const [name, setName] = useState(me.user.name);
  const [pw, setPw] = useState({ current: "", password: "" });
  const [deleting, setDeleting] = useState(false), [moving, setMoving] = useState(false);
  const root = document.documentElement;
  const [look, setLook] = useState({ accent: (root.getAttribute("data-accent") || "blue") as Accent, glass: (root.getAttribute("data-glass") || "light") as Glass, theme: root.getAttribute("data-theme") || "system" });
  const { data: sessions, reload: again } = useLoad(() => account<any[]>("/me/sessions"), [], false);
  const { busy, run } = useAsync();
  const tell = (what: string, detail: string) => window.dispatchEvent(new CustomEvent(`printos:set-${what}`, { detail }));
  return (
    <div className="grid cols-2">
      <Card title={tr("Profil")}>
        <div className="stack" style={{ gap: 14 }}>
          <Field label={tr("Nom")}><input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
          <div className="field"><span>{tr("Adresse e-mail")}</span><div className="row wrap"><span>{me.user.email}</span>{me.user.verified ? <Badge tone="ok">{tr("Confirmée")}</Badge> : <><Badge tone="warn">{tr("À confirmer")}</Badge>
            <button className="btn sm" disabled={busy} onClick={() => run(() => account("/me/verification", { method: "POST" }), tr("E-mail envoyé"))}>{tr("Renvoyer le lien")}</button></>}
            <button className="btn sm" onClick={() => setMoving(true)}>{tr("Changer…")}</button></div></div>
          <div><button className="btn primary" disabled={busy || !name.trim()} onClick={() => run(async () => { await account("/me", { method: "PATCH", body: { name: name.trim() } }); await reload(); }, tr("Profil enregistré"))}>{tr("Enregistrer")}</button></div>
        </div>
      </Card>
      <Card title={tr("Affichage")}>
        <div className="stack" style={{ gap: 14 }}>
          <Field label="Langue · Language · Idioma"><select value={lang} onChange={(e) => { const l = e.target.value as Lang; account("/me", { method: "PATCH", body: { lang: l } }).catch(() => undefined).finally(() => setLang(l)); }}>
            {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}</select></Field>
          <Field label={tr("Thème")}><select value={look.theme} onChange={(e) => { setLook({ ...look, theme: e.target.value }); tell("theme", e.target.value); }}>
            <option value="system">{tr("Système")}</option><option value="light">{tr("Clair")}</option><option value="dark">{tr("Sombre")}</option></select></Field>
          <div className="field"><span>{tr("Couleur principale")}</span><AccentPicker value={look.accent} onPick={(a) => setLook({ ...look, accent: a })} /></div>
          <Field label={tr("Effet verre")}><select value={look.glass} onChange={(e) => { setLook({ ...look, glass: e.target.value as Glass }); tell("glass", e.target.value); }}>
            <option value="off">{tr("Aucun")}</option><option value="light">{tr("Léger")}</option><option value="strong">{tr("Fort")}</option></select></Field>
        </div>
      </Card>
      <Card title={tr("Mot de passe")}>
        <form className="stack" style={{ gap: 14 }} onSubmit={(e) => { e.preventDefault(); run(async () => { await account("/me/password", { body: pw }); setPw({ current: "", password: "" }); again(); }, tr("Mot de passe changé. Vos autres sessions sont fermées.")); }}>
          <input type="email" autoComplete="username" value={me.user.email} readOnly hidden />
          <Field label={tr("Mot de passe actuel")}><input type="password" autoComplete="current-password" required value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field>
          <Field label={tr("Nouveau mot de passe")}><input type="password" autoComplete="new-password" required value={pw.password} onChange={(e) => setPw({ ...pw, password: e.target.value })} /></Field>
          <div><button className="btn" type="submit" disabled={busy}>{tr("Changer")}</button></div>
        </form>
      </Card>
      {(me.user.second_factor.available || me.user.second_factor.on) && <SecondFactor />}
      <Card title={tr("Sessions ouvertes")} pad={false}>
        {sessions?.map((s) => <div key={s.id} className="list-item"><div style={{ flex: 1, minWidth: 0 }}><div className="truncate small">{s.user_agent || "—"}</div><div className="faint small">{ago(new Date(s.last_seen_at).getTime() / 1000)}</div></div>
          {s.current ? <Badge tone="ok">{tr("Cette session")}</Badge> : <button className="btn sm" disabled={busy} onClick={() => run(async () => { await account(`/me/sessions/${s.id}`, { method: "DELETE" }); again(); }, tr("Session fermée"))}>{tr("Fermer")}</button>}</div>)}
      </Card>
      <Card title={tr("Mes données")}>
        <div className="row wrap"><button className="btn" disabled={busy} onClick={() => run(async () => save(`printos-compte-${today()}.json`, await account("/me/export")), tr("Export terminé"))}>{tr("Exporter")}</button>
          <button className="btn danger" onClick={() => setDeleting(true)}>{tr("Supprimer mon compte…")}</button></div>
      </Card>
      {moving && <ChangeEmail onClose={() => setMoving(false)} />}
      {deleting && <Prove title={tr("Supprimer mon compte")} danger button={tr("Supprimer définitivement")}
        text={<>{tr("Votre compte est supprimé tout de suite et pour de bon, avec les espaces dont vous êtes la seule personne membre.")}
          {me.organizations.some((o) => o.subscription) && <p>{tr("Leur abonnement est résilié en même temps, sans remboursement automatique de la période en cours.")}</p>}</>}
        onConfirm={async (proof) => { await account("/me/delete", { body: proof }); openSpace("", "login"); }} onClose={() => setDeleting(false)} />}
    </div>
  );
}
