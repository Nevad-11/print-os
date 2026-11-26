// Slicing page: prepare (models, printer, material, presets, settings), run OrcaSlicer in the
// background, follow the progress, read the results, send to a printer or add to the queue.
import { useEffect, useMemo, useRef, useState } from "react";
import { del, fetchBuffer, fileUrl, get, patch, post, put, waitJob } from "../lib/api";
import { FEATURE_COLOR, GcodeView } from "../three/GcodeView";
import { dateTime, duration, n1, num } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Menu, Modal, Progress, Stat, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { locale, tr, trn } from "../lib/i18n";
import { SAFETY } from "./Send";

export const ENGINE = "orca";
export type PType = "machine" | "process" | "filament";
export const TYPES: PType[] = ["machine", "process", "filament"];
export const typeLabel = (t: string) => ({ machine: tr("Machine"), process: tr("Impression"), filament: tr("Filament") }[t] || t);

export const JOB_STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: tr("Brouillon"), tone: "" },
  queued: { label: tr("En attente"), tone: "info" },
  running: { label: tr("En cours"), tone: "info" },
  done: { label: tr("Terminé"), tone: "ok" },
  error: { label: tr("Erreur"), tone: "err" },
  cancelled: { label: tr("Annulé"), tone: "warn" },
};

const SUPPORT: [string, string][] = [["normal(auto)", tr("Normaux (auto)")], ["tree(auto)", tr("Arborescents (auto)")], ["normal(manual)", tr("Normaux (manuel)")], ["tree(manual)", tr("Arborescents (manuel)")]];
const BRIM: [string, string][] = [["auto_brim", tr("Automatique")], ["no_brim", tr("Aucune")], ["outer_only", tr("Extérieure")], ["inner_only", tr("Intérieure")], ["outer_and_inner", tr("Extérieure et intérieure")], ["brim_ears", tr("Oreilles")]];
const INFILL = ["grid", "gyroid", "cubic", "adaptivecubic", "honeycomb", "3dhoneycomb", "triangles", "tri-hexagon", "rectilinear", "alignedrectilinear", "line", "zigzag", "crosshatch", "lightning", "concentric"];

type Common = { key: string; type: PType; label: string; unit?: string; kind: "num" | "pct" | "bool" | "enum"; options?: [string, string][]; step?: number };
/** The settings changed most often, shown as plain fields. Everything else: "Advanced settings". */
const COMMON: Common[] = [
  { key: "layer_height", type: "process", label: tr("Hauteur de couche"), unit: "mm", kind: "num", step: 0.01 },
  { key: "wall_loops", type: "process", label: tr("Nombre de parois"), kind: "num", step: 1 },
  { key: "top_shell_layers", type: "process", label: tr("Couches pleines dessus"), kind: "num", step: 1 },
  { key: "bottom_shell_layers", type: "process", label: tr("Couches pleines dessous"), kind: "num", step: 1 },
  { key: "sparse_infill_density", type: "process", label: tr("Remplissage"), unit: "%", kind: "pct", step: 1 },
  { key: "sparse_infill_pattern", type: "process", label: tr("Motif de remplissage"), kind: "enum", options: INFILL.map((v) => [v, v]) },
  { key: "enable_support", type: "process", label: tr("Supports"), kind: "bool" },
  { key: "support_type", type: "process", label: tr("Type de supports"), kind: "enum", options: SUPPORT },
  { key: "brim_type", type: "process", label: tr("Bordure (brim)"), kind: "enum", options: BRIM },
  { key: "nozzle_temperature", type: "filament", label: tr("Température de buse"), unit: "°C", kind: "num", step: 1 },
  { key: "hot_plate_temp", type: "filament", label: tr("Température du plateau"), unit: "°C", kind: "num", step: 1 },
];

const first = (v: any) => (Array.isArray(v) ? v[0] : v);
export const refName = (ref: string | null | undefined, presets?: any[]) => {
  if (!ref) return "";
  if (ref.startsWith("system:")) return ref.slice(7);
  const id = Number(ref.split(":")[1]);
  return presets?.find((p) => p.id === id)?.name || ref;
};
/** Text typed in a field -> value sent to the engine (numbers stay numbers, the rest is text). */
export const parseValue = (s: string): any => (/^-?\d+(\.\d+)?$/.test(s.trim()) ? Number(s) : s);

export function useEngine() {
  const { data, reload } = useLoad(() => get("/slicing/engines"), [], false);
  return { engine: data?.find((e: any) => e.id === ENGINE), loaded: !!data, reload };
}

export function EngineGate({ engine }: { engine: any }) {
  return (
    <Card title={tr("OrcaSlicer n'est pas prêt")}>
      <div className="stack">
        {(engine?.problems || []).map((p: string) => <div key={p} className="callout warn small">{p}</div>)}
        <div className="small muted">{tr("PRINT OS tranche avec OrcaSlicer, installé séparément (version 2.5 ou plus récente). Sa fenêtre ne s'ouvre jamais : tout se fait ici.")}</div>
        <div className="row wrap">
          <button className="btn primary" onClick={() => go("settings/slicer")}><Icon name="settings" />{tr("Réglages du trancheur")}</button>
          {engine?.install_url && <a className="btn" href={engine.install_url} target="_blank" rel="noreferrer"><Icon name="download" />{tr("Télécharger OrcaSlicer")}</a>}
        </div>
      </div>
    </Card>
  );
}

export default function Slicing({ id, query }: { id?: number; query: URLSearchParams }) {
  const { engine, loaded } = useEngine();
  const { data: jobs, reload: reloadJobs } = useLoad(() => get("/slicing/jobs?limit=30"));
  const [deleting, setDeleting] = useState<any>(null);
  if (!loaded) return <Loading />;
  return (
    <>
      <div className="page-head">
        <h1>{tr("Tranchage")}</h1>
        <span className="faint small">{engine?.version ? `OrcaSlicer ${engine.version}` : ""}</span>
        <div className="spacer" />
        {id && <button className="btn" onClick={() => go("slicing")}><Icon name="plus" />{tr("Nouveau tranchage")}</button>}
      </div>
      {!engine?.compatible ? <EngineGate engine={engine} /> : (
        <div className="slice-layout">
          <div className="stack" style={{ gap: 16, minWidth: 0 }}>
            <JobEditor key={id || `new-${query.get("model") || ""}`} jobId={id} initialModel={query.get("model") ? Number(query.get("model")) : undefined} onSaved={reloadJobs} />
          </div>
          <Card title={tr("Tranchages récents")} pad={false} className="slice-history">
            {!jobs?.length ? <div className="card-body faint small">{tr("Aucun tranchage pour l'instant.")}</div> : (
              <div className="table-wrap"><table className="table">
                <tbody>{jobs.map((j: any) => (
                  <tr key={j.id} className={`clickable ${j.id === id ? "selected" : ""}`} onClick={() => go(`slicing/${j.id}`)}>
                    <td className="truncate" style={{ maxWidth: 180 }}><div className="truncate">{j.name}</div><div className="faint small">{dateTime(j.finished_at || j.created_at)}</div></td>
                    <td><Badge tone={JOB_STATUS[j.status]?.tone}>{JOB_STATUS[j.status]?.label}</Badge>{j.status === "done" && j.stats?.summary?.time_s != null && <div className="faint small">{duration(j.stats.summary.time_s)}</div>}</td>
                    <td style={{ width: 36 }}><button className="btn ghost icon sm" aria-label={tr("Supprimer")} title={tr("Supprimer")} disabled={j.status === "queued" || j.status === "running"} onClick={(e) => { e.stopPropagation(); setDeleting(j); }}><Icon name="trash" size={14} /></button></td>
                  </tr>))}</tbody>
              </table></div>
            )}
          </Card>
        </div>
      )}
      {deleting && <Confirm title={tr("Supprimer le tranchage")} danger confirmLabel={tr("Supprimer")} text={tr("Le G-code et les résultats de « {0} » seront supprimés. Les fichiers déjà envoyés ou mis dans la file sont conservés.", { 0: deleting.name })}
        onConfirm={async () => { await del(`/slicing/jobs/${deleting.id}`); if (deleting.id === id) go("slicing"); reloadJobs(); }} onClose={() => setDeleting(null)} />}
    </>
  );
}

