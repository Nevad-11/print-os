// Machine control of one printer: axes, homing, temperatures, fans, lights, calibrations, macros,
// G-code console. Only what the machine itself reports is shown (GET /printers/{id}/controls);
// every command is checked again by the engine before it is sent.
import { useEffect, useState } from "react";
import { get, post, waitJob } from "../lib/api";
import { inCloud } from "../lib/features";
import { n1, num } from "../lib/format";
import { tr } from "../lib/i18n";
import { toast } from "../lib/store";
import { Badge, Card, Confirm, Empty, Loading, Seg } from "./kit";
import { Icon } from "./Icon";

type Ctl = any;
type Pending = { title: string; text: string; danger?: boolean; label: string; action: string; args?: any };

export function MachineControl({ printerId, name }: { printerId: number; name: string }) {
  const [d, setD] = useState<Ctl | null>(null);
  const [step, setStep] = useState("10");
  const [busy, setBusy] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Pending | null>(null);
  const [log, setLog] = useState<string[]>([]);
  const [ready, setReady] = useState(!inCloud());        // from elsewhere: asked once before anything moves or heats
  const load = () => get(`/printers/${printerId}/controls`).then(setD).catch((e) => setD({ available: false, reason: e.message }));
  useEffect(() => {
    load();
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId]);

  const send = async (action: string, args: any = {}, label?: string) => {
    setBusy(action + JSON.stringify(args));
    try {
      const r = await post(`/printers/${printerId}/control`, { action, args });
      if (r.job) {
        toast("info", tr("{0} : commande lancée", { 0: name }), label);
        const res = await waitJob(r.job.id);
        if (res?.responses?.length) setLog((l) => [...l, ...res.responses].slice(-60));
        toast("success", label || tr("Commande terminée"));
      } else if (r.responses?.length) setLog((l) => [...l, ...r.responses].slice(-60));
      load();
    } catch (e: any) {
      toast("error", tr("Commande refusée"), e.message);
    } finally {
      setBusy(null);
    }
  };

  if (!d) return <Loading />;
  if (!d.available) return <Card><Empty icon="wrench" title={tr("Commandes machine indisponibles")} text={d.reason} /></Card>;
  const homed: string | null = d.homed;
  const axisOk = (ax: string) => homed == null || homed.includes(ax);
  const lock = d.busy ? tr("Impression en cours : déplacements bloqués") : undefined;
  const ask = (p: Pending) => setConfirm(p);
  const hold = !!busy || !ready;

  return (
    <div className="stack" style={{ gap: 14 }}>
      {d.busy && <div className="callout warn small">{tr("Impression en cours : déplacements, homing, calibrations, macros et console sont bloqués. Températures, ventilateurs et éclairage restent réglables.")}</div>}
      {inCloud() && <label className="check callout warn" style={{ alignItems: "flex-start" }}>
        <input type="checkbox" checked={ready} onChange={(e) => setReady(e.target.checked)} style={{ marginTop: 2 }} />
        <span><strong>{tr("Vous n'êtes pas devant la machine.")}</strong> {tr("J'ai vérifié que personne n'y travaille et que rien ne gêne la tête ni le plateau. Ce qui est chauffé d'ici se coupe tout seul après 30 minutes sans impression.")}</span>
      </label>}
      {(d.notes || []).map((n: string) => <div key={n} className="callout small">{n}</div>)}
      <div className="grid cols-2">
        {d.axes.length > 0 && <Card title={tr("Déplacements")} actions={d.position && <span className="faint small num">X {num(d.position[0], 1)} · Y {num(d.position[1], 1)} · Z {num(d.position[2], 2)}</span>}>
          <div className="stack" style={{ gap: 10 }}>
            <div className="row wrap" style={{ gap: 8 }}>
              <span className="small muted">{tr("Pas")}</span>
              <Seg value={step} onChange={setStep} items={d.jog_steps.map((s: number) => [String(s), `${s} mm`])} />
            </div>
            <div className="jog-grid">
              {[["y", 1, "up", "Y+"], ["x", -1, "left", "X−"], ["x", 1, "right", "X+"], ["y", -1, "down", "Y−"], ["z", 1, "up", "Z+"], ["z", -1, "down", "Z−"]].map(([ax, sign, icon, label]: any) => (
                <button key={label} className={`btn jog-${label.replace("+", "p").replace("−", "m")}`} disabled={!!d.busy || !axisOk(ax) || hold}
                  title={lock || (!axisOk(ax) ? tr("Axe {0} non référencé : faites d'abord le homing", { 0: ax.toUpperCase() }) : undefined)}
                  onClick={() => send("jog", { axis: ax, distance: sign * Number(step) })}><Icon name={icon} size={14} />{label}</button>))}
            </div>
            <div className="row wrap" style={{ gap: 6 }}>
              {d.home && <button className="btn sm" disabled={!!d.busy || hold} onClick={() => send("home", { axes: [] }, tr("Homing de tous les axes"))}><Icon name="refresh" size={14} />{tr("Homing")}</button>}
              {d.home && d.axes.map((ax: string) => <button key={ax} className="btn ghost sm" disabled={!!d.busy || hold} onClick={() => send("home", { axes: [ax] }, tr("Homing {0}", { 0: ax.toUpperCase() }))}>{tr("Homing {0}", { 0: ax.toUpperCase() })}</button>)}
              {d.motors_off && <button className="btn ghost sm" disabled={!!d.busy || hold} onClick={() => send("motors_off")}>{tr("Couper les moteurs")}</button>}
            </div>
            {homed != null && <div className="faint small">{homed ? tr("Axes référencés : {0}", { 0: homed.toUpperCase() }) : tr("Aucun axe référencé : faites le homing avant de déplacer la tête.")}</div>}
          </div>
        </Card>}

        {d.heaters.length > 0 && <Card title={tr("Températures")}>
          <div className="stack" style={{ gap: 8 }}>
            {d.heaters.map((h: any) => <HeaterRow key={h.id} h={h} disabled={hold} onSet={(t) => send("set_temp", { heater: h.id, target: t })} />)}
          </div>
        </Card>}

        {d.fans.length > 0 && <Card title={tr("Ventilateurs")}>
          <div className="stack" style={{ gap: 8 }}>
            {d.fans.map((f: any) => <LevelRow key={f.id} label={f.label} value={f.speed} disabled={hold} onSet={(v) => send("set_fan", { fan: f.id, speed: v })} />)}
          </div>
        </Card>}

        {d.lights.length > 0 && <Card title={tr("Éclairage")}>
          <div className="stack" style={{ gap: 8 }}>
            {d.lights.map((l: any) => l.kind === "switch" ? (
              <div key={l.id} className="row between">
                <span className="row" style={{ gap: 6 }}><Icon name="sun" size={14} />{l.label}{l.value != null && <Badge tone={l.value > 0 ? "ok" : ""}>{l.value > 0 ? tr("allumé") : tr("éteint")}</Badge>}</span>
                <span className="row" style={{ gap: 6 }}>
                  <button className="btn sm" disabled={hold} onClick={() => send("set_light", { light: l.id, value: 1 })}>{tr("Allumer")}</button>
                  <button className="btn ghost sm" disabled={hold} onClick={() => send("set_light", { light: l.id, value: 0 })}>{tr("Éteindre")}</button>
                </span>
              </div>) : <LevelRow key={l.id} label={l.label} icon="sun" value={l.value} disabled={hold} onSet={(v) => send("set_light", { light: l.id, value: v })} />)}
          </div>
        </Card>}

        {(d.calibrations.length > 0 || d.save_config) && <Card title={tr("Calibrations")}>
          <div className="stack" style={{ gap: 6 }}>
            {d.calibrations.filter((c: any) => !c.target).map((c: any) => (
              <div key={c.id} className="row between">
                <span className="small">{c.label} <code className="faint">{c.command}</code></span>
                <button className="btn sm" disabled={!!d.busy || hold} title={lock}
                  onClick={() => ask({ title: c.label, label: tr("Lancer"), action: "calibrate", args: { id: c.id },
                    text: c.needs_home ? tr("La machine fait d'abord le homing si nécessaire, puis lance « {0} ». La tête et le plateau vont bouger : vérifiez que rien ne gêne.", { 0: c.command }) : tr("Lancer « {0} » ?", { 0: c.command }) })}>{tr("Lancer")}</button>
              </div>))}
            {d.calibrations.filter((c: any) => c.target).map((c: any) => <PidRow key={c.id} c={c} disabled={!!d.busy || hold} onRun={(t) => ask({ title: c.label, label: tr("Lancer"), action: "calibrate", args: { id: c.id, target: t },
              text: tr("L'élément va chauffer jusqu'à {0} °C plusieurs fois (quelques minutes). Restez à proximité.", { 0: t }) })} />)}
            {d.save_config && <div className="callout small row between" style={{ marginTop: 6 }}>
              <span>{tr("Des résultats de calibration ne sont pas encore enregistrés dans la configuration de Klipper.")}</span>
              <button className="btn sm" disabled={!!d.busy || hold} onClick={() => ask({ title: tr("Enregistrer la configuration"), label: tr("Enregistrer"), action: "save_config",
                text: tr("SAVE_CONFIG écrit les résultats dans printer.cfg puis redémarre Klipper.") })}>{tr("Enregistrer (SAVE_CONFIG)")}</button>
            </div>}
          </div>
        </Card>}

        {d.macros.length > 0 && <Card title={tr("Macros ({0})", { 0: d.macros.length })}>
          <div className="row wrap" style={{ gap: 6 }}>
            {d.macros.map((m: any) => <button key={m.name} className="btn sm" disabled={!!d.busy || hold} title={m.description || lock}
              onClick={() => ask({ title: tr("Macro {0}", { 0: m.name }), label: tr("Exécuter"), action: "macro", args: { name: m.name },
                text: m.description ? `${m.description}\n\n${tr("Exécuter cette macro sur « {0} » ?", { 0: name })}` : tr("Exécuter cette macro sur « {0} » ?", { 0: name }) })}>{m.name}</button>)}
          </div>
        </Card>}
      </div>

      {d.console && <Console disabled={!!d.busy} responses={d.console.responses} log={log} onSend={(script) => send("gcode", { script })} onClear={() => setLog([])} />}

      {d.emergency_stop && <div className="row" style={{ justifyContent: "flex-end" }}>
        <button className="btn danger" onClick={() => ask({ title: tr("Arrêt d'urgence"), label: tr("Arrêt d'urgence"), danger: true, action: "emergency_stop",
          text: tr("Coupe immédiatement moteurs et chauffes. L'impression en cours est perdue et la machine doit être redémarrée.") })}><Icon name="stop" />{tr("Arrêt d'urgence")}</button>
      </div>}

      {confirm && <Confirm title={confirm.title} danger={confirm.danger} confirmLabel={confirm.label} text={<span style={{ whiteSpace: "pre-wrap" }}>{confirm.text}</span>}
        onConfirm={() => send(confirm.action, confirm.args || {}, confirm.title)} onClose={() => setConfirm(null)} />}
    </div>
  );
}

