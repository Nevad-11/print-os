import { useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { del, fetchBuffer, fileUrl, get, post, waitJob } from "../lib/api";
import { can, has, inCloud } from "../lib/features";
import { sendModel, sendThumbnail } from "../lib/library";
import { dateTime, n2, num } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { OVERLAY_STYLE, Viewer } from "../three/Viewer";
import { Badge, Card, Confirm, Empty, Field, Loading, May, Modal, NumInput, Progress, Seg, useAsync } from "../ui/kit";
import { EngineGate, JobEditor, LayerPreview, SliceHistory, useEngine, type SliceScene } from "./Slicing";
import { AskAssistant } from "../ui/AskAssistant";
import { Icon } from "../ui/Icon";
import { tr, locale } from "../lib/i18n";

interface Item { key: string; name: string; modelId?: number; ext: string; triangles: number; visible: boolean; analysis?: any; local?: File; copies: number }
type Preview = { jobId: number; plate: number; layers: any[] | null; stamp: string };

/** 3D Studio: one scene for viewing, analysing, simulating and slicing (OrcaSlicer) the same parts.
 *  #/studio opens the analysis tab, #/slicing[/<job id>] the slicing tab. */
export default function Studio({ path, query }: { path: string[]; query: URLSearchParams }) {
  const tab: "analyze" | "slice" = path[0] === "slicing" ? "slice" : "analyze";
  const jobId = tab === "slice" && path[1] ? Number(path[1]) : undefined;
  const lastSlice = useRef("slicing");
  if (tab === "slice") lastSlice.current = path.join("/");
  const host = useRef<HTMLDivElement>(null);
  const viewer = useRef<Viewer | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [measure, setMeasure] = useState(false);
  const [wire, setWire] = useState(false);
  const [measures, setMeasures] = useState<{ id: number; distance: number }[]>([]);
  const [picker, setPicker] = useState(false);
  const [volumePrinter, setVolumePrinter] = useState<string>("");
  const [loadingFile, setLoadingFile] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const itemsRef = useRef<Item[]>([]);
  itemsRef.current = items;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [view, setView] = useState<"parts" | "gcode">("parts");
  const shownStamp = useRef<string | null>(null);
  const shownJob = useRef<number | null>(null);
  const panel = useRef<HTMLElement>(null);
  useEffect(() => { panel.current?.scrollTo({ top: 0 }); }, [jobId, tab]);  // a job opened or just sliced: its results first

  useEffect(() => {
    const v = new Viewer(host.current!);
    viewer.current = v;
    v.onChange = () => {
      setSel(v.selected);
      setMeasures(v.measurements.map((m) => ({ id: m.id, distance: m.distance })));
    };
    const onTheme = () => setTimeout(() => v.applyTheme(), 0);
    window.addEventListener("printos-theme", onTheme);
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", onTheme);
    return () => { window.removeEventListener("printos-theme", onTheme); mq.removeEventListener("change", onTheme); v.dispose(); viewer.current = null; };
  }, []);

  const loadLibraryModel = async (id: number, copies = 1, quiet = false) => {
    if (itemsRef.current.some((i) => i.modelId === id)) { if (!quiet) toast("info", tr("Déjà dans la scène")); return; }
    const m = await get(`/models/${id}`);
    setLoadingFile(m.name);
    try {
      const buf = await fetchBuffer(`/models/${id}/file`);
      const sm = viewer.current!.addModel(m.name, buf, m.file_format, `lib-${id}`);
      setItems((xs) => [...xs, { key: sm.id, name: m.name, modelId: id, ext: m.file_format, triangles: sm.triangles, visible: true, analysis: m.analysis, copies }]);
      if (m.analysis?.overlay_key) loadOverlays(sm.id, m.analysis.overlay_key, defaultOverlay(m.analysis));
      if (!m.thumbnail_path) sendThumbnail(id, buf, m.file_format);
    } catch (e: any) {
      toast("error", tr("Ouverture impossible"), e.message);
    } finally {
      setLoadingFile(null);
    }
  };

  useEffect(() => {
    const id = Number(query.get("model"));
    if (id) loadLibraryModel(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);  // a new navigation (the page stays mounted between tabs), not only a new id

  const openLocal = async (files: File[]) => {
    for (const f of files) {
      const ext = f.name.split(".").pop()?.toLowerCase() || "";
      if (!["stl", "obj", "3mf"].includes(ext)) { toast("warning", tr("Format non supporté"), f.name); continue; }
      setLoadingFile(f.name);
      try {
        const buf = await f.arrayBuffer();
        const sm = viewer.current!.addModel(f.name, buf, ext);
        setItems((xs) => [...xs, { key: sm.id, name: f.name, ext, triangles: sm.triangles, visible: true, local: f, copies: 1 }]);
      } catch (e: any) {
        toast("error", tr("Lecture de {0} impossible", { 0: f.name }), e.message);
      } finally {
        setLoadingFile(null);
      }
    }
  };

  const [overlayTypes, setOverlayTypes] = useState<Record<string, Set<string>>>({});
  const overlayData = useRef<Record<string, any>>({});
  const loadOverlays = async (key: string, overlayKey: string, enabled: Set<string>) => {
    try {
      const data = await get(`/analysis/${overlayKey}/overlays`);
      overlayData.current[key] = data;
      setOverlayTypes((o) => ({ ...o, [key]: enabled }));
      viewer.current?.setOverlays(key, data, enabled);
    } catch { /* no overlays */ }
  };
  const toggleOverlay = (key: string, t: string) => {
    const cur = new Set(overlayTypes[key] || []);
    cur.has(t) ? cur.delete(t) : cur.add(t);
    setOverlayTypes((o) => ({ ...o, [key]: cur }));
    viewer.current?.setOverlays(key, overlayData.current[key] || {}, cur);
  };

  const item = items.find((i) => i.key === sel) || null;
  const volume = printers?.find((p: any) => String(p.id) === volumePrinter);
  useEffect(() => {
    viewer.current?.setBuildVolume(volume?.build_x ?? null, volume?.build_y ?? null, volume?.build_z ?? null);
  }, [volume]);
  const dims = item ? viewer.current?.dims(item.key) : null;
  const fits = item && volume?.build_x ? viewer.current?.fits(item.key, volume.build_x, volume.build_y, volume.build_z) : null;

  const saveToLibrary = async (it: Item) => {
    if (!it.local) return;
    const m = await sendModel(it.local, { name: it.name.replace(/\.[^.]+$/, "") });
    sendThumbnail(m.id, await it.local.arrayBuffer(), it.ext);
    setItems((xs) => xs.map((x) => (x.key === it.key ? { ...x, modelId: m.id, local: undefined, name: m.name } : x)));
    itemsRef.current = itemsRef.current.map((x) => (x.key === it.key ? { ...x, modelId: m.id, local: undefined, name: m.name } : x));
    toast("success", tr("Ajouté à la bibliothèque"), m.name);
    return m.id as number;
  };
  const removeItem = (key: string) => { viewer.current?.removeModel(key); setItems((xs) => xs.filter((x) => x.key !== key)); itemsRef.current = itemsRef.current.filter((x) => x.key !== key); };

  // the slicing tab works on the parts of this scene
  const scene: SliceScene = {
    parts: items.map((i) => ({ key: i.key, name: i.name, copies: i.copies, saved: !!i.modelId })),
    setCopies: (key, n) => setItems((xs) => xs.map((x) => (x.key === key ? { ...x, copies: n } : x))),
    remove: removeItem,
    addLibrary: () => setPicker(true),
    addFiles: openLocal,
    load: async (id, models, printerId) => {
      if (shownJob.current === id) return;
      shownJob.current = id;
      setVolumePrinter(printerId ? String(printerId) : "");
      const want = new Map(models.map((m) => [m.model_id, m.copies]));
      for (const it of itemsRef.current) if (!it.modelId || !want.has(it.modelId)) removeItem(it.key);
      setItems((xs) => xs.map((x) => (x.modelId && want.has(x.modelId) ? { ...x, copies: want.get(x.modelId)! } : x)));
      for (const [id, copies] of want) await loadLibraryModel(id, copies, true);
      setTimeout(() => viewer.current?.frame(), 0);
    },
    prepare: async () => {
      for (const it of itemsRef.current) if (!it.modelId && it.local) await saveToLibrary(it);
      return itemsRef.current.filter((i) => i.modelId).map((i) => ({ model_id: i.modelId!, copies: i.copies }));
    },
    printer: (id) => setVolumePrinter(id ? String(id) : ""),
    preview: setPreview,
  };
  // a new result: shown in the viewport; no result: back to the parts
  useEffect(() => {
    if (!preview) { setView("parts"); shownStamp.current = null; return; }
    if (shownStamp.current !== preview.stamp) { shownStamp.current = preview.stamp; setView("gcode"); }
  }, [preview]);
  const tools = has("analysis") || has("simulation") || has("slicing");       // none: a viewer, without the panel on the right
  const { busy: saving, run: runSave } = useAsync();
  const showGcode = tab === "slice" && view === "gcode" && !!preview;

  return (
    <div className={`studio ${tab === "slice" ? "slicing" : ""} ${tools ? "" : "viewer"}`} onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)}
      onDrop={(e) => { e.preventDefault(); setDragOver(false); openLocal(Array.from(e.dataTransfer.files)); }}>
      <aside className="studio-panel">
        <section>
          <h3>{tr("Scène")}</h3>
          <div className="row wrap" style={{ marginBottom: 10 }}>
            <button className="btn sm" onClick={() => setPicker(true)}><Icon name="library" size={15} />{tr("Bibliothèque")}</button>
            <LocalPick onFiles={openLocal} />
          </div>
          {items.length === 0 ? <div className="faint small">{tr("Aucun modèle chargé.")}</div> : items.map((it) => (
            <div key={it.key} className={`scene-item ${sel === it.key ? "sel" : ""}`} onClick={() => { viewer.current!.selected = it.key; setSel(it.key); }}>
              <button className="btn ghost icon sm" aria-label={tr("Visibilité")} onClick={(e) => { e.stopPropagation(); viewer.current!.setVisible(it.key, !it.visible); setItems((xs) => xs.map((x) => (x.key === it.key ? { ...x, visible: !x.visible } : x))); }}>
                <Icon name={it.visible ? "eye" : "eyeOff"} size={15} />
              </button>
              <span className="truncate" style={{ flex: 1 }}>{it.name}</span>
              {tab === "slice" && it.copies > 1 && <span className="faint small num">×{it.copies}</span>}
              {it.analysis && <Badge tone={it.analysis.printable ? "ok" : "warn"}>{it.analysis.score}</Badge>}
              <button className="btn ghost icon sm" aria-label={tr("Retirer")} onClick={(e) => { e.stopPropagation(); removeItem(it.key); }}><Icon name="x" size={14} /></button>
            </div>
          ))}
          {(!tools || inCloud()) && item?.local && can("workshop.write") && <button className="btn sm" style={{ marginTop: 10 }} disabled={saving} onClick={() => runSave(() => saveToLibrary(item))}>
            {saving ? <span className="spinner" /> : <Icon name="upload" size={15} />}{tr("Ajouter à la bibliothèque")}</button>}
        </section>
        <section>
          <h3>{tr("Volume d'impression")}</h3>
          <select value={volumePrinter} onChange={(e) => setVolumePrinter(e.target.value)}>
            <option value="">{tr("— Aucun —")}</option>
            {printers?.filter((p: any) => p.build_x).map((p: any) => <option key={p.id} value={p.id}>{p.name} ({n2(p.build_x)}×{n2(p.build_y)}×{n2(p.build_z)})</option>)}
          </select>
          {fits != null && <div className="small" style={{ marginTop: 8 }}>{fits ? <span className="fits ok">{tr("Le modèle sélectionné tient dans le volume")}</span> : <span className="fits err">{tr("Dépasse le volume (sans rotation)")}</span>}</div>}
        </section>
        <section>
          <h3>{tr("Mesures")}</h3>
          {measures.length === 0 ? <div className="faint small">{tr("Activez l'outil règle puis cliquez deux points sur le modèle.")}</div> :
            <div className="stack" style={{ gap: 4 }}>{measures.map((m, i) => <div key={m.id} className="row between small"><span>{tr("Mesure {0}", { 0: i + 1 })}</span><strong className="num">{n2(m.distance)} mm</strong></div>)}
              <button className="btn sm" onClick={() => viewer.current?.clearMeasurements()}>{tr("Effacer")}</button></div>}
        </section>
      </aside>

      <div className="viewport">
        <div ref={host} style={{ position: "absolute", inset: 0, visibility: showGcode ? "hidden" : undefined }} />
        {tab === "slice" && preview && <div style={{ position: "absolute", inset: 0, display: showGcode ? undefined : "none" }}>
          <LayerPreview key={preview.stamp} jobId={preview.jobId} plate={preview.plate} layerStats={preview.layers} /></div>}
        {tab === "slice" && preview && <div className="overlay-tools right">
          <Seg value={view} onChange={setView} items={[["parts", tr("Pièces")], ["gcode", tr("Aperçu G-code")]]} /></div>}
        {!showGcode && <div className="overlay-tools">
          <button className={`btn sm ${measure ? "on" : ""}`} onClick={() => { const v = !measure; setMeasure(v); viewer.current!.measureMode = v; }} title={tr("Mesurer une distance")}><Icon name="ruler" size={15} />{tr("Règle")}</button>
          <button className={`btn sm ${wire ? "on" : ""}`} onClick={() => { setWire(!wire); viewer.current?.setWireframe(!wire); }}><Icon name="layers" size={15} />{tr("Filaire")}</button>
          <button className="btn sm" onClick={() => viewer.current?.frame()}><Icon name="refresh" size={15} />{tr("Recadrer")}</button>
        </div>}
        {items.length === 0 && !loadingFile && !showGcode && <div className="drop"><Icon name="cube" size={40} /><div>{tr("Glissez un fichier STL, OBJ ou 3MF ici")}</div><div className="faint small">{tr("ou ouvrez un modèle de la bibliothèque")}</div></div>}
        {(loadingFile || dragOver) && <div className="drop" style={{ background: "color-mix(in srgb, var(--viewer-bg) 70%, transparent)" }}>{loadingFile ? <><span className="spinner" />{tr("Chargement de {0}…", { 0: loadingFile })}</> : tr("Déposer pour ouvrir")}</div>}
        {item && dims && !showGcode && <div className="hud num">{tr("{0} · {1} × {2} × {3} mm · {4} triangles{5}", { 0: item.name, 1: n2(dims[0]), 2: n2(dims[1]), 3: n2(dims[2]), 4: item.triangles.toLocaleString(locale), 5: measure ? tr(" · mode mesure") : "" })}</div>}
      </div>

      {tools && <aside className="studio-panel right" ref={panel}>
        {has("slicing") && (has("analysis") || has("simulation")) && <div className="studio-tabs">
          <Seg value={tab} onChange={(t) => go(t === "slice" ? lastSlice.current : "studio")} items={[["analyze", <><Icon name="cube" size={14} />{tr("Analyse")}</>], ["slice", <><Icon name="layers" size={14} />{tr("Tranchage")}</>]]} />
        </div>}
        {tab === "slice" && has("slicing") ? <SliceTab jobId={jobId} scene={scene} /> : !item ? <section><Empty icon="cube" title={tr("Aucun modèle sélectionné")} text={tr("Chargez ou sélectionnez un modèle pour l'analyser.")} /></section> : <>
          {has("analysis") && <AnalysisPanel key={item.key} item={item} onSave={saveToLibrary}
            onOpenModel={loadLibraryModel}
            onAnalysis={(a) => { setItems((xs) => xs.map((x) => (x.key === item.key ? { ...x, analysis: a } : x))); loadOverlays(item.key, a.overlay_key, defaultOverlay(a)); }}
            overlays={overlayTypes[item.key]} toggleOverlay={(t) => toggleOverlay(item.key, t)} />}
          {has("simulation") && <SimulationPanel key={`sim-${item.key}`} item={item} viewer={viewer} onSave={saveToLibrary} />}
        </>}
      </aside>}
      {picker && <LibraryPicker onClose={() => setPicker(false)} onPick={(id) => { setPicker(false); loadLibraryModel(id); }} />}
    </div>
  );
}

/** Slicing tab: OrcaSlicer settings for the scene's parts, then results and recent jobs. */
function SliceTab({ jobId, scene }: { jobId?: number; scene: SliceScene }) {
  const { engine, loaded } = useEngine();
  const online = !!engine?.compatible, seen = useRef(false);
  if (online) seen.current = true;
  if (!loaded) return <section><Loading /></section>;
  // in the cloud, what was sliced stays there when the computer that did it is off
  if (!online && !(inCloud() && (jobId || seen.current))) return <section><EngineGate engine={engine} />{inCloud() && <Card title={tr("Tranchages récents")}><SliceHistory /></Card>}</section>;
  return (
    <div className="slice-panel">
      <div className="row between small">
        <span className="faint">{engine?.version ? `OrcaSlicer ${engine.version}` : ""}</span>
        {jobId && <May><button className="btn sm" onClick={() => go("slicing")}><Icon name="plus" size={14} />{tr("Nouveau tranchage")}</button></May>}
      </div>
      {!online && (engine?.problems || []).map((p: string) => <div key={p} className="callout warn small">{p}</div>)}
      <JobEditor key={jobId || "new"} jobId={jobId} scene={scene} online={online} />
      <details className="card" open={!can("workshop.write") || undefined}>
        <summary className="card-head"><h2>{tr("Tranchages récents")}</h2></summary>
        <div className="card-body"><SliceHistory id={jobId} /></div>
      </details>
    </div>
  );
}

function defaultOverlay(a: any): Set<string> { return new Set<string>(a?.overlays_available || []); }

function LocalPick({ onFiles }: { onFiles: (f: File[]) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  return <><button className="btn sm" onClick={() => ref.current?.click()}><Icon name="upload" size={15} />{tr("Fichier")}</button>
    <input ref={ref} type="file" hidden multiple accept=".stl,.obj,.3mf" onChange={(e) => { onFiles(Array.from(e.target.files || [])); e.target.value = ""; }} /></>;
}

function AnalysisPanel({ item, onAnalysis, overlays, toggleOverlay, onSave, onOpenModel }: { item: Item; onAnalysis: (a: any) => void; overlays?: Set<string>; toggleOverlay: (t: string) => void; onSave: (i: Item) => Promise<number | undefined>; onOpenModel: (id: number) => void }) {
  const [minWall, setMinWall] = useState<number | null>(0.8);
  const [repairing, setRepairing] = useState(false);
  const [prog, setProg] = useState<{ p: number; m: string } | null>(null);
  const { run } = useAsync();
  const edit = can("workshop.write");
  const a = item.analysis;
  const analyze = () => run(async () => {
    let id = item.modelId;
    if (!id) id = await onSave(item);
    if (!id) return;
    const job = await post(`/models/${id}/analyze`, { min_wall_mm: minWall || 0.8 });
    setProg({ p: 0, m: tr("En file d'attente…") });
    try {
      const res = await waitJob(job.id, (p, m) => setProg({ p, m }));
      onAnalysis(res);
    } finally {
      setProg(null);
    }
  });
  const report = () => run(async () => { const r = await post(`/models/${item.modelId}/report`); window.open(fileUrl(`/reports/file/${r.name}`), "_blank"); });
  return (
    <section>
      <h3>{tr("Analyse géométrique")}</h3>
      {!edit && !a && <div className="faint small">{tr("Ce modèle n'a pas encore été analysé.")}</div>}
      {edit && <div className="row" style={{ alignItems: "flex-end" }}>
        <Field label={tr("Paroi minimale (mm)")}><NumInput value={minWall} onChange={setMinWall} min={0.05} /></Field>
        <button className="btn primary" onClick={analyze} disabled={!!prog}>{prog ? <span className="spinner" /> : <Icon name="activity" size={15} />}{tr("Analyser")}</button>
        {has("slicing") && <button className="btn" title={tr("Trancher avec OrcaSlicer")} onClick={() => go("slicing")}><Icon name="layers" size={15} />{tr("Trancher")}</button>}
      </div>}
      {item.local && <div className="faint small" style={{ marginTop: 6 }}>{tr("Le fichier sera ajouté à la bibliothèque pour être analysé.")}</div>}
      {prog && <div style={{ marginTop: 10 }}><Progress value={prog.p} /><div className="faint small">{prog.m}</div></div>}
      {a && !prog && (
        <div className="stack" style={{ marginTop: 12 }}>
          <div className="row"><Badge tone={a.printable ? "ok" : "warn"}>{a.printable ? tr("Imprimable") : tr("À corriger")}</Badge><span className="small muted">{tr("Score {0}/100 · {1} s", { 0: a.score, 1: a.elapsed_s })}</span></div>
          <dl className="kv small">
            <dt>{tr("Dimensions")}</dt><dd>{a.metrics.dimensions_mm.map((d: number) => n2(d)).join(" × ")} mm</dd>
            <dt>{tr("Volume")}</dt><dd>{num(a.metrics.volume_cm3, 3)} cm³ {!a.metrics.volume_reliable && <span style={{ color: "var(--warn)" }}>{tr("(non fiable)")}</span>}</dd>
            <dt>{tr("Surface")}</dt><dd>{n2(a.metrics.surface_area_mm2 / 100)} cm²</dd>
            <dt>{tr("Triangles")}</dt><dd>{a.metrics.triangles.toLocaleString(locale)}</dd>
            <dt>{tr("Coques")}</dt><dd>{a.metrics.shells}</dd>
            <dt>{tr("Fermé")}</dt><dd>{a.checks.watertight ? tr("oui") : tr("non")}</dd>
            <dt>{tr("Parois < {0} mm", { 0: a.checks.thin_walls.min_wall_mm })}</dt><dd>{a.checks.thin_walls.checked ? tr("{0} / {1} faces échant.", { 0: a.checks.thin_walls.thin_faces, 1: a.checks.thin_walls.sampled_faces }) : tr("non mesuré")}</dd>
          </dl>
          {a.issues.length === 0 ? <div className="callout ok small">{tr("Aucune anomalie détectée.")}</div> : a.issues.map((i: any) => (
            <div key={i.type} className={`callout small ${i.severity === "error" ? "err" : i.severity === "warning" ? "warn" : ""}`}>{i.message}</div>
          ))}
          {(a.overlays_available || []).length > 0 && <div className="stack" style={{ gap: 6 }}>
            <span className="small muted">{tr("Afficher dans la vue :")}</span>
            {a.overlays_available.map((t: string) => (
              <label key={t} className="check small"><input type="checkbox" checked={!!overlays?.has(t)} onChange={() => toggleOverlay(t)} /><i className="swatch" style={{ background: OVERLAY_STYLE[t]?.color }} />{OVERLAY_STYLE[t]?.label || t}</label>
            ))}
          </div>}
          {edit && a.issues.some((i: any) => REPAIRABLE.has(i.type)) && item.modelId && (
            <button className="btn primary" onClick={() => setRepairing(true)}><Icon name="wrench" size={15} />{tr("Réparer le maillage…")}</button>
          )}
          <div className="row wrap">
            {edit && <button className="btn sm" onClick={report}><Icon name="report" size={15} />{tr("Rapport")}</button>}
            <AskAssistant prompt={tr("Interprète l'analyse du modèle « {0} » (id {1}) et dis-moi quoi corriger avant impression.", { 0: item.name, 1: item.modelId })} />
          </div>
        </div>
      )}
      {repairing && item.modelId && <RepairModal modelId={item.modelId} name={item.name} analysis={a} onClose={() => setRepairing(false)} onOpen={(id) => { setRepairing(false); onOpenModel(id); }} />}
    </section>
  );
}

const REPAIRABLE = new Set(["open_edges", "non_manifold", "inconsistent_normals", "inverted_normals", "degenerate_faces", "multiple_shells", "self_intersections"]);
const ISSUE_LABEL: Record<string, string> = {
  open_edges: tr("Arêtes ouvertes (trous)"), non_manifold: tr("Arêtes non-manifold"), inconsistent_normals: tr("Normales incohérentes"),
  inverted_normals: tr("Normales inversées"), degenerate_faces: tr("Faces dégénérées"), multiple_shells: tr("Coques multiples"),
  self_intersections: tr("Auto-intersections"), thin_walls: tr("Parois fines"),
};

function RepairModal({ modelId, name, analysis, onClose, onOpen }: { modelId: number; name: string; analysis: any; onClose: () => void; onOpen: (id: number) => void }) {
  const [o, setO] = useState<any>({ fix_non_manifold: true, remove_debris: true, debris_max_faces_pct: 0.5, debris_max_size_pct: 5, fill_holes: true, max_hole_edges: 0, fix_normals: true, merge_shells: true });
  const [prog, setProg] = useState<{ p: number; m: string } | null>(null);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string, v: any) => setO((x: any) => ({ ...x, [k]: v }));
  const start = async () => {
    setErr(null);
    try {
      const job = await post(`/models/${modelId}/repair`, o);
      setProg({ p: 0, m: tr("En file d'attente…") });
      setRes(await waitJob(job.id, (p, m) => setProg({ p, m })));
    } catch (e: any) { setErr(e.message || String(e)); } finally { setProg(null); }
  };
  const opt = (k: string, label: string, hint: string) => (
    <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!o[k]} onChange={(e) => set(k, e.target.checked)} disabled={!!prog} style={{ marginTop: 2 }} />
      <span><strong>{label}</strong><br /><span className="faint small">{hint}</span></span></label>
  );
  const issueRow = (t: string) => {
    const b = res.before.issues.find((i: any) => i.type === t), af = res.after.issues.find((i: any) => i.type === t);
    return <tr key={t}><td>{ISSUE_LABEL[t] || t}</td><td className="num">{b ? b.count.toLocaleString(locale) : "—"}</td><td className="num" style={{ color: af ? (af.severity === "error" ? "var(--err)" : "var(--warn)") : "var(--ok)" }}>{af ? af.count.toLocaleString(locale) : "✓"}</td></tr>;
  };
  return (
    <Modal title={tr("Réparer « {0} »", { 0: name })} onClose={() => { if (!prog) onClose(); }} wide footer={res ? <>
      <a className="btn" href={fileUrl(`/models/${res.model_id}/file`)} download><Icon name="download" />{tr("Télécharger le STL réparé")}</a>
      <button className="btn primary" onClick={() => onOpen(res.model_id)}><Icon name="cube" />{tr("Ouvrir le modèle réparé")}</button>
    </> : <>
      <button className="btn" onClick={onClose} disabled={!!prog}>{tr("Annuler")}</button>
      <button className="btn primary" onClick={start} disabled={!!prog}>{prog ? <span className="spinner" /> : <Icon name="wrench" />}{tr("Réparer")}</button>
    </>}>
      {!res ? (
        <div className="stack" style={{ gap: 12 }}>
          <div className="callout small">{tr("Le modèle d'origine n'est pas modifié : la version réparée est ajoutée à la bibliothèque comme nouveau modèle, puis analysée pour comparer avant / après.")}</div>
          <div className="small muted">{tr("Toujours fait : soudure des sommets confondus, suppression des faces dégénérées et en double.")}</div>
          {opt("fix_non_manifold", tr("Corriger les arêtes non-manifold"), tr("Sur chaque arête partagée par plus de deux faces, garde les deux faces les mieux reliées au reste ; les ouvertures créées sont refermées."))}
          {opt("fill_holes", tr("Fermer les trous"), tr("Chaque trou est bouché par une surface plane (ou un éventail si le trou n'est pas plan). La forme d'origine d'un grand trou n'est pas reconstruite."))}
          {o.fill_holes && <div className="row" style={{ marginLeft: 26 }}><Field label={tr("Ignorer les trous de plus de (arêtes)")} hint={tr("0 = tous")}><NumInput value={o.max_hole_edges} min={0} step="1" onChange={(v) => set("max_hole_edges", Math.max(0, Math.round(v || 0)))} /></Field></div>}
          {opt("remove_debris", tr("Supprimer les débris isolés"), tr("Petites coques détachées (fragments, poussières de modélisation)."))}
          {o.remove_debris && <div className="row wrap" style={{ marginLeft: 26 }}>
            <Field label={tr("Moins de (% des faces) ou volume < 0,1 %")}><NumInput value={o.debris_max_faces_pct} min={0} onChange={(v) => set("debris_max_faces_pct", v ?? 0)} /></Field>
            <Field label={tr("Et taille < (% du modèle)")}><NumInput value={o.debris_max_size_pct} min={0} onChange={(v) => set("debris_max_size_pct", v ?? 0)} /></Field>
          </div>}
          {opt("fix_normals", tr("Réorienter les faces"), tr("Normales cohérentes, coques vers l'extérieur ; les cavités d'évidement (coque à l'intérieur d'une autre) restent orientées vers l'intérieur."))}
          {opt("merge_shells", tr("Fusionner les coques qui se chevauchent"), tr("Union booléenne des coques fermées : supprime les intersections entre pièces superposées. Les cavités sont conservées."))}
          {analysis?.issues.some((i: any) => i.type === "self_intersections") && <div className="callout warn small">{tr("Les auto-intersections à l'intérieur d'une même coque ne sont pas réparées automatiquement : seules celles entre coques différentes disparaissent avec la fusion.")}</div>}
          {prog && <div className="stack" style={{ gap: 4 }}><Progress value={prog.p} /><div className="faint small">{prog.m}</div></div>}
          {err && <div className="callout err small">{err}</div>}
        </div>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          <div className={`callout ${res.after.printable ? "ok" : "warn"}`}>{tr("{0} Score {1} →", { 0: res.after.printable ? tr("Le modèle réparé est fermé et cohérent : prêt pour le trancheur.") : tr("Le modèle est amélioré mais pas entièrement réparé (voir ci-dessous)."), 1: res.before.score })} <strong>{res.after.score}</strong>/100.</div>
          <div className="grid cols-2">
            <div>
              <h3>{tr("Opérations")}</h3>
              <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>{res.operations.filter((x: any) => x.count > 0).map((x: any) => <li key={x.step}>{x.label} : <strong>{x.count.toLocaleString(locale)}</strong>{x.detail ? <span className="faint"> — {x.detail}</span> : null}</li>)}
                {res.operations.every((x: any) => x.count === 0) && <li>{tr("Aucune modification nécessaire.")}</li>}</ul>
            </div>
            <div>
              <h3>{tr("Avant / après")}</h3>
              <table className="table small"><thead><tr><th /><th className="num">{tr("Avant")}</th><th className="num">{tr("Après")}</th></tr></thead><tbody>
                {[...new Set([...res.before.issues, ...res.after.issues].map((i: any) => i.type))].map(issueRow)}
                <tr><td>{tr("Fermé (étanche)")}</td><td className="num">{res.before.watertight ? tr("oui") : tr("non")}</td><td className="num">{res.after.watertight ? tr("oui") : tr("non")}</td></tr>
                <tr><td>{tr("Coques")}</td><td className="num">{res.before.shells}</td><td className="num">{res.after.shells}</td></tr>
                <tr><td>{tr("Triangles")}</td><td className="num">{res.before.triangles.toLocaleString(locale)}</td><td className="num">{res.after.triangles.toLocaleString(locale)}</td></tr>
                <tr><td>{tr("Volume (cm³)")}</td><td className="num">{res.before.volume_reliable ? num(res.before.volume_cm3, 3) : tr("non fiable")}</td><td className="num">{num(res.after.volume_cm3, 3)}{res.volume_change_pct != null ? ` (${res.volume_change_pct > 0 ? "+" : ""}${num(res.volume_change_pct, 2)} %)` : ""}</td></tr>
              </tbody></table>
            </div>
          </div>
          {res.warnings.map((w: string) => <div key={w} className="callout warn small">{w}</div>)}
        </div>
      )}
    </Modal>
  );
}

