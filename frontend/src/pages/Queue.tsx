import { useEffect, useRef, useState } from "react";
import { del, get, patch, post, uploadWithProgress, waitJob } from "../lib/api";
import { bytes, dateTime, duration, n1, PRINTER_STATE } from "../lib/format";
import { go, useIntent } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Card, Confirm, DurationInput, Empty, ErrorBox, Field, Loading, Menu, Modal, NumInput, Progress, Seg, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { SAFETY } from "./Send";
import { tr, trn } from "../lib/i18n";

const KIND_LABEL: Record<string, string> = { resin: tr("résine"), fdm: "FDM" };
const unit = (kind: string) => (kind === "resin" ? "ml" : "g");

export function targetLabel(item: any, printers: any[] | undefined) {
  if (item.printer_id) return printers?.find((p) => p.id === item.printer_id)?.name || tr("Imprimante #{0}", { 0: item.printer_id });
  return tr("Toute imprimante {0}", { 0: KIND_LABEL[item.kind] });
}

function statusBadge(item: any, printers: any[] | undefined) {
  const on = printers?.find((p) => p.id === item.active_printer_id)?.name;
  if (item.status === "launching") return <Badge tone="info" dot>{item.last_result?.includes("machine") ? tr("Attente du démarrage{0}", { 0: on ? ` · ${on}` : "" }) : tr("Envoi en cours{0}", { 0: on ? ` · ${on}` : "" })}</Badge>;
  if (item.status === "printing") return <Badge tone="info" dot>{tr("En cours{0}", { 0: on ? ` · ${on}` : "" })}</Badge>;
  if (item.status === "done") return <Badge tone="ok">{tr("Terminé")}</Badge>;
  if (item.status === "cancelled") return <Badge tone="warn">{tr("Annulé")}</Badge>;
  return null;
}

