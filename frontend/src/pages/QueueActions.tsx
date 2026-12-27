import { useEffect, useRef, useState } from "react";
import { get, post, waitJob } from "../lib/api";
import { can, inCloud } from "../lib/features";
import { bytes, duration, PRINTER_STATE } from "../lib/format";
import { go } from "../lib/router";
import { toast, useLoad, useStore } from "../lib/store";
import { Badge, Empty, Field, Modal, Progress } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { SAFETY } from "./Send";
import { tr, trn } from "../lib/i18n";

const KIND_LABEL: Record<string, string> = { resin: tr("résine"), fdm: "FDM" };
export const unit = (kind: string) => (kind === "resin" ? "ml" : "g");

export function targetLabel(item: any, printers: any[] | undefined) {
  if (item.printer_id) return printers?.find((p) => p.id === item.printer_id)?.name || tr("Imprimante #{0}", { 0: item.printer_id });
  return tr("Toute imprimante {0}", { 0: KIND_LABEL[item.kind] });
}

export function statusBadge(item: any, printers: any[] | undefined) {
  const on = printers?.find((p) => p.id === item.active_printer_id)?.name;
  if (item.status === "launching") return <Badge tone="info" dot>{item.last_result ? tr("Attente du démarrage{0}", { 0: on ? ` · ${on}` : "" }) : tr("Envoi en cours{0}", { 0: on ? ` · ${on}` : "" })}</Badge>;
  if (item.status === "printing") return <Badge tone="info" dot>{tr("En cours{0}", { 0: on ? ` · ${on}` : "" })}</Badge>;
  if (item.status === "done") return <Badge tone="ok">{tr("Terminé")}</Badge>;
  if (item.status === "cancelled") return <Badge tone="warn">{tr("Annulé")}</Badge>;
  return null;
}

/** How far the file of a launch has gone. The messages of the transfer arrive by themselves (lib/store.ts). */
export function Sending({ job }: { job: string }) {
  const { data } = useLoad(() => get(`/jobs/${job}`), [job], false);        // where it is when the page opens
  const j = useStore((s) => s.jobs[job]) || data;
  if (!j || j.status !== "running") return null;
  return <div className="stack" style={{ gap: 4, maxWidth: 420 }}><Progress value={j.progress} /><div className="faint small">{j.message}</div></div>;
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
  const [sent, setSent] = useState(false);       // under way without this window
  const closed = useRef(false);
  const close = () => { closed.current = true; onClose(); };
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
      if (r.job) {
        setSent(true);
        await waitJob(r.job.id, (p, m) => setPhase({ p, label: m || tr("Envoi vers l'imprimante…") }));
      }
      setDone(r);
      toast("success", mode === "manual" ? tr("Lancement enregistré") : tr("Impression lancée"), `${item.name} → ${printer?.name}`);
    } catch (e: any) {
      if (closed.current) { if (e.status !== 499) toast("error", tr("Impression non lancée"), `${item.name} — ${e.message || e}`); }
      else setError(e.message || String(e));
    } finally {
      setPhase(null);
      setSent(false);
    }
  };

  const modes: [string, string, string, boolean][] = [
    ["printer_file", tr("Lancer le fichier déjà présent sur l'imprimante"), item.printer_file || "", !!(caps?.start && onPrinter)],
    ["send", tr("Envoyer le fichier puis lancer"), item.file_name ? `${item.file_name} · ${bytes(item.file_size)}` : tr("aucun fichier joint"), !!(caps?.upload && caps?.start && item.has_file && formatOk)],
    ["manual", monitored ? tr("Je lance depuis l'écran de la machine") : tr("Marquer comme lancée"), monitored ? tr("PRINT OS rattache automatiquement le travail qui démarre sur cette imprimante") : tr("Imprimante non connectée : vous indiquerez la fin de l'impression"), true],
  ];

  return (
    <Modal title={tr("Lancer « {0} »", { 0: item.name })} onClose={() => { if (!phase || sent) close(); }} wide footer={done ? <>
      {done.print_id && <button className="btn" onClick={() => go(`prints/${done.print_id}`)}>{tr("Fiche d'impression")}</button>}
      <button className="btn primary" onClick={onClose}>{tr("Fermer")}</button>
    </> : <>
      <button className="btn" onClick={close} disabled={!!phase && !sent}>{sent ? tr("Fermer") : tr("Annuler")}</button>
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
            <span><strong>{tr("Machine prête.")}</strong> {tr("{0} La pièce précédente a été retirée.", { 0: SAFETY[printer?.kind || item.kind] })}
              {inCloud() && <> {tr("Si vous n'êtes pas sur place, demandez à quelqu'un de le vérifier.")}</>}</span>
          </label>
          {phase && <div className="stack" style={{ gap: 4 }}><Progress value={phase.p} /><div className="faint small">{phase.label} {Math.round(phase.p * 100)} %</div>
            {sent && <div className="faint small">{tr("Vous pouvez fermer cette fenêtre : l'envoi continue, et s'annule depuis la file d'attente.")}</div>}</div>}
          {error && <div className="callout err small">{error}</div>}
        </div>
      )}
    </Modal>
  );
}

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
          {i.programmed ? <a href="#/plan">{tr("Départ programmé · Voir le plan")}</a> : i.status === "queued" ? can("printers.command") && <button className="btn sm" onClick={() => setLaunching(i)}><Icon name="play" size={13} />{tr("Lancer")}</button> : statusBadge(i, printers)}
        </div>
      ))}
    {list.length > limit && <a className="list-item small" href="#/queue">{trn("+ {0} autre →", "+ {0} autres →", list.length - limit)}</a>}
    {launching && printers && <LaunchModal item={launching} printers={printers} onClose={() => setLaunching(null)} />}
  </>;
}
