import { useEffect, useMemo, useRef, useState } from "react";
import { del, get, post, put } from "../lib/api";
import { duration } from "../lib/format";
import { toast, useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, ErrorBox, Field, Loading, Modal, NumInput, Seg, useAsync, useNow } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { LaunchModal } from "./Queue";
import { SAFETY } from "./Send";
import { lang, locale, tr } from "../lib/i18n";

const DAYS = [tr("Lundi"), tr("Mardi"), tr("Mercredi"), tr("Jeudi"), tr("Vendredi"), tr("Samedi"), tr("Dimanche")];
const SOURCE: Record<string, string> = { user: tr("trancheur"), gcode: tr("lue dans le G-code"), history: tr("impressions précédentes") };
const KIND: Record<string, string> = { resin: tr("Résine"), fdm: "FDM" };
const AUTO: Record<string, { label: string; hint: string }> = {
  off: { label: tr("Lancement manuel"), hint: tr("Vous lancez chaque impression (le plan vous le rappelle).") },
  confirm: { label: tr("Plateau confirmé"), hint: tr("Vous confirmez que le plateau est vide et programmez la suivante (par ex. le soir) : elle démarre seule à l'heure prévue, la nuit si besoin, pour finir à votre retour.") },
  auto: { label: tr("Entièrement automatique"), hint: tr("Sans confirmation : seulement pour une machine qui dégage elle-même son plateau (éjecteur, tapis). Sinon, risque d'imprimer sur une pièce restée en place.") },
};

export function hm(ts: number) {
  return new Date(ts * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
}
export function dayLabel(ts: number) {
  const d = new Date(ts * 1000), t = new Date();
  const k = Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() - new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime()) / 86400000);
  if (k === 0) return tr("Aujourd'hui");
  if (k === 1) return tr("Demain");
  return d.toLocaleDateString(locale, { weekday: "long", day: "numeric", month: "long" });
}
export const when = (ts: number) => { const d = dayLabel(ts); return `${d === tr("Aujourd'hui") ? "" : (lang === "en" ? d : d.toLowerCase()) + " "}${hm(ts)}`; };
const hours = (s: number | null | undefined) => (s == null ? "—" : s < 60 ? "0" : duration(s));

