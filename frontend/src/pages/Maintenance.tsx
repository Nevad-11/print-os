import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { ago, date, dateTime, money, n1 } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Menu, Modal, NumInput, Progress, useAsync, May } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { can } from "../lib/features";
import { tr, locale } from "../lib/i18n";

const STATE: Record<string, { label: string; tone: string }> = {
  due: { label: tr("À faire"), tone: "err" },
  soon: { label: tr("Bientôt"), tone: "warn" },
  ok: { label: "OK", tone: "ok" },
  off: { label: tr("Désactivée"), tone: "" },
};
const fmt = (v: number, metric: string) => (metric === "hours" || metric === "days" ? n1(v) : Math.round(v).toLocaleString(locale));

export default function Maintenance() {
  const { data: printers, error, loading } = useLoad(() => get("/printers"));
  const { data: tasks } = useLoad(() => get("/maintenance/tasks"));
  const { data: log } = useLoad(() => get("/maintenance/log?limit=50"));
  const [creating, setCreating] = useState<any>(null);
  if (loading && !printers) return <Loading />;
  const due = (tasks || []).filter((t: any) => t.state === "due").length;
  const soon = (tasks || []).filter((t: any) => t.state === "soon").length;
  const pname = (id: number) => printers?.find((p: any) => p.id === id)?.name || "—";
  return (
    <>
      <div className="page-head"><h1>{tr("Entretien")}</h1>
        {due > 0 && <Badge tone="err">{tr("{0} à faire", { 0: due })}</Badge>}{soon > 0 && <Badge tone="warn">{tr("{0} bientôt", { 0: soon })}</Badge>}
        <span className="spacer" /><May><button className="btn primary" disabled={!printers?.length} onClick={() => setCreating({})}><Icon name="plus" />{tr("Nouvelle tâche")}</button></May></div>
      <ErrorBox error={error} />
      {printers?.length === 0 ? <Card><Empty icon="printer" title={tr("Aucune imprimante")} text={tr("Ajoutez d'abord vos machines.")} /></Card> :
        <div className="stack" style={{ gap: 16 }}>
          {printers?.map((p: any) => <MaintenancePanel key={p.id} printer={p} titled />)}
          <Card title={tr("Historique des entretiens")} pad={false}>
            {!log?.length ? <Empty icon="history" title={tr("Aucun entretien enregistré")} /> : (
              <div className="table-wrap"><table className="table">
                <thead><tr><th>{tr("Date")}</th><th>{tr("Imprimante")}</th><th>{tr("Entretien")}</th><th>{tr("Usage au moment")}</th><th>{tr("Coût")}</th><th>{tr("Notes")}</th></tr></thead>
                <tbody>{log.map((l: any) => <tr key={l.id}><td className="nowrap">{dateTime(l.ts)}</td><td>{pname(l.printer_id)}</td><td>{l.name}</td>
                  <td className="num">{l.usage != null ? `${fmt(l.usage, l.metric)} ${unitOf(l.metric)}` : "—"}</td><td className="num">{l.cost != null ? money(l.cost) : "—"}</td><td className="muted">{l.notes || ""}</td></tr>)}</tbody>
              </table></div>)}
          </Card>
        </div>}
      {creating && <TaskForm printers={printers || []} onClose={() => setCreating(null)} />}
    </>
  );
}

const unitOf = (m: string) => ({ hours: "h", prints: tr("impr."), layers: tr("couches"), days: tr("j") } as Record<string, string>)[m] || "";

