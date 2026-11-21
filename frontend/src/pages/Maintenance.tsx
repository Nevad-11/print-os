import { useState } from "react";
import { del, get, patch, post } from "../lib/api";
import { ago, date, dateTime, money, n1 } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Modal, NumInput, Progress, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const STATE: Record<string, { label: string; tone: string }> = {
  due: { label: "À faire", tone: "err" },
  soon: { label: "Bientôt", tone: "warn" },
  ok: { label: "OK", tone: "ok" },
  off: { label: "Désactivée", tone: "" },
};
const fmt = (v: number, metric: string) => (metric === "hours" || metric === "days" ? n1(v) : Math.round(v).toLocaleString("fr-FR"));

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
      <div className="page-head"><h1>Entretien</h1>
        {due > 0 && <Badge tone="err">{due} à faire</Badge>}{soon > 0 && <Badge tone="warn">{soon} bientôt</Badge>}
        <span className="spacer" /><button className="btn primary" disabled={!printers?.length} onClick={() => setCreating({})}><Icon name="plus" />Nouvelle tâche</button></div>
      <ErrorBox error={error} />
      {printers?.length === 0 ? <Card><Empty icon="printer" title="Aucune imprimante" text="Ajoutez d'abord vos machines." /></Card> :
        <div className="stack" style={{ gap: 16 }}>
          {printers?.map((p: any) => <MaintenancePanel key={p.id} printer={p} titled />)}
          <Card title="Historique des entretiens" pad={false}>
            {!log?.length ? <Empty icon="history" title="Aucun entretien enregistré" /> : (
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Date</th><th>Imprimante</th><th>Entretien</th><th>Usage au moment</th><th>Coût</th><th>Notes</th></tr></thead>
                <tbody>{log.map((l: any) => <tr key={l.id}><td className="nowrap">{dateTime(l.ts)}</td><td>{pname(l.printer_id)}</td><td>{l.name}</td>
                  <td className="num">{l.usage != null ? `${fmt(l.usage, l.metric)} ${unitOf(l.metric)}` : "—"}</td><td className="num">{l.cost != null ? money(l.cost) : "—"}</td><td className="muted">{l.notes || ""}</td></tr>)}</tbody>
              </table></div>)}
          </Card>
        </div>}
      {creating && <TaskForm printers={printers || []} onClose={() => setCreating(null)} />}
    </>
  );
}

const unitOf = (m: string) => ({ hours: "h", prints: "impr.", layers: "couches", days: "j" } as Record<string, string>)[m] || "";

