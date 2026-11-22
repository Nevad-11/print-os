import { useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { api, fetchBuffer, fileUrl, get, post, upload, waitJob } from "../lib/api";
import { n2, num } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { OVERLAY_STYLE, Viewer } from "../three/Viewer";
import { Badge, Empty, Field, Modal, NumInput, Progress, Seg, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

interface Item { key: string; name: string; modelId?: number; ext: string; triangles: number; visible: boolean; analysis?: any; local?: File }

export default function Studio({ query }: { query: URLSearchParams }) {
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

  const loadLibraryModel = async (id: number) => {
    if (items.some((i) => i.modelId === id)) { toast("info", "Déjà dans la scène"); return; }
    const m = await get(`/models/${id}`);
    setLoadingFile(m.name);
    try {
      const buf = await fetchBuffer(`/models/${id}/file`);
      const sm = viewer.current!.addModel(m.name, buf, m.file_format, `lib-${id}`);
      setItems((xs) => [...xs, { key: sm.id, name: m.name, modelId: id, ext: m.file_format, triangles: sm.triangles, visible: true, analysis: m.analysis }]);
      if (m.analysis?.overlay_key) loadOverlays(sm.id, m.analysis.overlay_key, defaultOverlay(m.analysis));
      if (!m.thumbnail_path) {
        Viewer.thumbnail(buf, m.file_format).then((png) => api(`/models/${id}/thumbnail`, { method: "PUT", raw: png })).catch(() => {});
      }
    } catch (e: any) {
      toast("error", "Ouverture impossible", e.message);
    } finally {
      setLoadingFile(null);
    }
  };

  useEffect(() => {
    const id = Number(query.get("model"));
    if (id) loadLibraryModel(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query.get("model")]);

  const openLocal = async (files: File[]) => {
    for (const f of files) {
      const ext = f.name.split(".").pop()?.toLowerCase() || "";
      if (!["stl", "obj", "3mf"].includes(ext)) { toast("warning", "Format non supporté", f.name); continue; }
      setLoadingFile(f.name);
      try {
        const buf = await f.arrayBuffer();
        const sm = viewer.current!.addModel(f.name, buf, ext);
        setItems((xs) => [...xs, { key: sm.id, name: f.name, ext, triangles: sm.triangles, visible: true, local: f }]);
      } catch (e: any) {
        toast("error", `Lecture de ${f.name} impossible`, e.message);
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
    const m = await upload("/models", it.local, { name: it.name.replace(/\.[^.]+$/, "") });
    const buf = await it.local.arrayBuffer();
    Viewer.thumbnail(buf, it.ext).then((png) => api(`/models/${m.id}/thumbnail`, { method: "PUT", raw: png })).catch(() => {});
    setItems((xs) => xs.map((x) => (x.key === it.key ? { ...x, modelId: m.id, local: undefined, name: m.name } : x)));
    toast("success", "Ajouté à la bibliothèque", m.name);
    return m.id as number;
  };

  return (
    <div className="studio" onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)}
      onDrop={(e) => { e.preventDefault(); setDragOver(false); openLocal(Array.from(e.dataTransfer.files)); }}>
      <aside className="studio-panel">
        <section>
          <h3>Scène</h3>
          <div className="row wrap" style={{ marginBottom: 10 }}>
            <button className="btn sm" onClick={() => setPicker(true)}><Icon name="library" size={15} />Bibliothèque</button>
            <LocalPick onFiles={openLocal} />
          </div>
          {items.length === 0 ? <div className="faint small">Aucun modèle chargé.</div> : items.map((it) => (
            <div key={it.key} className={`scene-item ${sel === it.key ? "sel" : ""}`} onClick={() => { viewer.current!.selected = it.key; setSel(it.key); }}>
              <button className="btn ghost icon sm" aria-label="Visibilité" onClick={(e) => { e.stopPropagation(); viewer.current!.setVisible(it.key, !it.visible); setItems((xs) => xs.map((x) => (x.key === it.key ? { ...x, visible: !x.visible } : x))); }}>
                <Icon name={it.visible ? "eye" : "eyeOff"} size={15} />
              </button>
              <span className="truncate" style={{ flex: 1 }}>{it.name}</span>
              {it.analysis && <Badge tone={it.analysis.printable ? "ok" : "warn"}>{it.analysis.score}</Badge>}
              <button className="btn ghost icon sm" aria-label="Retirer" onClick={(e) => { e.stopPropagation(); viewer.current!.removeModel(it.key); setItems((xs) => xs.filter((x) => x.key !== it.key)); }}><Icon name="x" size={14} /></button>
            </div>
          ))}
        </section>
        <section>
          <h3>Volume d'impression</h3>
          <select value={volumePrinter} onChange={(e) => setVolumePrinter(e.target.value)}>
            <option value="">— Aucun —</option>
            {printers?.filter((p: any) => p.build_x).map((p: any) => <option key={p.id} value={p.id}>{p.name} ({n2(p.build_x)}×{n2(p.build_y)}×{n2(p.build_z)})</option>)}
          </select>
          {fits != null && <div className="small" style={{ marginTop: 8 }}>{fits ? <Badge tone="ok">Le modèle sélectionné tient dans le volume</Badge> : <Badge tone="err">Dépasse le volume (sans rotation)</Badge>}</div>}
        </section>
        <section>
          <h3>Mesures</h3>
          {measures.length === 0 ? <div className="faint small">Activez l'outil règle puis cliquez deux points sur le modèle.</div> :
            <div className="stack" style={{ gap: 4 }}>{measures.map((m, i) => <div key={m.id} className="row between small"><span>Mesure {i + 1}</span><strong className="num">{n2(m.distance)} mm</strong></div>)}
              <button className="btn sm" onClick={() => viewer.current?.clearMeasurements()}>Effacer</button></div>}
        </section>
      </aside>

      <div className="viewport">
        <div ref={host} style={{ position: "absolute", inset: 0 }} />
        <div className="overlay-tools">
          <button className={`btn sm ${measure ? "on" : ""}`} onClick={() => { const v = !measure; setMeasure(v); viewer.current!.measureMode = v; }} title="Mesurer une distance"><Icon name="ruler" size={15} />Règle</button>
          <button className={`btn sm ${wire ? "on" : ""}`} onClick={() => { setWire(!wire); viewer.current?.setWireframe(!wire); }}><Icon name="layers" size={15} />Filaire</button>
          <button className="btn sm" onClick={() => viewer.current?.frame()}><Icon name="refresh" size={15} />Recadrer</button>
        </div>
        {items.length === 0 && !loadingFile && <div className="drop"><Icon name="cube" size={40} /><div>Glissez un fichier STL, OBJ ou 3MF ici</div><div className="faint small">ou ouvrez un modèle de la bibliothèque</div></div>}
        {(loadingFile || dragOver) && <div className="drop" style={{ background: "color-mix(in srgb, var(--viewer-bg) 70%, transparent)" }}>{loadingFile ? <><span className="spinner" />Chargement de {loadingFile}…</> : "Déposer pour ouvrir"}</div>}
        {item && dims && <div className="hud num">{item.name} · {n2(dims[0])} × {n2(dims[1])} × {n2(dims[2])} mm · {item.triangles.toLocaleString("fr-FR")} triangles{measure ? " · mode mesure" : ""}</div>}
      </div>

      <aside className="studio-panel right">
        {!item ? <section><Empty icon="cube" title="Aucun modèle sélectionné" text="Chargez ou sélectionnez un modèle pour l'analyser." /></section> : <>
          <AnalysisPanel key={item.key} item={item} onSave={saveToLibrary}
            onOpenModel={loadLibraryModel}
            onAnalysis={(a) => { setItems((xs) => xs.map((x) => (x.key === item.key ? { ...x, analysis: a } : x))); loadOverlays(item.key, a.overlay_key, defaultOverlay(a)); }}
            overlays={overlayTypes[item.key]} toggleOverlay={(t) => toggleOverlay(item.key, t)} />
          <SimulationPanel key={`sim-${item.key}`} item={item} viewer={viewer} onSave={saveToLibrary} />
        </>}
      </aside>
      {picker && <LibraryPicker onClose={() => setPicker(false)} onPick={(id) => { setPicker(false); loadLibraryModel(id); }} />}
    </div>
  );
}

function defaultOverlay(a: any): Set<string> { return new Set<string>(a?.overlays_available || []); }

function LocalPick({ onFiles }: { onFiles: (f: File[]) => void }) {
  const ref = useRef<HTMLInputElement>(null);
  return <><button className="btn sm" onClick={() => ref.current?.click()}><Icon name="upload" size={15} />Fichier</button>
    <input ref={ref} type="file" hidden multiple accept=".stl,.obj,.3mf" onChange={(e) => { onFiles(Array.from(e.target.files || [])); e.target.value = ""; }} /></>;
}

function AnalysisPanel({ item, onAnalysis, overlays, toggleOverlay, onSave, onOpenModel }: { item: Item; onAnalysis: (a: any) => void; overlays?: Set<string>; toggleOverlay: (t: string) => void; onSave: (i: Item) => Promise<number | undefined>; onOpenModel: (id: number) => void }) {
  const [minWall, setMinWall] = useState<number | null>(0.8);
  const [repairing, setRepairing] = useState(false);
  const [prog, setProg] = useState<{ p: number; m: string } | null>(null);
  const { run } = useAsync();
  const a = item.analysis;
  const analyze = () => run(async () => {
    let id = item.modelId;
    if (!id) id = await onSave(item);
    if (!id) return;
    const job = await post(`/models/${id}/analyze`, { min_wall_mm: minWall || 0.8 });
    setProg({ p: 0, m: "En file d'attente…" });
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
      <h3>Analyse géométrique</h3>
      <div className="row" style={{ alignItems: "flex-end" }}>
        <Field label="Paroi minimale (mm)"><NumInput value={minWall} onChange={setMinWall} min={0.05} /></Field>
        <button className="btn primary" onClick={analyze} disabled={!!prog}>{prog ? <span className="spinner" /> : <Icon name="activity" size={15} />}Analyser</button>
      </div>
      {item.local && <div className="faint small" style={{ marginTop: 6 }}>Le fichier sera ajouté à la bibliothèque pour être analysé.</div>}
      {prog && <div style={{ marginTop: 10 }}><Progress value={prog.p} /><div className="faint small">{prog.m}</div></div>}
      {a && !prog && (
        <div className="stack" style={{ marginTop: 12 }}>
          <div className="row"><Badge tone={a.printable ? "ok" : "warn"}>{a.printable ? "Imprimable" : "À corriger"}</Badge><span className="small muted">Score {a.score}/100 · {a.elapsed_s} s</span></div>
          <dl className="kv small">
            <dt>Dimensions</dt><dd>{a.metrics.dimensions_mm.map((d: number) => n2(d)).join(" × ")} mm</dd>
            <dt>Volume</dt><dd>{num(a.metrics.volume_cm3, 3)} cm³ {!a.metrics.volume_reliable && <span style={{ color: "var(--warn)" }}>(non fiable)</span>}</dd>
            <dt>Surface</dt><dd>{n2(a.metrics.surface_area_mm2 / 100)} cm²</dd>
            <dt>Triangles</dt><dd>{a.metrics.triangles.toLocaleString("fr-FR")}</dd>
            <dt>Coques</dt><dd>{a.metrics.shells}</dd>
            <dt>Fermé</dt><dd>{a.checks.watertight ? "oui" : "non"}</dd>
            <dt>Parois &lt; {a.checks.thin_walls.min_wall_mm} mm</dt><dd>{a.checks.thin_walls.checked ? `${a.checks.thin_walls.thin_faces} / ${a.checks.thin_walls.sampled_faces} faces échant.` : "non mesuré"}</dd>
          </dl>
          {a.issues.length === 0 ? <div className="callout ok small">Aucune anomalie détectée.</div> : a.issues.map((i: any) => (
            <div key={i.type} className={`callout small ${i.severity === "error" ? "err" : i.severity === "warning" ? "warn" : ""}`}>{i.message}</div>
          ))}
          {(a.overlays_available || []).length > 0 && <div className="stack" style={{ gap: 6 }}>
            <span className="small muted">Afficher dans la vue :</span>
            {a.overlays_available.map((t: string) => (
              <label key={t} className="check small"><input type="checkbox" checked={!!overlays?.has(t)} onChange={() => toggleOverlay(t)} /><i className="swatch" style={{ background: OVERLAY_STYLE[t]?.color }} />{OVERLAY_STYLE[t]?.label || t}</label>
            ))}
          </div>}
          {a.issues.some((i: any) => REPAIRABLE.has(i.type)) && item.modelId && (
            <button className="btn primary" onClick={() => setRepairing(true)}><Icon name="wrench" size={15} />Réparer le maillage…</button>
          )}
          <div className="row wrap">
            <button className="btn sm" onClick={report}><Icon name="report" size={15} />Rapport</button>
            <AskAssistant prompt={`Interprète l'analyse du modèle « ${item.name} » (id ${item.modelId}) et dis-moi quoi corriger avant impression.`} />
          </div>
        </div>
      )}
      {repairing && item.modelId && <RepairModal modelId={item.modelId} name={item.name} analysis={a} onClose={() => setRepairing(false)} onOpen={(id) => { setRepairing(false); onOpenModel(id); }} />}
    </section>
  );
}

const REPAIRABLE = new Set(["open_edges", "non_manifold", "inconsistent_normals", "inverted_normals", "degenerate_faces", "multiple_shells", "self_intersections"]);
const ISSUE_LABEL: Record<string, string> = {
  open_edges: "Arêtes ouvertes (trous)", non_manifold: "Arêtes non-manifold", inconsistent_normals: "Normales incohérentes",
  inverted_normals: "Normales inversées", degenerate_faces: "Faces dégénérées", multiple_shells: "Coques multiples",
  self_intersections: "Auto-intersections", thin_walls: "Parois fines",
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
      setProg({ p: 0, m: "En file d'attente…" });
      setRes(await waitJob(job.id, (p, m) => setProg({ p, m })));
    } catch (e: any) { setErr(e.message || String(e)); } finally { setProg(null); }
  };
  const opt = (k: string, label: string, hint: string) => (
    <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!o[k]} onChange={(e) => set(k, e.target.checked)} disabled={!!prog} style={{ marginTop: 2 }} />
      <span><strong>{label}</strong><br /><span className="faint small">{hint}</span></span></label>
  );
  const issueRow = (t: string) => {
    const b = res.before.issues.find((i: any) => i.type === t), af = res.after.issues.find((i: any) => i.type === t);
    return <tr key={t}><td>{ISSUE_LABEL[t] || t}</td><td className="num">{b ? b.count.toLocaleString("fr-FR") : "—"}</td><td className="num" style={{ color: af ? (af.severity === "error" ? "var(--err)" : "var(--warn)") : "var(--ok)" }}>{af ? af.count.toLocaleString("fr-FR") : "✓"}</td></tr>;
  };
  return (
    <Modal title={`Réparer « ${name} »`} onClose={() => { if (!prog) onClose(); }} wide footer={res ? <>
      <a className="btn" href={fileUrl(`/models/${res.model_id}/file`)} download><Icon name="download" />Télécharger le STL réparé</a>
      <button className="btn primary" onClick={() => onOpen(res.model_id)}><Icon name="cube" />Ouvrir le modèle réparé</button>
    </> : <>
      <button className="btn" onClick={onClose} disabled={!!prog}>Annuler</button>
      <button className="btn primary" onClick={start} disabled={!!prog}>{prog ? <span className="spinner" /> : <Icon name="wrench" />}Réparer</button>
    </>}>
      {!res ? (
        <div className="stack" style={{ gap: 12 }}>
          <div className="callout small">Le modèle d'origine n'est pas modifié : la version réparée est ajoutée à la bibliothèque comme nouveau modèle, puis analysée pour comparer avant / après.</div>
          <div className="small muted">Toujours fait : soudure des sommets confondus, suppression des faces dégénérées et en double.</div>
          {opt("fix_non_manifold", "Corriger les arêtes non-manifold", "Sur chaque arête partagée par plus de deux faces, garde les deux faces les mieux reliées au reste ; les ouvertures créées sont refermées.")}
          {opt("fill_holes", "Fermer les trous", "Chaque trou est bouché par une surface plane (ou un éventail si le trou n'est pas plan). La forme d'origine d'un grand trou n'est pas reconstruite.")}
          {o.fill_holes && <div className="row" style={{ marginLeft: 26 }}><Field label="Ignorer les trous de plus de (arêtes)" hint="0 = tous"><NumInput value={o.max_hole_edges} min={0} step="1" onChange={(v) => set("max_hole_edges", Math.max(0, Math.round(v || 0)))} /></Field></div>}
          {opt("remove_debris", "Supprimer les débris isolés", "Petites coques détachées (fragments, poussières de modélisation).")}
          {o.remove_debris && <div className="row wrap" style={{ marginLeft: 26 }}>
            <Field label="Moins de (% des faces) ou volume < 0,1 %"><NumInput value={o.debris_max_faces_pct} min={0} onChange={(v) => set("debris_max_faces_pct", v ?? 0)} /></Field>
            <Field label="Et taille < (% du modèle)"><NumInput value={o.debris_max_size_pct} min={0} onChange={(v) => set("debris_max_size_pct", v ?? 0)} /></Field>
          </div>}
          {opt("fix_normals", "Réorienter les faces", "Normales cohérentes, coques vers l'extérieur ; les cavités d'évidement (coque à l'intérieur d'une autre) restent orientées vers l'intérieur.")}
          {opt("merge_shells", "Fusionner les coques qui se chevauchent", "Union booléenne des coques fermées : supprime les intersections entre pièces superposées. Les cavités sont conservées.")}
          {analysis?.issues.some((i: any) => i.type === "self_intersections") && <div className="callout warn small">Les auto-intersections à l'intérieur d'une même coque ne sont pas réparées automatiquement : seules celles entre coques différentes disparaissent avec la fusion.</div>}
          {prog && <div className="stack" style={{ gap: 4 }}><Progress value={prog.p} /><div className="faint small">{prog.m}</div></div>}
          {err && <div className="callout err small">{err}</div>}
        </div>
      ) : (
        <div className="stack" style={{ gap: 12 }}>
          <div className={`callout ${res.after.printable ? "ok" : "warn"}`}>{res.after.printable ? "Le modèle réparé est fermé et cohérent : prêt pour le trancheur." : "Le modèle est amélioré mais pas entièrement réparé (voir ci-dessous)."} Score {res.before.score} → <strong>{res.after.score}</strong>/100.</div>
          <div className="grid cols-2">
            <div>
              <h3>Opérations</h3>
              <ul className="small" style={{ paddingLeft: 18, margin: 0 }}>{res.operations.filter((x: any) => x.count > 0).map((x: any) => <li key={x.step}>{x.label} : <strong>{x.count.toLocaleString("fr-FR")}</strong>{x.detail ? <span className="faint"> — {x.detail}</span> : null}</li>)}
                {res.operations.every((x: any) => x.count === 0) && <li>Aucune modification nécessaire.</li>}</ul>
            </div>
            <div>
              <h3>Avant / après</h3>
              <table className="table small"><thead><tr><th /><th className="num">Avant</th><th className="num">Après</th></tr></thead><tbody>
                {[...new Set([...res.before.issues, ...res.after.issues].map((i: any) => i.type))].map(issueRow)}
                <tr><td>Fermé (étanche)</td><td className="num">{res.before.watertight ? "oui" : "non"}</td><td className="num">{res.after.watertight ? "oui" : "non"}</td></tr>
                <tr><td>Coques</td><td className="num">{res.before.shells}</td><td className="num">{res.after.shells}</td></tr>
                <tr><td>Triangles</td><td className="num">{res.before.triangles.toLocaleString("fr-FR")}</td><td className="num">{res.after.triangles.toLocaleString("fr-FR")}</td></tr>
                <tr><td>Volume (cm³)</td><td className="num">{res.before.volume_reliable ? num(res.before.volume_cm3, 3) : "non fiable"}</td><td className="num">{num(res.after.volume_cm3, 3)}{res.volume_change_pct != null ? ` (${res.volume_change_pct > 0 ? "+" : ""}${num(res.volume_change_pct, 2)} %)` : ""}</td></tr>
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
  const { data: status } = useLoad(() => get("/simulation/status"), [], false);
  const { data: materials } = useLoad(() => get("/materials"), [], false);
  const [open, setOpen] = useState(false);
  const [p, setP] = useState<any>({ youngs_modulus_mpa: null, poisson_ratio: null, strength_mpa: null, fixed_side: "z-", load_side: "z+", force_n: [0, 0, -100], mesh_size_mm: null, material_label: "" });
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
    setProg({ p: 0, m: job.message || "En file d'attente…" });
    setSimJob(job.id); setT0(Date.now());
    try {
      const r = await waitJob(job.id, (pp, m) => setProg({ p: pp, m: m || "En file d'attente…" }));
      const full = await get(`/simulation/runs/${r.run_id}`);
      setResult(full);
      setShow("von_mises");
    } finally {
      setProg(null); setSimJob(null);
    }
  });

  const vals = result?.field?.[show === "displacement" ? "displacement" : "von_mises"] as number[] | undefined;
  const range = useMemo(() => (vals ? [Math.min(...vals), Math.max(...vals)] : null), [vals]);

  return (
    <section>
      <div className="row between"><h3 style={{ margin: 0 }}>Simulation mécanique</h3><button className="btn ghost sm" onClick={() => setOpen(!open)}>{open ? "Masquer" : "Configurer"}</button></div>
      {!status ? null : !status.ready ? (
        <div className="callout warn small" style={{ marginTop: 8 }}>Outils indisponibles : gmsh {status.gmsh.available ? "✓" : "✗"}, CalculiX {status.ccx.available ? "✓" : "✗"}. {status.help}</div>
      ) : open && (
        <div className="stack" style={{ marginTop: 10 }}>
          <div className="faint small">Statique linéaire (gmsh + CalculiX, éléments C3D10) : une face de la boîte englobante est encastrée, une force est répartie sur une autre. Résultats indicatifs (matériau isotrope, sans anisotropie d'impression).</div>
          {matWithProps.length > 0 && <Field label="Propriétés depuis un matériau"><select onChange={(e) => { const m = matWithProps.find((x: any) => String(x.id) === e.target.value); if (m) setP((o: any) => ({ ...o, youngs_modulus_mpa: m.properties.youngs_modulus_mpa, poisson_ratio: m.properties.poisson_ratio ?? o.poisson_ratio, strength_mpa: m.properties.tensile_strength_mpa ?? o.strength_mpa, material_label: `${m.brand || ""} ${m.name}`.trim() })); }}>
            <option value="">—</option>{matWithProps.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>}
          <div className="form-grid">
            <Field label="Module d'Young E (MPa)" hint="Fiche technique du matériau"><NumInput value={p.youngs_modulus_mpa} onChange={(v) => set("youngs_modulus_mpa", v)} /></Field>
            <Field label="Coef. de Poisson ν"><NumInput value={p.poisson_ratio} onChange={(v) => set("poisson_ratio", v)} /></Field>
            <Field label="Résistance (MPa)" hint="Pour le facteur de sécurité"><NumInput value={p.strength_mpa} onChange={(v) => set("strength_mpa", v)} /></Field>
            <Field label="Taille de maille (mm)" hint="Vide = auto (1/20 de la taille)"><NumInput value={p.mesh_size_mm} onChange={(v) => set("mesh_size_mm", v)} /></Field>
            <Field label="Face encastrée"><SideSelect value={p.fixed_side} onChange={(v) => set("fixed_side", v)} /></Field>
            <Field label="Face chargée"><SideSelect value={p.load_side} onChange={(v) => set("load_side", v)} /></Field>
            {["X", "Y", "Z"].map((ax, i) => <Field key={ax} label={`Force ${ax} (N)`}><NumInput value={p.force_n[i]} onChange={(v) => { const f = [...p.force_n]; f[i] = v ?? 0; set("force_n", f); }} /></Field>)}
          </div>
          <button className="btn primary" disabled={!!prog || !p.youngs_modulus_mpa || p.poisson_ratio == null || p.fixed_side === p.load_side} onClick={launch}>{prog ? <span className="spinner" /> : <Icon name="zap" size={15} />}Lancer la simulation</button>
          {prog && <><Progress value={prog.p} />
            <div className="row between small" style={{ gap: 8 }}>
              <span className="faint">{prog.m} · {Math.floor((Date.now() - t0) / 1000)} s au total</span>
              {simJob && <button className="btn sm" onClick={() => post(`/jobs/${simJob}/cancel`).catch(() => {})}>Annuler</button>}
            </div></>}
        </div>
      )}
      {result && (
        <div className="stack" style={{ marginTop: 12 }}>
          <dl className="kv small">
            <dt>Von Mises max</dt><dd>{n2(result.results.von_mises_max_mpa)} MPa</dd>
            <dt>Von Mises 99e c.</dt><dd>{n2(result.results.von_mises_p99_mpa)} MPa</dd>
            <dt>Déplacement max</dt><dd>{num(result.results.displacement_max_mm, 4)} mm</dd>
            <dt>Facteur de sécurité</dt><dd>{result.results.safety_factor ? n2(result.results.safety_factor) : "— (résistance non fournie)"}</dd>
            <dt>Maillage</dt><dd>{result.mesh.elements.toLocaleString("fr-FR")} éléments</dd>
          </dl>
          <Seg value={show} onChange={setShow} items={[["off", "Modèle"], ["von_mises", "Contraintes"], ["displacement", "Déplacements"]]} />
          {show !== "off" && range && <div><div className="colorbar" /><div className="row between faint small num"><span>{num(range[0], 3)}</span><span>{show === "von_mises" ? "MPa" : "mm"}</span><span>{num(range[1], 3)}</span></div></div>}
          <ul className="faint small" style={{ margin: 0, paddingLeft: 18 }}>{result.assumptions.map((s: string) => <li key={s}>{s}</li>)}</ul>
          <div className="row wrap">
            <button className="btn sm" onClick={() => run(async () => { const r = await post(`/simulation/runs/${result.run_id}/report`); window.open(fileUrl(`/reports/file/${r.name}`), "_blank"); })}><Icon name="report" size={15} />Rapport</button>
            <AskAssistant prompt={`Interprète la simulation ${result.run_id} du modèle « ${item.name} » : von Mises max ${n2(result.results.von_mises_max_mpa)} MPa (99e centile ${n2(result.results.von_mises_p99_mpa)} MPa), déplacement max ${num(result.results.displacement_max_mm, 4)} mm, facteur de sécurité ${result.results.safety_factor ? n2(result.results.safety_factor) : "inconnu"}, matériau E=${result.params.youngs_modulus_mpa} MPa ν=${result.params.poisson_ratio}, encastrement ${result.params.fixed_side}, charge ${result.params.load_side} F=${JSON.stringify(result.params.force_n)} N. La pièce est-elle adaptée ? Quelles limites ?`} />
          </div>
        </div>
      )}
    </section>
  );
}

function SideSelect({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const opts: [string, string][] = [["z-", "Dessous (Z−)"], ["z+", "Dessus (Z+)"], ["x-", "Gauche (X−)"], ["x+", "Droite (X+)"], ["y-", "Avant (Y−)"], ["y+", "Arrière (Y+)"]];
  return <select value={value} onChange={(e) => onChange(e.target.value)}>{opts.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>;
}

export function AskAssistant({ prompt, label = "Demander à l'assistant" }: { prompt: string; label?: string }) {
  const { busy, run } = useAsync();
  return <button className="btn sm" disabled={busy} onClick={() => run(async () => {
    const c = await post("/assistant/conversations");
    sessionStorage.setItem(`printos.draft.${c.id}`, prompt);
    go(`assistant/${c.id}`);
  })}><Icon name="chat" size={15} />{label}</button>;
}

function LibraryPicker({ onClose, onPick }: { onClose: () => void; onPick: (id: number) => void }) {
  const [q, setQ] = useState("");
  const { data } = useLoad(() => get(`/models?limit=60${q ? `&q=${encodeURIComponent(q)}` : ""}`), [q], false);
  return (
    <Modal title="Ouvrir depuis la bibliothèque" onClose={onClose} wide>
      <input placeholder="Rechercher…" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
      <div className="grid auto" style={{ marginTop: 12, gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))" }}>
        {data?.items.map((m: any) => (
          <div key={m.id} className="card model-card" onClick={() => onPick(m.id)}>
            <div className="thumb">{m.thumbnail_path ? <img src={fileUrl(`/models/${m.id}/thumbnail`)} alt="" loading="lazy" /> : <Icon name="cube" size={28} />}</div>
            <div style={{ padding: "6px 8px" }} className="small truncate">{m.name}</div>
          </div>
        ))}
      </div>
      {data?.items.length === 0 && <Empty icon="library" title="Aucun modèle" />}
    </Modal>
  );
}