export default function Plan() {
  const { data: plan, error, loading, reload } = useLoad(() => get("/planner/plan"));
  const { data: queue } = useLoad(() => get("/queue"));
  const { data: printers } = useLoad(() => get("/printers"));
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [applying, setApplying] = useState(false);
  const [pin, setPin] = useState(false);
  const [launch, setLaunch] = useState<{ item: any; printerId: number } | null>(null);
  const [program, setProgram] = useState<any>(null);
  const [autoFor, setAutoFor] = useState<any>(null);
  const setMode = async (p: any, mode: string) => {
    try { await put(`/planner/autostart/printers/${p.id}`, { mode }); reload(); } catch (err: any) { toast("error", tr("Action impossible"), err.message); }
  };
  const [span, setSpan] = useState<"24" | "48" | "168">("48");
  // a print dragged in the calendar is pinned there; the engine arranges the rest of the plan around it
  const pinJob = async (j: any, printerId: number, start: number) => {
    try { await post("/planner/pins", { item_id: j.item_id, printer_id: printerId, start_at: start, pin_id: j.pin_id || null }); reload(); }
    catch (err: any) { toast("error", tr("Déplacement impossible"), err.message); throw err; }
  };
  const unpin = async (pinId: string | null) => {
    try { await del(pinId ? `/planner/pins/${pinId}` : "/planner/pins"); reload(); toast("success", pinId ? tr("Rendue au plan automatique") : tr("Toutes les impressions sont rendues au plan automatique")); }
    catch (err: any) { toast("error", tr("Action impossible"), err.message); }
  };
  useEffect(() => { const h = setInterval(reload, 120000); return () => clearInterval(h); }, [reload]);
  if (loading && !plan) return <Loading />;
  if (!plan) return <ErrorBox error={error} />;
  const open = settingsOpen || !plan.configured;
  const pname = (id: number) => plan.printers.find((p: any) => p.id === id)?.name || `#${id}`;
  const queuedItem = (id: number) => (queue || []).find((i: any) => i.id === id && i.status === "queued");

  return (
    <>
      <div className="page-head"><h1>{tr("Plan de l'atelier")}</h1><span className="spacer" />
        {plan.configured && <button className="btn" onClick={() => setSettingsOpen(!settingsOpen)}><Icon name="settings" />{settingsOpen ? tr("Masquer les réglages") : tr("Horaires et réglages")}</button>}
        {plan.jobs.length > 0 && <button className="btn primary" onClick={() => setApplying(true)}><Icon name="queue" />{tr("Appliquer à la file")}</button>}
      </div>
      <ErrorBox error={error} />
      <div className="callout small" style={{ marginBottom: 16 }}>
        {tr("PRINT OS propose quand lancer chaque impression pour que vous lanciez et récupériez les pièces pendant vos heures de présence.")}{" "}
        <strong>{plan.printers.some((p: any) => p.autostart && p.autostart !== "off") ? tr("Lancement automatique activé sur : {0}.", { 0: plan.printers.filter((p: any) => p.autostart && p.autostart !== "off").map((p: any) => p.name).join(", ") }) : tr("Rien n'est lancé automatiquement.")}</strong>{" "}
        {tr("Le plan dépend des durées estimées et des horaires saisis.")}
      </div>
      {open && <PlannerSettingsCard onSaved={() => { reload(); setSettingsOpen(false); }} />}
      {plan.configured && <>
        {plan.warnings.length > 0 && <div className="callout warn small" style={{ marginBottom: 16 }}>{plan.warnings.map((w: string) => <div key={w}>{w}</div>)}</div>}
        <div className="grid cols-3" style={{ marginBottom: 16 }}>
          <NextCard plan={plan} pname={pname} queuedItem={queuedItem} onLaunch={(item, printerId) => setLaunch({ item, printerId })} onProgram={setProgram} />
          <CompareCard plan={plan} />
        </div>
        <Card title={tr("Calendrier")} actions={<Seg value={span} onChange={setSpan} items={[["24", "24 h"], ["48", "48 h"], ["168", tr("7 jours")]]} />} pad={false}>
          {plan.jobs.length > 0 && <div className="faint small row" style={{ gap: 6, padding: "10px 14px 0" }}><Icon name="pin" size={13} />
            {tr("Glissez une impression pour changer son heure ou sa machine : elle reste où vous la posez et le reste du plan s'organise autour. Double-cliquez sur une impression épinglée pour la rendre au plan automatique.")}</div>}
          <Timeline plan={plan} hoursSpan={Number(span)} onPin={pinJob} onUnpin={(j) => unpin(j.pin_id)} />
        </Card>
        <div className="grid cols-3" style={{ marginTop: 16 }}>
          <Card title={tr("Vos interventions")} className="span-2" pad={false}>
            <Agenda plan={plan} queuedItem={queuedItem} onLaunch={(item, printerId) => setLaunch({ item, printerId })} onProgram={setProgram} />
          </Card>
          <div className="stack" style={{ gap: 16 }}>
            <Card title={tr("Machines")}>
              <div className="stack" style={{ gap: 8 }}>{plan.printers.map((p: any) => (
                <div key={p.id} className="small">
                  <div className="row between"><strong>{p.name}</strong><span className="faint">{KIND[p.kind]}</span></div>
                  <div className="muted">{p.current ? tr("{0} · fin vers {1}{2}", { 0: p.current.name, 1: when(p.current.end), 2: p.current.estimated ? " (estimation)" : "" }) : tr("Libre")}</div>
                  {plan.factors[p.id]?.samples >= 3 && <div className="faint">{tr("Durées corrigées ×{0} d'après {1} impressions", { 0: plan.factors[p.id].factor.toLocaleString(locale), 1: plan.factors[p.id].samples })}</div>}
                  {p.warning && <div style={{ color: "var(--warn)" }}>{p.warning}</div>}
                  <label className="row small" style={{ gap: 6, marginTop: 4 }} title={AUTO[p.autostart || "off"].hint}>
                    <span className="faint">{tr("Lancement")}</span>
                    <select value={p.autostart || "off"} style={{ flex: 1 }} onChange={(e) => (e.target.value === "auto" ? setAutoFor(p) : setMode(p, e.target.value))}>{Object.entries(AUTO).map(([k, a]) => <option key={k} value={k}>{a.label}</option>)}</select>
                  </label>
                </div>))}</div>
            </Card>
            {plan.pins?.length > 0 && <Card title={tr("Placées à la main")} actions={plan.pins.length > 1 && <button className="btn ghost sm" onClick={() => unpin(null)}>{tr("Tout libérer")}</button>}>
              <div className="stack" style={{ gap: 8 }}>{plan.pins.map((pn: any) => {
                const j = plan.jobs.find((x: any) => x.pin_id === pn.id);
                return (
                  <div key={pn.id} className="row small" style={{ gap: 8 }}>
                    <Icon name="pin" size={14} />
                    <span style={{ flex: 1, minWidth: 0 }}><strong>{when(j?.start ?? pn.start_at)}</strong> · {pn.name}<div className="faint">{pn.printer_name}</div>
                      {j?.pin_warning && <div style={{ color: "var(--warn)" }}>{j.pin_warning}</div>}</span>
                    <button className="btn ghost sm" title={tr("Rendre au plan automatique")} onClick={() => unpin(pn.id)}>{tr("Libérer")}</button>
                  </div>);
              })}</div>
            </Card>}
            {plan.programmed?.length > 0 && <Card title={tr("Lancements programmés")}>
              <div className="stack" style={{ gap: 8 }}>{plan.programmed.map((e: any) => (
                <div key={e.id} className="row small" style={{ gap: 8 }}>
                  <Icon name="timer" size={14} />
                  <span style={{ flex: 1, minWidth: 0 }}><strong>{when(e.start_at)}</strong> · {e.item_name}<div className="faint">{e.printer_name} · {AUTO[e.mode]?.label}</div></span>
                  <button className="btn ghost sm" onClick={async () => { await del(`/planner/autostart/${e.id}`); reload(); }}>{tr("Annuler")}</button>
                </div>))}</div>
            </Card>}
            {plan.unplanned.length > 0 && <Card title={tr("Non planifié")}>
              <div className="stack" style={{ gap: 6 }}>{plan.unplanned.map((u: any, k: number) => (
                <div key={k} className="small"><a href="#/queue">{u.name}</a><div className="faint">{u.reason}</div></div>))}</div>
            </Card>}
          </div>
        </div>
        {plan.jobs.length > 0 && <div style={{ marginTop: 16 }}><Card title={tr("Détail du plan")} pad={false}>
          <div className="table-wrap"><table className="table">
            <thead><tr><th>{tr("Impression")}</th><th>{tr("Machine")}</th><th>{tr("Lancer")}</th><th>{tr("Fin")}</th><th>{tr("Attente de la pièce")}</th><th>{tr("Durée")}</th></tr></thead>
            <tbody>{plan.jobs.map((j: any) => (
              <tr key={j.key}>
                <td>{j.pin_id && <span title={tr("Placée à la main")} style={{ marginRight: 4, verticalAlign: "-2px", display: "inline-flex" }}><Icon name="pin" size={13} /></span>}{j.name}{j.urgent && <> <Badge tone="warn">{tr("Urgent")}</Badge></>}{j.late_s > 0 && <> <Badge tone="err">{tr("En retard {0}", { 0: duration(j.late_s) })}</Badge></>}</td>
                <td>{pname(j.printer_id)}</td>
                <td className="nowrap">{when(j.start)}{j.idle_s > 600 && <div className="faint small">{tr("attente volontaire {0}", { 0: duration(j.idle_s) })}</div>}</td>
                <td className="nowrap">{when(j.end)}</td>
                <td className="nowrap">{j.wait_s == null ? "—" : j.wait_s < 60 ? <span style={{ color: "var(--ok)" }}>{tr("aucune")}</span> : hours(j.wait_s)}</td>
                <td className="nowrap">{duration(j.duration_s)}<div className="faint small">{SOURCE[j.source] || j.source}{Math.abs(j.duration_s - j.raw_duration_s) > 30 ? tr(", corrigée") : ""}</div></td>
              </tr>))}</tbody>
          </table></div>
        </Card></div>}
      </>}
      {applying && <Confirm title={tr("Appliquer le plan à la file")} confirmLabel={tr("Appliquer")}
        text={<div className="stack"><span>{tr("La file d'attente est remise dans l'ordre des lancements prévus. Les notifications « machine libre » suivront cet ordre.")}</span>
          <label className="check"><input type="checkbox" checked={pin} onChange={(e) => setPin(e.target.checked)} />{tr("Fixer aussi la machine choisie (pour les pièces « toute imprimante résine / FDM »)")}</label></div>}
        onConfirm={async () => { await post("/planner/apply", { assign_printers: pin }); reload(); }} onClose={() => setApplying(false)} />}
      {autoFor && <Confirm title={tr("Lancement entièrement automatique")} danger confirmLabel={tr("Activer")}
        text={<div className="stack" style={{ gap: 8 }}><span>{tr("« {0} » lancera la prochaine impression prévue sans aucune confirmation, dès qu'elle est libre et à l'heure du plan.", { 0: autoFor.name })}</span>
          <strong>{tr("À n'activer que si cette machine dégage elle-même son plateau (éjecteur, tapis). Sinon, elle imprimera sur la pièce précédente.")}</strong></div>}
        onConfirm={() => setMode(autoFor, "auto")} onClose={() => setAutoFor(null)} />}
      {program && <ProgramModal action={program} printer={plan.printers.find((p: any) => p.id === program.printer_id)} item={queuedItem(program.item_id)} onClose={() => { setProgram(null); reload(); }} />}
      {launch && printers && <LaunchModal item={launch.item} printers={printers} printerId={launch.printerId} onClose={() => { setLaunch(null); reload(); }} />}
    </>
  );
}