export default function Queue() {
  const [showDone, setShowDone] = useState(false);
  const { data: items, error, loading, reload } = useLoad(() => get(`/queue?include_finished=${showDone}`), [showDone]);
  const { data: printers } = useLoad(() => get("/printers"));
  const [editing, setEditing] = useState<any>(null);
  useIntent("queue.new", () => setEditing({}));
  const [dragId, setDragId] = useState<number | null>(null);
  const [overId, setOverId] = useState<number | null>(null);
  const [launching, setLaunching] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  const [finishing, setFinishing] = useState<any>(null);
  const { run } = useAsync();
  if (loading && !items) return <Loading />;
  const active = (items || []).filter((i: any) => i.status === "launching" || i.status === "printing");
  const waiting = (items || []).filter((i: any) => i.status === "queued");
  const finished = (items || []).filter((i: any) => i.status === "done" || i.status === "cancelled");

  // drag & drop: the dragged part takes the place of the one it is dropped on
  const dropOn = (from: number, to: number) => {
    const ids = waiting.map((i: any) => i.id).filter((id: number) => id !== from);
    ids.splice(ids.indexOf(to) + (waiting.findIndex((i: any) => i.id === from) < waiting.findIndex((i: any) => i.id === to) ? 1 : 0), 0, from);
    run(async () => { await post("/queue/reorder", { ids }); reload(); });
  };
  const move = (id: number, dir: -1 | 1) => {
    const ids = waiting.map((i: any) => i.id);
    const k = ids.indexOf(id), j = k + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[k], ids[j]] = [ids[j], ids[k]];
    run(async () => { await post("/queue/reorder", { ids }); reload(); });
  };

  // estimated workload per target (slicer estimates entered by the user)
  const load = new Map<string, { s: number; n: number; unknown: number }>();
  for (const i of waiting) {
    const k = targetLabel(i, printers);
    const e = load.get(k) || { s: 0, n: 0, unknown: 0 };
    e.n += i.remaining;
    if (i.duration_estimate_s) e.s += i.duration_estimate_s * i.remaining; else e.unknown += i.remaining;
    load.set(k, e);
  }

  return (
    <>
      <div className="page-head"><h1>{tr("File d'attente")}</h1><span className="faint">{trn("{0} entrée", "{0} entrées", waiting.length)} · {trn("{0} pièce à imprimer", "{0} pièces à imprimer", waiting.reduce((n: number, x: any) => n + Math.max(0, x.quantity - x.done_count), 0))}</span><span className="spacer" />
        <Seg value={showDone ? "all" : "open"} onChange={(v) => setShowDone(v === "all")} items={[["open", tr("À faire")], ["all", tr("Avec l'historique")]]} />
        <button className="btn primary" onClick={() => setEditing({})}><Icon name="plus" />{tr("Ajouter")}</button></div>
      <ErrorBox error={error} />
      {load.size > 0 && <div className="row wrap" style={{ marginBottom: 12, gap: 8 }}>
        {[...load.entries()].map(([k, v]) => <span key={k} className="chip"><strong>{k}</strong>{trn("\u00a0· {0} pièce{1}{2}", "\u00a0· {0} pièces{1}{2}", v.n, { 1: v.s ? ` · ≈ ${duration(v.s)}` : "", 2: v.unknown ? tr(" ({0} sans estimation)", { 0: v.unknown }) : "" })}</span>)}
      </div>}
      {active.length > 0 && <Card title={tr("En cours")} pad={false} className="" >
        {active.map((i: any) => <QueueRow key={i.id} item={i} printers={printers} pos={null}
          actions={<>
            {i.current_print_id && <button className="btn sm" onClick={() => go(`prints/${i.current_print_id}`)}>{tr("Fiche")}</button>}
            {i.status === "launching" && i.last_result?.includes("machine") && <button className="btn sm" onClick={() => run(async () => { await post(`/queue/${i.id}/reset`); reload(); }, tr("Lancement annulé"))}>{tr("Annuler le lancement")}</button>}
            {i.status === "printing" && unmonitored(i.active_printer_id, printers) && <>
              <button className="btn sm primary" onClick={() => setFinishing({ item: i, result: "success" })}><Icon name="check" size={14} />{tr("Terminée")}</button>
              <button className="btn sm danger" onClick={() => setFinishing({ item: i, result: "failed" })}>{tr("Échouée")}</button>
            </>}
          </>} />)}
      </Card>}
      <Card title={tr("En attente")} pad={false} className="" >
        {waiting.length === 0 ? <Empty icon="queue" title={tr("File d'attente vide")} text={tr("Ajoutez les pièces à imprimer, avec leur fichier tranché si vous voulez les envoyer depuis PRINT OS.")} action={<button className="btn primary" onClick={() => setEditing({})}>{tr("Ajouter une pièce")}</button>} /> :
          waiting.map((i: any, k: number) => <QueueRow key={i.id} item={i} printers={printers} pos={k + 1}
            dragClass={dragId === i.id ? "dragging" : overId === i.id && dragId !== i.id ? "drop-target" : ""}
            drag={{
              draggable: true, title: tr("Glisser pour changer l'ordre"),
              onDragStart: (e) => { setDragId(i.id); e.dataTransfer.effectAllowed = "move"; },
              onDragOver: (e) => { if (dragId != null) { e.preventDefault(); setOverId(i.id); } },
              onDragEnd: () => { setDragId(null); setOverId(null); },
              onDrop: (e) => { e.preventDefault(); if (dragId != null && dragId !== i.id) dropOn(dragId, i.id); setDragId(null); setOverId(null); },
            }}
            actions={<>
              <button className="btn sm primary" onClick={() => setLaunching(i)}><Icon name="play" size={13} />{tr("Lancer")}</button>
              <Menu items={[
                { label: tr("Modifier"), icon: "edit", onClick: () => setEditing(i) },
                { label: tr("Monter"), icon: "up", disabled: k === 0, onClick: () => move(i.id, -1) },
                { label: tr("Descendre"), icon: "down", disabled: k === waiting.length - 1, onClick: () => move(i.id, 1) },
                { label: tr("Supprimer"), icon: "trash", danger: true, onClick: () => setDeleting(i) },
              ]} />
            </>} />)}
      </Card>
      {showDone && finished.length > 0 && <Card title={tr("Terminés")} pad={false}>
        {finished.map((i: any) => <QueueRow key={i.id} item={i} printers={printers} pos={null}
          actions={<button className="btn ghost icon sm" aria-label={tr("Supprimer")} onClick={() => setDeleting(i)}><Icon name="trash" size={14} /></button>} />)}
      </Card>}
      <div className="faint small" style={{ marginTop: 10 }}>{tr("Le lancement est toujours manuel : PRINT OS ne peut pas vérifier que le plateau est vide et la machine prête. Quand une imprimante se libère, la pièce suivante vous est proposée par une notification.")}</div>
      {editing && <QueueForm item={editing.id ? editing : undefined} printers={printers || []} onClose={() => { setEditing(null); reload(); }} />}
      {launching && <LaunchModal item={launching} printers={printers || []} onClose={() => { setLaunching(null); reload(); }} />}
      {deleting && <Confirm title={tr("Retirer de la file")} danger confirmLabel={tr("Retirer")} text={<>{tr("Retirer « {0} » de la file d'attente ?{1}", { 0: deleting.name, 1: deleting.has_file ? tr(" Le fichier tranché stocké par PRINT OS sera supprimé.") : "" })}</>}
        onConfirm={async () => { await del(`/queue/${deleting.id}`); reload(); }} onClose={() => setDeleting(null)} />}
      {finishing && <FinishModal {...finishing} onClose={() => { setFinishing(null); reload(); }} />}
    </>
  );
}

