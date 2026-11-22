import { useEffect, useRef, useState } from "react";
import { del, get, patch, post, uploadWithProgress, waitJob } from "../lib/api";
import { bytes, dateTime, duration, n1, PRINTER_STATE } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Card, Confirm, DurationInput, Empty, ErrorBox, Field, Loading, Modal, NumInput, Progress, Seg, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { SAFETY } from "./Send";

const KIND_LABEL: Record<string, string> = { resin: "résine", fdm: "FDM" };
const unit = (kind: string) => (kind === "resin" ? "ml" : "g");

export function targetLabel(item: any, printers: any[] | undefined) {
  if (item.printer_id) return printers?.find((p) => p.id === item.printer_id)?.name || `Imprimante #${item.printer_id}`;
  return `Toute imprimante ${KIND_LABEL[item.kind]}`;
}

function statusBadge(item: any, printers: any[] | undefined) {
  const on = printers?.find((p) => p.id === item.active_printer_id)?.name;
  if (item.status === "launching") return <Badge tone="info" dot>{item.last_result?.includes("machine") ? `Attente du démarrage${on ? ` · ${on}` : ""}` : `Envoi en cours${on ? ` · ${on}` : ""}`}</Badge>;
  if (item.status === "printing") return <Badge tone="info" dot>En cours{on ? ` · ${on}` : ""}</Badge>;
  if (item.status === "done") return <Badge tone="ok">Terminé</Badge>;
  if (item.status === "cancelled") return <Badge tone="warn">Annulé</Badge>;
  return null;
}

export default function Queue() {
  const [showDone, setShowDone] = useState(false);
  const { data: items, error, loading, reload } = useLoad(() => get(`/queue?include_finished=${showDone}`), [showDone]);
  const { data: printers } = useLoad(() => get("/printers"));
  const [editing, setEditing] = useState<any>(null);
  const [launching, setLaunching] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  const [finishing, setFinishing] = useState<any>(null);
  const { run } = useAsync();
  if (loading && !items) return <Loading />;
  const active = (items || []).filter((i: any) => i.status === "launching" || i.status === "printing");
  const waiting = (items || []).filter((i: any) => i.status === "queued");
  const finished = (items || []).filter((i: any) => i.status === "done" || i.status === "cancelled");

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
      <div className="page-head"><h1>File d'attente</h1><span className="faint">{waiting.length} en attente</span><span className="spacer" />
        <Seg value={showDone ? "all" : "open"} onChange={(v) => setShowDone(v === "all")} items={[["open", "À faire"], ["all", "Avec l'historique"]]} />
        <button className="btn primary" onClick={() => setEditing({})}><Icon name="plus" />Ajouter</button></div>
      <ErrorBox error={error} />
      {load.size > 0 && <div className="row wrap" style={{ marginBottom: 12, gap: 8 }}>
        {[...load.entries()].map(([k, v]) => <span key={k} className="chip"><strong>{k}</strong>&nbsp;· {v.n} pièce(s){v.s ? ` · ≈ ${duration(v.s)}` : ""}{v.unknown ? ` (${v.unknown} sans estimation)` : ""}</span>)}
      </div>}
      {active.length > 0 && <Card title="En cours" pad={false} className="" >
        {active.map((i: any) => <QueueRow key={i.id} item={i} printers={printers} pos={null}
          actions={<>
            {i.current_print_id && <button className="btn sm" onClick={() => go(`prints/${i.current_print_id}`)}>Fiche</button>}
            {i.status === "launching" && i.last_result?.includes("machine") && <button className="btn sm" onClick={() => run(async () => { await post(`/queue/${i.id}/reset`); reload(); }, "Lancement annulé")}>Annuler le lancement</button>}
            {i.status === "printing" && unmonitored(i.active_printer_id, printers) && <>
              <button className="btn sm primary" onClick={() => setFinishing({ item: i, result: "success" })}><Icon name="check" size={14} />Terminée</button>
              <button className="btn sm danger" onClick={() => setFinishing({ item: i, result: "failed" })}>Échouée</button>
            </>}
          </>} />)}
      </Card>}
      <Card title="En attente" pad={false} className="" >
        {waiting.length === 0 ? <Empty icon="queue" title="File d'attente vide" text="Ajoutez les pièces à imprimer, avec leur fichier tranché si vous voulez les envoyer depuis PRINT OS." action={<button className="btn primary" onClick={() => setEditing({})}>Ajouter une pièce</button>} /> :
          waiting.map((i: any, k: number) => <QueueRow key={i.id} item={i} printers={printers} pos={k + 1}
            actions={<>
              <button className="btn ghost icon sm" aria-label="Monter" disabled={k === 0} onClick={() => move(i.id, -1)}><Icon name="up" size={14} /></button>
              <button className="btn ghost icon sm" aria-label="Descendre" disabled={k === waiting.length - 1} onClick={() => move(i.id, 1)}><Icon name="down" size={14} /></button>
              <button className="btn ghost icon sm" aria-label="Modifier" onClick={() => setEditing(i)}><Icon name="edit" size={14} /></button>
              <button className="btn ghost icon sm" aria-label="Supprimer" onClick={() => setDeleting(i)}><Icon name="trash" size={14} /></button>
              <button className="btn sm primary" onClick={() => setLaunching(i)}><Icon name="play" size={13} />Lancer</button>
            </>} />)}
      </Card>
      {showDone && finished.length > 0 && <Card title="Terminés" pad={false}>
        {finished.map((i: any) => <QueueRow key={i.id} item={i} printers={printers} pos={null}
          actions={<button className="btn ghost icon sm" aria-label="Supprimer" onClick={() => setDeleting(i)}><Icon name="trash" size={14} /></button>} />)}
      </Card>}
      <div className="faint small" style={{ marginTop: 10 }}>Le lancement est toujours manuel : PRINT OS ne peut pas vérifier que le plateau est vide et la machine prête. Quand une imprimante se libère, la pièce suivante vous est proposée par une notification.</div>
      {editing && <QueueForm item={editing.id ? editing : undefined} printers={printers || []} onClose={() => { setEditing(null); reload(); }} />}
      {launching && <LaunchModal item={launching} printers={printers || []} onClose={() => { setLaunching(null); reload(); }} />}
      {deleting && <Confirm title="Retirer de la file" danger confirmLabel="Retirer" text={<>Retirer « {deleting.name} » de la file d'attente ?{deleting.has_file ? " Le fichier tranché stocké par PRINT OS sera supprimé." : ""}</>}
        onConfirm={async () => { await del(`/queue/${deleting.id}`); reload(); }} onClose={() => setDeleting(null)} />}
      {finishing && <FinishModal {...finishing} onClose={() => { setFinishing(null); reload(); }} />}
    </>
  );
}

