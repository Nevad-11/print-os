import { useState } from "react";
import { get } from "../lib/api";
import { dateTime } from "../lib/format";
import { tr } from "../lib/i18n";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Empty, Field, Modal, NumInput } from "../ui/kit";
import { Icon } from "../ui/Icon";

export type DriverField = { key: string; label: string; type: string; required: boolean; default: any; placeholder?: string; hint?: string; secret: boolean };
export type Driver = { id: string; name: string; vendors: string[]; machines: string; kinds: string[]; transport: string; support: string; support_label: string; notes: string; docs_url?: string; discovery: boolean; http_probe: boolean; files: boolean; source: string; fields: DriverField[] };

const SUPPORT_TONE: Record<string, string> = { verified: "ok", spec: "info", community: "warn", plugin: "warn" };

export function useDrivers(wanted = true) {
  const { data } = useLoad(() => (wanted ? get("/printers/drivers") : Promise.resolve(undefined)), [wanted], false);
  return data as { drivers: Driver[]; plugin_errors: { file: string; error: string }[]; plugins_dir: string } | undefined;
}

export function SupportBadge({ d }: { d: Driver }) {
  return <Badge tone={SUPPORT_TONE[d.support] || ""}>{d.support_label}</Badge>;
}

/** Connection part of the printer form, built from the chosen driver's declared fields. */
export function ConnectionFields({ drivers, conn, setC, secret, setSecret, secretSaved, kind }: {
  drivers: Driver[]; conn: any; setC: (k: string, v: any) => void; secret: string; setSecret: (v: string) => void;
  secretSaved?: { configured: boolean; hint?: string }; kind?: string;
}) {
  const [finding, setFinding] = useState(false);
  const [found, setFound] = useState<any[] | null>(null);
  const d = drivers.find((x) => x.id === (conn.type || "none"));
  const choices = drivers.filter((x) => x.id === "none" || !kind || x.kinds.includes(kind));
  const find = async () => {
    setFinding(true);
    try { setFound(((await get(`/printers/discover?timeout=3&scan=${!!d?.http_probe}`)).found as any[]).filter((r) => r.driver === d?.id)); }
    catch (e: any) { toast("error", tr("Découverte"), e.message); } finally { setFinding(false); }
  };
  return (
    <div className="stack" style={{ gap: 10 }}>
      <Field label={tr("Protocole / marque")}>
        <select value={conn.type || "none"} onChange={(e) => { setFound(null); setC("type", e.target.value); }}>
          {choices.map((x) => <option key={x.id} value={x.id}>{x.name}{x.vendors.length ? ` — ${x.vendors.slice(0, 4).join(", ")}` : ""}</option>)}
        </select>
      </Field>
      {d && d.id !== "none" && <div className="callout small stack" style={{ gap: 4 }}>
        <div className="row wrap" style={{ gap: 6 }}><SupportBadge d={d} />{d.docs_url && <a href={d.docs_url} target="_blank" rel="noreferrer">{tr("Documentation du protocole")}</a>}</div>
        {d.machines && <div>{d.machines}</div>}
        {d.notes && <div className="muted">{d.notes}</div>}
      </div>}
      {d && <div className="form-grid">
        {d.fields.map((f) => f.secret ? (
          <Field key={f.key} label={f.label} hint={secretSaved?.configured ? tr("Enregistrée ({0}) — laisser vide pour conserver", { 0: secretSaved.hint }) : f.hint || tr("Stockée dans le trousseau du système")}>
            <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} autoComplete="off" />
          </Field>
        ) : f.type === "number" ? (
          <Field key={f.key} label={f.label} hint={f.hint}><NumInput value={conn[f.key] ?? f.default} onChange={(v) => setC(f.key, v)} /></Field>
        ) : (
          <Field key={f.key} label={f.label + (f.required ? " *" : "")} hint={f.hint}>
            <input value={conn[f.key] ?? ""} placeholder={f.placeholder || ""} onChange={(e) => setC(f.key, e.target.value)} />
          </Field>
        ))}
      </div>}
      {d?.discovery && <div className="stack" style={{ gap: 6 }}>
        <div><button type="button" className="btn sm" onClick={find} disabled={finding}>{finding ? <span className="spinner" /> : <Icon name="search" size={14} />}{d.transport === "usb" ? tr("Lister les ports") : tr("Rechercher sur le réseau")}</button></div>
        {found && (found.length === 0 ? <div className="callout warn small">{tr("Rien trouvé. Vérifiez que la machine est allumée, sur le même réseau (ou branchée), et que le pare-feu ne bloque pas PRINT OS.")}</div> :
          <div className="row wrap" style={{ gap: 6 }}>{found.map((r, i) => (
            <button key={i} type="button" className="btn sm" onClick={() => Object.entries(r.connection || {}).forEach(([k, v]) => setC(k, v))}>
              {r.name || r.model || r.host || r.port}{r.host ? ` — ${r.host}` : r.port ? ` — ${r.port}` : ""}{r.firmware ? ` (fw ${r.firmware})` : ""}</button>))}</div>)}
      </div>}
    </div>
  );
}