/** Tasks of one printer with counters (Maintenance page and printer page). */
export function MaintenancePanel({ printer, titled }: { printer: any; titled?: boolean }) {
  const { data: tasks, reload } = useLoad(() => get(`/maintenance/tasks?printer_id=${printer.id}`), [printer.id]);
  const { data: cnt } = useLoad(() => get(`/maintenance/counters/${printer.id}`), [printer.id]);
  const [form, setForm] = useState<any>(null);
  const [doing, setDoing] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  return (
    <Card title={titled ? <a href={`#/printers/${printer.id}`} style={{ color: "inherit" }}>{printer.name}</a> : "Entretien"} pad={false}
      actions={<div className="row">
        {cnt && <span className="faint small">{n1(cnt.hours)} h · {cnt.prints} impr.{printer.kind === "resin" ? ` · ${Math.round(cnt.layers).toLocaleString("fr-FR")} couches` : ""}</span>}
        <button className="btn sm" onClick={() => setForm({ printer_id: printer.id })}><Icon name="plus" size={14} />Tâche</button></div>}>
      {!tasks ? <div className="card-body"><Loading /></div> : tasks.length === 0 ? (
        <Empty icon="wrench" title="Aucune tâche d'entretien" text={`Suivez l'usure (${printer.kind === "resin" ? "film du bac, écran LCD, nettoyage du bac…" : "buse, courroies, graissage…"}) avec vos propres intervalles.`}
          action={<button className="btn" onClick={() => setForm({ printer_id: printer.id })}>Ajouter une tâche</button>} />
      ) : tasks.map((t: any) => (
        <div key={t.id} className="maint-row">
          <div style={{ minWidth: 0 }}>
            <div className="row" style={{ gap: 6 }}><strong className="truncate">{t.name}</strong><Badge tone={STATE[t.state].tone}>{STATE[t.state].label}</Badge></div>
            <div className="faint small">
              {fmt(t.used, t.metric)} / {fmt(t.interval, t.metric)} {t.unit}
              {t.state !== "off" && (t.remaining > 1e-9 ? ` · reste ${fmt(t.remaining, t.metric)} ${t.unit}` : t.remaining > -1e-9 ? " · intervalle atteint" : ` · dépassé de ${fmt(-t.remaining, t.metric)} ${t.unit}`)}
              {t.last_done_at ? ` · fait ${ago(t.last_done_at)}` : " · dernier entretien non daté"}
            </div>
            {t.coverage_note && <div className="faint small" style={{ color: "var(--warn)" }}>{t.coverage_note}</div>}
          </div>
          <Progress value={t.ratio} tone={t.state === "due" ? "err" : t.state === "soon" ? "warn" : t.state === "ok" ? "ok" : ""} />
          <div className="qactions">
            <button className="btn ghost icon sm" aria-label="Modifier" onClick={() => setForm(t)}><Icon name="edit" size={14} /></button>
            <button className="btn ghost icon sm" aria-label="Supprimer" onClick={() => setDeleting(t)}><Icon name="trash" size={14} /></button>
            <button className={`btn sm ${t.state === "due" ? "primary" : ""}`} onClick={() => setDoing(t)}><Icon name="check" size={14} />Effectué</button>
          </div>
        </div>
      ))}
      {form && <TaskForm task={form.id ? form : undefined} printerId={form.printer_id} printers={[printer]} onClose={() => { setForm(null); reload(); }} />}
      {doing && <DoneModal task={doing} onClose={() => { setDoing(null); reload(); }} />}
      {deleting && <Confirm title="Supprimer la tâche" danger confirmLabel="Supprimer" text={<>Supprimer le suivi « {deleting.name} » ? L'historique des entretiens déjà faits est conservé.</>}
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
  }, "Tâche enregistrée");
  return (
    <Modal title={task ? `Modifier « ${task.name} »` : "Nouvelle tâche d'entretien"} onClose={onClose} wide footer={<>
      <button className="btn" onClick={onClose}>Annuler</button>
      <button className="btn primary" disabled={busy || !f.name.trim() || !f.interval || f.interval <= 0} onClick={save}>Enregistrer</button>
    </>}>
      <div className="stack" style={{ gap: 14 }}>
        {!task && printers.length > 1 && <Field label="Imprimante"><select value={f.printer_id} onChange={(e) => set("printer_id", Number(e.target.value))}>{printers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>}
        {!task && templates.length > 0 && <div className="stack" style={{ gap: 6 }}>
          <span className="small muted">Suggestions ({printer?.kind === "resin" ? "résine" : "FDM"})</span>
          <div className="chips">{templates.map((t: any) => <button key={t.component} type="button" className={`chip ${f.component === t.component ? "active" : ""}`}
            onClick={() => { setF((o: any) => ({ ...o, name: t.name, component: t.component, metric: t.metric })); setHint(t.hint); }}>{t.name}</button>)}</div>
        </div>}
        <div className="form-grid">
          <Field label="Nom" full><input value={f.name} onChange={(e) => set("name", e.target.value)} placeholder="ex. Film FEP" /></Field>
          <Field label="Compteur" hint={f.metric === "hours" ? "Temps total d'impression enregistré (pas le temps d'exposition de l'écran)" : f.metric === "layers" ? "Compté pour les impressions suivies par une imprimante connectée qui annonce les couches" : f.metric === "prints" ? "Impressions terminées, réussies ou non" : "Temps calendaire"}>
            <select value={f.metric} onChange={(e) => set("metric", e.target.value)}>{Object.entries(meta?.metrics || { hours: { label: "Heures" } }).map(([k, v]: any) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
          <Field label={`Intervalle (${unit})`} hint="Selon la notice du fabricant ou votre expérience — PRINT OS ne fournit aucune durée de vie par défaut."><NumInput value={f.interval} min={0} onChange={(v) => set("interval", v)} placeholder="à saisir" /></Field>
          <Field label="Prévenir à (% de l'intervalle)"><NumInput value={f.warn_pct} min={1} onChange={(v) => set("warn_pct", v)} /></Field>
          <Field label={task ? `Recaler l'usage actuel (${unit})` : `Déjà utilisé depuis le dernier entretien (${unit})`} hint={task ? "Laisser vide pour conserver le compteur actuel" : "0 si l'entretien vient d'être fait"}>
            <NumInput value={f.used_since} min={0} onChange={(v) => set("used_since", v)} placeholder={task ? `actuel : ${fmt(task.used, task.metric)}` : "0"} /></Field>
          <Field label="Pièce de rechange en stock" hint="Décomptée de 1 quand vous marquez l'entretien effectué (si vous le demandez)">
            <select value={f.consumable_id || ""} onChange={(e) => set("consumable_id", e.target.value ? Number(e.target.value) : null)}><option value="">—</option>{consumables?.map((c: any) => <option key={c.id} value={c.id}>{c.name} ({n1(c.quantity)} {c.unit})</option>)}</select></Field>
          <Field label="Notes" full><textarea value={f.notes || ""} onChange={(e) => set("notes", e.target.value)} placeholder="Procédure, référence de la pièce…" /></Field>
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
    <Modal title={`Entretien effectué : ${task.name}`} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Annuler</button>
      <button className="btn primary" disabled={busy} onClick={() => run(async () => { await post(`/maintenance/tasks/${task.id}/done`, { notes: notes || null, cost, consume: !!part && consume }); onClose(); }, "Entretien enregistré")}><Icon name="check" />Enregistrer</button>
    </>}>
      <div className="stack">
        <div className="muted small">Le compteur repart de zéro ({fmt(task.used, task.metric)} {task.unit} depuis le précédent). L'entrée est ajoutée au journal de l'imprimante.</div>
        <Field label="Notes"><textarea value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="ex. film remplacé, tension réglée" /></Field>
        <Field label="Coût (optionnel)"><NumInput value={cost} min={0} onChange={setCost} /></Field>
        {part && <label className="check"><input type="checkbox" checked={consume} onChange={(e) => setConsume(e.target.checked)} />Retirer 1 « {part.name} » du stock ({n1(part.quantity)} {part.unit} disponible{part.quantity > 1 ? "s" : ""})</label>}
        {task.last_done_at && <div className="faint small">Précédent entretien le {date(task.last_done_at)}</div>}
      </div>
    </Modal>
  );
}