/** Tasks of one printer with counters (Maintenance page and printer page). */
export function MaintenancePanel({ printer, titled }: { printer: any; titled?: boolean }) {
  const { data: tasks, reload } = useLoad(() => get(`/maintenance/tasks?printer_id=${printer.id}`), [printer.id]);
  const { data: cnt } = useLoad(() => get(`/maintenance/counters/${printer.id}`), [printer.id]);
  const [form, setForm] = useState<any>(null);
  const [doing, setDoing] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  return (
    <Card title={titled ? <a href={`#/printers/${printer.id}`} style={{ color: "inherit" }}>{printer.name}</a> : tr("Entretien")} pad={false}
      actions={<div className="row">
        {cnt && <span className="faint small">{n1(cnt.hours)} h · {cnt.prints} {tr("impr.")}{printer.kind === "resin" ? tr(" · {0} couches", { 0: Math.round(cnt.layers).toLocaleString(locale) }) : ""}</span>}
        {!titled && can("workshop.write") && <button className="btn sm" onClick={() => setForm({ printer_id: printer.id })}><Icon name="plus" size={14} />{tr("Tâche")}</button>}</div>}>
      {!tasks ? <div className="card-body"><Loading /></div> : tasks.length === 0 ? (
        <Empty icon="wrench" title={tr("Aucune tâche d'entretien")} text={tr("Suivez l'usure ({0}) avec vos propres intervalles.", { 0: printer.kind === "resin" ? tr("film du bac, écran LCD, nettoyage du bac…") : tr("buse, courroies, graissage…") })}
          action={<May><button className="btn" onClick={() => setForm({ printer_id: printer.id })}>{tr("Ajouter une tâche")}</button></May>} />
      ) : tasks.map((t: any) => (
        <div key={t.id} className="maint-row">
          <div style={{ minWidth: 0 }}>
            <div className="row" style={{ gap: 6 }}><strong className="truncate">{t.name}</strong><Badge tone={STATE[t.state].tone}>{STATE[t.state].label}</Badge></div>
            <div className="faint small">
              {fmt(t.used, t.metric)} / {fmt(t.interval, t.metric)} {t.unit}
              {t.state !== "off" && (t.remaining > 1e-9 ? tr(" · reste {0} {1}", { 0: fmt(t.remaining, t.metric), 1: t.unit }) : t.remaining > -1e-9 ? tr(" · intervalle atteint") : tr(" · dépassé de {0} {1}", { 0: fmt(-t.remaining, t.metric), 1: t.unit }))}
              {t.last_done_at ? tr(" · fait {0}", { 0: ago(t.last_done_at) }) : tr(" · dernier entretien non daté")}
            </div>
            {t.coverage_note && <div className="faint small" style={{ color: "var(--warn)" }}>{t.coverage_note}</div>}
          </div>
          <Progress value={t.ratio} tone={t.state === "due" ? "err" : t.state === "soon" ? "warn" : t.state === "ok" ? "ok" : ""} />
          <div className="qactions">
            <May><button className={`btn sm ${t.state === "due" ? "primary" : ""}`} onClick={() => setDoing(t)}><Icon name="check" size={14} />{tr("Effectué")}</button></May>
            <May><Menu items={[
              { label: tr("Modifier"), icon: "edit", onClick: () => setForm(t) },
              { label: tr("Supprimer"), icon: "trash", danger: true, onClick: () => setDeleting(t) },
            ]} /></May>
          </div>
        </div>
      ))}
      {form && <TaskForm task={form.id ? form : undefined} printerId={form.printer_id} printers={[printer]} onClose={() => { setForm(null); reload(); }} />}
      {doing && <DoneModal task={doing} onClose={() => { setDoing(null); reload(); }} />}
      {deleting && <Confirm title={tr("Supprimer la tâche")} danger confirmLabel={tr("Supprimer")} text={<>{tr("Supprimer le suivi « {0} » ? L'historique des entretiens déjà faits est conservé.", { 0: deleting.name })}</>}
        onConfirm={async () => { await del(`/maintenance/tasks/${deleting.id}`); reload(); }} onClose={() => setDeleting(null)} />}
    </Card>
  );
}