/** Looks for printers on the network and USB, then offers to add them. */
export function DiscoverModal({ onClose, onAdd }: { onClose: () => void; onAdd: (initial: any) => void }) {
  const drivers = useDrivers();
  const [scan, setScan] = useState(false);
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true); setRes(null);
    try { setRes(await get(`/printers/discover?timeout=4&scan=${scan}`)); } catch (e: any) { toast("error", tr("Découverte"), e.message); } finally { setBusy(false); }
  };
  const name = (id: string) => drivers?.drivers.find((d) => d.id === id)?.name || id;
  const kindOf = (r: any) => (r.driver === "sdcp" && !/centauri|neptune/i.test(`${r.model} ${r.name}`) ? "resin" : "fdm");
  return (
    <Modal title={tr("Rechercher des imprimantes")} onClose={onClose} wide footer={<><button className="btn" onClick={onClose}>{tr("Fermer")}</button>
      <button className="btn primary" onClick={run} disabled={busy}>{busy ? <span className="spinner" /> : <Icon name="search" />}{res ? tr("Relancer") : tr("Lancer la recherche")}</button></>}>
      <div className="stack">
        <div className="muted small">{tr("PRINT OS interroge les imprimantes Elegoo / Chitu (SDCP) et Bambu Lab qui s'annoncent sur le réseau, et liste les ports USB / série de ce PC.")}</div>
        <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={scan} onChange={(e) => setScan(e.target.checked)} style={{ marginTop: 2 }} />
          <span>{tr("Analyser aussi le réseau local pour Klipper / Moonraker, OctoPrint et PrusaLink")} <span className="faint">{tr("— interroge chaque adresse du réseau (/24) sur leurs ports habituels ; environ 10 s")}</span></span></label>
        {busy && <div className="row muted small"><span className="spinner" /> {tr("Recherche en cours…")}</div>}
        {res && (res.found.length === 0 ? <Empty icon="search" title={tr("Aucune imprimante trouvée")} text={tr("Vous pouvez toujours l'ajouter à la main avec son adresse IP ou son port USB.")} /> :
          <div className="table-wrap"><table className="table">
            <thead><tr><th>{tr("Machine")}</th><th>{tr("Protocole")}</th><th>{tr("Adresse")}</th><th>{tr("Firmware")}</th><th></th></tr></thead>
            <tbody>{res.found.map((r: any, i: number) => (
              <tr key={i}>
                <td>{r.name || r.model || "—"}{r.model && r.name && r.model !== r.name ? <div className="faint small">{r.model}</div> : null}</td>
                <td>{name(r.driver)}</td>
                <td className="mono small">{r.host || r.port || "—"}{r.usb ? <div className="faint">USB {r.usb}</div> : null}</td>
                <td className="small">{r.firmware || "—"}</td>
                <td>{r.known ? <Badge>{tr("Déjà ajoutée")}</Badge> :
                  <button className="btn sm primary" onClick={() => onAdd({ name: r.name || r.model || "", model: r.model || null, kind: kindOf(r), connection: r.connection })}><Icon name="plus" size={13} />{tr("Ajouter")}</button>}</td>
              </tr>))}</tbody>
          </table></div>)}
        {res && Object.keys(res.errors || {}).length > 0 && <div className="callout warn small">{Object.entries(res.errors).map(([k, v]) => <div key={k}>{name(k)} : {String(v)}</div>)}</div>}
        {res?.networks?.length > 0 && <div className="faint small">{tr("Réseaux analysés : {0}", { 0: res.networks.join(", ") })}</div>}
      </div>
    </Modal>
  );
}