function NextCard({ plan, pname, queuedItem, onLaunch, onProgram }: { plan: any; pname: (id: number) => string; queuedItem: (id: number) => any; onLaunch: (item: any, pid: number) => void; onProgram: (a: any) => void }) {
  const now = useNow(30000);
  const next = plan.actions.find((a: any) => (a.until ?? a.at) >= now - 1800);
  const item = next?.kind === "launch" ? queuedItem(next.item_id) : null;
  const nowSoon = next && next.at <= now + 900;
  return (
    <Card title={tr("Prochaine intervention")}>
      {!next ? <Empty icon="check" title={tr("Rien à faire")} text={plan.jobs.length ? undefined : tr("La file d'attente est vide ou rien n'est planifiable.")} /> : (
        <div className="stack">
          <div style={{ fontSize: 26, fontWeight: 600 }}>{nowSoon ? tr("Maintenant") : when(next.at)}</div>
          <div>{next.text}</div>
          {next.kind === "launch" && next.until && <div className="faint small">{tr("Préparation à partir de {0}, lancement à {1} sur {2}", { 0: hm(next.at), 1: hm(next.until), 2: pname(next.printer_id) })}</div>}
          {item && nowSoon && <button className="btn primary" onClick={() => onLaunch(item, next.printer_id)}><Icon name="play" />{tr("Lancer…")}</button>}
          {canProgram(plan, next) && queuedItem(next.item_id) && next.at <= now + 900 && <button className={next.kind === "arm" ? "btn primary" : "btn"} onClick={() => onProgram(next)}><Icon name="timer" />{tr("Programmer…")}</button>}
          {next.kind === "arm" && next.until && <div className="faint small">{tr("À programmer avant {0}", { 0: when(next.until) })}</div>}
          {!plan.present_now && plan.next_presence && <div className="faint small">{tr("Vous êtes absent selon vos horaires ; retour prévu {0}.", { 0: when(plan.next_presence) })}</div>}
        </div>)}
    </Card>
  );
}