function unmonitored(pid: number | null, printers: any[] | undefined) {
  const p = printers?.find((x) => x.id === pid);
  return !!p && (!p.connection?.type || p.connection.type === "none");
}

function QueueRow({ item: i, printers, pos, actions, drag, dragClass = "" }: { item: any; printers: any[] | undefined; pos: number | null; actions: React.ReactNode; drag?: React.HTMLAttributes<HTMLDivElement> & { draggable?: boolean }; dragClass?: string }) {
  const overdue = i.due_at && i.due_at * 1000 < Date.now() && i.status === "queued";
  const failed = i.last_result && i.last_result !== "success" && i.status === "queued";
  return (
    <div className={`list-item qrow ${dragClass}`} style={{ alignItems: "flex-start" }} {...drag}>
      <span className={`qpos ${pos == null ? "active" : ""}`}>{pos ?? <Icon name="play" size={12} />}</span>
      <div style={{ flex: 1, minWidth: 0 }} className="stack">
        <div className="row wrap" style={{ gap: 6 }}>
          <strong className="truncate">{i.name}</strong>
          {i.quantity > 1 && <Badge>{tr("{0}/{1} ex.", { 0: i.done_count, 1: i.quantity })}</Badge>}
          {i.urgent ? <Badge tone="err"><Icon name="star" size={11} />{tr("Urgent")}</Badge> : null}
          {statusBadge(i, printers)}
        </div>
        <div className="faint small row wrap qmeta" style={{ gap: 10, rowGap: 2 }}>
          <span><Icon name="printer" size={12} /> {targetLabel(i, printers)}</span>
          <span><Icon name="file" size={12} /> {i.file_name ? `${i.file_name} · ${bytes(i.file_size)}` : i.printer_file ? tr("sur l'imprimante : {0}", { 0: i.printer_file }) : tr("pas de fichier joint")}</span>
          {i.duration_estimate_s ? <span>≈ {duration(i.duration_estimate_s)} {tr("/ pièce")}</span> : null}
          {i.material_estimate != null && <span>{n1(i.material_estimate)} {unit(i.kind)} {tr("/ pièce")}</span>}
          {i.due_at && <span style={overdue ? { color: "var(--err)" } : undefined}>{tr("pour le {0}", { 0: dateTime(i.due_at) })}</span>}
        </div>
        {failed && <div className="small" style={{ color: "var(--warn)" }}>{tr("Dernière tentative : {0}", { 0: i.last_result.replace(/^failed: /, tr("échec — ")).replace(/^cancelled: /, tr("annulée — ")) })}</div>}
        {i.notes && <div className="small muted truncate">{i.notes}</div>}
      </div>
      <div className="qactions">{actions}</div>
    </div>
  );
}

