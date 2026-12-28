// Settings › Slicer: OrcaSlicer (path, version, presets folder, time limit) and the PRINT OS presets
// (create, change, import from a file or from the OrcaSlicer installed on this computer, export).
import { useEffect, useState } from "react";
import { del, fileUrl, get, patch, post, put, upload } from "../lib/api";
import { inCloud } from "../lib/features";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, Field, FilePick, Loading, Modal, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { locale, tr, trn } from "../lib/i18n";
import { ENGINE, KeyValueEditor, PresetPicker, TYPES, type PType, typeLabel } from "./Slicing";
import { OS, pick } from "../lib/platform";

const PRESET_STATUS: Record<string, { label: string; tone: string }> = {
  ok: { label: tr("vérifié"), tone: "ok" }, broken: { label: tr("à réparer"), tone: "err" }, unchecked: { label: tr("non vérifié"), tone: "warn" },
};

export function SlicerSettings() {
  const { data: engines, reload } = useLoad(() => get("/slicing/engines"), [], inCloud());
  const { data: settings } = useLoad(() => (inCloud() ? Promise.resolve({}) : get("/slicing/settings")), [], false);
  const engine = engines?.find((e: any) => e.id === ENGINE);
  if (!engines || !settings) return <Loading />;
  return (
    <div className="stack" style={{ gap: 16 }}>
      <EngineCard engine={engine} settings={settings} reload={reload} />
      {engine?.compatible && <PresetsCard />}
    </div>
  );
}

function EngineCard({ engine, settings, reload }: { engine: any; settings: any; reload: () => void }) {
  const [f, setF] = useState({ orca_path: settings.orca_path || "", orca_profiles_dir: settings.orca_profiles_dir || "", timeout_min: settings.timeout_min || 30 });
  const [result, setResult] = useState<any>(null);
  const { busy, run } = useAsync();
  const save = () => run(async () => {
    const r = await put("/slicing/settings", { orca_path: f.orca_path || null, orca_profiles_dir: f.orca_profiles_dir || null, timeout_min: Number(f.timeout_min) || 30 });
    setResult(r.engines.find((e: any) => e.id === ENGINE));
    reload();
  }, tr("Enregistré"));
  const refresh = () => run(async () => { const r = await post("/slicing/refresh"); setResult(r.find((e: any) => e.id === ENGINE)); reload(); });
  const e = result || engine;
  return (
    <Card title={tr("Trancheur : OrcaSlicer")} actions={<button className="btn sm" disabled={busy} onClick={refresh}>{busy ? <span className="spinner" /> : <Icon name="refresh" size={14} />}{tr("Détecter à nouveau")}</button>}>
      <div className="grid cols-2">
        <div className="stack">
          <dl className="kv small">
            <dt>{tr("État")}</dt><dd>{e?.compatible ? <Badge tone="ok">{tr("prêt")}</Badge> : e?.available ? <Badge tone="warn">{tr("non utilisable")}</Badge> : <Badge tone="err">{tr("introuvable")}</Badge>}</dd>
            <dt>{tr("Version")}</dt><dd>{e?.version || "—"} <span className="faint">({tr("minimum {0}, testé : {1}", { 0: e?.min_version, 1: (e?.tested_versions || []).join(", ") })})</span></dd>
            {inCloud() ? <><dt>{tr("Ordinateur")}</dt><dd>{e?.source || "—"}</dd></> : <>
              <dt>{tr("Programme")}</dt><dd className="mono truncate" title={e?.path || ""}>{e?.path || "—"}</dd>
              <dt>{tr("Profils système")}</dt><dd className="mono truncate" title={e?.profiles_dir || ""}>{e?.profiles_dir || "—"}</dd></>}
            {e?.presets != null && <><dt>{tr("Profils lus")}</dt><dd>{e.presets.toLocaleString(locale)}</dd></>}
            {e?.checked && <><dt>{tr("Profils PRINT OS")}</dt><dd>{tr("{0} vérifiés, {1} à réparer", { 0: e.checked.ok, 1: e.checked.broken })}</dd></>}
            <dt>{tr("Licence")}</dt><dd>{e?.license}</dd>
          </dl>
          {(e?.problems || []).map((p: string) => <div key={p} className="callout err small">{p}</div>)}
          {(e?.warnings || []).map((p: string) => <div key={p} className="callout warn small">{p}</div>)}
          {!e?.compatible && e?.install_url && <a className="btn" style={{ alignSelf: "flex-start" }} href={e.install_url} target="_blank" rel="noreferrer"><Icon name="download" />{tr("Télécharger OrcaSlicer (site officiel)")}</a>}
        </div>
        {inCloud() ? <div className="stack"><div className="callout small">{tr("Le tranchage est fait par l'OrcaSlicer d'un ordinateur de l'atelier, celui d'un Bridge dont le propriétaire a autorisé les calculs. Ses propres réglages n'y sont jamais modifiés. Après une mise à jour d'OrcaSlicer, cliquez sur « Détecter à nouveau ».")}</div></div> : <div className="stack">
          <div className="callout small">{tr("OrcaSlicer est un logiciel libre installé séparément. PRINT OS le lance en arrière-plan, sans ouvrir sa fenêtre, et ne modifie jamais vos réglages OrcaSlicer : il travaille dans son propre dossier. Après une mise à jour d'OrcaSlicer, cliquez sur « Détecter à nouveau ».")}</div>
          <Field label={tr("Chemin du programme OrcaSlicer")} hint={pick({ windows: tr("Vide : recherche automatique (Program Files, PATH)"), mac: tr("Vide : recherche automatique (dossier Applications)"), linux: tr("Vide : recherche automatique (PATH, Flatpak)") })}>
            <input value={f.orca_path} onChange={(ev) => setF({ ...f, orca_path: ev.target.value })} placeholder={pick({ windows: "C:\\Program Files\\OrcaSlicer\\orca-slicer.exe", mac: "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer", linux: "/usr/bin/orca-slicer" })} /></Field>
          <Field label={tr("Dossier des profils système")} hint={OS === "mac" ? tr("Vide : le dossier Resources/profiles de l'application OrcaSlicer") : tr("Vide : le dossier resources\\profiles à côté du programme")}>
            <input value={f.orca_profiles_dir} onChange={(ev) => setF({ ...f, orca_profiles_dir: ev.target.value })} /></Field>
          <Field label={tr("Temps limite d'un tranchage (minutes)")}><input type="number" min={1} max={600} value={f.timeout_min} onChange={(ev) => setF({ ...f, timeout_min: Number(ev.target.value) })} /></Field>
          <button className="btn primary" disabled={busy} style={{ alignSelf: "flex-start" }} onClick={save}>{tr("Enregistrer")}</button>
        </div>}
      </div>
    </Card>
  );
}