function HeaterRow({ h, disabled, onSet }: { h: any; disabled: boolean; onSet: (t: number) => void }) {
  const [v, setV] = useState<string>("");
  const ok = v !== "" && Number(v) >= 0 && Number(v) <= h.max;
  return (
    <div className="row wrap" style={{ gap: 8 }}>
      <span style={{ width: 110 }} className="truncate" title={h.label}>{h.label}</span>
      <span className="num" style={{ width: 120 }}>{h.current != null ? `${n1(h.current)} °C` : "—"}{h.target ? <span className="faint"> / {n1(h.target)}°</span> : null}</span>
      <input type="number" min={0} max={h.max} step={1} value={v} placeholder={tr("cible")} style={{ width: 80 }} onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && ok && onSet(Number(v))} title={tr("0 à {0} °C", { 0: Math.round(h.max) })} />
      <button className="btn sm" disabled={disabled || !ok} onClick={() => onSet(Number(v))}>{tr("Chauffer")}</button>
      <button className="btn ghost sm" disabled={disabled || !h.target} onClick={() => onSet(0)}>{tr("Arrêter")}</button>
      {h.off_in != null && <span className="faint small">{tr("coupé dans {0} min", { 0: Math.max(1, Math.round(h.off_in / 60)) })}</span>}
    </div>
  );
}

