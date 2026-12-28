import { useEffect, useRef, useState } from "react";
import { get, post, uploadWithProgress, waitJob } from "../lib/api";
import { bytes } from "../lib/format";
import { has } from "../lib/features";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Card, Confirm, Empty, Field, Modal, NumInput, Progress, Seg, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr } from "../lib/i18n";

export const SAFETY: Record<string, string> = {
  resin: tr("Cuve remplie et en place, plateau installé et serré, film FEP sans résidu, capot fermé."),
  fdm: tr("Plateau propre et dégagé, bon filament chargé, rien ne gêne les mouvements."),
};

function PrintOptions({ kind, v, set }: { kind: string; v: any; set: (k: string, x: any) => void }) {
  const { data: models } = useLoad(() => get("/models?limit=500"), [], false);
  const { data: materials } = useLoad(() => get(`/materials?kind=${kind === "resin" ? "resin" : "filament"}`), [kind], false);
  const unit = kind === "resin" ? "ml" : "g";
  return (
    <div className="form-grid">
      <Field label={tr("Nom de l'impression")} full><input value={v.name} onChange={(e) => set("name", e.target.value)} placeholder={tr("Par défaut : nom du fichier")} /></Field>
      <Field label={tr("Modèle 3D (bibliothèque)")}><select value={v.model_id || ""} onChange={(e) => set("model_id", e.target.value ? Number(e.target.value) : null)}>
        <option value="">—</option>{models?.items.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>
      <Field label={tr("Matériau")}><select value={v.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}>
        <option value="">—</option>{materials?.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
      <Field label={tr("Consommation estimée ({0})", { 0: unit })} hint={tr("Valeur du trancheur : déduite du stock à la fin de l'impression")}><NumInput value={v.material_used} onChange={(x) => set("material_used", x)} /></Field>
    </div>
  );
}

/** Send a sliced file to a printer, optionally starting it (dashboard + printer page). */
export function SendPrintModal({ printerId, onClose }: { printerId?: number; onClose: () => void }) {
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const [pid, setPid] = useState<number | null>(printerId ?? null);
  const [caps, setCaps] = useState<any>(null);
  const [file, setFile] = useState<File | null>(null);
  const [start, setStart] = useState(true);
  const [ready, setReady] = useState(false);
  const [opts, setOpts] = useState<any>({ name: "", model_id: null, material_id: null, material_used: null });
  const [phase, setPhase] = useState<null | { label: string; p: number }>(null);
  const [done, setDone] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<{ abort?: () => void }>({});
  const fileRef = useRef<HTMLInputElement>(null);
  const connected = (printers || []).filter((p: any) => p.connection?.type && p.connection.type !== "none");
  const printer = printers?.find((p: any) => p.id === pid);

  useEffect(() => {
    if (!pid && connected.length === 1) setPid(connected[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printers]);
  useEffect(() => {
    setCaps(null);
    if (pid) get(`/printers/${pid}/files/capabilities`).then((c) => { setCaps(c); if (!c.start) setStart(false); }).catch((e) => setCaps({ available: false, reason: e.message }));
  }, [pid]);

  const ext = file?.name.split(".").pop()?.toLowerCase() || "";
  const formatOk = !file || !caps?.formats?.length || caps.formats.includes(ext);
  const canSend = !!pid && !!file && caps?.upload && formatOk && (!start || ready) && !phase;

  const send = async () => {
    if (!pid || !file) return;
    setError(null);
    try {
      setPhase({ label: tr("Transfert vers PRINT OS…"), p: 0 });
      const fields: Record<string, string> = { start: String(start) };
      if (start) {
        if (opts.name) fields.name = opts.name;
        if (opts.model_id) fields.model_id = String(opts.model_id);
        if (opts.material_id) fields.material_id = String(opts.material_id);
        if (opts.material_used != null) fields.material_used = String(opts.material_used);
      }
      const job = await uploadWithProgress(`/printers/${pid}/files`, file, fields, (f) => setPhase({ label: tr("Transfert vers PRINT OS…"), p: f }), abortRef.current);
      const res = await waitJob(job.id, (p, m) => setPhase({ label: m || tr("Envoi vers l'imprimante…"), p }));
      setDone({ ...res, print_id: job.print_id });
      toast("success", start ? tr("Impression lancée") : tr("Fichier envoyé"), `${file.name} → ${printer?.name}`);
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setPhase(null);
    }
  };

  return (
    <Modal title={tr("Envoyer une impression")} onClose={() => { if (!phase) onClose(); }} wide footer={done ? <>
      {done.print_id && <button className="btn" onClick={() => go(`prints/${done.print_id}`)}>{tr("Voir la fiche d'impression")}</button>}
      <button className="btn primary" onClick={onClose}>{tr("Fermer")}</button>
    </> : <>
      {phase && <button className="btn" onClick={() => abortRef.current.abort?.()}>{tr("Annuler")}</button>}
      <button className="btn" onClick={onClose} disabled={!!phase}>{tr("Fermer")}</button>
      <button className="btn primary" disabled={!canSend} onClick={send}>{phase ? <span className="spinner" /> : <Icon name={start ? "play" : "upload"} />}{start ? tr("Envoyer et lancer") : tr("Envoyer")}</button>
    </>}>
      {done ? (
        <div className="stack">
          <div className="callout ok">{start ? tr("« {0} » a été reçu et l'impression a démarré sur {1}.", { 0: done.name, 1: printer?.name }) : tr("« {0} » a été reçu par {1}.", { 0: done.name, 1: printer?.name })}</div>
          <div className="faint small">{tr("La progression s'affiche sur le tableau de bord et la page de l'imprimante.")}</div>
        </div>
      ) : (
        <div className="stack" style={{ gap: 14 }}>
          {!printerId && (
            <Field label={tr("Imprimante")}>
              <select value={pid ?? ""} onChange={(e) => setPid(e.target.value ? Number(e.target.value) : null)} disabled={!!phase}>
                <option value="">{tr("— Choisir —")}</option>
                {connected.map((p: any) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </Field>
          )}
          {printers && connected.length === 0 && <div className="callout warn small">{tr("Aucune imprimante connectée. Configurez une connexion (SDCP, OctoPrint ou Moonraker) dans la fiche imprimante.")}</div>}
          {caps && !caps.available && <div className="callout warn small">{caps.reason}</div>}
          {caps?.available && !caps.upload && <div className="callout warn small">{tr("Cette imprimante n'annonce pas l'envoi de fichiers.")}</div>}
          {pid && caps?.upload && <>
            <div className="dropzone" onClick={() => !phase && fileRef.current?.click()} onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => { e.preventDefault(); if (!phase && e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); }}>
              <Icon name="file" size={26} />
              {file ? <div><strong>{file.name}</strong> <span className="faint">· {bytes(file.size)}</span></div>
                : <div>{tr("Déposez le fichier tranché ici ou cliquez pour le choisir")}</div>}
              <div className="faint small">{tr("Formats acceptés : {0} — un STL doit d'abord être tranché (Chitubox, Lychee, ElegooSlicer, PrusaSlicer…)", { 0: caps.formats.map((f: string) => "." + f).join(", ") })}</div>
              <input ref={fileRef} type="file" hidden accept={caps.formats.map((f: string) => "." + f).join(",")} onChange={(e) => { if (e.target.files?.[0]) setFile(e.target.files[0]); e.target.value = ""; }} />
            </div>
            {!formatOk && <div className="callout err small">{tr("Format .{0} non accepté par cette imprimante.", { 0: ext })}</div>}
            {caps.start && <label className="check"><input type="checkbox" checked={start} disabled={!!phase} onChange={(e) => setStart(e.target.checked)} />{tr("Lancer l'impression dès la réception")}</label>}
            {start && <>
              <PrintOptions kind={printer?.kind || "resin"} v={opts} set={(k, x) => setOpts((o: any) => ({ ...o, [k]: x }))} />
              <label className="check callout warn" style={{ alignItems: "flex-start" }}>
                <input type="checkbox" checked={ready} onChange={(e) => setReady(e.target.checked)} style={{ marginTop: 2 }} />
                <span><strong>{tr("Machine prête.")}</strong> {SAFETY[printer?.kind || "resin"]}</span>
              </label>
            </>}
          </>}
          {phase && <div className="stack" style={{ gap: 4 }}><Progress value={phase.p} /><div className="faint small">{phase.label} {Math.round(phase.p * 100)} %</div></div>}
          {error && <div className="callout err small">{error}</div>}
        </div>
      )}
    </Modal>
  );
}

/** Files stored on the printer: print, delete, send new. */
export function PrinterFiles({ printer }: { printer: any }) {
  const [caps, setCaps] = useState<any>(null);
  const [loc, setLoc] = useState<"local" | "usb">("local");
  const [files, setFiles] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [printing, setPrinting] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  // in the cloud, what is kept on a printer is shared by its Bridge apart from the right to send it something
  const kept = caps?.stored || caps;
  const load = () => {
    setErr(null);
    get(`/printers/${printer.id}/files/capabilities`).then((c) => {
      setCaps(c);
      if (c.list) return get(`/printers/${printer.id}/files?location=${loc}`).then(setFiles).catch((e) => { setErr(e.message); setFiles([]); });
    }).catch((e) => setErr(e.message));
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(load, [printer.id, loc]);
  return (
    <>
      <Card title={tr("Fichiers sur l'imprimante")} pad={false} actions={<div className="row">
        {caps?.locations?.length > 1 && <Seg value={loc} onChange={setLoc} items={[["local", tr("Mémoire interne")], ["usb", tr("Clé USB")]]} />}
        <button className="btn sm" onClick={load}><Icon name="refresh" size={14} />{tr("Actualiser")}</button>
        {caps?.upload && has("files") && <button className="btn sm primary" onClick={() => setSending(true)}><Icon name="upload" size={14} />{tr("Envoyer un fichier")}</button>}
      </div>}>
        {kept && !kept.available ? <div className="card-body"><div className="callout warn small">{kept.reason}</div></div>
          : caps && !caps.list ? <div className="card-body muted small">{tr("Cette imprimante ne donne pas accès à ses fichiers.")}</div>
          : err ? <div className="card-body"><div className="callout err small">{err}</div></div>
          : !files ? <div className="card-body row muted"><span className="spinner" />{tr("Lecture de la mémoire de l'imprimante…")}</div>
          : files.length === 0 ? <Empty icon="file" title={tr("Aucun fichier imprimable")} text={has("files") ? tr("Envoyez un fichier tranché depuis PRINT OS.") : tr("Un fichier tranché s'envoie depuis la file d'attente.")} />
          : files.map((f) => (
            <div key={f.path} className="list-item">
              <Icon name={f.kind === "folder" ? "library" : "file"} />
              <div style={{ flex: 1, minWidth: 0 }}><div className="truncate">{f.name}</div><div className="faint small mono truncate">{f.path}{f.size ? ` · ${bytes(f.size)}` : ""}</div></div>
              {f.kind === "file" && kept?.start && <button className="btn sm" onClick={() => setPrinting(f)}><Icon name="play" size={13} />{tr("Imprimer")}</button>}
              {caps?.delete && <button className="btn ghost icon sm" aria-label={tr("Supprimer")} onClick={() => setDeleting(f)}><Icon name="trash" size={13} /></button>}
            </div>
          ))}
      </Card>
      {sending && <SendPrintModal printerId={printer.id} onClose={() => { setSending(false); load(); }} />}
      {printing && <StartPrintModal printer={printer} file={printing} onClose={() => setPrinting(null)} />}
      {deleting && <Confirm title={tr("Supprimer le fichier")} danger confirmLabel={tr("Supprimer")} text={<>{tr("Supprimer")} <code>{deleting.path}</code>{tr("de la mémoire de « {0} » ?", { 0: printer.name })}</>}
        onConfirm={async () => { const r = await post(`/printers/${printer.id}/files/delete`, { paths: [deleting.path] }); if (r.failed.length) toast("warning", tr("Suppression incomplète"), r.failed.join(", ")); load(); }} onClose={() => setDeleting(null)} />}
    </>
  );
}

function StartPrintModal({ printer, file, onClose }: { printer: any; file: any; onClose: () => void }) {
  const [opts, setOpts] = useState<any>({ name: "", model_id: null, material_id: null, material_used: null });
  const [ready, setReady] = useState(false);
  const { busy, run } = useAsync();
  return (
    <Modal title={tr("Imprimer {0}", { 0: file.name })} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={!ready || busy} onClick={() => run(async () => {
        await post(`/printers/${printer.id}/print`, { path: file.path, ...Object.fromEntries(Object.entries(opts).filter(([, v]) => v !== null && v !== "")) });
        onClose();
      }, tr("Impression lancée"))}>{busy ? <span className="spinner" /> : <Icon name="play" />}{tr("Lancer l'impression")}</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        <div className="muted small">{tr("Sur « {0} » ·", { 0: printer.name })} <code>{file.path}</code></div>
        <PrintOptions kind={printer.kind} v={opts} set={(k, x) => setOpts((o: any) => ({ ...o, [k]: x }))} />
        <label className="check callout warn" style={{ alignItems: "flex-start" }}>
          <input type="checkbox" checked={ready} onChange={(e) => setReady(e.target.checked)} style={{ marginTop: 2 }} />
          <span><strong>{tr("Machine prête.")}</strong> {SAFETY[printer.kind] || SAFETY.resin}</span>
        </label>
      </div>
    </Modal>
  );
}