function SimulationPanel({ item, viewer, onSave }: { item: Item; viewer: MutableRefObject<Viewer | null>; onSave: (i: Item) => Promise<number | undefined> }) {
  const { data: status } = useLoad(() => get("/simulation/status"), [], inCloud());      // there, the computer that simulates comes and goes
  const { data: materials } = useLoad(() => get("/materials"), [], false);
  const { data: past, reload: reloadPast } = useLoad(() => (item.modelId ? get(`/simulation/runs?model_id=${item.modelId}`) : Promise.resolve([])), [item.modelId]);
  const edit = can("workshop.write");
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [p, setP] = useState<any>({ youngs_modulus_mpa: null, poisson_ratio: null, strength_mpa: null, fixed_side: "z-", load_side: "z+", force_n: [0, 0, -100], mesh_size_mm: null, quality: "balanced", material_label: "" });
  const [prog, setProg] = useState<{ p: number; m: string } | null>(null);
  const [simJob, setSimJob] = useState<string | null>(null);
  const [t0, setT0] = useState(0);
  const [, tick] = useState(0);
  useEffect(() => { if (!prog) return; const h = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(h); }, [!!prog]);
  const [result, setResult] = useState<any>(null);
  const [show, setShow] = useState<"off" | "von_mises" | "displacement">("off");
  const { run } = useAsync();
  const set = (k: string, v: any) => setP((o: any) => ({ ...o, [k]: v }));
  const matWithProps = (materials || []).filter((m: any) => m.properties?.youngs_modulus_mpa);
  const { data: presets } = useLoad(() => get("/simulation/presets"), [], false);
  const [pick, setPick] = useState("");
  const preset = pick.startsWith("p:") ? (presets || []).find((x: any) => `p:${x.id}` === pick) : null;
  // a value typed by hand no longer matches the chosen material: drop its name
  const setProp = (k: string, v: any) => { if (pick) { setPick(""); set("material_label", ""); } set(k, v); };
  const pickMaterial = (v: string) => {
    setPick(v);
    const m = v.startsWith("m:") && matWithProps.find((x: any) => `m:${x.id}` === v);
    if (m) setP((o: any) => ({ ...o, youngs_modulus_mpa: m.properties.youngs_modulus_mpa, poisson_ratio: m.properties.poisson_ratio ?? o.poisson_ratio, strength_mpa: m.properties.tensile_strength_mpa ?? o.strength_mpa, material_label: `${m.brand || ""} ${m.name}`.trim() }));
    const g = v.startsWith("p:") && (presets || []).find((x: any) => `p:${x.id}` === v);
    if (g) setP((o: any) => ({ ...o, youngs_modulus_mpa: g.youngs_modulus_mpa, poisson_ratio: g.poisson_ratio, strength_mpa: g.strength_mpa, material_label: tr("{0} (profil générique)", { 0: g.name }) }));
  };

  useEffect(() => {
    if (!result?.field) return;
    viewer.current?.setField(item.key, show === "off" ? null : result.field, show === "off" ? "von_mises" : show);
  }, [show, result, item.key, viewer]);
  useEffect(() => () => { viewer.current?.setField(item.key, null); }, [item.key, viewer]);

  const launch = () => run(async () => {
    let id = item.modelId;
    if (!id) id = await onSave(item);
    if (!id) return;
    const body = { ...p, material_label: p.material_label || null, mesh_size_mm: p.mesh_size_mm || null, strength_mpa: p.strength_mpa || null };
    const job = await post(`/models/${id}/simulate`, body);
    setProg({ p: 0, m: job.message || tr("En file d'attente…") });
    setSimJob(job.id); setT0(Date.now());
    try {
      const r = await waitJob(job.id, (pp, m) => setProg({ p: pp, m: m || tr("En file d'attente…") }));
      await openRun(r.run_id);
      reloadPast();
    } finally {
      setProg(null); setSimJob(null);
    }
  });
  const openRun = async (id: string) => { setResult(await get(`/simulation/runs/${id}`)); setShow("von_mises"); };
  const removeRun = async (id: string) => {
    await del(`/simulation/runs/${id}`);
    if (result?.run_id === id) { setShow("off"); setResult(null); viewer.current?.setField(item.key, null); }
    reloadPast();
  };

  const vals = result?.field?.[show === "displacement" ? "displacement" : "von_mises"] as number[] | undefined;
  const range = useMemo(() => (vals ? [Math.min(...vals), Math.max(...vals)] : null), [vals]);

  return (
    <section>
      <div className="row between"><h3 style={{ margin: 0 }}>{tr("Simulation mécanique")}</h3>{edit && <button className="btn ghost sm" onClick={() => setOpen(!open)}>{open ? tr("Masquer") : tr("Configurer")}</button>}</div>
      {!status || !edit ? null : !status.ready && inCloud() && !prog ? open && (
        <div className="stack small" style={{ marginTop: 8, gap: 8 }}>
          <div className="callout warn">{status.help}</div>
          <div className="muted">{tr("La simulation est calculée par un ordinateur de l'atelier, avec gmsh et CalculiX, puis le résultat est gardé ici.")}</div>
          <button className="btn sm" style={{ alignSelf: "flex-start" }} onClick={() => go("bridges")}><Icon name="link" size={15} />{tr("Voir les Bridges")}</button>
        </div>
      ) : !status.ready && !prog ? (
        <div className="callout warn small" style={{ marginTop: 8 }}>{tr("Outils indisponibles : gmsh {0}, CalculiX {1}. {2}", { 0: status.gmsh.available ? "✓" : "✗", 1: status.ccx.available ? "✓" : "✗", 2: status.help })}</div>
      ) : open && (
        <div className="stack" style={{ marginTop: 10 }}>
          <div className="faint small">{tr("Statique linéaire (gmsh + CalculiX, éléments C3D10) : une face de la boîte englobante est encastrée, une force est répartie sur une autre. Résultats indicatifs (matériau isotrope, sans anisotropie d'impression).")}{status.computer && <> {tr("Calculée par « {0} ».", { 0: status.computer })}</>}</div>
          <Field label={tr("Propriétés depuis un matériau")} hint={preset ? `${preset.note} ${preset.warning}` : undefined}>
            <select value={pick} onChange={(e) => pickMaterial(e.target.value)}>
              <option value="">—</option>
              {matWithProps.length > 0 && <optgroup label={tr("Mes matériaux")}>{matWithProps.map((m: any) => <option key={m.id} value={`m:${m.id}`}>{m.brand} {m.name}</option>)}</optgroup>}
              {(presets || []).length > 0 && <optgroup label={tr("Profils génériques")}>{presets.map((x: any) => <option key={x.id} value={`p:${x.id}`}>{x.name}</option>)}</optgroup>}
            </select></Field>
          <div className="form-grid">
            <Field label={tr("Module d'Young E (MPa)")} hint={tr("Fiche technique du matériau")}><NumInput value={p.youngs_modulus_mpa} onChange={(v) => setProp("youngs_modulus_mpa", v)} /></Field>
            <Field label={tr("Coef. de Poisson ν")}><NumInput value={p.poisson_ratio} onChange={(v) => setProp("poisson_ratio", v)} /></Field>
            <Field label={tr("Résistance (MPa)")} hint={tr("Pour le facteur de sécurité")}><NumInput value={p.strength_mpa} onChange={(v) => setProp("strength_mpa", v)} /></Field>
            <Field label={tr("Précision")} hint={SIM_QUALITY[p.quality]?.hint}>
              <select value={p.quality} disabled={!!p.mesh_size_mm} onChange={(e) => set("quality", e.target.value)}>
                {Object.entries(SIM_QUALITY).map(([k, q]) => <option key={k} value={k}>{q.label}</option>)}</select></Field>
            <Field label={tr("Taille de maille (mm)")} hint={tr("Vide = choisie d'après l'épaisseur des parois et la précision")}><NumInput value={p.mesh_size_mm} onChange={(v) => set("mesh_size_mm", v)} /></Field>
            <Field label={tr("Face encastrée")}><SideSelect value={p.fixed_side} onChange={(v) => set("fixed_side", v)} /></Field>
            <Field label={tr("Face chargée")}><SideSelect value={p.load_side} onChange={(v) => set("load_side", v)} /></Field>
            {["X", "Y", "Z"].map((ax, i) => <Field key={ax} label={tr("Force {0} (N)", { 0: ax })}><NumInput value={p.force_n[i]} onChange={(v) => { const f = [...p.force_n]; f[i] = v ?? 0; set("force_n", f); }} /></Field>)}
          </div>
          <button className="btn primary" disabled={!!prog || !p.youngs_modulus_mpa || p.poisson_ratio == null || p.fixed_side === p.load_side} onClick={launch}>{prog ? <span className="spinner" /> : <Icon name="zap" size={15} />}{tr("Lancer la simulation")}</button>
          {prog && <><Progress value={prog.p} />
            <div className="row between small" style={{ gap: 8 }}>
              <span className="faint">{tr("{0} · {1} s au total", { 0: prog.m, 1: Math.floor((Date.now() - t0) / 1000) })}</span>
              {simJob && <button className="btn sm" onClick={() => post(`/jobs/${simJob}/cancel`).catch(() => {})}>{tr("Annuler")}</button>}
            </div></>}
        </div>
      )}
      {result && (
        <div className="stack" style={{ marginTop: 12 }}>
          <dl className="kv small">
            <dt>{tr("Von Mises max")}</dt><dd>{n2(result.results.von_mises_max_mpa)} MPa</dd>
            <dt>{tr("Von Mises 99e c.")}</dt><dd>{n2(result.results.von_mises_p99_mpa)} MPa</dd>
            <dt>{tr("Déplacement max")}</dt><dd>{num(result.results.displacement_max_mm, 4)} mm</dd>
            <dt>{tr("Facteur de sécurité")}</dt><dd>{result.results.safety_factor ? n2(result.results.safety_factor) : tr("— (résistance non fournie)")}</dd>
            <dt>{tr("Maillage")}</dt><dd>{tr("{0} éléments", { 0: result.mesh.elements.toLocaleString(locale) })}{result.mesh.mesh_size_mm ? ` · ${num(result.mesh.mesh_size_mm, 2)} mm` : ""}{result.mesh.sizing?.quality ? ` · ${SIM_QUALITY[result.mesh.sizing.quality]?.label || ""}` : ""}</dd>
            {result.solver?.name && <><dt>{tr("Solveur")}</dt><dd>{result.solver.name === "iterative" ? tr("itératif (gradient conjugué)") : tr("direct")}</dd></>}
            {result.timings && <><dt>{tr("Durée")}</dt><dd>{tr("{0} s", { 0: num(result.elapsed_s, 1) })}</dd></>}
          </dl>
          {result.timings && <SimTimings timings={result.timings} reuse={result.reuse} />}
          <Seg value={show} onChange={setShow} items={[["off", tr("Modèle")], ["von_mises", tr("Contraintes")], ["displacement", tr("Déplacements")]]} />
          {show !== "off" && range && <div><div className="colorbar" /><div className="row between faint small num"><span>{num(range[0], 3)}</span><span>{show === "von_mises" ? "MPa" : "mm"}</span><span>{num(range[1], 3)}</span></div></div>}
          <ul className="faint small" style={{ margin: 0, paddingLeft: 18 }}>{result.assumptions.map((s: string) => <li key={s}>{s}</li>)}</ul>
          <div className="row wrap">
            <May><button className="btn sm" onClick={() => run(async () => { const r = await post(`/simulation/runs/${result.run_id}/report`); window.open(fileUrl(`/reports/file/${r.name}`), "_blank"); })}><Icon name="report" size={15} />{tr("Rapport")}</button></May>
            <AskAssistant prompt={tr("Interprète la simulation {0} du modèle « {1} » : von Mises max {2} MPa (99e centile {3} MPa), déplacement max {4} mm, facteur de sécurité {5}, matériau E={6} MPa ν={7}, encastrement {8}, charge {9} F={10} N. La pièce est-elle adaptée ? Quelles limites ?", { 0: result.run_id, 1: item.name, 2: n2(result.results.von_mises_max_mpa), 3: n2(result.results.von_mises_p99_mpa), 4: num(result.results.displacement_max_mm, 4), 5: result.results.safety_factor ? n2(result.results.safety_factor) : tr("inconnu"), 6: result.params.youngs_modulus_mpa, 7: result.params.poisson_ratio, 8: result.params.fixed_side, 9: result.params.load_side, 10: JSON.stringify(result.params.force_n) })} />
          </div>
        </div>
      )}
      {past?.length > 0 && (
        <details style={{ marginTop: 12 }} open={!edit || undefined}>
          <summary className="small muted">{tr("Simulations déjà faites ({0})", { 0: past.length })}</summary>
          <ul className="sim-runs small">{past.map((r: any) => (
            <li key={r.run_id} className={r.run_id === result?.run_id ? "on" : ""}>
              <button className="btn ghost sm" onClick={() => run(() => openRun(r.run_id))}>
                <span>{dateTime(r.created_at)}</span>
                <span className="faint num">{tr("{0} N · {1} MPa max", { 0: num(Math.hypot(...(r.params.force_n as [number, number, number])), 0), 1: n2(r.results.von_mises_max_mpa) })}{r.params.material_label ? ` · ${r.params.material_label}` : ""}</span>
              </button>
              <May><button className="btn ghost sm icon" title={tr("Supprimer")} aria-label={tr("Supprimer")} onClick={() => setDeleting(r.run_id)}><Icon name="trash" size={14} /></button></May>
            </li>))}</ul>
        </details>
      )}
      {deleting && <Confirm title={tr("Supprimer la simulation")} danger confirmLabel={tr("Supprimer")} text={tr("Le résultat de ce calcul sera supprimé. Le modèle et les rapports déjà créés sont conservés.")} onConfirm={() => removeRun(deleting)} onClose={() => setDeleting(null)} />}
    </section>
  );
}