function LevelRow({ label, value, icon, disabled, onSet }: { label: string; value: number | null; icon?: string; disabled: boolean; onSet: (v: number) => void }) {
  const [v, setV] = useState<number | null>(null);
  const shown = v ?? (value != null ? Math.round(value * 100) : 0);
  return (
    <div className="row" style={{ gap: 8 }}>
      <span style={{ width: 150 }} className="truncate row" title={label}>{icon && <Icon name={icon} size={14} />}{label}</span>
      <input type="range" min={0} max={100} step={5} value={shown} disabled={disabled} style={{ flex: 1 }} aria-label={label}
        onChange={(e) => setV(Number(e.target.value))} onPointerUp={() => v != null && (onSet(v / 100), setV(null))} onKeyUp={() => v != null && (onSet(v / 100), setV(null))} />
      <span className="num faint" style={{ width: 44, textAlign: "right" }}>{value == null && v == null ? "—" : `${shown} %`}</span>
      <button className="btn ghost sm" disabled={disabled} onClick={() => onSet(0)}>{tr("Arrêt")}</button>
    </div>
  );
}

function PidRow({ c, disabled, onRun }: { c: any; disabled: boolean; onRun: (t: number) => void }) {
  const [t, setT] = useState(c.heater === "heater_bed" ? "60" : "210");
  const ok = Number(t) >= 30 && Number(t) <= c.max;
  return (
    <div className="row between wrap" style={{ gap: 6 }}>
      <span className="small">{c.label} <code className="faint">{c.command}</code></span>
      <span className="row" style={{ gap: 6 }}>
        <input type="number" value={t} min={30} max={c.max} style={{ width: 72 }} onChange={(e) => setT(e.target.value)} aria-label={tr("Température de calibration")} />°C
        <button className="btn sm" disabled={disabled || !ok} onClick={() => onRun(Number(t))}>{tr("Lancer")}</button>
      </span>
    </div>
  );
}