function PresetsCard() {
  const { data: presets, reload } = useLoad(() => get(`/slicing/${ENGINE}/presets`), [], false);
  const [editing, setEditing] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  const [local, setLocal] = useState(false);
  const [report, setReport] = useState<any>(null);
  const { busy, run } = useAsync();
  const importFiles = (files: File[]) => run(async () => {
    const all: any = { imported: [], skipped: [], warnings: [] };
    for (const f of files) {
      const r = await upload(`/slicing/${ENGINE}/presets/import`, f);
      all.imported.push(...r.imported); all.skipped.push(...r.skipped); all.warnings.push(...r.warnings);
    }
    setReport(all);
    reload();
  });
  return (
    <Card title={tr("Profils PRINT OS")} pad={false} actions={<div className="row wrap" style={{ gap: 6, justifyContent: "flex-end" }}>
      <FilePick className="btn sm" accept=".json,.zip,.orca_printer,.orca_filament" multiple onFiles={importFiles}><Icon name="upload" size={14} />{tr("Importer")}</FilePick>
      {!inCloud() && <button className="btn sm" onClick={() => setLocal(true)}><Icon name="download" size={14} />{tr("Depuis OrcaSlicer")}</button>}
      <button className="btn sm primary" onClick={() => setEditing({ type: "process", name: "", inherits: null, overrides: {} })}><Icon name="plus" size={14} />{tr("Nouveau profil")}</button>
    </div>}>
      <div className="card-body faint small" style={{ paddingBottom: 0 }}>{tr("Un profil PRINT OS = un profil d'OrcaSlicer + vos modifications. Les profils d'OrcaSlicer eux-mêmes ne sont jamais copiés : une mise à jour d'OrcaSlicer apporte ses corrections, et PRINT OS signale un profil dont la base a disparu.")}</div>
      {busy && <div className="card-body"><Loading /></div>}
      {!presets ? <Loading /> : presets.length === 0 ? <div className="card-body"><Empty icon="layers" title={tr("Aucun profil PRINT OS")} text={tr("Créez-en un, importez un profil exporté d'OrcaSlicer, ou enregistrez vos réglages depuis la page Tranchage.")} /></div> : (
        <div className="table-wrap"><table className="table">
          <thead><tr><th>{tr("Type")}</th><th>{tr("Nom")}</th><th>{tr("Basé sur")}</th><th>{tr("Modifications")}</th><th>{tr("État")}</th><th /></tr></thead>
          <tbody>{presets.map((p: any) => (
            <tr key={p.id} className="clickable" onClick={() => setEditing(p)}>
              <td>{typeLabel(p.type)}</td>
              <td><strong>{p.name}</strong>{p.origin === "imported" && <span className="faint small"> · {tr("importé")}</span>}</td>
              <td className="truncate small" style={{ maxWidth: 260 }} title={p.inherits || ""}>{p.inherits || <span className="faint">{tr("profil complet")}</span>}</td>
              <td className="num">{Object.keys(p.overrides || {}).length}</td>
              <td><Badge tone={PRESET_STATUS[p.status]?.tone}>{PRESET_STATUS[p.status]?.label || p.status}</Badge>{p.status_message && <div className="faint small truncate" style={{ maxWidth: 220 }} title={p.status_message}>{p.status_message}</div>}</td>
              <td className="nowrap" onClick={(e) => e.stopPropagation()}>
                <a className="btn ghost icon sm" href={fileUrl(`/slicing/${ENGINE}/presets/${p.id}/export`)} download title={tr("Exporter (format OrcaSlicer)")} aria-label={tr("Exporter (format OrcaSlicer)")}><Icon name="download" size={14} /></a>
                <button className="btn ghost icon sm" title={tr("Supprimer")} aria-label={tr("Supprimer")} onClick={() => setDeleting(p)}><Icon name="trash" size={14} /></button>
              </td>
            </tr>))}</tbody>
        </table></div>
      )}
      {editing && <PresetEditor preset={editing} onClose={() => { setEditing(null); reload(); }} />}
      {deleting && <Confirm title={tr("Supprimer le profil")} danger confirmLabel={tr("Supprimer")} text={tr("« {0} » sera supprimé, ainsi que ses liens avec les imprimantes et matériaux. Les tranchages déjà faits ne changent pas.", { 0: deleting.name })}
        onConfirm={async () => { await del(`/slicing/${ENGINE}/presets/${deleting.id}`); reload(); }} onClose={() => setDeleting(null)} />}
      {local && <LocalImport onClose={(r) => { setLocal(false); if (r) { setReport(r); reload(); } }} />}
      {report && <ImportReport report={report} onClose={() => setReport(null)} />}
    </Card>
  );
}