const SIM_QUALITY: Record<string, { label: string; hint: string }> = {
  fast: { label: tr("Rapide"), hint: tr("Maillage grossier : ordre de grandeur en quelques secondes") },
  balanced: { label: tr("Équilibré"), hint: tr("Déplacement à environ 1 % du niveau précis sur les pièces de test") },
  precise: { label: tr("Précis"), hint: tr("Maillage fin : contraintes locales plus fiables, calcul plus long") },
};
const STAGE_LABEL: Record<string, string> = { prepare: tr("Surface"), mesh: tr("Maillage"), input: tr("Fichier CalculiX"), solve: tr("Résolution"), read: tr("Lecture"), post: tr("Post-traitement") };

/** Time spent in each step of the simulation, longest first, and what was reused. */
function SimTimings({ timings, reuse }: { timings: Record<string, number>; reuse?: { mesh?: boolean; solution?: string | null } }) {
  const total = Object.values(timings).reduce((a, b) => a + b, 0) || 1;
  const rows = Object.entries(timings).filter(([, v]) => v >= 0.005).sort((a, b) => b[1] - a[1]);
  return (
    <div className="stack" style={{ gap: 4 }}>
      {rows.map(([k, v]) => (
        <div key={k} className="row small" style={{ gap: 8 }}>
          <span className="faint" style={{ width: 110 }}>{STAGE_LABEL[k] || k}</span>
          <div className="stage-bar" style={{ flex: 1 }}><div style={{ width: `${Math.max(2, (v / total) * 100)}%` }} /></div>
          <span className="num faint" style={{ width: 56, textAlign: "right" }}>{num(v, v < 10 ? 2 : 1)} s</span>
        </div>))}
      {(reuse?.mesh || reuse?.solution) && <div className="faint small">
        {reuse.solution === "scaled" ? tr("Même pièce, mêmes appuis et même direction de force : la solution précédente a été mise à l'échelle (exact en élasticité linéaire), sans nouveau calcul.")
          : tr("Maillage réutilisé (même pièce et même taille de maille).")}</div>}
    </div>
  );
}

