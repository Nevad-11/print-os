import { Fragment, useEffect, useState } from "react";
import { MachineControl } from "../ui/MachineControl";
import { del, get, patch, post, put } from "../lib/api";
import { ago, dateTime, duration, n1, n2, PRINT_STATUS, PRINTER_STATE, stateLabel } from "../lib/format";
import { CMD_ICON, cmdLabel, type Cmd } from "../lib/links";
import { go, useRoute } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, May, Modal, NumInput, Progress, Tabs, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { CameraLive, CameraTab, WatchCard } from "./Camera";
import { PrinterFiles, SendPrintModal } from "./Send";
import { MaintenancePanel } from "./Maintenance";
import { QueuePreview } from "./QueueActions";
import { can, has, inCloud } from "../lib/features";
import { tr } from "../lib/i18n";
import { ConnectionFields, DiscoverModal, MachineCard, useDrivers } from "./PrinterConnect";

export default function Printers({ id }: { id?: number }) {
  return id ? <PrinterDetail id={id} /> : <PrinterList />;
}

function PrinterList() {
  const route = useRoute();
  const { data, error, loading } = useLoad(() => get("/printers"));
  const live = useStore((s) => s.printers);
  const [creating, setCreating] = useState<any>(route.query.get("new") === "1" ? {} : null);
  const [discovering, setDiscovering] = useState(route.query.get("find") === "1");
  // the list may already be mounted (kept on another tab): react to ?new=1 / ?find=1 on each visit
  useEffect(() => { if (route.query.get("new") === "1") setCreating((c: any) => c || {}); }, [route.query.get("new")]);
  useEffect(() => { if (route.query.get("find") === "1") setDiscovering(true); }, [route.query.get("find")]);
  return (
    <>
      <div className="page-head"><h1>{tr("Imprimantes")}</h1><span className="spacer" />
        <May do="printers.manage">
          {/* in the cloud, only a Bridge can see the workshop's network */}
          <button className="btn" onClick={() => (inCloud() ? go("bridges") : setDiscovering(true))}><Icon name="search" />{tr("Rechercher des imprimantes")}</button>
          <button className="btn primary" onClick={() => setCreating({})}><Icon name="plus" />{tr("Ajouter")}</button>
        </May></div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : data?.length === 0 ? (
        <Card><Empty icon="printer" title={tr("Aucune imprimante")} text={tr("Ajoutez vos machines résine et FDM pour suivre leur état et leur historique.")} action={<May do="printers.manage"><button className="btn primary" onClick={() => setCreating({})}>{tr("Ajouter une imprimante")}</button></May>} /></Card>
      ) : (
        <div className="grid auto">
          {data?.map((p: any) => {
            const s = live[p.id] || p.live;
            const meta = PRINTER_STATE[s.state] || PRINTER_STATE.unknown;
            return (
              <div key={p.id} className="card model-card" onClick={() => go(`printers/${p.id}`)}>
                <div className="card-body stack">
                  <div className="row between"><strong className="truncate">{p.name}</strong><Badge tone={meta.tone} dot>{meta.label}</Badge></div>
                  <div className="muted small">{[p.manufacturer, p.model].filter(Boolean).join(" ") || "—"} · {p.kind === "resin" ? tr("Résine") : "FDM"}</div>
                  <div className="faint small">{p.build_x ? tr("{0} × {1} × {2} mm", { 0: n2(p.build_x), 1: n2(p.build_y), 2: n2(p.build_z) }) : tr("Volume non renseigné")} · {connLabel(p.connection?.type)}</div>
                  {(s.state === "printing" || s.state === "paused") && <><div className="small truncate">{s.filename}</div><Progress value={s.progress} /></>}
                </div>
              </div>
            );
          })}
        </div>
      )}
      {creating && can("printers.manage") && <PrinterForm initial={creating} onClose={() => { setCreating(null); if (route.query.get("new")) go("printers"); }} />}
      {discovering && <DiscoverModal onClose={() => { setDiscovering(false); if (route.query.get("find")) go("printers"); }} onAdd={(init) => { setDiscovering(false); setCreating(init); }} />}
    </>
  );
}

