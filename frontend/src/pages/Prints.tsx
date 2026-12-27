import { Fragment, useState } from "react";
import { del, fileUrl, get, patch, post, upload } from "../lib/api";
import { preparePhoto } from "../lib/library";
import { dateTime, duration, money, n1, PRINT_STATUS, unitOf } from "../lib/format";
import { go } from "../lib/router";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, FilePick, Loading, May, Modal, NumInput, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { AskAssistant } from "../ui/AskAssistant";
import { can, has, inCloud } from "../lib/features";
import { TimelapseGallery } from "./Camera";
import { PrintPostProcess } from "./TimerControls";
import { tr, trn } from "../lib/i18n";

const PAGE = 50;

function toLocalInput(ts?: number | null) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
const fromLocalInput = (s: string) => (s ? new Date(s).getTime() / 1000 : null);

export default function Prints({ id }: { id?: number }) {
  const [status, setStatus] = useState("");
  const [printer, setPrinter] = useState("");
  const [page, setPage] = useState(0);
  const { data, error, loading } = useLoad(() => get(`/prints?limit=${PAGE}&offset=${page * PAGE}${status ? `&status=${status}` : ""}${printer ? `&printer_id=${printer}` : ""}`), [status, printer, page]);
  const { data: printers } = useLoad(() => get("/printers"));
  const [creating, setCreating] = useState(false);
  const pname = (pid: number) => printers?.find((p: any) => p.id === pid)?.name || "—";
  return (
    <>
      <div className="page-head"><h1>{tr("Impressions")}</h1><span className="faint">{data?.total ?? ""}</span><span className="spacer" /><May><button className="btn primary" onClick={() => setCreating(true)}><Icon name="plus" />{tr("Nouvelle fiche")}</button></May></div>
      <div className="row wrap" style={{ marginBottom: 12 }}>
        <select style={{ maxWidth: 200 }} value={status} onChange={(e) => { setStatus(e.target.value); setPage(0); }}><option value="">{tr("Tous les statuts")}</option>{Object.entries(PRINT_STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select>
        <select style={{ maxWidth: 220 }} value={printer} onChange={(e) => { setPrinter(e.target.value); setPage(0); }}><option value="">{tr("Toutes les imprimantes")}</option>{printers?.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : <Card pad={false}>{data?.items.length === 0 ? <Empty icon="history" title={tr("Aucune impression")} text={tr("Les impressions sont créées automatiquement pour les imprimantes connectées, ou saisies manuellement.")} /> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>{tr("Nom")}</th><th>{tr("Statut")}</th><th>{tr("Imprimante")}</th><th>{tr("Début")}</th><th>{tr("Durée")}</th><th>{tr("Matériau")}</th><th>{tr("Coût")}</th><th /></tr></thead>
          <tbody>{data?.items.map((p: any) => (
            <tr key={p.id} className="clickable" onClick={() => go(`prints/${p.id}`)}>
              <td><strong>{p.name}</strong>{p.source !== "manual" && <span className="faint small"> · {p.source}</span>}</td>
              <td><Badge tone={PRINT_STATUS[p.status]?.tone}>{PRINT_STATUS[p.status]?.label}</Badge></td>
              <td>{pname(p.printer_id)}</td><td className="nowrap">{dateTime(p.started_at)}</td><td>{duration(p.duration_s)}</td>
              <td className="num">{p.material_used != null ? n1(p.material_used) : "—"}</td>
              <td className="num">{p.cost?.stale ? tr("À recalculer") : p.cost?.total_cost != null ? money(p.cost.total_cost, p.cost.currency) : "—"}</td>
              <td>{p.photo_count > 0 && <span className="faint small row"><Icon name="camera" size={14} />{p.photo_count}</span>}</td>
            </tr>
          ))}</tbody>
        </table></div>)}</Card>}
      {data && data.total > PAGE && <div className="row" style={{ justifyContent: "center", marginTop: 14 }}><button className="btn sm" disabled={page === 0} onClick={() => setPage(page - 1)}>{tr("Précédent")}</button><span className="small muted">{tr("Page {0}/{1}", { 0: page + 1, 1: Math.ceil(data.total / PAGE) })}</span><button className="btn sm" disabled={(page + 1) * PAGE >= data.total} onClick={() => setPage(page + 1)}>{tr("Suivant")}</button></div>}
      {creating && <PrintForm onClose={() => setCreating(false)} />}
      {id && <PrintDetail id={id} onClose={() => go("prints")} />}
    </>
  );
}

function PrintForm({ print, onClose }: { print?: any; onClose: () => void }) {
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const { data: materials } = useLoad(() => get("/materials"), [], false);
  const { data: models } = useLoad(() => has("library") ? get("/models?limit=500") : Promise.resolve({ items: [] }), [], false);
  const { data: profiles } = useLoad(() => get("/profiles"), [], false);
  const [f, setF] = useState<any>(print ? { ...print } : { name: "", status: "success", params: {} });
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const mat = materials?.find((m: any) => m.id === f.material_id);
  const save = () => run(async () => {
    const body: any = {};
    for (const k of ["name", "status", "printer_id", "model_id", "material_id", "profile_id", "started_at", "ended_at", "duration_s", "material_used", "params", "result_notes", "failure_reason"]) if (f[k] !== undefined) body[k] = f[k] === "" ? null : f[k];
    const r = print ? await patch(`/prints/${print.id}`, body) : await post("/prints", body);
    onClose();
    if (!print) go(`prints/${r.id}`);
  }, tr("Fiche enregistrée"));
  const num = (k: string) => (v: number | null) => set(k, v);
  return (
    <Modal title={print ? tr("Modifier la fiche") : tr("Nouvelle fiche d'impression")} onClose={onClose} wide footer={<><button className="btn" onClick={onClose}>{tr("Annuler")}</button><button className="btn primary" disabled={busy || !f.name} onClick={save}>{tr("Enregistrer")}</button></>}>
      {print && ["success", "failed", "cancelled"].includes(print.status) &&
        <p className="muted small">{tr("Toute correction de la consommation ou de la durée ajuste le stock et les heures de la machine.")}</p>}
      <div className="form-grid">
        <Field label={tr("Nom")} full><input value={f.name} onChange={(e) => set("name", e.target.value)} /></Field>
        <Field label={tr("Statut")}><select value={f.status} onChange={(e) => set("status", e.target.value)}>{Object.entries(PRINT_STATUS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
        <Field label={tr("Imprimante")}><select value={f.printer_id || ""} onChange={(e) => set("printer_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{printers?.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
        {has("library") && <Field label={tr("Modèle 3D")}><select value={f.model_id || ""} onChange={(e) => set("model_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{models?.items.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>}
        <Field label={tr("Matériau")}><select value={f.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{materials?.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        <Field label={tr("Profil")}><select value={f.profile_id || ""} onChange={(e) => set("profile_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{profiles?.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
        <Field label={tr("Matériau consommé ({0})", { 0: mat ? unitOf(mat.kind) : tr("ml ou g") })} hint={tr("Déduit du stock une fois l'impression terminée")}><NumInput value={f.material_used} onChange={num("material_used")} /></Field>
        <Field label={tr("Début")}><input type="datetime-local" value={toLocalInput(f.started_at)} onChange={(e) => set("started_at", fromLocalInput(e.target.value))} /></Field>
        <Field label={tr("Durée (heures)")}><NumInput value={f.duration_s != null ? Math.round((f.duration_s / 3600) * 100) / 100 : null} onChange={(v) => set("duration_s", v == null ? null : v * 3600)} /></Field>
        <Field label={tr("Paramètres (JSON)")} full hint={tr("ex. {\"layer_height_mm\": 0.05, \"exposure_s\": 2.5}")}>
          <textarea className="mono" value={JSON.stringify(f.params || {}, null, 0)} onChange={(e) => { try { set("params", JSON.parse(e.target.value || "{}")); } catch { /* keep typing */ } }} />
        </Field>
        <Field label={tr("Résultat / observations")} full><textarea value={f.result_notes || ""} onChange={(e) => set("result_notes", e.target.value)} /></Field>
        {(f.status === "failed" || f.status === "cancelled") && <Field label={tr("Cause de l'échec")} full><input value={f.failure_reason || ""} onChange={(e) => set("failure_reason", e.target.value)} /></Field>}
      </div>
    </Modal>
  );
}

function PrintDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const { data: p, error, reload } = useLoad(() => get(`/prints/${id}`), [id]);
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const { data: materials } = useLoad(() => get("/materials"), [], false);
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [zoom, setZoom] = useState<string | null>(null);
  const [kwh, setKwh] = useState<number | null>(null);
  const { busy, run } = useAsync();
  if (!p) return error ? <Modal title={tr("Impression")} onClose={onClose}><ErrorBox error={error} /></Modal> : null;
  const printer = printers?.find((x: any) => x.id === p.printer_id);
  const mat = materials?.find((x: any) => x.id === p.material_id);
  return (
    <Modal title={p.name} onClose={onClose} wide footer={<>
      <May><button className="btn danger" onClick={() => setDeleting(true)}><Icon name="trash" />{tr("Supprimer")}</button></May><span className="spacer" />
      <AskAssistant prompt={tr("Analyse l'impression #{0} « {1} » (statut {2}). {3}Que faut-il retenir ou corriger ?", { 0: p.id, 1: p.name, 2: PRINT_STATUS[p.status]?.label, 3: p.photos.length ? tr("Examine ses photos. ") : "" })} />
      <May><button className="btn" onClick={() => setEditing(true)}><Icon name="edit" />{tr("Modifier")}</button></May>
    </>}>
      <div className="grid cols-2">
        <div className="stack">
          <div className="row"><Badge tone={PRINT_STATUS[p.status]?.tone}>{PRINT_STATUS[p.status]?.label}</Badge>{p.source !== "manual" && <Badge>{p.source}</Badge>}</div>
          <dl className="kv small">
            <dt>{tr("Imprimante")}</dt><dd>{printer ? <a href={`#/printers/${printer.id}`}>{printer.name}</a> : "—"}</dd>
            <dt>{tr("Matériau")}</dt><dd>{mat ? `${mat.brand || ""} ${mat.name}` : "—"}</dd>
            {has("library") && <><dt>{tr("Modèle")}</dt><dd>{p.model_id ? <a href={`#/studio?model=${p.model_id}`}>{tr("Ouvrir dans 3D Studio")}</a> : "—"}</dd></>}
            <dt>{tr("Début / fin")}</dt><dd>{dateTime(p.started_at)} → {dateTime(p.ended_at)}</dd>
            <dt>{tr("Durée")}</dt><dd>{duration(p.duration_s)}</dd>
            <dt>{tr("Consommation")}</dt><dd>{p.material_used != null ? `${n1(p.material_used)} ${mat ? unitOf(mat.kind) : ""}` : "—"}{p.stock_deducted ? tr(" (déduite du stock)") : ""}</dd>
            {Object.entries(p.params || {}).filter(([k]) => k !== "auto").map(([k, v]: any) => <Fragment key={k}><dt>{k}</dt><dd>{String(v)}</dd></Fragment>)}
          </dl>
          {p.result_notes && <div><h3>{tr("Observations")}</h3><div style={{ whiteSpace: "pre-wrap" }}>{p.result_notes}</div></div>}
          {p.failure_reason && <div className="callout err small">{tr("Cause : {0}", { 0: p.failure_reason })}</div>}
          <Card title={tr("Coût")}>
            {p.cost?.stale && <div className="callout warn small">{tr("La fiche a changé. Recalculez le coût personnalisé.")}</div>}
            {p.cost?.automatic && <div className="faint small" style={{ marginBottom: 6 }}>{tr("Estimé automatiquement à la fin de l'impression avec les tarifs de l'atelier.")}</div>}
            {p.cost ? <dl className="kv small">{p.cost.lines.map((l: any, i: number) => <Fragment key={i}><dt>{l.label}</dt><dd>{money(l.amount, p.cost.currency)}</dd></Fragment>)}<dt><strong>{tr("Total")}</strong></dt><dd><strong>{money(p.cost.total_cost, p.cost.currency)}</strong></dd></dl> : <div className="faint small">{tr("Non calculé.")}</div>}
            {p.cost?.warnings?.length > 0 && <ul className="small" style={{ color: "var(--warn)", paddingLeft: 18 }}>{p.cost.warnings.map((w: string) => <li key={w}>{w}</li>)}</ul>}
            {can("workshop.write") && <div className="row" style={{ marginTop: 8 }}><NumInput value={kwh} onChange={setKwh} placeholder={tr("Post-traitement kWh (opt.)")} /><button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/prints/${id}/cost`, { post_processing_kwh: kwh || 0 }); reload(); }, tr("Coût calculé"))}>{tr("Calculer")}</button></div>}
          </Card>
        </div>
        <div className="stack">
          {(printer?.kind === "resin" || mat?.kind === "resin") && <PrintPostProcess print={p} />}
          {has("timelapses") && can("cameras.view") && <><h3>{tr("Timelapse")}</h3><TimelapseGallery printId={id} compact /></>}
          {has("library") && <><div className="row between"><h3>{tr("Photos ({0})", { 0: p.photos.length })}</h3>
            <May><FilePick accept="image/*" multiple className="btn sm" onFiles={(files) => run(async () => {
              try { for (const f of files) await upload(`/prints/${id}/photos`, await preparePhoto(f)); } finally { reload(); }      // those already sent are there
            }, trn("Photo ajoutée", "Photos ajoutées", files.length))}><Icon name="camera" size={15} />{tr("Ajouter")}</FilePick></May></div>
          {p.photos.length === 0 ? <div className="faint small">{inCloud() ? tr("Ajoutez des photos du résultat (réussite ou défaut). Le lieu et l'appareil inscrits dans la photo sont retirés avant l'envoi.") + (has("assistant") ? " " + tr("L'assistant peut les examiner.") : "") : tr("Ajoutez des photos du résultat (réussite ou défaut) : l'assistant peut les examiner.")}</div> :
            <div className="photo-grid">{p.photos.map((ph: any) => <div key={ph.id} style={{ position: "relative" }}><img src={fileUrl(`/photos/${ph.id}`)} alt={ph.caption || ""} onClick={() => setZoom(fileUrl(`/photos/${ph.id}`))} />
              <May><button className="btn icon sm" style={{ position: "absolute", top: 4, right: 4 }} onClick={() => run(async () => { await del(`/photos/${ph.id}`); reload(); })} aria-label={tr("Supprimer la photo")}><Icon name="x" size={13} /></button></May></div>)}</div>}</>}
        </div>
      </div>
      {editing && <PrintForm print={p} onClose={() => { setEditing(false); reload(); }} />}
      {deleting && <Confirm title={tr("Supprimer la fiche")} danger confirmLabel={tr("Supprimer")} text={tr("La fiche et ses photos seront supprimées. Le stock déjà déduit n'est pas restitué automatiquement.")} onConfirm={async () => { await del(`/prints/${id}`); onClose(); }} onClose={() => setDeleting(false)} />}
      {zoom && <div className="modal-back" onClick={() => setZoom(null)}><img src={zoom} alt="" style={{ maxWidth: "92vw", maxHeight: "86vh", borderRadius: 8 }} /></div>}
    </Modal>
  );
}
