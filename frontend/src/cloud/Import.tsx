// Brings the workshop of the desktop application here, from the file it prepares: chosen, checked by the service, then confirmed.
import { useRef, useState } from "react";
import { api } from "../lib/api";
import { date } from "../lib/format";
import { tr } from "../lib/i18n";
import { Modal, useAsync } from "../ui/kit";

interface Report {
  digest: string; done: boolean; created_at: number | null; problems: string[]; costs: boolean;
  add: Record<string, number>; merged: Record<string, number>; existing: Record<string, number>; left: Record<string, number>;
}

const ROWS: Record<string, string> = {
  printers: tr("Imprimantes"), prints: tr("Impressions"), materials: tr("Résines et filaments"), consumables: tr("Consommables"), profiles: tr("Profils d'impression"),
  inventory_movements: tr("Mouvements de stock"), printer_events: tr("Lignes du journal des machines"), maintenance_tasks: tr("Tâches d'entretien"),
  maintenance_log: tr("Entretiens faits"), postprocess_presets: tr("Préréglages de post-traitement"), postprocess_timers: tr("Post-traitements terminés"),
  slicer_presets: tr("Préréglages de tranchage"), slicer_links: tr("Préréglages choisis pour une imprimante ou un matériau"),
};
const LEFT: Record<string, string> = {
  prints_running: tr("Impressions en cours"), timers_running: tr("Minuteurs en cours"), models: tr("Modèles 3D"), photos: tr("Photos"), timelapses: tr("Timelapses"), queue: tr("File d'attente"),
  automations: tr("Automatisations"), conversations: tr("Conversations avec l'assistant"), memory: tr("Mémoire de l'assistant"), slicings: tr("Tranchages"),
};

function Counts({ of, labels }: { of: Record<string, number>; labels: Record<string, string> }) {
  return <dl className="kv small" style={{ margin: 0, gridTemplateColumns: "minmax(0, 17em) auto" }}>{Object.keys(labels).filter((k) => of[k]).map((k) => <div key={k} style={{ display: "contents" }}><dt>{labels[k]}</dt><dd className="num">{of[k]}</dd></div>)}</dl>;
}

export function ImportWorkshop({ onDone, onClose }: { onDone: () => void; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [r, setR] = useState<Report | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const { busy, run } = useAsync();
  const check = (f: File) => { setFile(f); setR(null); run(async () => setR(await api("/cloud/import/check", { method: "POST", raw: f }))); };
  const bring = () => run(async () => { await api(`/cloud/import/${r!.digest}`, { method: "POST", raw: file! }); onDone(); onClose(); }, tr("Atelier importé"));
  const nothing = r && !Object.values(r.add).some(Boolean) && !Object.values(r.merged).some(Boolean);
  const ready = r && !r.problems.length && !nothing;
  return (
    <Modal title={tr("Importer un atelier")} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      {r && <button className="btn" disabled={busy} onClick={() => input.current!.click()}>{tr("Autre fichier…")}</button>}
      {r ? <button className="btn primary" disabled={busy || !ready} onClick={bring}>{busy && <span className="spinner" />}{tr("Importer")}</button>
        : <button className="btn primary" disabled={busy} onClick={() => input.current!.click()}>{tr("Choisir le fichier…")}</button>}</>}>
      <input ref={input} type="file" accept=".gz,application/gzip" hidden onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) check(f); }} />
      <div className="stack" style={{ gap: 14 }}>
        {!r && (busy ? <div className="row muted"><span className="spinner" /> {tr("Vérification du fichier…")}</div> : <>
          <div>{tr("Sur l'ordinateur de l'atelier : PRINT OS › Paramètres › PRINT OS Cloud › Préparer un fichier d'import. Choisissez ensuite ce fichier ici.")}</div>
          <div className="muted small">{tr("Vous verrez ce qu'il contient avant de confirmer. Rien n'est effacé, ni ici ni sur l'ordinateur.")}</div></>)}
        {r && <>
          {r.problems.map((p) => <div key={p} className="callout err small">{p}</div>)}
          {nothing && <div className="callout small">{tr("Ce fichier ne contient rien à importer.")}</div>}
          {ready && <>
            <section className="stack" style={{ gap: 6 }}><strong>{r.created_at ? tr("Ajouté à cet espace, d'après le fichier du {0}", { 0: date(r.created_at) }) : tr("Ajouté à cet espace")}</strong><Counts of={r.add} labels={ROWS} />
              {r.costs && <div className="muted small">{tr("Les réglages de coûts sont repris aussi.")}</div>}</section>
            {Object.keys(r.merged).length > 0 && <section className="stack" style={{ gap: 6 }}><strong>{tr("Déjà ici grâce à un Bridge")}</strong><Counts of={r.merged} labels={ROWS} />
              <div className="muted small">{tr("Complété sans doublon : ce que vous avez rempli ici est gardé.")}</div></section>}
            {Object.keys(r.existing).length > 0 && <section className="stack" style={{ gap: 6 }}><strong>{tr("Sans changement dans cet espace")}</strong><Counts of={r.existing} labels={ROWS} /></section>}
            {Object.keys(r.left).length > 0 && <section className="stack" style={{ gap: 6 }}><strong>{tr("Reste seulement sur l'ordinateur")}</strong><Counts of={r.left} labels={LEFT} /></section>}
          </>}
        </>}
      </div>
    </Modal>
  );
}