const TEMP_LABEL: Record<string, string> = {
  extruder: tr("Buse"), heater_bed: tr("Plateau"), chamber: tr("Caisson"), box: tr("Intérieur de la machine"),
  uv_led: tr("LED UV"),
};
const connLabel = (t?: string) => ({ sdcp: tr("SDCP (Wi-Fi)"), octoprint: "OctoPrint", moonraker: tr("Moonraker"), prusalink: "PrusaLink", bambu: "Bambu Lab", serial: "USB", bridge: tr("Par un Bridge"), none: tr("Sans connexion") } as Record<string, string>)[t || "none"] || t || "—";

/** Editable printer fields (backend/printos/api/schemas.py › PrinterIn). */
const PRINTER_FIELDS = ["name", "kind", "manufacturer", "model", "catalog_id", "serial", "build_x", "build_y", "build_z", "specs",
  "connection", "power_w", "purchase_price", "lifetime_hours", "hours_used", "notes"];

function PrinterForm({ printer, initial, onClose }: { printer?: any; initial?: any; onClose: () => void }) {
  const { data: catalog } = useLoad(() => get("/printers/catalog"), [], false);
  const drivers = useDrivers(!inCloud());
  const [f, setF] = useState<any>(() => printer ? { ...printer, connection: { type: "none", ...(printer.connection || {}) } }
    : { name: "", kind: "resin", specs: {}, ...(initial || {}), connection: { type: "none", ...(initial?.connection || {}) } });
  const [catalogId, setCatalogId] = useState<string>(printer?.catalog_id || "");
  const [apiKey, setApiKey] = useState("");
  const { busy, run } = useAsync();
  const cat = catalog?.find((c: any) => c.id === catalogId);
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const setC = (k: string, v: any) => setF((o: any) => ({ ...o, connection: { ...o.connection, [k]: v === "" ? null : v } }));

  const applyCatalog = (id: string) => {
    setCatalogId(id);
    const c = catalog?.find((x: any) => x.id === id);
    if (!c) return;
    setF((o: any) => ({ ...o, catalog_id: id, kind: c.kind, manufacturer: c.manufacturer, model: c.model, build_x: c.build_x, build_y: c.build_y, build_z: c.build_z, specs: c.specs, name: o.name || c.model, connection: { ...o.connection, type: c.connection_types[0] } }));
  };


  const save = () => run(async () => {
    // only the fields the form edits (PrinterIn on the engine side): the record also carries fields managed
    // elsewhere (camera, detected, live state…) that the engine refuses here
    const body: any = Object.fromEntries(PRINTER_FIELDS.filter((k) => k in f && !(k === "connection" && inCloud())).map((k) => [k, f[k]]));
    const saved = printer ? await patch(`/printers/${printer.id}`, body) : await post("/printers", body);
    if (apiKey) await put(`/printers/${saved.id}/api-key`, { value: apiKey });
    onClose();
    if (!printer) go(`printers/${saved.id}`);
  }, printer ? tr("Imprimante mise à jour") : tr("Imprimante ajoutée"));

  return (
    <Modal title={printer ? tr("Modifier l'imprimante") : tr("Ajouter une imprimante")} onClose={onClose} wide footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="stack" style={{ gap: 14 }}>
        {!printer && (
          <Field label={tr("Modèle du catalogue")} hint={tr("Les caractéristiques non publiées par le fabricant restent vides : complétez-les avec vos mesures.")}>
            <select value={catalogId} onChange={(e) => applyCatalog(e.target.value)}>
              <option value="">{tr("— Saisie manuelle —")}</option>
              {catalog?.map((c: any) => <option key={c.id} value={c.id}>{[c.manufacturer, c.model].filter(Boolean).join(" ")}</option>)}
            </select>
          </Field>
        )}
        {cat?.integration_notes && <div className="callout small">{cat.integration_notes}</div>}
        <div className="form-grid">
          <Field label={tr("Nom")}><input value={f.name || ""} onChange={(e) => set("name", e.target.value)} /></Field>
          <Field label={tr("Technologie")}><select value={f.kind} onChange={(e) => set("kind", e.target.value)}><option value="resin">{tr("Résine (MSLA/SLA)")}</option><option value="fdm">FDM</option></select></Field>
          <Field label={tr("Fabricant")}><input value={f.manufacturer || ""} onChange={(e) => set("manufacturer", e.target.value || null)} /></Field>
          <Field label={tr("Modèle")}><input value={f.model || ""} onChange={(e) => set("model", e.target.value || null)} /></Field>
          <Field label={tr("Volume X (mm)")}><NumInput value={f.build_x} onChange={(v) => set("build_x", v)} /></Field>
          <Field label={tr("Volume Y (mm)")}><NumInput value={f.build_y} onChange={(v) => set("build_y", v)} /></Field>
          <Field label={tr("Volume Z (mm)")}><NumInput value={f.build_z} onChange={(v) => set("build_z", v)} /></Field>
          <Field label={tr("N° de série")}><input value={f.serial || ""} onChange={(e) => set("serial", e.target.value || null)} /></Field>
          <Field label={tr("Puissance moyenne (W)")} hint={tr("Mesurée au wattmètre — sert au coût électrique")}><NumInput value={f.power_w} onChange={(v) => set("power_w", v)} /></Field>
          <Field label={tr("Prix d'achat")}><NumInput value={f.purchase_price} onChange={(v) => set("purchase_price", v)} /></Field>
          <Field label={tr("Durée de vie estimée (h)")} hint={tr("Pour l'amortissement")}><NumInput value={f.lifetime_hours} onChange={(v) => set("lifetime_hours", v)} /></Field>
          <Field label={tr("Heures déjà effectuées")}><NumInput value={f.hours_used} onChange={(v) => set("hours_used", v ?? 0)} /></Field>
        </div>
        <h3>{tr("Connexion")}</h3>
        {inCloud() ? <div className="faint small">{tr("L'adresse et le code d'accès de la machine se règlent sur le Bridge et n'en sortent pas. Une imprimante ajoutée ici à la main sert à tenir son historique, sans suivi en direct.")}</div>
          : drivers ? <ConnectionFields drivers={drivers.drivers} conn={f.connection} setC={setC} secret={apiKey} setSecret={setApiKey}
          secretSaved={printer?.api_key} kind={f.kind} /> : <Loading />}
        <Field label={tr("Notes")}><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value || null)} /></Field>
      </div>
    </Modal>
  );
}