const FEATURE: Record<string, string> = {
  PRINT_CONTROL: tr("Pause / reprise / arrêt"), FILE_TRANSFER: tr("Envoi de fichiers"), VIDEO_STREAM: tr("Caméra"), TEMPERATURES: tr("Températures"),
  LAYERS: tr("Couches"), JOB_HISTORY: tr("Historique des travaux"), SDCARD: tr("Carte SD"), AUTOREPORT_TEMP: tr("Rapport automatique des températures"),
};

/** What the machine itself reports: firmware, protocol version, model, features, and firmware history. */
export function MachineCard({ p }: { p: any }) {
  const d: Driver | null = p.driver;
  const det = p.detected;
  if (!d || d.id === "none") return null;
  return (
    <Card title={tr("Machine et firmware")}>
      <div className="stack" style={{ gap: 8 }}>
        <div className="row wrap" style={{ gap: 6 }}><strong>{d.name}</strong><SupportBadge d={d} /></div>
        {p.compat_warning && <div className="callout warn small">{p.compat_warning}</div>}
        {!det ? <div className="faint small">{tr("Les informations apparaîtront à la première connexion réussie.")}</div> : <>
          <dl className="kv">
            {det.model && <><dt>{tr("Modèle annoncé")}</dt><dd>{det.model}</dd></>}
            {det.firmware && <><dt>{tr("Firmware")}</dt><dd>{det.firmware}</dd></>}
            {det.protocol_version && <><dt>{tr("Version du protocole")}</dt><dd>{det.protocol_version}</dd></>}
            {det.server && <><dt>{tr("Logiciel")}</dt><dd>{det.server}</dd></>}
            {det.at && <><dt>{tr("Relevé le")}</dt><dd>{dateTime(det.at)}</dd></>}
          </dl>
          {det.features?.length > 0 && <div className="row wrap" style={{ gap: 4 }}>{det.features.map((f: string) => <span key={f} className="chip small">{FEATURE[f] || f}</span>)}</div>}
          {det.history?.length > 0 && <div className="small"><div className="faint">{tr("Changements de version")}</div>
            {det.history.slice(-5).reverse().map((h: any, i: number) => <div key={i}>{dateTime(h.at)} · {h.field === "firmware" ? tr("Firmware") : tr("Version du protocole")} : {h.from} → {h.to}</div>)}</div>}
        </>}
      </div>
    </Card>
  );
}

/** Settings › Drivers: every driver, how far it is checked, plugin folder and errors. */
export function DriversSettings() {
  const data = useDrivers();
  if (!data) return null;
  return (
    <div className="stack" style={{ gap: 16 }}>
      <Card title={tr("Pilotes d'imprimantes")} pad={false}>
        <div className="table-wrap"><table className="table">
          <thead><tr><th>{tr("Pilote")}</th><th>{tr("Machines")}</th><th>{tr("Vérification")}</th><th>{tr("Fonctions")}</th></tr></thead>
          <tbody>{data.drivers.filter((d) => d.id !== "none").map((d) => (
            <tr key={d.id}>
              <td><strong>{d.name}</strong>{d.source !== "builtin" && <div className="faint small">{tr("Fichier : {0}", { 0: d.source })}</div>}</td>
              <td className="small">{d.machines || d.vendors.join(", ")}</td>
              <td><SupportBadge d={d} /></td>
              <td className="small">{[d.discovery && tr("Détection automatique"), d.files && tr("Fichiers"), d.transport === "usb" ? "USB" : tr("Réseau")].filter(Boolean).join(" · ")}</td>
            </tr>))}</tbody>
        </table></div>
      </Card>
      <Card title={tr("Ajouter un constructeur (extensions)")}>
        <div className="stack small">
          <div>{tr("Déposez un fichier Python décrivant un pilote dans ce dossier, puis redémarrez PRINT OS :")}</div>
          <code className="mono" style={{ wordBreak: "break-all" }}>{data.plugins_dir}</code>
          <div className="callout warn">{tr("Une extension s'exécute avec les mêmes droits que PRINT OS : n'installez que des fichiers dont vous connaissez la provenance.")}</div>
          <div className="faint">{tr("Le format est décrit dans docs/drivers.md (dépôt GitHub).")}</div>
          {data.plugin_errors.map((e) => <div key={e.file} className="callout err">{e.file} : {e.error}</div>)}
        </div>
      </Card>
    </div>
  );
}