function QueueForm({ item, printers, onClose }: { item?: any; printers: any[]; onClose: () => void }) {
  const [f, setF] = useState<any>(() => item ? { ...item, target: item.printer_id ? String(item.printer_id) : `kind:${item.kind}` } : { name: "", quantity: 1, urgent: false, target: printers.length === 1 ? String(printers[0].id) : "kind:resin" });
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const kind = f.target.startsWith("kind:") ? f.target.slice(5) : printers.find((p) => String(p.id) === f.target)?.kind || "resin";
  const { data: models } = useLoad(() => get("/models?limit=500"), [], false);
  const { data: materials } = useLoad(() => get(`/materials?kind=${kind === "resin" ? "resin" : "filament"}`), [kind], false);
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const ext = file?.name.split(".").pop()?.toLowerCase();
  const mesh = ext && ["stl", "obj", "3mf"].includes(ext) && !file?.name.toLowerCase().endsWith(".gcode.3mf");
  const save = () => run(async () => {
    const body: any = {
      name: f.name, quantity: f.quantity || 1, urgent: !!f.urgent, model_id: f.model_id || null, material_id: f.material_id || null,
      material_estimate: f.material_estimate ?? null, duration_estimate_s: f.duration_estimate_s ?? null, due_at: f.due_at ?? null, notes: f.notes || null,
      printer_id: f.target.startsWith("kind:") ? null : Number(f.target), kind,
    };
    const saved = item ? await patch(`/queue/${item.id}`, body) : await post("/queue", body);
    if (file) {
      setProgress(0);
      await uploadWithProgress(`/queue/${saved.id}/file`, file, {}, setProgress, {});
    }
    onClose();
  }, item ? tr("Élément modifié") : tr("Ajouté à la file d'attente"));
  const toLocal = (ts?: number | null) => { if (!ts) return ""; const d = new Date(ts * 1000); const p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };
  return (
    <Modal title={item ? tr("Modifier « {0} »", { 0: item.name }) : tr("Ajouter à la file d'attente")} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose} disabled={busy}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !f.name.trim()} onClick={save}>{busy && <span className="spinner" />}{tr("Enregistrer")}</button>
    </>}>
      <div className="form-grid">
        <Field label={tr("Pièce")} full><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder={tr("ex. Support de caméra")} autoFocus /></Field>
        <Field label={tr("Imprimante")} hint={tr("Une imprimante précise, ou la première libre de la technologie")}>
          <select value={f.target} onChange={(e) => set("target", e.target.value)} disabled={item && item.status !== "queued"}>
            {printers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            <option value="kind:resin">{tr("Toute imprimante résine")}</option>
            <option value="kind:fdm">{tr("Toute imprimante FDM")}</option>
          </select></Field>
        <Field label={tr("Exemplaires")}><input type="number" min={Math.max(1, item?.done_count || 1)} value={f.quantity} onChange={(e) => set("quantity", Math.max(1, Number(e.target.value) || 1))} /></Field>
        <Field label={tr("Modèle 3D (bibliothèque)")}><select value={f.model_id || ""} onChange={(e) => set("model_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{models?.items.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>
        <Field label={tr("Matériau")}><select value={f.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{materials?.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        <Field label={tr("Durée par pièce")} hint={tr("Estimation du trancheur (optionnelle)")}><DurationInput value={f.duration_estimate_s} onChange={(v) => set("duration_estimate_s", v)} /></Field>
        <Field label={tr("Matériau par pièce ({0})", { 0: unit(kind) })} hint={tr("Estimation du trancheur : déduite du stock à la fin")}><NumInput value={f.material_estimate} onChange={(v) => set("material_estimate", v)} /></Field>
        <Field label={tr("À terminer pour le")}><input type="datetime-local" value={toLocal(f.due_at)} onChange={(e) => set("due_at", e.target.value ? new Date(e.target.value).getTime() / 1000 : null)} /></Field>
        <Field label={tr("Priorité")}><label className="check"><input type="checkbox" checked={!!f.urgent} onChange={(e) => set("urgent", e.target.checked)} />{tr("Urgent (passe en tête de file)")}</label></Field>
        <Field label={tr("Notes")} full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} placeholder={tr("Orientation, supports, client…")} /></Field>
        <div className="field full">
          <span>{tr("Fichier tranché (optionnel)")}</span>
          <div className="dropzone" onClick={() => fileRef.current?.click()} onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); }}>
            <Icon name="file" size={22} />
            {file ? <div><strong>{file.name}</strong> <span className="faint">· {bytes(file.size)}</span></div>
              : item?.file_name ? <div>{tr("Actuel :")} <strong>{item.file_name}</strong>{tr("· {0} — cliquez pour le remplacer", { 0: bytes(item.file_size) })}</div>
              : <div>{tr("Déposez le fichier tranché (.goo, .ctb, .gcode…) ou cliquez pour le choisir")}</div>}
            <div className="faint small">{tr("Stocké par PRINT OS jusqu'à la fin de la dernière copie, puis supprimé. Sans fichier, vous lancerez depuis l'écran de la machine.")}</div>
            <input ref={fileRef} type="file" hidden onChange={(e) => { if (e.target.files?.[0]) setFile(e.target.files[0]); e.target.value = ""; }} />
          </div>
          {mesh && <div className="callout warn small" style={{ marginTop: 6 }}>{tr("Un fichier .{0} est un maillage, pas un fichier tranché : l'imprimante ne pourra pas l'imprimer directement.", { 0: ext })}</div>}
          {item?.file_name && !file && <button className="btn sm ghost" style={{ alignSelf: "flex-start", marginTop: 4 }} onClick={() => run(async () => { await del(`/queue/${item.id}/file`); onClose(); }, tr("Fichier retiré"))}>{tr("Retirer le fichier")}</button>}
          {progress != null && <div className="stack" style={{ gap: 4, marginTop: 6 }}><Progress value={progress} /><span className="faint small">{tr("Transfert du fichier… {0} %", { 0: Math.round(progress * 100) })}</span></div>}
        </div>
      </div>
    </Modal>
  );
}