function PrinterDetail({ id }: { id: number }) {
  const { data: p, error, loading, reload } = useLoad(() => get(`/printers/${id}`), [id]);
  const liveAll = useStore((s) => s.printers);
  const [tab, setTab] = useState<"overview" | "machine" | "camera" | "files" | "history" | "profiles" | "maintenance" | "log">(() => (new URLSearchParams(location.hash.split("?")[1] || "").get("tab") === "machine" ? "machine" : "overview"));
  const [sending, setSending] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState<null | { cmd: string }>(null);
  const [deleting, setDeleting] = useState(false);
  const [note, setNote] = useState({ kind: "maintenance", message: "" });
  const { run } = useAsync();
  const [events, setEvents] = useState<any[]>([]);
  useEffect(() => { get(`/printers/${id}/events?limit=200`).then(setEvents).catch(() => {}); }, [id, tab, p]);
  if (loading && !p) return <Loading />;
  if (!p) return <ErrorBox error={error} />;
  const s = liveAll[id] || p.live;
  const meta = PRINTER_STATE[s.state] || PRINTER_STATE.unknown;
  // in the cloud, connected means followed by a Bridge that is online
  const linked = inCloud() ? s.connection === "bridge" && s.state !== "bridge_offline" : p.connection?.type !== "none";

  return (
    <>
      <div className="page-head">
        <a href="#/printers" className="btn ghost sm">{tr("← Imprimantes")}</a>
        <h1>{p.name}</h1><Badge tone={meta.tone} dot>{stateLabel(s)}</Badge>
        <span className="spacer" />
        {linked && can("printers.command") && <button className="btn" onClick={() => run(() => post(`/printers/${id}/reconnect`), tr("Reconnexion lancée"))}><Icon name="refresh" />{tr("Reconnecter")}</button>}
        {linked && has("files") && <button className="btn primary" onClick={() => setSending(true)}><Icon name="upload" />{tr("Envoyer une impression")}</button>}
        <May do="printers.manage">
          <button className="btn" onClick={() => setEditing(true)}><Icon name="edit" />{tr("Modifier")}</button>
          {/* followed by a Bridge, it would come back: it is removed there first */}
          {s.connection !== "bridge" && <button className="btn danger" aria-label={tr("Supprimer")} onClick={() => setDeleting(true)}><Icon name="trash" /></button>}
        </May>
      </div>
      <Tabs value={tab} onChange={setTab} items={[["overview", tr("Vue d'ensemble")], ...(has("machine") && p.connection?.type && p.connection.type !== "none" ? [["machine", tr("Commandes machine")] as ["machine", string]] : []), ...(has("timelapses") && can("cameras.view") ? [["camera", can("printers.manage") ? tr("Caméra & timelapses") : tr("Timelapses")] as ["camera", string]] : []), ...(has("storage") && (!inCloud() || p.connection?.type === "bridge") ? [["files", tr("Fichiers")] as ["files", string]] : []), ["history", tr("Impressions ({0})", { 0: p.recent_prints.length })], ["profiles", tr("Profils ({0})", { 0: p.profiles.length })], ["maintenance", tr("Entretien")], ["log", tr("Journal")]]} />
      {tab === "overview" && (
        <div className="grid cols-2">
          <Card title={tr("État en direct")}>
            {s.state === "bridge_offline" ? (
              <div className="stack">
                <div className="callout warn small">{tr("Le Bridge qui suit cette machine est hors ligne : son état actuel est inconnu. L'imprimante, elle, continue normalement.")}</div>
                {s.last?.state && <div className="muted small">{tr("Dernier état reçu {0} : {1}", { 0: ago(s.updated_at), 1: (PRINTER_STATE[s.last.state] || PRINTER_STATE.unknown).label })}</div>}
              </div>
            ) : s.state === "unmonitored" ? <div className="muted">{tr("Aucune connexion configurée : l'état n'est pas surveillé. Les impressions se saisissent dans l'historique.")}</div> : (
              <div className="stack">
                {s.error && <div className="callout err small">{s.error}</div>}
                {(s.state === "printing" || s.state === "paused") && <>
                  <div className="row between"><strong className="truncate">{s.filename}</strong><span className="num">{Math.round((s.progress || 0) * 100)} %</span></div>
                  <Progress value={s.progress} />
                </>}
                <dl className="kv">
                  {s.layer_total != null && <><dt>{tr("Couche")}</dt><dd>{s.layer_current} / {s.layer_total}</dd></>}
                  {s.elapsed_s != null && <><dt>{tr("Écoulé")}</dt><dd>{duration(s.elapsed_s)}</dd></>}
                  {s.remaining_s != null && <><dt>{tr("Restant")}</dt><dd>{duration(s.remaining_s)}{s.remaining_is_estimate ? tr(" (estimation linéaire)") : ""}</dd></>}
                  {Object.entries(s.temperatures || {}).filter(([k]) => !k.endsWith("_target")).map(([k, v]: any) => <Fragment key={k}><dt>{TEMP_LABEL[k] || tr("Temp. {0}", { 0: k.replace("_", " ") })}</dt><dd>{v != null ? `${n1(v)} °C` : "—"}{s.temperatures[`${k}_target`] ? ` / ${n1(s.temperatures[`${k}_target`])} °C` : ""}</dd></Fragment>)}
                  {s.device && Object.entries(s.device).filter(([, v]) => v != null && v !== "").map(([k, v]: any) => <Fragment key={k}><dt>{k}</dt><dd className="small">{String(v)}</dd></Fragment>)}
                  <dt>{tr("Mise à jour")}</dt><dd>{s.updated_at ? dateTime(s.updated_at) : "—"}</dd>
                </dl>
                {s.commands?.some((c: string) => !c.startsWith("camera")) && can("printers.command") && <div className="row wrap">{s.commands.filter((c: string) => !c.startsWith("camera")).map((c: string) => <button key={c} className={`btn ${c === "stop" ? "danger" : ""}`} onClick={() => setConfirm({ cmd: c })}><Icon name={CMD_ICON[c as Cmd] || "camera"} />{cmdLabel(c)}</button>)}</div>}
                {s.control_locked && <div className="faint small">{tr("Pause, reprise et arrêt à distance ne sont pas autorisés sur ce Bridge. Cela se décide sur l'ordinateur du Bridge.")}</div>}
                {!s.commands?.some((c: string) => !c.startsWith("camera")) && s.online && !s.control_locked && <div className="faint small">{tr("Aucune commande disponible dans cet état (ou non annoncée par l'imprimante).")}</div>}
              </div>
            )}
          </Card>
          {has("cameras") && can("cameras.view") && (!inCloud() || s.has_camera) && <Card title={tr("Caméra en direct")} actions={has("camera setup") && can("printers.manage") && !(s.timelapse_locked && s.watch_locked) && <button className="btn ghost sm" onClick={() => setTab("camera")}>{tr("Réglages")}</button>}>
            {s.camera_locked ? <div className="faint small">{tr("Les caméras ne sont pas partagées par ce Bridge. Cela se décide sur l'ordinateur du Bridge.")}</div> : <CameraLive printerId={id} printing={s.state === "printing" || s.state === "paused" || p.recent_prints.some((r: any) => r.status === "printing")} />}
          </Card>}
          <MachineCard p={p} />
          {has("failure watch") && can("cameras.view") && (!inCloud() || s.has_camera) && <WatchCard printer={p} live={s} />}
          {has("queue") && <Card title={tr("File d'attente")} pad={false} actions={<a href="#/queue" className="small">{tr("Tout voir")}</a>}>
            <QueuePreview printer={p} />
          </Card>}
          <Card title={tr("Caractéristiques")}>
            <dl className="kv">
              <dt>{tr("Fabricant / modèle")}</dt><dd>{[p.manufacturer, p.model].filter(Boolean).join(" ") || "—"}</dd>
              <dt>{tr("Technologie")}</dt><dd>{p.kind === "resin" ? tr("Résine") : "FDM"}</dd>
              <dt>{tr("Volume d'impression")}</dt><dd>{p.build_x ? tr("{0} × {1} × {2} mm", { 0: n2(p.build_x), 1: n2(p.build_y), 2: n2(p.build_z) }) : "—"}</dd>
              <dt>{tr("Puissance")}</dt><dd>{p.power_w ? `${p.power_w} W` : <span className="faint">{tr("non renseignée")}</span>}</dd>
              <dt>{tr("Heures d'utilisation")}</dt><dd>{n1(p.hours_used)} h{p.lifetime_hours ? ` / ${n1(p.lifetime_hours)} h` : ""}</dd>
              <dt>{tr("Connexion")}</dt><dd>{connLabel(p.connection?.type)} {p.connection?.host || p.connection?.base_url || ""}</dd>
              {Object.entries(p.specs || {}).map(([k, v]: any) => <Fragment key={k}><dt>{k.replace(/_/g, " ")}</dt><dd className="small">{Array.isArray(v) ? v.join(", ") : String(v)}</dd></Fragment>)}
            </dl>
            {p.catalog?.sources?.length > 0 && <div className="faint small" style={{ marginTop: 10 }}>{tr("Sources :")} {p.catalog.sources.map((u: string, i: number) => <a key={u} href={u} target="_blank" rel="noreferrer">[{i + 1}] </a>)}</div>}
          </Card>
          <Card title={tr("Notes")}><div className="muted" style={{ whiteSpace: "pre-wrap" }}>{p.notes || "—"}</div></Card>
        </div>
      )}
      {tab === "machine" && <MachineControl printerId={id} name={p.name} />}
      {tab === "camera" && <CameraTab printer={p} />}
      {tab === "maintenance" && <MaintenancePanel printer={p} />}
      {tab === "files" && <PrinterFiles printer={p} />}
      {sending && <SendPrintModal printerId={id} onClose={() => setSending(false)} />}
      {tab === "history" && (
        <Card pad={false}>{p.recent_prints.length === 0 ? <Empty icon="history" title={tr("Aucune impression")} /> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>{tr("Nom")}</th><th>{tr("Statut")}</th><th>{tr("Début")}</th><th>{tr("Durée")}</th></tr></thead><tbody>
            {p.recent_prints.map((r: any) => <tr key={r.id} className="clickable" onClick={() => go(`prints/${r.id}`)}><td>{r.name}</td><td><Badge tone={PRINT_STATUS[r.status]?.tone}>{PRINT_STATUS[r.status]?.label}</Badge></td><td>{dateTime(r.started_at)}</td><td>{duration(r.duration_s)}</td></tr>)}
          </tbody></table></div>)}</Card>
      )}
      {tab === "profiles" && (
        <Card pad={false} title={tr("Profils d'impression")} actions={<a href="#/inventory/profiles" className="small">{tr("Gérer les profils")}</a>}>
          {p.profiles.length === 0 ? <Empty icon="layers" title={tr("Aucun profil")} text={tr("Créez des profils (exposition, hauteur de couche, températures…) dans Matériaux › Profils.")} /> :
            p.profiles.map((pr: any) => <div key={pr.id} className="list-item"><strong>{pr.name}</strong><span className="faint small mono truncate">{JSON.stringify(pr.params)}</span></div>)}
        </Card>
      )}
      {tab === "log" && (
        <div className="grid cols-3">
          {can("workshop.write") && <Card title={tr("Ajouter une entrée")}>
            <div className="stack">
              <select value={note.kind} onChange={(e) => setNote({ ...note, kind: e.target.value })}><option value="maintenance">{tr("Maintenance")}</option><option value="part_change">{tr("Changement de pièce")}</option><option value="incident">{tr("Incident")}</option><option value="note">{tr("Note")}</option></select>
              <textarea value={note.message} onChange={(e) => setNote({ ...note, message: e.target.value })} placeholder={tr("ex. Remplacement du film FEP")} />
              <button className="btn primary" disabled={!note.message.trim()} onClick={() => run(async () => { await post(`/printers/${id}/events`, note); setNote({ ...note, message: "" }); reload(); }, tr("Entrée ajoutée"))}>{tr("Ajouter")}</button>
            </div>
          </Card>}
          <Card title={tr("Journal")} pad={false} className="span-2">
            {events.length === 0 ? <Empty icon="history" title={tr("Journal vide")} /> : events.map((e) => (
              <div key={e.id} className="list-item"><span className="faint small nowrap">{dateTime(e.ts)}</span><Badge tone={e.kind.includes("error") || e.kind === "incident" ? "err" : e.kind.includes("offline") ? "warn" : ""}>{e.kind}</Badge><span className="truncate">{e.message}</span></div>
            ))}
          </Card>
        </div>
      )}
      {editing && <PrinterForm printer={p} onClose={() => { setEditing(false); reload(); }} />}
      {confirm && <Confirm title={cmdLabel(confirm.cmd)} danger={confirm.cmd === "stop"} confirmLabel={cmdLabel(confirm.cmd)}
        text={<>{tr("Envoyer la commande")} <strong>{cmdLabel(confirm.cmd)}</strong>{" "}{tr("à « {0} » ? L'action est exécutée par l'imprimante et enregistrée dans le journal d'audit.", { 0: p.name })}</>}
        onConfirm={async () => { const r = await post(`/printers/${id}/command/${confirm.cmd}`); if (r.video_url) toast("info", tr("Flux caméra"), r.video_url); }} onClose={() => setConfirm(null)} />}
      {deleting && <Confirm title={tr("Supprimer l'imprimante")} danger confirmLabel={tr("Supprimer")} text={tr("La fiche, son journal et sa clé API seront supprimés. Les impressions restent dans l'historique (sans machine associée).")}
        onConfirm={async () => { await del(`/printers/${id}`); go("printers"); }} onClose={() => setDeleting(false)} />}
    </>
  );
}