function CompareCard({ plan }: { plan: any }) {
  const a = plan.metrics, b = plan.baseline;
  if (!a || !b) return <Card title={tr("Comparaison")} className="span-2"><div className="faint small">{tr("Ajoutez des impressions avec une durée dans la file pour voir le plan.")}</div></Card>;
  const rows: [string, (m: any) => any, (m: any) => number, boolean?][] = [
    [tr("Pièces finies pendant votre absence"), (m) => m.ends_while_away, (m) => m.ends_while_away],
    [tr("Attente totale des pièces finies"), (m) => hours(m.wait_h * 3600), (m) => m.wait_h],
    [tr("Attente la plus longue"), (m) => hours(m.max_wait_h * 3600), (m) => m.max_wait_h],
    [tr("Au-delà de l'attente acceptée"), (m) => m.over_max_wait, (m) => m.over_max_wait],
    [tr("Impressions en retard"), (m) => m.late, (m) => m.late],
    [tr("Planifiées dans l'horizon"), (m) => m.planned, (m) => -m.planned],
    [tr("Tout fini"), (m) => (m.all_done_at ? when(m.all_done_at) : "—"), (m) => m.all_done_at || 0],
    [tr("Machines à l'arrêt (cumul)"), (m) => hours(m.idle_h * 3600), (m) => m.idle_h, true],
  ];
  if (a.energy_cost != null || b.energy_cost != null) rows.push([tr("Électricité estimée"), (m) => (m.energy_cost == null ? "—" : `${m.energy_cost.toLocaleString(locale, { minimumFractionDigits: 2 })} €`), (m) => m.energy_cost ?? 0]);
  return (
    <Card title={tr("Avec le plan / dans l'ordre de la file")} className="span-2" pad={false}>
      <div className="table-wrap"><table className="table">
        <thead><tr><th></th><th>{tr("Plan proposé")}</th><th>{tr("Ordre de la file")}</th></tr></thead>
        <tbody>{rows.map(([label, show, val, neutral]) => {
          const better = val(a) < val(b) - 1e-6, worse = val(a) > val(b) + 1e-6;
          return <tr key={label}><td className="small">{label}</td>
            <td style={{ fontWeight: better ? 600 : undefined, color: neutral ? undefined : better ? "var(--ok)" : worse ? "var(--warn)" : undefined }}>{show(a)}</td>
            <td className="muted">{show(b)}</td></tr>;
        })}</tbody>
      </table></div>
      <div className="faint small" style={{ padding: "8px 14px 12px" }}>{tr("« Ordre de la file » : chaque pièce lancée dès que possible, dans l'ordre actuel. Le plan peut laisser une machine à l'arrêt exprès pour qu'une pièce ne finisse pas la nuit.")}</div>
    </Card>
  );
}

function Agenda({ plan, queuedItem, onLaunch, onProgram }: { plan: any; queuedItem: (id: number) => any; onLaunch: (item: any, pid: number) => void; onProgram: (a: any) => void }) {
  const now = useNow(30000);
  const acts = plan.actions.filter((a: any) => (a.until ?? a.at) >= now - 1800).slice(0, 40);
  if (!acts.length) return <Empty icon="check" title={tr("Aucune intervention prévue")} />;
  const groups: [string, any[]][] = [];
  for (const a of acts) {
    const d = dayLabel(a.at);
    if (!groups.length || groups[groups.length - 1][0] !== d) groups.push([d, []]);
    groups[groups.length - 1][1].push(a);
  }
  return <>{groups.map(([d, list]) => (
    <div key={d}>
      <div className="small faint" style={{ padding: "10px 14px 4px", textTransform: "capitalize" }}>{d}</div>
      {list.map((a: any, k: number) => {
        const item = a.kind === "launch" ? queuedItem(a.item_id) : null;
        return (
          <div key={k} className="list-item">
            <span className="nowrap" style={{ width: 52, fontWeight: 600 }}>{hm(a.at)}</span>
            <Icon name={a.kind === "launch" ? "play" : a.kind === "arm" ? "timer" : a.kind === "auto" ? "zap" : "box"} size={16} />
            <span style={{ flex: 1, minWidth: 0 }}>{a.text}</span>
            {item && a.at <= now + 900 && <button className="btn sm" onClick={() => onLaunch(item, a.printer_id)}>{tr("Lancer…")}</button>}
            {canProgram(plan, a) && queuedItem(a.item_id) && a.at <= now + 900 && <button className="btn sm" onClick={() => onProgram(a)}>{tr("Programmer…")}</button>}
          </div>);
      })}
    </div>))}</>;
}

/** A launch the user can program instead of starting it by hand (printer in plate confirmed mode). */
const canProgram = (plan: any, a: any) => a.kind === "arm" || (a.kind === "launch" && plan.printers.find((p: any) => p.id === a.printer_id)?.autostart === "confirm");