function eligiblePrinters(item: any, printers: any[]) {
  return printers.filter((p) => (item.printer_id ? p.id === item.printer_id : p.kind === item.kind));
}

export function LaunchModal({ item, printers, onClose, printerId }: { item: any; printers: any[]; onClose: () => void; printerId?: number }) {
  const live = useStore((s) => s.printers);
  const options = eligiblePrinters(item, printers);
  const [pid, setPid] = useState<number | null>(() => {
    if (printerId && options.some((p) => p.id === printerId)) return printerId;
    const free = options.find((p) => !["printing", "paused"].includes((live[p.id] || p.live)?.state));
    return (free || options[0])?.id ?? null;
  });
  const [caps, setCaps] = useState<any>(null);
  const [mode, setMode] = useState<string>("manual");
  const [ready, setReady] = useState(false);
  const [phase, setPhase] = useState<{ p: number; label: string } | null>(null);
  const [done, setDone] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const printer = printers.find((p) => p.id === pid);
  const monitored = !!printer && printer.connection?.type && printer.connection.type !== "none";
  const state = printer ? (live[printer.id] || printer.live)?.state : null;
  const busyPrinter = state === "printing" || state === "paused";
  const onPrinter = item.printer_file && item.printer_file_printer_id === pid;

  useEffect(() => {
    setCaps(null);
    if (!pid) return;
    if (!monitored) { setMode("manual"); return; }
    get(`/printers/${pid}/files/capabilities`).then((c) => {
      setCaps(c);
      if (c.start && onPrinter) setMode("printer_file");
      else if (c.upload && c.start && item.has_file) setMode("send");
      else setMode("manual");
    }).catch(() => setMode("manual"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pid]);

  const ext = item.file_name?.split(".").pop()?.toLowerCase();
  const formatOk = !caps?.formats?.length || !ext || caps.formats.includes(ext);
  const launch = async () => {
    if (!pid) return;
    setError(null);
    try {
      setPhase({ p: 0, label: tr("Préparation…") });
      const r = await post(`/queue/${item.id}/launch`, { printer_id: pid, mode });
      if (r.job) await waitJob(r.job.id, (p, m) => setPhase({ p, label: m || tr("Envoi vers l'imprimante…") }));
      setDone(r);
      toast("success", mode === "manual" ? tr("Lancement enregistré") : tr("Impression lancée"), `${item.name} → ${printer?.name}`);
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setPhase(null);
    }
  };

  const modes: [string, string, string, boolean][] = [
    ["printer_file", tr("Lancer le fichier déjà présent sur l'imprimante"), item.printer_file || "", !!(caps?.start && onPrinter)],
    ["send", tr("Envoyer le fichier puis lancer"), item.file_name ? `${item.file_name} · ${bytes(item.file_size)}` : tr("aucun fichier joint"), !!(caps?.upload && caps?.start && item.has_file && formatOk)],
    ["manual", monitored ? tr("Je lance depuis l'écran de la machine") : tr("Marquer comme lancée"), monitored ? tr("PRINT OS rattache automatiquement le travail qui démarre sur cette imprimante") : tr("Imprimante non connectée : vous indiquerez la fin de l'impression"), true],
  ];

  return (
    <Modal title={tr("Lancer « {0} »", { 0: item.name })} onClose={() => { if (!phase) onClose(); }} wide footer={done ? <>
      {done.print_id && <button className="btn" onClick={() => go(`prints/${done.print_id}`)}>{tr("Fiche d'impression")}</button>}
      <button className="btn primary" onClick={onClose}>{tr("Fermer")}</button>
    </> : <>
      <button className="btn" onClick={onClose} disabled={!!phase}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={!pid || !ready || !!phase || busyPrinter} onClick={launch}>{phase ? <span className="spinner" /> : <Icon name="play" />}{mode === "manual" ? tr("Confirmer") : tr("Lancer")}</button>
    </>}>
      {done ? <div className="callout ok">{mode === "manual" ? (monitored ? tr("Démarrez l'impression sur {0} : elle sera rattachée à cette pièce dès qu'elle commence.", { 0: printer?.name }) : tr("Impression enregistrée comme en cours sur {0}. Indiquez sa fin depuis la file d'attente.", { 0: printer?.name })) : tr("Impression lancée sur {0}.", { 0: printer?.name })}</div> : (
        <div className="stack" style={{ gap: 14 }}>
          {item.quantity > 1 && <div className="muted small">{tr("Exemplaire {0} sur {1}", { 0: item.done_count + 1, 1: item.quantity })}</div>}
          {options.length === 0 ? <div className="callout warn small">{tr("Aucune imprimante {0} disponible.", { 0: item.printer_id ? "" : KIND_LABEL[item.kind] })}</div> :
            <Field label={tr("Imprimante")}><select value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))} disabled={!!phase}>
              {options.map((p) => { const st = (live[p.id] || p.live)?.state; return <option key={p.id} value={p.id}>{p.name} — {PRINTER_STATE[st]?.label || "—"}</option>; })}
            </select></Field>}
          {busyPrinter && <div className="callout warn small">{tr("« {0} » est en train d'imprimer.", { 0: printer?.name })}</div>}
          {monitored && caps && !caps.available && <div className="callout warn small">{tr("{0} — seul le lancement depuis la machine est possible.", { 0: caps.reason })}</div>}
          {item.has_file && caps?.formats?.length > 0 && !formatOk && <div className="callout err small">{tr("Le fichier .{0} n'est pas accepté par cette imprimante ({1}).", { 0: ext, 1: caps.formats.map((x: string) => "." + x).join(", ") })}</div>}
          <div className="stack" style={{ gap: 6 }}>
            {modes.filter(([, , , ok]) => ok).map(([k, label, sub]) => (
              <label key={k} className="check callout" style={{ alignItems: "flex-start", background: mode === k ? undefined : "var(--surface)", borderLeftColor: mode === k ? undefined : "var(--border)" }}>
                <input type="radio" name="mode" checked={mode === k} onChange={() => setMode(k)} style={{ marginTop: 3 }} disabled={!!phase} />
                <span><strong>{label}</strong><br /><span className="faint small mono">{sub}</span></span>
              </label>
            ))}
          </div>
          <label className="check callout warn" style={{ alignItems: "flex-start" }}>
            <input type="checkbox" checked={ready} onChange={(e) => setReady(e.target.checked)} style={{ marginTop: 2 }} />
            <span><strong>{tr("Machine prête.")}</strong> {tr("{0} La pièce précédente a été retirée.", { 0: SAFETY[printer?.kind || item.kind] })}</span>
          </label>
          {phase && <div className="stack" style={{ gap: 4 }}><Progress value={phase.p} /><div className="faint small">{phase.label} {Math.round(phase.p * 100)} %</div></div>}
          {error && <div className="callout err small">{error}</div>}
        </div>
      )}
    </Modal>
  );
}