function PresetEditor({ preset, onClose }: { preset: any; onClose: () => void }) {
  const isNew = !preset.id;
  const [f, setF] = useState({ type: preset.type as PType, name: preset.name, inherits: preset.inherits as string | null, overrides: { ...(preset.overrides || {}) }, notes: preset.notes || "" });
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { busy, run } = useAsync();
  const save = () => run(async () => {
    setError(null);
    try {
      if (isNew) await post(`/slicing/${ENGINE}/presets`, { type: f.type, name: f.name, inherits: f.inherits, overrides: f.overrides, notes: f.notes || null });
      else await patch(`/slicing/${ENGINE}/presets/${preset.id}`, { name: f.name, inherits: f.inherits, overrides: f.overrides, notes: f.notes || null });
      onClose();
    } catch (e: any) { setError(e.message); }
  });
  return (
    <Modal title={isNew ? tr("Nouveau profil") : f.name} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !f.name.trim() || (!f.inherits && !Object.keys(f.overrides).length)} onClick={save}>{tr("Enregistrer")}</button></>}>
      <div className="stack" style={{ gap: 12 }}>
        {preset.status === "broken" && <div className="callout err small">{preset.status_message} {tr("Choisissez un nouveau profil de base.")}</div>}
        <div className="form-grid">
          <Field label={tr("Type")}><select value={f.type} disabled={!isNew} onChange={(e) => setF({ ...f, type: e.target.value as PType, inherits: null, overrides: {} })}>
            {TYPES.map((t) => <option key={t} value={t}>{typeLabel(t)}</option>)}</select></Field>
          <Field label={tr("Nom")}><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label={tr("Basé sur le profil OrcaSlicer")} full>
            <div className="row" style={{ gap: 8 }}><span className="truncate" style={{ flex: 1 }}>{f.inherits || <span className="faint">{tr("Aucun (profil complet)")}</span>}</span>
              <button className="btn sm" onClick={() => setPicking(true)}>{tr("Choisir")}</button></div></Field>
        </div>
        <KeyValueEditor type={f.type} values={f.overrides} onChange={(k, v) => setF((o) => { const n = { ...o.overrides }; if (v === undefined) delete n[k]; else n[k] = v; return { ...o, overrides: n }; })} />
        <Field label={tr("Notes")}><textarea value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} /></Field>
        {error && <div className="callout err small">{error}</div>}
      </div>
      {picking && <PresetPicker type={f.type} value={f.inherits ? `system:${f.inherits}` : null} suggestions={[]} printos={[]}
        onPick={(ref) => { setF({ ...f, inherits: ref.slice(7) }); setPicking(false); }} onClose={() => setPicking(false)} />}
    </Modal>
  );
}