function SideSelect({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const opts: [string, string][] = [["z-", tr("Dessous (Z−)")], ["z+", tr("Dessus (Z+)")], ["x-", tr("Gauche (X−)")], ["x+", tr("Droite (X+)")], ["y-", tr("Avant (Y−)")], ["y+", tr("Arrière (Y+)")]];
  return <select value={value} onChange={(e) => onChange(e.target.value)}>{opts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>;
}

function LibraryPicker({ onClose, onPick }: { onClose: () => void; onPick: (id: number) => void }) {
  const [q, setQ] = useState("");
  const { data } = useLoad(() => get(`/models?limit=60${q ? `&q=${encodeURIComponent(q)}` : ""}`), [q], false);
  return (
    <Modal title={tr("Ouvrir depuis la bibliothèque")} onClose={onClose} wide>
      <input placeholder={tr("Rechercher…")} value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
      <div className="grid auto" style={{ marginTop: 12, gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))" }}>
        {data?.items.map((m: any) => (
          <div key={m.id} className="card model-card" onClick={() => onPick(m.id)}>
            <div className="thumb">{m.thumbnail_path ? <img src={fileUrl(`/models/${m.id}/thumbnail`)} alt="" loading="lazy" /> : <Icon name="cube" size={28} />}</div>
            <div style={{ padding: "6px 8px" }} className="small truncate">{m.name}</div>
          </div>
        ))}
      </div>
      {data?.items.length === 0 && <Empty icon="library" title={tr("Aucun modèle")} />}
    </Modal>
  );
}