// ------------------------------------------------------------------ editor
type Draft = { name: string; models: { model_id: number; copies: number }[]; printer_id: number | null; material_id: number | null;
  presets: Record<PType, string | null>; overrides: Record<PType, Record<string, any>>; options: { orient: boolean; allow_rotations: boolean; export_3mf: boolean } };

const emptyDraft = (model?: number): Draft => ({
  name: "", models: model ? [{ model_id: model, copies: 1 }] : [], printer_id: null, material_id: null,
  presets: { machine: null, process: null, filament: null }, overrides: { machine: {}, process: {}, filament: {} },
  options: { orient: false, allow_rotations: false, export_3mf: true },
});

function JobEditor({ jobId, initialModel, onSaved }: { jobId?: number; initialModel?: number; onSaved: () => void }) {
  const [job, setJob] = useState<any>(null);
  const [d, setD] = useState<Draft>(() => emptyDraft(initialModel));
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const { data: models } = useLoad(() => get("/models?limit=500"), [], false);
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const { data: materials } = useLoad(() => get("/materials?kind=filament"), [], false);
  const { data: myPresets, reload: reloadPresets } = useLoad(() => get(`/slicing/${ENGINE}/presets`), [], false);
  const [resolved, setResolved] = useState<any>(null);
  const [resolveErr, setResolveErr] = useState<string | null>(null);
  const [suggest, setSuggest] = useState<any>(null);
  const [picking, setPicking] = useState<PType | null>(null);
  const [addModel, setAddModel] = useState(false);
  const [saveAs, setSaveAs] = useState<PType | null>(null);
  const [launchErr, setLaunchErr] = useState<string | null>(null);
  const { busy, run } = useAsync();
  const version = useStore((s) => s.version);

  // load an existing job (and follow it while it runs)
  useEffect(() => {
    if (!jobId) return;
    let alive = true;
    get(`/slicing/jobs/${jobId}`).then((j) => {
      if (!alive) return;
      setJob(j);
      setD((cur) => job ? cur : {
        name: j.name, models: j.models.map((m: any) => ({ model_id: m.model_id, copies: m.copies })), printer_id: j.printer_id, material_id: j.material_id,
        presets: { machine: j.presets.machine || null, process: j.presets.process || null, filament: j.presets.filament || null },
        overrides: { machine: j.overrides?.machine || {}, process: j.overrides?.process || {}, filament: j.overrides?.filament || {} },
        options: { orient: false, allow_rotations: false, export_3mf: true, ...(j.options || {}) },
      });
    }).catch((e) => setLoadErr(e.message));
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId, version]);
  const active = job && (job.status === "queued" || job.status === "running");
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => get(`/slicing/jobs/${jobId}`).then(setJob).catch(() => undefined), 1000);
    return () => clearInterval(t);
  }, [active, jobId]);
  const live = useStore((s) => (job?.job_id ? s.jobs[job.job_id] : undefined));

  // printer / material chosen: presets linked to them, suggestions
  // another printer / material: its remembered presets, or empty slots filled from the suggestions below
  // (the previous machine's process preset usually does not fit the new machine)
  const pickPrinter = async (pid: number | null) => {
    setD((o) => ({ ...o, printer_id: pid }));
    if (!pid) return;
    const links = await get(`/slicing/${ENGINE}/links/printer/${pid}`).catch(() => ({}));
    setD((o) => ({ ...o, presets: { ...o.presets, machine: links.machine?.ref || null, process: links.process?.ref || null } }));
  };
  const pickMaterial = async (mid: number | null) => {
    setD((o) => ({ ...o, material_id: mid }));
    if (!mid) return;
    const links = await get(`/slicing/${ENGINE}/links/material/${mid}`).catch(() => ({}));
    setD((o) => ({ ...o, presets: { ...o.presets, filament: links.filament?.ref || null } }));
  };
  // a process preset OrcaSlicer itself accepts with the machine preset (checks the best suggestions in turn)
  const [finding, setFinding] = useState(false);
  const autoTried = useRef<string | null>(null);
  const findProcess = async (machine: string, quiet = false) => {
    setFinding(true);
    try {
      const r = await post(`/slicing/${ENGINE}/compatible-process`, { machine, filament: d.presets.filament?.startsWith("system:") ? d.presets.filament : null });
      if (r.process) setD((o) => (o.presets.machine === machine ? { ...o, presets: { ...o.presets, process: r.process } } : o));
      else if (!quiet) toast("warning", tr("Aucun profil d'impression compatible trouvé"), tr("{0} profils essayés : choisissez-en un dans la liste complète.", { 0: r.tried }));
    } catch (e: any) {
      if (!quiet) toast("error", tr("Recherche impossible"), e.message);
    } finally {
      setFinding(false);
    }
  };
  useEffect(() => {
    if (!suggest || job) return;  // a saved job keeps its presets
    const m = d.presets.machine;
    if (!m && d.printer_id && suggest.machine?.[0]) setD((o) => (o.presets.machine ? o : { ...o, presets: { ...o.presets, machine: `system:${suggest.machine[0]}` } }));
    if (!d.presets.filament && d.material_id && suggest.filament?.[0]) setD((o) => (o.presets.filament ? o : { ...o, presets: { ...o.presets, filament: `system:${suggest.filament[0]}` } }));
    if (m?.startsWith("system:") && !d.presets.process && autoTried.current !== m) { autoTried.current = m; findProcess(m, true); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [suggest]);
  useEffect(() => {
    const q = new URLSearchParams();
    if (d.printer_id) q.set("printer_id", String(d.printer_id));
    if (d.material_id) q.set("material_id", String(d.material_id));
    if (d.presets.machine?.startsWith("system:")) q.set("machine", d.presets.machine.slice(7));
    get(`/slicing/${ENGINE}/suggest?${q}`).then(setSuggest).catch(() => setSuggest(null));
  }, [d.printer_id, d.material_id, d.presets.machine]);

  // every setting OrcaSlicer would use with these presets (without the values typed here)
  const ready = TYPES.every((t) => d.presets[t]);
  useEffect(() => {
    if (!ready) { setResolved(null); return; }
    let alive = true;
    setResolveErr(null);
    const t = setTimeout(() => {
      post(`/slicing/${ENGINE}/resolve`, { presets: d.presets, printer_id: d.printer_id, material_id: d.material_id })
        .then((r) => alive && setResolved(r)).catch((e) => alive && (setResolved(null), setResolveErr(e.message)));
    }, 300);
    return () => { alive = false; clearTimeout(t); };
  }, [ready, d.presets.machine, d.presets.process, d.presets.filament, d.printer_id, d.material_id]);

  const setOverride = (t: PType, key: string, value: any) => setD((o) => {
    const next = { ...o.overrides[t] };
    if (value === undefined || value === "") delete next[key]; else next[key] = value;
    return { ...o, overrides: { ...o.overrides, [t]: next } };
  });
  const nOverrides = TYPES.reduce((n, t) => n + Object.keys(d.overrides[t]).length, 0);

  const launch = () => run(async () => {
    setLaunchErr(null);
    const body = { name: d.name || undefined, models: d.models, printer_id: d.printer_id, material_id: d.material_id, presets: d.presets,
      overrides: Object.fromEntries(TYPES.filter((t) => Object.keys(d.overrides[t]).length).map((t) => [t, d.overrides[t]])), options: d.options };
    try {
      let j = job && !active ? await patch(`/slicing/jobs/${job.id}`, body) : await post("/slicing/jobs", body);
      j = await post(`/slicing/jobs/${j.id}/start`);
      setJob(j);
      onSaved();
      if (j.id !== jobId) go(`slicing/${j.id}`);
    } catch (e: any) { setLaunchErr(e.message); }
  });
  const remember = () => run(async () => {
    if (d.printer_id) await put(`/slicing/${ENGINE}/links/printer/${d.printer_id}`, { presets: { machine: d.presets.machine, process: d.presets.process } });
    if (d.material_id) await put(`/slicing/${ENGINE}/links/material/${d.material_id}`, { presets: { filament: d.presets.filament } });
  }, tr("Profils mémorisés pour la prochaine fois"));

  if (loadErr) return <ErrorBox error={loadErr} />;
  const modelName = (mid: number) => models?.items.find((m: any) => m.id === mid)?.name || tr("Modèle #{0}", { 0: mid });
  const printer = printers?.find((p: any) => p.id === d.printer_id);
  const fdmPrinters = (printers || []).filter((p: any) => p.kind === "fdm");

  return (
    <>
      {job && <JobStatus job={job} live={live} />}
      {job?.status === "done" && <JobResult job={job} />}
      <Card title={tr("1. Pièces")} actions={<button className="btn sm" disabled={!!active} onClick={() => setAddModel(true)}><Icon name="plus" size={14} />{tr("Ajouter depuis la bibliothèque")}</button>}>
        {d.models.length === 0 ? <Empty icon="cube" title={tr("Aucune pièce")} text={tr("Choisissez un ou plusieurs modèles de la bibliothèque (STL, OBJ, 3MF). OrcaSlicer les place sur le plateau.")} /> : (
          <div className="stack" style={{ gap: 6 }}>
            {d.models.map((m, i) => (
              <div key={i} className="row" style={{ gap: 8 }}>
                <Icon name="cube" size={16} /><span className="truncate" style={{ flex: 1 }}>{modelName(m.model_id)}</span>
                <label className="row small" style={{ gap: 6 }}>{tr("Exemplaires")}<input type="number" min={1} max={50} value={m.copies} style={{ width: 70 }} disabled={!!active}
                  onChange={(e) => setD((o) => ({ ...o, models: o.models.map((x, k) => k === i ? { ...x, copies: Math.max(1, Math.min(50, Number(e.target.value) || 1)) } : x) }))} /></label>
                <button className="btn ghost icon sm" aria-label={tr("Retirer")} title={tr("Retirer")} disabled={!!active} onClick={() => setD((o) => ({ ...o, models: o.models.filter((_, k) => k !== i) }))}><Icon name="x" size={14} /></button>
              </div>
            ))}
          </div>
        )}
        <div className="row wrap small" style={{ marginTop: 10, gap: 14 }}>
          <label className="check"><input type="checkbox" checked={d.options.orient} onChange={(e) => setD((o) => ({ ...o, options: { ...o.options, orient: e.target.checked } }))} />{tr("Orientation automatique")}</label>
          <label className="check"><input type="checkbox" checked={d.options.allow_rotations} onChange={(e) => setD((o) => ({ ...o, options: { ...o.options, allow_rotations: e.target.checked } }))} />{tr("Autoriser la rotation au placement")}</label>
          <label className="check"><input type="checkbox" checked={d.options.export_3mf} onChange={(e) => setD((o) => ({ ...o, options: { ...o.options, export_3mf: e.target.checked } }))} />{tr("Garder le projet 3MF")}</label>
        </div>
      </Card>

      <Card title={tr("2. Machine, matériau et profils")}>
        <div className="form-grid">
          <Field label={tr("Imprimante")} hint={tr("Facultatif : sert à retrouver ses profils et à vérifier le volume d'impression")}>
            <select value={d.printer_id ?? ""} onChange={(e) => pickPrinter(e.target.value ? Number(e.target.value) : null)}>
              <option value="">—</option>{fdmPrinters.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          <Field label={tr("Matériau (filament)")} hint={tr("Facultatif : diamètre, densité et prix au kg sont transmis à OrcaSlicer")}>
            <select value={d.material_id ?? ""} onChange={(e) => pickMaterial(e.target.value ? Number(e.target.value) : null)}>
              <option value="">—</option>{(materials || []).map((m: any) => <option key={m.id} value={m.id}>{[m.brand, m.name, m.material_type && `(${m.material_type})`].filter(Boolean).join(" ")}</option>)}</select></Field>
        </div>
        <div className="faint small" style={{ marginTop: 12 }}>{tr("Profils OrcaSlicer (réglages de tranchage), remplis d'après l'imprimante et le matériau choisis. Le matériau sert au stock, au coût, au diamètre et à la densité ; le profil filament donne les températures et les vitesses.")}</div>
        <div className="stack" style={{ gap: 8, marginTop: 8 }}>
          {TYPES.map((t) => (
            <div key={t} className="preset-row">
              <span className="faint small" style={{ width: 90 }}>{typeLabel(t)}</span>
              {d.presets[t] ? <span className="truncate" style={{ flex: 1 }} title={refName(d.presets[t], myPresets)}>
                {d.presets[t]!.startsWith("printos:") && <Badge tone="info">PRINT OS</Badge>} {refName(d.presets[t], myPresets)}</span>
                : <span className="faint" style={{ flex: 1 }}>{tr("Aucun profil choisi")}</span>}
              <button className="btn sm" onClick={() => setPicking(t)}>{d.presets[t] ? tr("Changer") : tr("Choisir")}</button>
            </div>
          ))}
        </div>
        {suggest?.material_values?.length > 0 && <div className="faint small" style={{ marginTop: 10 }}>
          {tr("Valeurs prises dans la fiche du matériau :")} {suggest.material_values.map((n: any) => MATERIAL_VALUE[n.key] ? MATERIAL_VALUE[n.key](n.value) : `${n.key} = ${n.value}`).join(" · ")}</div>}
        {(resolved?.warnings || []).map((w: string) => <div key={w} className="callout warn small" style={{ marginTop: 10 }}>{w}</div>)}
        {resolveErr && <div className="callout err small" style={{ marginTop: 10 }}>{resolveErr}
          {d.presets.machine?.startsWith("system:") && <div style={{ marginTop: 8 }}><button className="btn sm" disabled={finding} onClick={() => findProcess(d.presets.machine!)}>
            {finding ? <span className="spinner" /> : <Icon name="search" size={14} />}{tr("Trouver un profil d'impression compatible")}</button></div>}</div>}
        {finding && !resolveErr && <div className="faint small row" style={{ marginTop: 10 }}><span className="spinner" />{tr("Recherche d'un profil d'impression compatible…")}</div>}
        {(d.printer_id || d.material_id) && ready && <div className="row" style={{ marginTop: 10 }}>
          <button className="btn sm" disabled={busy} onClick={remember} title={tr("Mémoriser ces profils pour cette imprimante / ce matériau")}><Icon name="star" size={14} />{tr("Mémoriser ces profils")}</button></div>}
      </Card>

      <Card title={tr("3. Réglages")} actions={nOverrides > 0 ? <button className="btn ghost sm" onClick={() => setD((o) => ({ ...o, overrides: { machine: {}, process: {}, filament: {} } }))}>{tr("Revenir aux valeurs des profils ({0})", { 0: nOverrides })}</button> : undefined}>
        {!ready ? <div className="faint small">{tr("Choisissez les trois profils pour voir et modifier leurs réglages.")}</div> : !resolved ? (resolveErr ? <div className="faint small">{tr("OrcaSlicer refuse cette combinaison de profils : changez le profil signalé plus haut.")}</div> : <Loading />) : (
          <div className="stack" style={{ gap: 14 }}>
            <div className="settings-grid">
              {COMMON.map((c) => <CommonField key={c.key} c={c} base={resolved.values[c.key]} value={d.overrides[c.type][c.key]} onChange={(v) => setOverride(c.type, c.key, v)} />)}
            </div>
            <div className="faint small">{tr("Un champ vide garde la valeur du profil (affichée en gris).")}</div>
            <details>
              <summary className="small">{tr("Réglages avancés ({0} réglages d'OrcaSlicer)", { 0: Object.keys(resolved.values).length })}</summary>
              <div className="stack" style={{ gap: 12, marginTop: 10 }}>
                {TYPES.map((t) => <KeyValueEditor key={t} type={t} values={d.overrides[t]} base={resolved.values} types={resolved.types}
                  hiddenKeys={COMMON.filter((c) => c.type === t).map((c) => c.key)} onChange={(k, v) => setOverride(t, k, v)} />)}
              </div>
            </details>
            {nOverrides > 0 && <div className="row wrap" style={{ gap: 6 }}>
              {TYPES.filter((t) => Object.keys(d.overrides[t]).length).map((t) => <button key={t} className="btn sm" onClick={() => setSaveAs(t)}>
                <Icon name="star" size={14} />{tr("Enregistrer comme profil {0}", { 0: typeLabel(t).toLowerCase() })}</button>)}</div>}
          </div>
        )}
      </Card>

      <Card title={tr("4. Lancer")}>
        <div className="stack">
          <Field label={tr("Nom du tranchage")}><input value={d.name} onChange={(e) => setD((o) => ({ ...o, name: e.target.value }))} placeholder={d.models.length ? d.models.map((m) => modelName(m.model_id)).join(" + ") : tr("Par défaut : nom des pièces")} /></Field>
          <ErrorBox error={launchErr} />
          <div className="row wrap">
            <button className="btn primary" disabled={busy || !!active || !d.models.length || !ready || !!resolveErr} onClick={launch}>{busy ? <span className="spinner" /> : <Icon name="layers" />}{job?.status === "done" ? tr("Trancher à nouveau") : tr("Trancher")}</button>
            {!ready && <span className="faint small">{tr("Il manque : {0}", { 0: [!d.models.length && tr("une pièce"), ...TYPES.filter((t) => !d.presets[t]).map((t) => tr("profil {0}", { 0: typeLabel(t).toLowerCase() }))].filter(Boolean).join(", ") })}</span>}
            {printer && <span className="faint small">{tr("Imprimante : {0}", { 0: printer.name })}</span>}
          </div>
        </div>
      </Card>

      {picking && <PresetPicker type={picking} value={d.presets[picking]} suggestions={suggest?.[picking] || []} printos={(myPresets || []).filter((p: any) => p.type === picking)}
        onPick={(ref) => { setD((o) => ({ ...o, presets: { ...o.presets, [picking]: ref } })); setPicking(null); }} onClose={() => setPicking(null)} />}
      {addModel && <ModelPicker items={models?.items || []} onPick={(mid) => { setD((o) => ({ ...o, models: [...o.models, { model_id: mid, copies: 1 }] })); setAddModel(false); }} onClose={() => setAddModel(false)} />}
      {saveAs && <SaveAsPreset type={saveAs} base={d.presets[saveAs]!} values={d.overrides[saveAs]} presets={myPresets || []}
        onDone={(p) => { reloadPresets(); setD((o) => ({ ...o, presets: { ...o.presets, [saveAs]: `printos:${p.id}` }, overrides: { ...o.overrides, [saveAs]: {} } })); setSaveAs(null); }} onClose={() => setSaveAs(null)} />}
    </>
  );
}

function CommonField({ c, base, value, onChange }: { c: Common; base: any; value: any; onChange: (v: any) => void }) {
  const b = first(base);
  const shown = value === undefined ? "" : String(value);
  if (c.kind === "bool") {
    const cur = value === undefined ? b === "1" || b === 1 || b === true : value === true || value === 1 || value === "1";
    return <Field label={c.label}><select value={value === undefined ? "" : cur ? "1" : "0"} onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value === "1")}>
      <option value="">{tr("Profil : {0}", { 0: b === "1" ? tr("oui") : tr("non") })}</option><option value="1">{tr("Oui")}</option><option value="0">{tr("Non")}</option></select></Field>;
  }
  if (c.kind === "enum") {
    const label = (v: string) => c.options?.find((o) => o[0] === v)?.[1] || v;
    return <Field label={c.label}><select value={shown} onChange={(e) => onChange(e.target.value || undefined)}>
      <option value="">{tr("Profil : {0}", { 0: label(String(b ?? "—")) })}</option>
      {c.options!.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></Field>;
  }
  const pct = c.kind === "pct";
  const baseNum = b == null ? "" : String(b).replace("%", "");
  return (
    <Field label={c.unit ? `${c.label} (${c.unit})` : c.label}>
      <input type="number" step={c.step ?? "any"} min={0} placeholder={baseNum} value={pct ? shown.replace("%", "") : shown}
        onChange={(e) => onChange(e.target.value === "" ? undefined : pct ? `${e.target.value}%` : Number(e.target.value))} />
    </Field>
  );
}

/** Any OrcaSlicer setting of one preset type, by name. The engine checks the value itself. */
export function KeyValueEditor({ type, values, base, types, hiddenKeys = [], onChange }: { type: PType; values: Record<string, any>; base?: Record<string, any>; types?: Record<string, string | null>;
  hiddenKeys?: string[]; onChange: (k: string, v: any) => void }) {
  const [keys, setKeys] = useState<string[]>([]);
  const [newKey, setNewKey] = useState("");
  useEffect(() => { get(`/slicing/${ENGINE}/keys?type=${type}`).then((r) => setKeys(r.keys)).catch(() => setKeys([])); }, [type]);
  const listId = `keys-${type}`;
  const rows = Object.entries(values).filter(([k]) => !hiddenKeys.includes(k));
  const known = types ? Object.keys(types).filter((k) => types[k] === type) : keys;
  const add = () => {
    const k = newKey.trim();
    if (!k) return;
    onChange(k, first(base?.[k]) ?? "");
    setNewKey("");
  };
  return (
    <div className="stack" style={{ gap: 6 }}>
      <strong className="small">{tr("Profil {0}", { 0: typeLabel(type).toLowerCase() })}</strong>
      {rows.map(([k, v]) => (
        <div key={k} className="row" style={{ gap: 6 }}>
          <code className="truncate" style={{ width: 240 }} title={k}>{k}</code>
          <input value={Array.isArray(v) ? v.join(",") : String(v)} onChange={(e) => onChange(k, parseValue(e.target.value))} placeholder={base ? String(first(base[k]) ?? "") : ""} style={{ flex: 1 }} />
          {base && <span className="faint small truncate" style={{ maxWidth: 140 }} title={String(base[k] ?? "")}>{tr("profil : {0}", { 0: String(first(base[k]) ?? "—") })}</span>}
          <button className="btn ghost icon sm" aria-label={tr("Retirer")} onClick={() => onChange(k, undefined)}><Icon name="x" size={14} /></button>
        </div>
      ))}
      <div className="row" style={{ gap: 6 }}>
        <input list={listId} value={newKey} onChange={(e) => setNewKey(e.target.value)} onKeyDown={(e) => e.key === "Enter" && add()} placeholder={tr("Nom du réglage, ex. {0}", { 0: type === "process" ? "outer_wall_speed" : type === "filament" ? "fan_max_speed" : "retraction_length" })} style={{ flex: 1 }} />
        <datalist id={listId}>{known.filter((k) => !(k in values)).map((k) => <option key={k} value={k} />)}</datalist>
        <button className="btn sm" disabled={!newKey.trim()} onClick={add}><Icon name="plus" size={14} />{tr("Ajouter")}</button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ pickers
export function PresetPicker({ type, value, suggestions, printos, onPick, onClose }: { type: PType; value: string | null; suggestions: string[]; printos: any[]; onPick: (ref: string) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [vendor, setVendor] = useState("");
  const [res, setRes] = useState<any>(null);
  useEffect(() => {
    const t = setTimeout(() => {
      const p = new URLSearchParams({ type, limit: "150" });
      if (q.trim()) p.set("q", q.trim());
      if (vendor) p.set("vendor", vendor);
      get(`/slicing/${ENGINE}/catalog?${p}`).then(setRes).catch(() => setRes(null));
    }, 200);
    return () => clearTimeout(t);
  }, [q, vendor, type]);
  const item = (ref: string, label: string, sub?: string, badge?: string) => (
    <button key={ref} className={`list-item ${value === ref ? "active" : ""}`} onClick={() => onPick(ref)}>
      <span className="truncate" style={{ flex: 1, textAlign: "left" }}>{badge && <Badge tone="info">{badge}</Badge>} {label}</span>
      {sub && <span className="faint small">{sub}</span>}
    </button>
  );
  return (
    <Modal title={tr("Profil {0}", { 0: typeLabel(type).toLowerCase() })} onClose={onClose} wide>
      <div className="stack" style={{ gap: 12 }}>
        <div className="row" style={{ gap: 8 }}>
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Rechercher (ex. Ender-3 V2, PLA, 0.20mm)")} style={{ flex: 1 }} />
          <select value={vendor} onChange={(e) => setVendor(e.target.value)} style={{ maxWidth: 200 }}>
            <option value="">{tr("Toutes les marques")}</option>{(res?.vendors || []).map((v: string) => <option key={v} value={v}>{v}</option>)}</select>
        </div>
        {!q && !vendor && suggestions.length > 0 && <div className="stack" style={{ gap: 4 }}>
          <strong className="small">{tr("Suggestions (d'après l'imprimante et le matériau)")}</strong>
          {suggestions.slice(0, 8).map((n) => item(`system:${n}`, n, undefined, undefined))}
        </div>}
        {printos.length > 0 && <div className="stack" style={{ gap: 4 }}>
          <strong className="small">{tr("Profils PRINT OS")}</strong>
          {printos.filter((p) => !q || p.name.toLowerCase().includes(q.toLowerCase())).map((p) => item(`printos:${p.id}`, p.name, p.inherits ? tr("basé sur {0}", { 0: p.inherits }) : undefined, p.status === "broken" ? tr("à réparer") : "PRINT OS"))}
        </div>}
        <div className="stack" style={{ gap: 4 }}>
          <strong className="small">{tr("Profils OrcaSlicer")} {res && <span className="faint">({res.total})</span>}</strong>
          {!res ? <Loading /> : res.presets.length === 0 ? <div className="faint small">{tr("Aucun profil ne correspond.")}</div>
            : res.presets.map((p: any) => item(`system:${p.name}`, p.name, p.vendor))}
          {res && res.total > res.presets.length && <div className="faint small">{tr("{0} profils de plus : précisez la recherche.", { 0: res.total - res.presets.length })}</div>}
        </div>
      </div>
    </Modal>
  );
}

function ModelPicker({ items, onPick, onClose }: { items: any[]; onPick: (id: number) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const ok = items.filter((m) => ["stl", "obj", "3mf", "step", "stp", "amf"].includes((m.file_format || "").toLowerCase()))
    .filter((m) => !q || m.name.toLowerCase().includes(q.toLowerCase()));
  return (
    <Modal title={tr("Ajouter une pièce")} onClose={onClose}>
      <div className="stack" style={{ gap: 8 }}>
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Rechercher un modèle")} />
        {ok.length === 0 ? <Empty icon="library" title={tr("Aucun modèle")} text={tr("Importez vos fichiers 3D dans la bibliothèque.")} action={<button className="btn" onClick={() => go("library")}>{tr("Bibliothèque")}</button>} />
          : ok.slice(0, 100).map((m) => <button key={m.id} className="list-item" onClick={() => onPick(m.id)}><Icon name="cube" size={16} /><span className="truncate" style={{ flex: 1, textAlign: "left" }}>{m.name}</span><span className="faint small">.{m.file_format}</span></button>)}
      </div>
    </Modal>
  );
}

function SaveAsPreset({ type, base, values, presets, onDone, onClose }: { type: PType; base: string; values: Record<string, any>; presets: any[]; onDone: (p: any) => void; onClose: () => void }) {
  const [name, setName] = useState("");
  const { busy, run } = useAsync();
  const save = () => run(async () => {
    let inherits = base.startsWith("system:") ? base.slice(7) : null;
    let overrides = values;
    if (base.startsWith("printos:")) {   // a PRINT OS preset: its changes are kept, the new values on top
      const p = presets.find((x) => x.id === Number(base.split(":")[1]));
      inherits = p?.inherits ?? null;
      overrides = { ...(p?.overrides || {}), ...values };
    }
    onDone(await post(`/slicing/${ENGINE}/presets`, { type, name: name.trim(), inherits, overrides }));
  }, tr("Profil enregistré"));
  return (
    <Modal title={tr("Enregistrer comme profil {0}", { 0: typeLabel(type).toLowerCase() })} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !name.trim()} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="stack">
        <Field label={tr("Nom du profil")}><input autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <div className="small muted">{trn("Basé sur « {1} », avec {0} réglage modifié : {2}", "Basé sur « {1} », avec {0} réglages modifiés : {2}", Object.keys(values).length, { 1: refName(base, presets), 2: Object.keys(values).join(", ") })}</div>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ progress and results
function JobStatus({ job, live }: { job: any; live: any }) {
  const { run } = useAsync();
  const active = job.status === "queued" || job.status === "running";
  const p = live && active ? live.progress : job.progress;
  const msg = (live && active ? live.message : job.message) || "";
  if (job.status === "done") return null;
  return (
    <Card title={<span className="row" style={{ gap: 8 }}>{tr("Tranchage")} <Badge tone={JOB_STATUS[job.status]?.tone}>{JOB_STATUS[job.status]?.label}</Badge></span>}
      actions={active ? <button className="btn sm" onClick={() => run(() => post(`/slicing/jobs/${job.id}/cancel`))}><Icon name="stop" size={14} />{tr("Annuler")}</button> : undefined}>
      {active && <div className="stack" style={{ gap: 6 }}><Progress value={p} /><div className="faint small">{msg || tr("Démarrage…")} · {Math.round((p || 0) * 100)} %</div></div>}
      {job.status === "error" && <div className="stack" style={{ gap: 6 }}>
        <div className="callout err">{job.error}{job.error_code != null && <span className="faint small"> ({tr("code OrcaSlicer {0}", { 0: job.error_code })})</span>}</div>
        {job.message && <div className="small"><span className="faint">{tr("Message d'OrcaSlicer :")}</span> <code>{job.message}</code></div>}
        <a className="small" href={fileUrl(`/slicing/jobs/${job.id}/files/engine-log.txt`)} target="_blank" rel="noreferrer">{tr("Journal d'OrcaSlicer")}</a>
      </div>}
      {job.status === "cancelled" && <div className="faint small">{tr("Tranchage annulé : OrcaSlicer a été arrêté.")}</div>}
      {job.status === "draft" && <div className="faint small">{tr("Brouillon : modifiez puis lancez le tranchage.")}</div>}
    </Card>
  );
}

const FEATURE: Record<string, string> = {
  "Outer wall": tr("Paroi extérieure"), "Inner wall": tr("Parois intérieures"), "Sparse infill": tr("Remplissage"), "Internal solid infill": tr("Remplissage plein"),
  "Top surface": tr("Surface du dessus"), "Bottom surface": tr("Surface du dessous"), "Bridge": tr("Ponts"), "Internal Bridge": tr("Ponts internes"), "Support": tr("Supports"),
  "Support interface": tr("Interface des supports"), "Skirt": tr("Jupe"), "Brim": tr("Bordure"), "Overhang wall": tr("Parois en surplomb"), "Gap infill": tr("Remplissage des interstices"),
  "Custom": tr("G-code de départ / fin"), "Prime tower": tr("Tour de purge"),
};

function JobResult({ job }: { job: any }) {
  const plates = job.outputs?.plates || [];
  const [plate, setPlate] = useState<number>(plates[0]?.index || 1);
  const [sending, setSending] = useState(false);
  const [layers, setLayers] = useState<any[] | null>(null);
  const { busy, run } = useAsync();
  const p = plates.find((x: any) => x.index === plate) || plates[0];
  const s = job.stats?.summary || {};
  useEffect(() => {
    setLayers(null);
    if (p?.statistics) get(`/slicing/jobs/${job.id}/plates/${p.index}/statistics`).then((r) => setLayers(r.layers || [])).catch(() => setLayers([]));
  }, [job.id, p?.index, p?.statistics, job.finished_at]);
  const feats = useMemo(() => Object.entries(p?.summary?.features || {}).filter(([, v]: any) => v.time_s).sort((a: any, b: any) => b[1].time_s - a[1].time_s), [p]);
  const total = feats.reduce((n, [, v]: any) => n + v.time_s, 0) || 1;
  const queue = () => run(async () => { const it = await post(`/slicing/jobs/${job.id}/queue`, { plate: p.index }); toast("success", tr("Ajouté à la file d'attente"), it.name); go("queue"); });
  return (
    <>
      <div className="grid cols-4">
        <Stat label={tr("Durée estimée")} value={duration(s.time_s)} sub={s.plates > 1 ? tr("{0} plateaux", { 0: s.plates }) : undefined} />
        <Stat label={tr("Filament")} value={s.weight_g != null ? `${n1(s.weight_g)} g` : "—"} sub={s.length_mm != null ? `${num(s.length_mm / 1000, 2)} m` : undefined} />
        <Stat label={tr("Coût du filament")} value={s.cost != null ? num(s.cost, 2) : "—"} sub={tr("prix au kg du matériau choisi, sinon celui du profil filament")} />
        <Stat label={tr("Couches")} value={s.layers ?? "—"} />
      </div>
      {(job.warnings || []).length > 0 && <Card title={tr("Avertissements")}>
        <div className="stack" style={{ gap: 6 }}>{job.warnings.map((w: string) => <div key={w} className="callout warn small">{w}</div>)}</div></Card>}
      <Card title={tr("Résultat")} actions={plates.length > 1 ? <select value={plate} onChange={(e) => setPlate(Number(e.target.value))}>{plates.map((x: any) => <option key={x.index} value={x.index}>{tr("Plateau {0}", { 0: x.index })}</option>)}</select> : undefined}>
        <div className="grid cols-2">
          <div className="stack" style={{ gap: 6 }}>
            <strong className="small">{tr("Temps par type de trajet")}</strong>
            {feats.length === 0 ? <div className="faint small">{tr("Pas de détail pour ce plateau.")}</div> : feats.map(([k, v]: any) => (
              <div key={k} className="feature-row"><span className="truncate">{FEATURE[k] || k}</span>
                <div className="bar"><div style={{ width: `${(v.time_s / total) * 100}%` }} /></div>
                <span className="faint small nowrap">{duration(v.time_s)}{v.weight_g ? ` · ${n1(v.weight_g)} g` : ""}</span></div>))}
          </div>
          <div className="stack" style={{ gap: 6 }}>
            <strong className="small">{tr("Temps par couche")}</strong>
            <LayerChart layers={layers} />
          </div>
        </div>
        <div className="row wrap" style={{ marginTop: 14, gap: 8 }}>
          <button className="btn primary" onClick={() => setSending(true)}><Icon name="send" />{tr("Envoyer à l'imprimante")}</button>
          <button className="btn" disabled={busy} onClick={queue}><Icon name="queue" />{tr("Ajouter à la file")}</button>
          <Menu label={tr("Télécharger")} icon="download" items={[
            { label: tr("G-code"), icon: "download", onClick: () => saveFile(fileUrl(`/slicing/jobs/${job.id}/files/${p.gcode}`)) },
            { label: tr("Projet 3MF (OrcaSlicer)"), icon: "cube", hidden: !job.outputs?.project_3mf, onClick: () => saveFile(fileUrl(`/slicing/jobs/${job.id}/files/${job.outputs.project_3mf}`)) },
            { label: tr("Réglages utilisés"), icon: "file", hidden: !job.outputs?.settings, onClick: () => saveFile(fileUrl(`/slicing/jobs/${job.id}/files/${job.outputs.settings}`)) },
          ]} />
        </div>
        <div className="faint small" style={{ marginTop: 8 }}>{tr("Tranché le {0} avec OrcaSlicer {1}.", { 0: dateTime(job.finished_at), 1: job.engine_version || "" })} {tr("Le projet 3MF s'ouvre dans OrcaSlicer pour un contrôle visuel.")}</div>
      </Card>
      {p && <LayerPreview key={`${job.id}-${p.index}-${job.finished_at}`} jobId={job.id} plate={p.index} layerStats={layers} />}
      {sending && <SendSliceModal job={job} plate={p} onClose={() => setSending(false)} />}
    </>
  );
}

function LayerChart({ layers }: { layers: any[] | null }) {
  if (layers === null) return <Loading />;
  if (!layers.length) return <div className="faint small">{tr("Pas de statistiques par couche.")}</div>;
  const max = Math.max(...layers.map((l) => l.time || 0), 1);
  const w = 100 / layers.length;
  return (
    <svg className="chart" viewBox="0 0 100 60" preserveAspectRatio="none" role="img" aria-label={tr("Temps par couche")}>
      {layers.map((l, i) => <rect key={i} x={i * w} y={55 - ((l.time || 0) / max) * 52} width={Math.max(w * 0.85, 0.2)} height={((l.time || 0) / max) * 52} fill="var(--accent)" opacity="0.85">
        <title>{tr("Couche {0} · Z {1} mm · {2}", { 0: i + 1, 1: num(l.z, 2), 2: duration(l.time) })}</title></rect>)}
      <line x1="0" x2="100" y1="55.2" y2="55.2" stroke="var(--border-strong)" strokeWidth="0.3" />
    </svg>
  );
}

function SendSliceModal({ job, plate, onClose }: { job: any; plate: any; onClose: () => void }) {
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const targets = (printers || []).filter((p: any) => p.kind === "fdm" && p.connection?.type && p.connection.type !== "none");
  const [pid, setPid] = useState<number | null>(job.printer_id && targets.some((p: any) => p.id === job.printer_id) ? job.printer_id : null);
  const [caps, setCaps] = useState<any>(null);
  const [start, setStart] = useState(false);
  const [ready, setReady] = useState(false);
  const [phase, setPhase] = useState<null | { label: string; p: number }>(null);
  const [done, setDone] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const printer = targets.find((p: any) => p.id === pid);
  useEffect(() => { if (!pid && targets.length === 1) setPid(targets[0].id); }, [printers]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    setCaps(null);
    if (pid) get(`/printers/${pid}/files/capabilities`).then(setCaps).catch((e) => setCaps({ available: false, reason: e.message }));
  }, [pid]);
  const gcodeOk = caps?.upload && (!caps.formats?.length || caps.formats.includes("gcode"));
  const send = async () => {
    setError(null);
    try {
      setPhase({ label: tr("Envoi vers l'imprimante…"), p: 0 });
      const t = await post(`/slicing/jobs/${job.id}/send`, { printer_id: pid, plate: plate.index, start });
      const res = await waitJob(t.id, (p, m) => setPhase({ label: m || tr("Envoi vers l'imprimante…"), p }));
      setDone({ ...res, print_id: t.print_id });
      toast("success", start ? tr("Impression lancée") : tr("Fichier envoyé"), `${job.name} → ${printer?.name}`);
    } catch (e: any) { setError(e.message); } finally { setPhase(null); }
  };
  return (
    <Modal title={tr("Envoyer à l'imprimante")} onClose={() => !phase && onClose()} footer={done ? <>
      {done.print_id && <button className="btn" onClick={() => go(`prints/${done.print_id}`)}>{tr("Voir la fiche d'impression")}</button>}
      <button className="btn primary" onClick={onClose}>{tr("Fermer")}</button></> : <>
      <button className="btn" onClick={onClose} disabled={!!phase}>{tr("Fermer")}</button>
      <button className="btn primary" disabled={!pid || !gcodeOk || (start && !ready) || !!phase} onClick={send}>{phase ? <span className="spinner" /> : <Icon name={start ? "play" : "upload"} />}{start ? tr("Envoyer et lancer") : tr("Envoyer")}</button></>}>
      {done ? <div className="callout ok">{start ? tr("L'impression a démarré sur {0}.", { 0: printer?.name }) : tr("Le fichier a été reçu par {0}.", { 0: printer?.name })}</div> : (
        <div className="stack" style={{ gap: 12 }}>
          <Field label={tr("Imprimante")}><select value={pid ?? ""} disabled={!!phase} onChange={(e) => setPid(e.target.value ? Number(e.target.value) : null)}>
            <option value="">{tr("— Choisir —")}</option>{targets.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
          {printers && targets.length === 0 && <div className="callout warn small">{tr("Aucune imprimante FDM connectée. Téléchargez le G-code ou configurez une connexion dans la fiche imprimante.")}</div>}
          {caps && !caps.available && <div className="callout warn small">{caps.reason}</div>}
          {caps?.available && !caps.upload && <div className="callout warn small">{tr("Cette imprimante n'accepte pas l'envoi de fichiers : téléchargez le G-code et copiez-le sur sa carte.")}</div>}
          {caps?.upload && !gcodeOk && <div className="callout warn small">{tr("Cette imprimante n'accepte pas le G-code (formats : {0}).", { 0: caps.formats.join(", ") })}</div>}
          {pid && job.printer_id && pid !== job.printer_id && <div className="callout warn small">{tr("Attention : ce G-code a été tranché pour une autre imprimante.")}</div>}
          {gcodeOk && caps.start && <label className="check"><input type="checkbox" checked={start} onChange={(e) => setStart(e.target.checked)} />{tr("Lancer l'impression dès la réception")}</label>}
          {start && <label className="check callout warn" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={ready} onChange={(e) => setReady(e.target.checked)} style={{ marginTop: 2 }} />
            <span><strong>{tr("Machine prête.")}</strong> {SAFETY.fdm}</span></label>}
          {phase && <div className="stack" style={{ gap: 4 }}><Progress value={phase.p} /><div className="faint small">{phase.label}</div></div>}
          {error && <div className="callout err small">{error}</div>}
        </div>
      )}
    </Modal>
  );
}

/** 3D preview of the extrusion moves, layer by layer, coloured by feature. */
function LayerPreview({ jobId, plate, layerStats }: { jobId: number; plate: number; layerStats: any[] | null }) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<GcodeView | null>(null);
  const [state, setState] = useState<{ layers: number; types: string[]; counts: number[]; simplified: boolean; segments: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [layer, setLayer] = useState(0);
  const [only, setOnly] = useState(false);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  useEffect(() => {
    let alive = true;
    fetchBuffer(`/slicing/jobs/${jobId}/plates/${plate}/preview`).then((buf) => {
      if (!alive || !host.current) return;
      const v = new GcodeView(host.current, buf);
      view.current = v;
      setState({ layers: v.header.layers.length, types: v.header.types, counts: v.counts(), simplified: v.header.simplified, segments: v.header.segments });
      setLayer(v.header.layers.length - 1);
    }).catch((e) => alive && setError(e.message));
    const onTheme = () => setTimeout(() => view.current?.viewer.applyTheme(), 0);
    window.addEventListener("printos-theme", onTheme);
    return () => { alive = false; window.removeEventListener("printos-theme", onTheme); view.current?.dispose(); view.current = null; };
  }, [jobId, plate]);
  useEffect(() => { view.current?.setLayer(layer); }, [layer]);
  useEffect(() => { view.current?.setOnly(only); }, [only]);
  const L = view.current?.header.layers[layer];
  const stat = layerStats?.[layer];
  const step = (d: number) => state && setLayer((l) => Math.max(0, Math.min(state.layers - 1, l + d)));
  return (
    <Card title={tr("Aperçu des couches")} pad={false}>
      <div className="viewport" style={{ height: 460 }} ref={host}
        onKeyDown={(e) => { if (e.key === "ArrowUp" || e.key === "ArrowRight") step(1); if (e.key === "ArrowDown" || e.key === "ArrowLeft") step(-1); }} tabIndex={0}>
        {!state && !error && <div style={{ position: "absolute", inset: 0, display: "grid", placeItems: "center" }}><Loading /></div>}
      </div>
      <div className="card-body stack" style={{ gap: 10 }}>
        {error && <div className="callout err small">{error}</div>}
        {state && <>
          <div className="row" style={{ gap: 8 }}>
            <button className="btn ghost icon sm" aria-label={tr("Couche précédente")} onClick={() => step(-1)}><Icon name="down" size={14} /></button>
            <input type="range" min={0} max={state.layers - 1} value={layer} onChange={(e) => setLayer(Number(e.target.value))} style={{ flex: 1 }} aria-label={tr("Couche")} />
            <button className="btn ghost icon sm" aria-label={tr("Couche suivante")} onClick={() => step(1)}><Icon name="up" size={14} /></button>
            <span className="small nowrap" style={{ minWidth: 190, textAlign: "right" }}>{tr("Couche {0} / {1}", { 0: layer + 1, 1: state.layers })} · Z {num(L?.z, 2)} mm{stat?.time != null ? ` · ${duration(stat.time)}` : ""}</span>
          </div>
          <div className="row wrap" style={{ gap: 6 }}>
            <label className="check small" style={{ marginRight: 8 }}><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />{tr("Cette couche seule")}</label>
            {state.types.map((t, i) => state.counts[i] > 0 && (
              <label key={t} className="chip small" style={{ cursor: "pointer", opacity: hidden.has(i) ? 0.45 : 1 }}>
                <input type="checkbox" hidden checked={!hidden.has(i)} onChange={(e) => {
                  const n = new Set(hidden); if (e.target.checked) n.delete(i); else n.add(i); setHidden(n); view.current?.toggleType(i, e.target.checked);
                }} />
                <span className="swatch" style={{ background: FEATURE_COLOR[t] || "#8c8c8c" }} />{FEATURE[t] || t}
              </label>))}
          </div>
          <div className="faint small">{tr("Glisser pour tourner, molette pour zoomer, flèches du clavier pour changer de couche. Déplacements à vide non affichés.")}{state.simplified ? " " + tr("Aperçu simplifié : {0} segments affichés sur un fichier plus gros.", { 0: state.segments.toLocaleString(locale) }) : ""}</div>
        </>}
      </div>
    </Card>
  );
}


/** Starts a download without leaving the page. */
function saveFile(url: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}

/** Material values passed to the slicer, as the user reads them. */
const MATERIAL_VALUE: Record<string, (v: number) => string> = {
  filament_diameter: (v) => tr("diamètre {0} mm", { 0: num(v, 2) }),
  filament_density: (v) => tr("densité {0} g/cm³", { 0: num(v, 2) }),
  filament_cost: (v) => tr("{0} au kg", { 0: num(v, 2) }),
};