function FinishModal({ item, result, onClose }: { item: any; result: string; onClose: () => void }) {
  const [notes, setNotes] = useState("");
  const { busy, run } = useAsync();
  return (
    <Modal title={result === "success" ? tr("Impression terminée") : tr("Impression échouée")} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className={`btn ${result === "success" ? "primary" : "danger"}`} disabled={busy} onClick={() => run(async () => { await post(`/queue/${item.id}/finish`, { result, notes: notes || null }); onClose(); }, tr("Enregistré"))}>{tr("Enregistrer")}</button>
    </>}>
      <div className="stack">
        <div>{result === "success" ? tr("Un exemplaire de « {0} » sera compté.", { 0: item.name }) : tr("« {0} » sera remis en file d'attente.", { 0: item.name })}</div>
        <Field label={result === "success" ? tr("Observations (optionnel)") : tr("Cause de l'échec (optionnel)")}><textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      </div>
    </Modal>
  );
}

/** Next items for one printer (printer page, dashboard). */
export function QueuePreview({ printer, limit = 3 }: { printer?: any; limit?: number }) {
  const { data: items } = useLoad(() => get("/queue"));
  const { data: printers } = useLoad(() => get("/printers"), [], false);
  const [launching, setLaunching] = useState<any>(null);
  const list = (items || []).filter((i: any) => !printer || (i.printer_id ? i.printer_id === printer.id : i.kind === printer.kind) || i.active_printer_id === printer.id);
  return <>
    {list.length === 0 ? <Empty icon="queue" title={tr("Rien en attente")} text={printer ? tr("Aucune pièce prévue pour cette imprimante.") : undefined} /> :
      list.slice(0, limit).map((i: any) => (
        <div key={i.id} className="list-item">
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="row" style={{ gap: 6 }}><span className="truncate">{i.name}</span>{i.quantity > 1 && <span className="faint small">{i.done_count}/{i.quantity}</span>}{i.urgent ? <Badge tone="err">{tr("Urgent")}</Badge> : null}</div>
            <div className="faint small truncate">{targetLabel(i, printers)}{i.duration_estimate_s ? ` · ≈ ${duration(i.duration_estimate_s)}` : ""}</div>
          </div>
          {i.status === "queued" ? <button className="btn sm" onClick={() => setLaunching(i)}><Icon name="play" size={13} />{tr("Lancer")}</button> : statusBadge(i, printers)}
        </div>
      ))}
    {list.length > limit && <a className="list-item small" href="#/queue">{trn("+ {0} autre →", "+ {0} autres →", list.length - limit)}</a>}
    {launching && printers && <LaunchModal item={launching} printers={printers} onClose={() => setLaunching(null)} />}
  </>;
}