function TaskForm({ task, printerId, printers, onClose }: { task?: any; printerId?: number; printers: any[]; onClose: () => void }) {
  const { data: meta } = useLoad(() => get("/maintenance/templates"), [], false);
  const { data: consumables } = useLoad(() => get("/consumables"), [], false);
  const [f, setF] = useState<any>(() => task ? { ...task, used_since: null } : { printer_id: printerId ?? printers[0]?.id, name: "", metric: "hours", interval: null, warn_pct: 90, used_since: 0 });
  const [hint, setHint] = useState("");
  const { busy, run } = useAsync();
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const printer = printers.find((p) => p.id === f.printer_id);
  const templates = meta?.templates[printer?.kind || "resin"] || [];
  const unit = unitOf(f.metric);
  const save = () => run(async () => {
    const body: any = { name: f.name, component: f.component || null, metric: f.metric, interval: f.interval, warn_pct: f.warn_pct || 90, consumable_id: f.consumable_id || null, notes: f.notes || null };
    if (task) {
      if (f.used_since != null) body.used_since = f.used_since;
      await patch(`/maintenance/tasks/${task.id}`, body);
    } else await post("/maintenance/tasks", { ...body, printer_id: f.printer_id, used_since: f.used_since || 0 });
    onClose();
  }, tr("Tâche enregistrée"));
  return (
    <Modal title={task ? tr("Modifier « {0} »", { 0: task.name }) : tr("Nouvelle tâche d'entretien")} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !f.name.trim() || !f.interval || f.interval <= 0} onClick={save}>{tr("Enregistrer")}</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        {!task && printers.length > 1 && <Field label={tr("Imprimante")}><select value={f.printer_id} onChange={(e) => set("printer_id", Number(e.target.value))}>{printers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>}
        {!task && templates.length > 0 && <div className="stack" style={{ gap: 6 }}>
          <span className="small muted">{tr("Suggestions ({0})", { 0: printer?.kind === "resin" ? tr("résine") : "FDM" })}</span>
          <div className="chips">{templates.map((t: any) => <button key={t.component} type="button" className={`chip ${f.component === t.component ? "active" : ""}`}
            onClick={() => { setF((o: any) => ({ ...o, name: t.name, component: t.component, metric: t.metric })); setHint(t.hint); }}>{t.name}</button>)}</div>
        </div>}
        <div className="form-grid">
          <Field label={tr("Nom")} full><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder={tr("ex. Film FEP")} /></Field>
          <Field label={tr("Compteur")} hint={f.metric === "hours" ? tr("Temps total d'impression enregistré (pas le temps d'exposition de l'écran)") : f.metric === "layers" ? tr("Compté pour les impressions suivies par une imprimante connectée qui annonce les couches") : f.metric === "prints" ? tr("Impressions terminées, réussies ou non") : tr("Temps calendaire")}>
            <select value={f.metric} onChange={(e) => set("metric", e.target.value)}>{Object.entries(meta?.metrics || { hours: { label: tr("Heures") } }).map(([k, v]: any) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
          <Field label={tr("Intervalle ({0})", { 0: unit })} hint={tr("Selon la notice du fabricant ou votre expérience — PRINT OS ne fournit aucune durée de vie par défaut.")}><NumInput value={f.interval} min={0} onChange={(v) => set("interval", v)} placeholder={tr("à saisir")} /></Field>
          <Field label={tr("Prévenir à (% de l'intervalle)")}><NumInput value={f.warn_pct} min={1} onChange={(v) => set("warn_pct", v)} /></Field>
          <Field label={task ? tr("Recaler l'usage actuel ({0})", { 0: unit }) : tr("Déjà utilisé depuis le dernier entretien ({0})", { 0: unit })} hint={task ? tr("Laisser vide pour conserver le compteur actuel") : tr("0 si l'entretien vient d'être fait")}>
            <NumInput value={f.used_since} min={0} onChange={(v) => set("used_since", v)} placeholder={task ? tr("actuel : {0}", { 0: fmt(task.used, task.metric) }) : "0"} /></Field>
          <Field label={tr("Pièce de rechange en stock")} hint={tr("Décomptée de 1 quand vous marquez l'entretien effectué (si vous le demandez)")}>
            <select value={f.consumable_id || ""} onChange={(e) => set("consumable_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{consumables?.map((c: any) => <option key={c.id} value={c.id}>{c.name} ({n1(c.quantity)} {c.unit})</option>)}</select></Field>
          <Field label={tr("Notes")} full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} placeholder={tr("Procédure, référence de la pièce…")} /></Field>
        </div>
        {hint && <div className="callout small">{hint}</div>}
      </div>
    </Modal>
  );
}

function DoneModal({ task, onClose }: { task: any; onClose: () => void }) {
  const { data: consumables } = useLoad(() => get("/consumables"), [], false);
  const part = consumables?.find((c: any) => c.id === task.consumable_id);
  const [notes, setNotes] = useState("");
  const [cost, setCost] = useState<number | null>(null);
  const [consume, setConsume] = useState(true);
  const { busy, run } = useAsync();
  return (
    <Modal title={tr("Entretien effectué : {0}", { 0: task.name })} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy} onClick={() => run(async () => { await post(`/maintenance/tasks/${task.id}/done`, { notes: notes || null, cost, consume: !!part && consume }); onClose(); }, tr("Entretien enregistré"))}><Icon name="check" />{tr("Enregistrer")}</button>
    </>}>
      <div className="stack">
        <div className="muted small">{tr("Le compteur repart de zéro ({0} {1} depuis le précédent). L'entrée est ajoutée au journal de l'imprimante.", { 0: fmt(task.used, task.metric), 1: task.unit })}</div>
        <Field label={tr("Notes")}><textarea value={notes} onChange={(e) => setNotes(e.target.value)} placeholder={tr("ex. film remplacé, tension réglée")} /></Field>
        <Field label={tr("Coût (optionnel)")}><NumInput value={cost} min={0} onChange={setCost} /></Field>
        {part && <label className="check"><input type="checkbox" checked={consume} onChange={(e) => setConsume(e.target.checked)} />{tr("Retirer 1 « {0} » du stock ({1} {2} disponible{3})", { 0: part.name, 1: n1(part.quantity), 2: part.unit, 3: part.quantity > 1 ? "s" : "" })}</label>}
        {task.last_done_at && <div className="faint small">{tr("Précédent entretien le {0}", { 0: date(task.last_done_at) })}</div>}
      </div>
    </Modal>
  );
}