/** Plate confirmed: the user checks the plate now and the print starts on its own at the planned time. */
function ProgramModal({ action, printer, item, onClose }: { action: any; printer: any; item: any; onClose: () => void }) {
  const [ok, setOk] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const local = (ts: number) => { const d = new Date(ts * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
  const [at, setAt] = useState(local(action.start));
  const startTs = new Date(at).getTime() / 1000;
  const submit = async () => {
    setBusy(true); setErr(null);
    try {
      await post("/planner/autostart", { printer_id: action.printer_id, item_id: action.item_id, start_at: startTs, plate_confirmed: ok });
      toast("success", tr("Lancement programmé"), tr("« {0} » démarrera seul {1} sur {2}.", { 0: item?.name || action.part, 1: when(startTs), 2: printer?.name }));
      onClose();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  };
  return (
    <Modal title={tr("Programmer le lancement")} onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>{tr("Annuler")}</button>
      <button className="btn primary" disabled={busy || !ok || !(startTs > 0)} onClick={submit}><Icon name="timer" />{tr("Programmer")}</button></>}>
      <div className="stack" style={{ gap: 12 }}>
        <div><strong>{item?.name || action.part}</strong> · {printer?.name}</div>
        <Field label={tr("Démarrage automatique")} hint={tr("Heure proposée par le plan : {0}, fin vers {1}.", { 0: when(action.start), 1: when(action.end) })}>
          <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></Field>
        <div className="callout warn small">{SAFETY[printer?.kind] || SAFETY.fdm}</div>
        <label className="check"><input type="checkbox" checked={ok} onChange={(e) => setOk(e.target.checked)} />{tr("Le plateau est vide et la machine est prête : je confirme pour cette impression.")}</label>
        <div className="faint small">{tr("Vous recevrez une notification 2 minutes avant le démarrage pour pouvoir annuler. Le lancement est abandonné si une autre impression a lieu entre-temps, si la machine n'est pas libre ou si PRINT OS est fermé à l'heure prévue.")}</div>
        <ErrorBox error={err} />
      </div>
    </Modal>
  );
}

type Drag = { key: string; x0: number; y0: number; moved: boolean; start: number; pid: number; ok: boolean };
const SNAP = 900;   // a dragged print snaps to the quarter hour

function Timeline({ plan, hoursSpan, onPin, onUnpin }: { plan: any; hoursSpan: number; onPin: (j: any, printerId: number, start: number) => Promise<void>; onUnpin: (j: any) => void }) {
  const now = useNow(60000);
  const tracks = useRef<Record<number, HTMLDivElement | null>>({});
  const [drag, setDrag] = useState<Drag | null>(null);
  const [pending, setPending] = useState<{ key: string; pid: number; start: number } | null>(null);
  useEffect(() => setPending(null), [plan]);   // the new plan has arrived
  const durOn = (j: any, pid: number) => (pid === j.printer_id ? j.duration_s : j.raw_duration_s * (plan.factors[pid]?.factor ?? 1));
  const t0 = Math.floor(now / 3600) * 3600 - 3600, t1 = t0 + hoursSpan * 3600;
  const x = (t: number) => `${((Math.min(Math.max(t, t0), t1) - t0) / (t1 - t0)) * 100}%`;
  const w = (a: number, b: number) => `${((Math.min(b, t1) - Math.max(a, t0)) / (t1 - t0)) * 100}%`;
  const vis = (a: number, b: number) => b > t0 && a < t1;
  const step = hoursSpan <= 24 ? 2 : hoursSpan <= 48 ? 3 : 12;
  const ticks = useMemo(() => {
    const out: number[] = [];
    for (let t = t0; t <= t1; t += 3600) if (new Date(t * 1000).getHours() % step === 0) out.push(t);
    return out;
  }, [t0, t1, step]);
  const absent: [number, number][] = [];
  let c = Math.max(t0, now);
  for (const [a, b] of plan.presence as [number, number][]) { if (a > c) absent.push([c, a]); c = Math.max(c, b); }
  if (c < t1) absent.push([c, t1]);
  const minW = hoursSpan <= 24 ? 760 : hoursSpan <= 48 ? 1080 : 1500;
  const LABEL = 130;
  const hatch = "repeating-linear-gradient(135deg, var(--surface-2) 0 6px, var(--surface-3) 6px 8px)";
  const moving = drag?.moved ? plan.jobs.find((j: any) => j.key === drag.key) : null;

  const dragProps = (j: any) => ({
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0 || pending) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      setDrag({ key: j.key, x0: e.clientX, y0: e.clientY, moved: false, start: j.start, pid: j.printer_id, ok: true });
    },
    onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => {
      if (!drag || drag.key !== j.key) return;
      const dx = e.clientX - drag.x0, dy = e.clientY - drag.y0;
      if (!drag.moved && Math.hypot(dx, dy) < 5) return;   // a click, not a drag
      const track = tracks.current[j.printer_id]?.getBoundingClientRect();
      if (!track) return;
      const earliest = Math.ceil(now / SNAP) * SNAP;
      const start = Math.min(Math.max(Math.round((j.start + (dx / track.width) * (t1 - t0)) / SNAP) * SNAP, earliest), plan.horizon_end);
      let pid = drag.pid;
      for (const p of plan.printers) {
        const r = tracks.current[p.id]?.getBoundingClientRect();
        if (r && e.clientY >= r.top && e.clientY < r.bottom) pid = p.id;
      }
      setDrag({ ...drag, moved: true, start, pid, ok: (j.printers || [j.printer_id]).includes(pid) });
    },
    onPointerUp: () => {
      const d = drag;
      setDrag(null);
      if (!d || d.key !== j.key || !d.moved) return;
      if (!d.ok) { toast("error", tr("Cette impression ne peut pas aller sur cette machine"), tr("Autre technologie, ou pièce réservée à une machine dans la file.")); return; }
      if (d.pid === j.printer_id && Math.abs(d.start - j.start) < SNAP / 2) return;
      setPending({ key: j.key, pid: d.pid, start: d.start });
      onPin(j, d.pid, d.start).catch(() => setPending(null));
    },
    onPointerCancel: () => setDrag(null),
    onDoubleClick: () => { if (j.pin_id) onUnpin(j); },
  });
  const ghost = (j: any, pid: number, start: number, ok: boolean, waiting: boolean) => (
    <div style={{ position: "absolute", left: x(start), width: w(start, start + durOn(j, pid)), top: 4, bottom: 4, zIndex: 3, minWidth: 6,
      border: `2px dashed ${ok ? "var(--accent)" : "var(--err)"}`, background: ok ? "var(--accent-soft)" : "var(--err-soft)", borderRadius: 6,
      pointerEvents: "none", boxShadow: "var(--shadow)" }}>
      {/* readable whatever the print's length: where it would go */}
      <div className="small row" style={{ position: "absolute", left: 0, bottom: "calc(100% + 4px)", gap: 6, whiteSpace: "nowrap", padding: "2px 8px", borderRadius: 6,
        background: ok ? "var(--accent)" : "var(--err)", color: "#fff", boxShadow: "var(--shadow)" }}>
        {waiting ? <><span className="spinner" />{tr("Recalcul du plan…")}</>
          : ok ? <><strong>{when(start)}</strong>{tr("{0} · fin {1}", { 0: plan.printers.find((p: any) => p.id === pid)?.name ?? "", 1: when(start + durOn(j, pid)) })}</>
          : tr("Pas sur cette machine")}
      </div>
    </div>);
  return (
    <div style={{ overflowX: "auto" }}>
      <div style={{ minWidth: minW, position: "relative", padding: "6px 0 10px" }}>
        <div style={{ display: "flex", height: 28 }}>
          <div style={{ width: LABEL, flex: "none" }} />
          <div style={{ position: "relative", flex: 1 }}>
            {plan.offpeak.filter(([a, b]: number[]) => vis(a, b)).map(([a, b]: number[], k: number) =>
              <div key={k} title={tr("Heures creuses")} style={{ position: "absolute", left: x(a), width: w(a, b), top: 0, height: 4, background: "var(--info)", opacity: 0.45, borderRadius: 2 }} />)}
            {ticks.map((t) => { const d = new Date(t * 1000); return (
              <div key={t} className="small faint" style={{ position: "absolute", left: x(t), top: 6, transform: "translateX(-50%)", whiteSpace: "nowrap" }}>
                {d.getHours() === 0 ? <strong>{d.toLocaleDateString(locale, { weekday: "short", day: "numeric" })}</strong> : `${d.getHours()} h`}
              </div>); })}
          </div>
        </div>
        {plan.printers.map((p: any) => {
          const jobs = plan.jobs.filter((j: any) => j.printer_id === p.id && vis(j.prep, j.back ?? j.end));
          return (
            <div key={p.id} style={{ display: "flex", height: 46, borderTop: "1px solid var(--border)" }}>
              <div className="small truncate" style={{ width: LABEL, flex: "none", padding: "6px 10px", position: "sticky", left: 0, background: "var(--surface)", zIndex: 2 }}>
                <strong>{p.name}</strong><div className="faint">{KIND[p.kind]}</div>
              </div>
              <div ref={(el) => { tracks.current[p.id] = el; }} style={{ position: "relative", flex: 1, opacity: moving && !(moving.printers || []).includes(p.id) ? 0.45 : 1 }}>
                {absent.filter(([a, b]) => vis(a, b)).map(([a, b], k) => <div key={k} style={{ position: "absolute", left: x(a), width: w(a, b), top: 0, bottom: 0, background: hatch }} />)}
                {ticks.map((t) => <div key={t} style={{ position: "absolute", left: x(t), top: 0, bottom: 0, borderLeft: "1px dashed var(--border)" }} />)}
                {p.current && vis(now, p.current.end) && <Block left={x(now)} width={w(now, p.current.end)} tone="current" title={tr("{0} — fin vers {1}", { 0: p.current.name, 1: when(p.current.end) })} label={p.current.name} />}
                {jobs.map((j: any) => {
                  const over = j.wait_s != null && j.wait_s > (plan.settings.max_wait_h[p.kind] ?? 12) * 3600;
                  return <div key={j.key}>
                    <div title={tr("Préparation")} style={{ position: "absolute", left: x(j.prep), width: w(j.prep, j.start), top: 12, bottom: 12, background: "var(--border-strong)", borderRadius: 3 }} />
                    <Block left={x(j.start)} width={w(j.start, j.end)} tone={j.late_s > 0 ? "err" : j.urgent ? "warn" : "plan"} pinned={!!j.pin_id} warn={!!j.pin_warning}
                      faded={(drag?.moved && drag.key === j.key) || pending?.key === j.key} drag={dragProps(j)}
                      title={tr("{0}\nLancer {1} · fin {2}\nDurée {3} ({4}){5}", { 0: j.name, 1: when(j.start), 2: when(j.end), 3: duration(j.duration_s), 4: SOURCE[j.source] || j.source, 5: j.wait_s ? tr("\nAttente de la pièce : {0}", { 0: duration(j.wait_s) }) : "" })
                        + (j.pin_id ? "\n" + tr("Placée à la main (double-clic : rendre au plan automatique)") + (j.pin_warning ? "\n⚠ " + j.pin_warning : "") : "\n" + tr("Glisser pour déplacer"))} label={j.name} />
                    {j.wait_s > 60 && j.back && vis(j.end, j.back) && <div title={tr("La pièce attend {0}", { 0: duration(j.wait_s) })} style={{ position: "absolute", left: x(j.end), width: w(j.end, j.back), top: 30, height: 5, background: over ? "var(--err)" : "var(--warn)", opacity: 0.7, borderRadius: 2 }} />}
                  </div>;
                })}
                <div style={{ position: "absolute", left: x(now), top: 0, bottom: 0, borderLeft: "2px solid var(--err)", zIndex: 1 }} />
                {moving && drag && drag.pid === p.id && ghost(moving, p.id, drag.start, drag.ok, false)}
                {pending && pending.pid === p.id && (() => { const j = plan.jobs.find((x: any) => x.key === pending.key); return j ? ghost(j, p.id, pending.start, true, true) : null; })()}
              </div>
            </div>);
        })}
        <div className="row small faint" style={{ gap: 14, padding: "10px 12px 0", flexWrap: "wrap" }}>
          <span className="legend"><i style={{ background: hatch }} />{tr("Absent")}</span>
          <span className="legend"><i style={{ background: "var(--accent)" }} />{tr("Impression prévue")}</span>
          <span className="legend"><i style={{ background: "var(--border-strong)" }} />{tr("Préparation")}</span>
          <span className="legend"><i style={{ background: "var(--warn)" }} />{tr("Pièce qui attend")}</span>
          {plan.offpeak.length > 0 && <span className="legend"><i style={{ background: "var(--info)", opacity: 0.45 }} />{tr("Heures creuses")}</span>}
          <span className="legend"><i style={{ background: "var(--err)" }} />{tr("Maintenant")}</span>
        </div>
      </div>
    </div>
  );
}