function unmonitored(pid: number | null, printers: any[] | undefined) {
  const p = printers?.find((x) => x.id === pid);
  return !!p && (!p.connection?.type || p.connection.type === "none");
}

function QueueRow({ item: i, printers, pos, actions }: { item: any; printers: any[] | undefined; pos: number | null; actions: React.ReactNode }) {
  const overdue = i.due_at && i.due_at * 1000 < Date.now() && i.status === "queued";
  const failed = i.last_result && i.last_result !== "success" && i.status === "queued";
  return (
    <div className="list-item qrow" style={{ alignItems: "flex-start" }}>
      <span className={`qpos ${pos == null ? "active" : ""}`}>{pos ?? <Icon name="play" size={12} />}</span>
      <div style={{ flex: 1, minWidth: 0 }} className="stack">
        <div className="row wrap" style={{ gap: 6 }}>
          <strong className="truncate">{i.name}</strong>
          {i.quantity > 1 && <Badge>{i.done_count}/{i.quantity} ex.</Badge>}
          {i.urgent ? <Badge tone="err"><Icon name="star" size={11} />Urgent</Badge> : null}
          {statusBadge(i, printers)}
        </div>
        <div className="faint small row wrap qmeta" style={{ gap: 10, rowGap: 2 }}>
          <span><Icon name="printer" size={12} /> {targetLabel(i, printers)}</span>
          <span><Icon name="file" size={12} /> {i.file_name ? `${i.file_name} · ${bytes(i.file_size)}` : i.printer_file ? `sur l'imprimante : ${i.printer_file}` : "pas de fichier joint"}</span>
          {i.duration_estimate_s ? <span>≈ {duration(i.duration_estimate_s)} / pièce</span> : null}
          {i.material_estimate != null && <span>{n1(i.material_estimate)} {unit(i.kind)} / pièce</span>}
          {i.due_at && <span style={overdue ? { color: "var(--err)" } : undefined}>pour le {dateTime(i.due_at)}</span>}
        </div>
        {failed && <div className="small" style={{ color: "var(--warn)" }}>Dernière tentative : {i.last_result.replace(/^failed: /, "échec — ").replace(/^cancelled: /, "annulée — ")}</div>}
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
  }, item ? "Élément modifié" : "Ajouté à la file d'attente");
  const toLocal = (ts?: number | null) => { if (!ts) return ""; const d = new Date(ts * 1000); const p = (n: number) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };
  return (
    <Modal title={item ? `Modifier « ${item.name} »` : "Ajouter à la file d'attente"} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose} disabled={busy}>Annuler</button>
      <button className="btn primary" disabled={busy || !f.name.trim()} onClick={save}>{busy && <span className="spinner" />}Enregistrer</button>
    </>}>
      <div className="form-grid">
        <Field label="Pièce" full><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="ex. Support de caméra" autoFocus /></Field>
        <Field label="Imprimante" hint="Une imprimante précise, ou la première libre de la technologie">
          <select value={f.target} onChange={(e) => set("target", e.target.value)} disabled={item && item.status !== "queued"}>
            {printers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            <option value="kind:resin">Toute imprimante résine</option>
            <option value="kind:fdm">Toute imprimante FDM</option>
          </select></Field>
        <Field label="Exemplaires"><input type="number" min={Math.max(1, item?.done_count || 1)} value={f.quantity} onChange={(e) => set("quantity", Math.max(1, Number(e.target.value) || 1))} /></Field>
        <Field label="Modèle 3D (bibliothèque)"><select value={f.model_id || ""} onChange={(e) => set("model_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{models?.items.map((m: any) => <option key={m.id} value={m.id}>{m.name}</option>)}</select></Field>
        <Field label="Matériau"><select value={f.material_id || ""} onChange={(e) => set("material_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{materials?.map((m: any) => <option key={m.id} value={m.id}>{m.brand} {m.name}</option>)}</select></Field>
        <Field label="Durée par pièce" hint="Estimation du trancheur (optionnelle)"><DurationInput value={f.duration_estimate_s} onChange={(v) => set("duration_estimate_s", v)} /></Field>
        <Field label={`Matériau par pièce (${unit(kind)})`} hint="Estimation du trancheur : déduite du stock à la fin"><NumInput value={f.material_estimate} onChange={(v) => set("material_estimate", v)} /></Field>
        <Field label="À terminer pour le"><input type="datetime-local" value={toLocal(f.due_at)} onChange={(e) => set("due_at", e.target.value ? new Date(e.target.value).getTime() / 1000 : null)} /></Field>
        <Field label="Priorité"><label className="check"><input type="checkbox" checked={!!f.urgent} onChange={(e) => set("urgent", e.target.checked)} />Urgent (passe en tête de file)</label></Field>
        <Field label="Notes" full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} placeholder="Orientation, supports, client…" /></Field>
        <div className="field full">
          <span>Fichier tranché (optionnel)</span>
          <div className="dropzone" onClick={() => fileRef.current?.click()} onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); }}>
            <Icon name="file" size={22} />
            {file ? <div><strong>{file.name}</strong> <span className="faint">· {bytes(file.size)}</span></div>
              : item?.file_name ? <div>Actuel : <strong>{item.file_name}</strong> · {bytes(item.file_size)} — cliquez pour le remplacer</div>
              : <div>Déposez le fichier tranché (.goo, .ctb, .gcode…) ou cliquez pour le choisir</div>}
            <div className="faint small">Stocké par PRINT OS jusqu'à la fin de la dernière copie, puis supprimé. Sans fichier, vous lancerez depuis l'écran de la machine.</div>
            <input ref={fileRef} type="file" hidden onChange={(e) => { if (e.target.files?.[0]) setFile(e.target.files[0]); e.target.value = ""; }} />
          </div>
          {mesh && <div className="callout warn small" style={{ marginTop: 6 }}>Un fichier .{ext} est un maillage, pas un fichier tranché : l'imprimante ne pourra pas l'imprimer directement.</div>}
          {item?.file_name && !file && <button className="btn sm ghost" style={{ alignSelf: "flex-start", marginTop: 4 }} onClick={() => run(async () => { await del(`/queue/${item.id}/file`); onClose(); }, "Fichier retiré")}>Retirer le fichier</button>}
          {progress != null && <div className="stack" style={{ gap: 4, marginTop: 6 }}><Progress value={progress} /><span className="faint small">Transfert du fichier… {Math.round(progress * 100)} %</span></div>}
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
      setPhase({ p: 0, label: "Préparation…" });
      const r = await post(`/queue/${item.id}/launch`, { printer_id: pid, mode });
      if (r.job) await waitJob(r.job.id, (p, m) => setPhase({ p, label: m || "Envoi vers l'imprimante…" }));
      setDone(r);
      toast("success", mode === "manual" ? "Lancement enregistré" : "Impression lancée", `${item.name} → ${printer?.name}`);
    } catch (e: any) {
      setError(e.message || String(e));
    } finally {
      setPhase(null);
    }
  };

  const modes: [string, string, string, boolean][] = [
    ["printer_file", "Lancer le fichier déjà présent sur l'imprimante", item.printer_file || "", !!(caps?.start && onPrinter)],
    ["send", "Envoyer le fichier puis lancer", item.file_name ? `${item.file_name} · ${bytes(item.file_size)}` : "aucun fichier joint", !!(caps?.upload && caps?.start && item.has_file && formatOk)],
    ["manual", monitored ? "Je lance depuis l'écran de la machine" : "Marquer comme lancée", monitored ? "PRINT OS rattache automatiquement le travail qui démarre sur cette imprimante" : "Imprimante non connectée : vous indiquerez la fin de l'impression", true],
  ];

  return (
    <Modal title={`Lancer « ${item.name} »`} onClose={() => { if (!phase) onClose(); }} wide footer={done ? <>
      {done.print_id && <button className="btn" onClick={() => go(`prints/${done.print_id}`)}>Fiche d'impression</button>}
      <button className="btn primary" onClick={onClose}>Fermer</button>
    </> : <>
      <button className="btn" onClick={onClose} disabled={!!phase}>Annuler</button>
      <button className="btn primary" disabled={!pid || !ready || !!phase || busyPrinter} onClick={launch}>{phase ? <span className="spinner" /> : <Icon name="play" />}{mode === "manual" ? "Confirmer" : "Lancer"}</button>
    </>}>
      {done ? <div className="callout ok">{mode === "manual" ? (monitored ? `Démarrez l'impression sur ${printer?.name} : elle sera rattachée à cette pièce dès qu'elle commence.` : `Impression enregistrée comme en cours sur ${printer?.name}. Indiquez sa fin depuis la file d'attente.`) : `Impression lancée sur ${printer?.name}.`}</div> : (
        <div className="stack" style={{ gap: 14 }}>
          {item.quantity > 1 && <div className="muted small">Exemplaire {item.done_count + 1} sur {item.quantity}</div>}
          {options.length === 0 ? <div className="callout warn small">Aucune imprimante {item.printer_id ? "" : KIND_LABEL[item.kind]} disponible.</div> :
            <Field label="Imprimante"><select value={pid ?? ""} onChange={(e) => setPid(Number(e.target.value))} disabled={!!phase}>
              {options.map((p) => { const st = (live[p.id] || p.live)?.state; return <option key={p.id} value={p.id}>{p.name} — {PRINTER_STATE[st]?.label || "—"}</option>; })}
            </select></Field>}
          {busyPrinter && <div className="callout warn small">« {printer?.name} » est en train d'imprimer.</div>}
          {monitored && caps && !caps.available && <div className="callout warn small">{caps.reason} — seul le lancement depuis la machine est possible.</div>}
          {item.has_file && caps?.formats?.length > 0 && !formatOk && <div className="callout err small">Le fichier .{ext} n'est pas accepté par cette imprimante ({caps.formats.map((x: string) => "." + x).join(", ")}).</div>}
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
            <span><strong>Machine prête.</strong> {SAFETY[printer?.kind || item.kind]} La pièce précédente a été retirée.</span>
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
    <Modal title={result === "success" ? "Impression terminée" : "Impression échouée"} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Annuler</button>
      <button className={`btn ${result === "success" ? "primary" : "danger"}`} disabled={busy} onClick={() => run(async () => { await post(`/queue/${item.id}/finish`, { result, notes: notes || null }); onClose(); }, "Enregistré")}>Enregistrer</button>
    </>}>
      <div className="stack">
        <div>{result === "success" ? `Un exemplaire de « ${item.name} » sera compté.` : `« ${item.name} » sera remis en file d'attente.`}</div>
        <Field label={result === "success" ? "Observations (optionnel)" : "Cause de l'échec (optionnel)"}><textarea value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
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
    {list.length === 0 ? <Empty icon="queue" title="Rien en attente" text={printer ? "Aucune pièce prévue pour cette imprimante." : undefined} /> :
      list.slice(0, limit).map((i: any) => (
        <div key={i.id} className="list-item">
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="row" style={{ gap: 6 }}><span className="truncate">{i.name}</span>{i.quantity > 1 && <span className="faint small">{i.done_count}/{i.quantity}</span>}{i.urgent ? <Badge tone="err">Urgent</Badge> : null}</div>
            <div className="faint small truncate">{targetLabel(i, printers)}{i.duration_estimate_s ? ` · ≈ ${duration(i.duration_estimate_s)}` : ""}</div>
          </div>
          {i.status === "queued" ? <button className="btn sm" onClick={() => setLaunching(i)}><Icon name="play" size={13} />Lancer</button> : statusBadge(i, printers)}
        </div>
      ))}
    {list.length > limit && <a className="list-item small" href="#/queue">+ {list.length - limit} autre(s) →</a>}
    {launching && printers && <LaunchModal item={launching} printers={printers} onClose={() => setLaunching(null)} />}
  </>;
}