function Console({ disabled, responses, log, onSend, onClear }: { disabled: boolean; responses: boolean; log: string[]; onSend: (s: string) => void; onClear: () => void }) {
  const [s, setS] = useState("");
  return (
    <details className="card">
      <summary className="card-body small" style={{ cursor: "pointer" }}><strong>{tr("Console G-code")}</strong> <span className="faint">{tr("pour les commandes absentes des boutons")}</span></summary>
      <div className="card-body stack" style={{ gap: 8, paddingTop: 0 }}>
        <textarea value={s} rows={3} className="mono" placeholder={"M106 S128\nG1 Z10 F600"} onChange={(e) => setS(e.target.value)} disabled={disabled} />
        <div className="row wrap" style={{ gap: 6 }}>
          <button className="btn sm" disabled={disabled || !s.trim()} onClick={() => { onSend(s); setS(""); }}><Icon name="send" size={14} />{tr("Envoyer")}</button>
          {log.length > 0 && <button className="btn ghost sm" onClick={onClear}>{tr("Effacer")}</button>}
          {!responses && <span className="faint small">{tr("Ce protocole n'affiche pas les réponses de l'imprimante.")}</span>}
        </div>
        {log.length > 0 && <pre className="mono small console-log">{log.join("\n")}</pre>}
      </div>
    </details>
  );
}