function Block({ left, width, tone, title, label, pinned, warn, faded, drag }: { left: string; width: string; tone: string; title: string; label: string; pinned?: boolean; warn?: boolean; faded?: boolean; drag?: React.HTMLAttributes<HTMLDivElement> }) {
  const bg: Record<string, [string, string]> = {
    plan: ["var(--accent-soft)", "var(--accent)"], warn: ["var(--warn-soft)", "var(--warn)"], err: ["var(--err-soft)", "var(--err)"],
    current: ["repeating-linear-gradient(135deg, var(--accent-soft) 0 8px, var(--surface) 8px 12px)", "var(--accent)"],
  };
  const [b, c] = bg[tone];
  return (
    <div title={title} className="small truncate" {...drag}
      style={{ position: "absolute", left, width, top: 6, bottom: 6, background: b, border: `${pinned ? 2 : 1}px solid ${warn ? "var(--warn)" : c}`, borderRadius: 5,
        padding: pinned ? "3px 5px" : "4px 6px", color: "var(--text)", zIndex: 1, minWidth: 3, opacity: faded ? 0.35 : 1,
        cursor: drag ? "grab" : undefined, touchAction: drag ? "none" : undefined, userSelect: "none" }}>
      {pinned && <span style={{ display: "inline-flex", verticalAlign: "-2px", marginRight: 3 }}><Icon name="pin" size={12} /></span>}{label}
    </div>);
}