function LocalImport({ onClose }: { onClose: (report?: any) => void }) {
  const [items, setItems] = useState<any[] | null>(null);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const { busy, run } = useAsync();
  useEffect(() => { get(`/slicing/${ENGINE}/local-presets`).then((r) => { setItems(r); setSel(new Set(r.filter((x: any) => !x.exists).map((x: any) => x.path))); }).catch(() => setItems([])); }, []);
  const go = () => run(async () => onClose(await post(`/slicing/${ENGINE}/local-presets/import`, { paths: [...sel] })));
  return (
    <Modal title={tr("Importer depuis OrcaSlicer")} onClose={() => onClose()} wide footer={<>
      <button className="btn" onClick={() => onClose()}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !sel.size} onClick={go}>{trn("Importer {0} profil", "Importer {0} profils", sel.size)}</button></>}>
      {!items ? <Loading /> : items.length === 0 ? <Empty icon="layers" title={tr("Aucun profil utilisateur trouvé")} text={tr("PRINT OS lit les profils que vous avez enregistrés dans OrcaSlicer sur cet ordinateur (dossier utilisateur d'OrcaSlicer). Il n'y en a pas, ou OrcaSlicer n'a jamais été ouvert.")} /> : (
        <div className="stack" style={{ gap: 4 }}>
          <div className="faint small">{tr("Profils enregistrés dans OrcaSlicer sur cet ordinateur. Ils sont copiés dans PRINT OS ; OrcaSlicer n'est pas modifié.")}</div>
          {items.map((x) => (
            <label key={x.path} className="check" title={x.path}>
              <input type="checkbox" checked={sel.has(x.path)} onChange={(e) => { const n = new Set(sel); if (e.target.checked) n.add(x.path); else n.delete(x.path); setSel(n); }} />
              <span><Badge>{typeLabel(x.type)}</Badge> {x.name} {x.inherits && <span className="faint small">← {x.inherits}</span>} {x.exists && <span className="faint small">({tr("déjà présent : sera renommé")})</span>}</span>
            </label>
          ))}
        </div>
      )}
    </Modal>
  );
}

function ImportReport({ report, onClose }: { report: any; onClose: () => void }) {
  return (
    <Modal title={tr("Import des profils")} onClose={onClose} footer={<button className="btn primary" onClick={onClose}>{tr("Fermer")}</button>}>
      <div className="stack" style={{ gap: 8 }}>
        <div className="callout ok small">{trn("{0} profil importé.", "{0} profils importés.", report.imported.length)}</div>
        {report.imported.map((p: any) => <div key={p.id} className="small">{typeLabel(p.type)} · <strong>{p.name}</strong> {p.renamed && <span className="faint">({tr("renommé")})</span>} {p.status === "broken" && <Badge tone="err">{tr("à réparer")}</Badge>}</div>)}
        {report.skipped.length > 0 && <div className="callout warn small">{tr("Ignorés : {0}", { 0: report.skipped.map((s: any) => `${s.source} (${s.reason})`).join(", ") })}</div>}
        {report.warnings.length > 0 && <details><summary className="small">{tr("Réglages non repris ({0})", { 0: report.warnings.length })}</summary>
          <ul className="small">{report.warnings.slice(0, 100).map((w: string, i: number) => <li key={i}>{w}</li>)}</ul></details>}
      </div>
    </Modal>
  );
}