// ------------------------------------------------------------------ settings

function blankWeek(): Record<string, { start: string; end: string }[]> {
  return Object.fromEntries([0, 1, 2, 3, 4, 5, 6].map((d) => [String(d), []]));
}

export function PlannerSettingsCard({ onSaved }: { onSaved: () => void }) {
  const { data } = useLoad(() => get("/planner/settings"), [], false);
  const [f, setF] = useState<any>(null);
  const { busy, run } = useAsync();
  useEffect(() => { if (data) setF({ ...data, presence: { ...blankWeek(), ...data.presence } }); }, [data]);
  if (!f) return null;
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const setDay = (d: number, wins: any[]) => setF((o: any) => ({ ...o, presence: { ...o.presence, [String(d)]: wins } }));
  const preset = (days: number[], start: string, end: string) => setF((o: any) => ({ ...o, presence: Object.fromEntries([0, 1, 2, 3, 4, 5, 6].map((d) => [String(d), days.includes(d) ? [{ start, end }] : []])) }));
  const hasAny = Object.values(f.presence).some((w: any) => w.length);
  return (
    <Card title={tr("Vos horaires et réglages")} className="" >
      <div className="stack" style={{ gap: 18 }}>
        <div className="stack">
          <div className="row between wrap"><strong>{tr("Quand êtes-vous à l'atelier ?")}</strong>
            <div className="row wrap" style={{ gap: 6 }}>
              <button className="btn sm" onClick={() => preset([0, 1, 2, 3, 4], "08:00", "19:00")}>{tr("Lun–ven 8 h–19 h")}</button>
              <button className="btn sm" onClick={() => preset([0, 1, 2, 3, 4, 5, 6], "08:00", "22:00")}>{tr("Tous les jours 8 h–22 h")}</button>
              <button className="btn sm ghost" onClick={() => set("presence", blankWeek())}>{tr("Tout effacer")}</button>
            </div></div>
          <div className="faint small">{tr("Les lancements et le retrait des pièces sont prévus dans ces plages. Une plage qui finit avant de commencer passe minuit (ex. 20:00 → 01:00).")}</div>
          {DAYS.map((name, d) => {
            const wins = f.presence[String(d)] || [];
            return (
              <div key={d} className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                <span style={{ width: 90 }} className="small">{name}</span>
                {wins.length === 0 && <span className="faint small" style={{ minWidth: 70 }}>{tr("absent")}</span>}
                {wins.map((w: any, k: number) => (
                  <span key={k} className="row" style={{ gap: 4 }}>
                    <input type="time" value={w.start} onChange={(e) => setDay(d, wins.map((x: any, i: number) => (i === k ? { ...x, start: e.target.value } : x)))} style={{ width: 132 }} />
                    <span className="faint">→</span>
                    <input type="time" value={w.end === "24:00" ? "00:00" : w.end} onChange={(e) => setDay(d, wins.map((x: any, i: number) => (i === k ? { ...x, end: e.target.value } : x)))} style={{ width: 132 }} />
                    <button className="btn ghost sm" title={tr("Retirer")} onClick={() => setDay(d, wins.filter((_: any, i: number) => i !== k))}><Icon name="x" size={13} /></button>
                  </span>))}
                {wins.length < 4 && <button className="btn ghost sm" onClick={() => setDay(d, [...wins, wins.length ? { start: "14:00", end: "19:00" } : { start: "08:00", end: "19:00" }])}><Icon name="plus" size={13} />{tr("Plage")}</button>}
                {d > 0 && <button className="btn ghost sm" title={tr("Copier le jour précédent")} onClick={() => setDay(d, [...(f.presence[String(d - 1)] || [])])}>{tr("= veille")}</button>}
              </div>);
          })}
        </div>

        <div className="stack">
          <strong>{tr("Absences")}</strong>
          {f.absences.map((a: any, k: number) => (
            <div key={k} className="row wrap" style={{ gap: 6 }}>
              <input type="date" value={a.start} onChange={(e) => set("absences", f.absences.map((x: any, i: number) => (i === k ? { ...x, start: e.target.value, end: x.end < e.target.value ? e.target.value : x.end } : x)))} />
              <span className="faint">au</span>
              <input type="date" value={a.end} min={a.start} onChange={(e) => set("absences", f.absences.map((x: any, i: number) => (i === k ? { ...x, end: e.target.value } : x)))} />
              <input placeholder={tr("Motif (facultatif)")} value={a.label || ""} onChange={(e) => set("absences", f.absences.map((x: any, i: number) => (i === k ? { ...x, label: e.target.value || null } : x)))} style={{ flex: 1, minWidth: 140 }} />
              <button className="btn ghost sm" onClick={() => set("absences", f.absences.filter((_: any, i: number) => i !== k))}><Icon name="trash" size={13} /></button>
            </div>))}
          <div><button className="btn sm" onClick={() => { const t = new Date().toISOString().slice(0, 10); set("absences", [...f.absences, { start: t, end: t, label: null }]); }}><Icon name="plus" size={13} />{tr("Ajouter une absence")}</button></div>
        </div>

        <div className="form-grid">
          <Field label={tr("Préparation résine (min)")} hint={tr("Retirer la pièce, nettoyer, lancer")}><NumInput value={f.handling_min.resin} onChange={(v) => set("handling_min", { ...f.handling_min, resin: Math.max(0, v ?? 15) })} /></Field>
          <Field label={tr("Préparation FDM (min)")}><NumInput value={f.handling_min.fdm} onChange={(v) => set("handling_min", { ...f.handling_min, fdm: Math.max(0, v ?? 10) })} /></Field>
          <Field label={tr("Égouttage résine (min)")} hint={tr("La pièce reste sur la machine pour s'égoutter avant d'être retirée ; 0 = aucun")}><NumInput value={f.drip_min?.resin ?? 60} onChange={(v) => set("drip_min", { fdm: 0, ...f.drip_min, resin: Math.max(0, v ?? 60) })} /></Field>
          <Field label={tr("Attente acceptée résine (h)")} hint={tr("Pièce finie qui attend sur le plateau")}><NumInput value={f.max_wait_h.resin} onChange={(v) => set("max_wait_h", { ...f.max_wait_h, resin: Math.max(0, v ?? 2) })} /></Field>
          <Field label={tr("Attente acceptée FDM (h)")}><NumInput value={f.max_wait_h.fdm} onChange={(v) => set("max_wait_h", { ...f.max_wait_h, fdm: Math.max(0, v ?? 12) })} /></Field>
          <Field label={tr("Horizon (jours)")}><NumInput value={f.horizon_days} step="1" onChange={(v) => set("horizon_days", Math.min(14, Math.max(1, Math.round(v ?? 7))))} /></Field>
        </div>

        <div className="stack">
          <strong>{tr("Électricité (facultatif)")}</strong>
          <div className="row wrap" style={{ gap: 8 }}>
            <span className="small">{tr("Heures creuses :")}</span>
            {f.offpeak.map((w: any, k: number) => (
              <span key={k} className="row" style={{ gap: 4 }}>
                <input type="time" value={w.start} onChange={(e) => set("offpeak", f.offpeak.map((x: any, i: number) => (i === k ? { ...x, start: e.target.value } : x)))} style={{ width: 132 }} />
                <span className="faint">→</span>
                <input type="time" value={w.end} onChange={(e) => set("offpeak", f.offpeak.map((x: any, i: number) => (i === k ? { ...x, end: e.target.value } : x)))} style={{ width: 132 }} />
                <button className="btn ghost sm" onClick={() => set("offpeak", f.offpeak.filter((_: any, i: number) => i !== k))}><Icon name="x" size={13} /></button>
              </span>))}
            {f.offpeak.length < 3 && <button className="btn ghost sm" onClick={() => set("offpeak", [...f.offpeak, { start: "22:00", end: "06:00" }])}><Icon name="plus" size={13} />{tr("Plage")}</button>}
          </div>
          <div className="form-grid">
            <Field label={tr("Prix heures pleines (€/kWh)")} hint={tr("Vide : prix de Coûts › Paramètres")}><NumInput value={f.price_peak_kwh} onChange={(v) => set("price_peak_kwh", v)} /></Field>
            <Field label={tr("Prix heures creuses (€/kWh)")}><NumInput value={f.price_offpeak_kwh} onChange={(v) => set("price_offpeak_kwh", v)} /></Field>
            <Field label={tr("Favoriser les heures creuses")}><Seg value={f.eco} onChange={(v) => set("eco", v)} items={[["off", tr("Non")], ["normal", tr("Un peu")], ["strong", tr("Beaucoup")]]} /></Field>
          </div>
          <div className="faint small">{tr("Utilise la puissance renseignée sur chaque imprimante. Une imprimante résine consomme peu : l'économie est souvent de quelques centimes.")}</div>
        </div>

        <div className="stack" style={{ gap: 6 }}>
          <label className="check"><input type="checkbox" checked={f.learn} onChange={(e) => set("learn", e.target.checked)} />{tr("Corriger les durées d'après les vraies impressions (à partir de 3 impressions lancées depuis la file)")}</label>
          <label className="check"><input type="checkbox" checked={f.reminders} onChange={(e) => set("reminders", e.target.checked)} />{tr("Me prévenir quand c'est le moment de lancer une impression du plan")}</label>
        </div>
        <div className="row">
          <button className="btn primary" disabled={busy || !hasAny} onClick={() => run(async () => { await put("/planner/settings", f); onSaved(); }, tr("Réglages du plan enregistrés"))}>{tr("Enregistrer")}</button>
          {!hasAny && <span className="faint small">{tr("Indiquez au moins une plage de présence.")}</span>}
        </div>
      </div>
    </Card>
  );
}

/** Dashboard widget: next planned interventions. */
export function PlanPreview({ limit = 4 }: { limit?: number }) {
  const { data: plan } = useLoad(() => get("/planner/plan"));
  const now = useNow(60000);
  if (!plan) return null;
  if (!plan.configured) return <div className="list-item small"><span className="muted" style={{ flex: 1 }}>{tr("Indiquez vos horaires pour savoir quand lancer chaque impression.")}</span><a href="#/plan">{tr("Configurer")}</a></div>;
  const acts = plan.actions.filter((a: any) => (a.until ?? a.at) >= now - 1800).slice(0, limit);
  if (!acts.length) return <Empty icon="check" title={tr("Aucune intervention prévue")} />;
  return <>{acts.map((a: any, k: number) => (
    <div key={k} className="list-item small">
      <span className="nowrap" style={{ fontWeight: 600, minWidth: 92 }}>{a.at <= now + 900 ? tr("Maintenant") : when(a.at)}</span>
      <span style={{ flex: 1, minWidth: 0 }} className="truncate" title={a.text}>{a.text}</span>
    </div>))}</>;
}
