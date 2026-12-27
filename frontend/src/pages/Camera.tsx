import { useEffect, useRef, useState } from "react";
import { del, fileUrl, get, post, put } from "../lib/api";
import { bytes, dateTime, n1 } from "../lib/format";
import { useLoad, useStore } from "../lib/store";
import { usePageActive } from "../lib/active";
import { can, has, inCloud } from "../lib/features";
import { Badge, Card, Confirm, Empty, Field, Modal, NumInput, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { tr, trn, locale } from "../lib/i18n";
import { pick } from "../lib/platform";

const PREF_KEY = (id: number) => `printos.camera.live.${id}`;
function prefGet(k: string): string | null { try { return localStorage.getItem(k); } catch { return null; } }
function prefSet(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

const TL_STATUS: Record<string, { label: string; tone: string }> = {
  recording: { label: tr("Enregistrement"), tone: "err" },
  encoding: { label: tr("Encodage…"), tone: "info" },
  done: { label: tr("Prêt"), tone: "ok" },
  failed: { label: tr("Échec"), tone: "warn" },
  cancelled: { label: tr("Annulé"), tone: "" },
  // in the cloud, a finished film that is not there: `film` says where it is
  awaited: { label: tr("En route"), tone: "info" },
  full: { label: tr("En attente"), tone: "warn" },
  kept: { label: tr("Dans l'atelier"), tone: "" },
};
const tlState = (t: any): string => (t.status === "done" ? t.film || "done" : t.status);

/** Whether this camera is on screen. In the cloud its pictures use the workshop's connection: a browser tab in the background does not ask for them. */
function useShown(): boolean {
  const page = usePageActive();
  const [hidden, setHidden] = useState(document.hidden);
  useEffect(() => {
    const look = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", look);
    return () => document.removeEventListener("visibilitychange", look);
  }, []);
  return page && !(inCloud() && hidden);
}

/** Live camera view (MJPEG relayed by the engine) with snapshot and timelapse controls. */
export function CameraLive({ printerId, printing }: { printerId: number; printing: boolean }) {
  // in the cloud, opening the page never switches the workshop's camera on by itself
  const [on, setOn] = useState(() => !inCloud() && prefGet(PREF_KEY(printerId)) === "1");
  const [nonce, setNonce] = useState(0);
  const [failed, setFailed] = useState(false);
  const [resting, setResting] = useState(false);
  const [seen, setSeen] = useState(-1);          // the attempt whose first picture is on screen
  const [info, setInfo] = useState<any>(null);
  const stopped = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  const { busy, run } = useAsync();
  // on another tab the stream is closed (no bandwidth, camera released) and reopened on return
  const active = useShown();

  // an image that no longer moves looks like a live one: twice in a row without a stream, say so and offer to try again
  const refresh = () => get(`/printers/${printerId}/camera`).then((r) => {
    setInfo(r);
    stopped.current = on && active && !r.stream.running ? stopped.current + 1 : 0;
    if (stopped.current >= 2) { stopped.current = 0; setFailed(true); }
  }).catch(() => {});
  useEffect(() => {
    if (!active) return undefined;
    stopped.current = 0;                          // a new attempt: what was seen before says nothing about it
    refresh();
    const t = setInterval(refresh, on ? 2500 : 8000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId, on, active, nonce]);
  // nobody may be in front of the screen any more: the cloud stops there too, a little later
  const restAfter = info?.stream?.watch_for;
  useEffect(() => {
    if (!on || !restAfter) return undefined;
    const t = setTimeout(() => { setOn(false); setResting(true); }, (restAfter - 30) * 1000);
    return () => clearTimeout(t);
  }, [on, restAfter, nonce]);

  const toggle = (v: boolean) => { setOn(v); setFailed(false); setResting(false); prefSet(PREF_KEY(printerId), v ? "1" : "0"); if (v) setNonce((n) => n + 1); };
  const st = info?.stream;
  const tl = info?.timelapse;
  const rotate = info?.settings?.rotate || 0;
  const cssRotate = rotate && st?.source_kind && st.source_kind !== "ffmpeg" ? rotate : 0;  // FFmpeg sources are rotated server-side

  return (
    <div className="stack">
      <div ref={box} className="camera-box" style={{ position: "relative" }}>
        {on && !failed && !active ? <div className="camera-placeholder"><Icon name="camera" size={34} /></div> : on && !failed ? (
          <LiveImg key={nonce} src={fileUrl(`/printers/${printerId}/camera/stream?n=${nonce}`)} rotate={cssRotate}
            onLoad={() => setSeen(nonce)} onError={() => { setFailed(true); refresh(); }} />
        ) : (
          <div className="camera-placeholder">
            <Icon name="camera" size={34} />
            {failed ? <><div>{tr("Flux indisponible")}</div>{st?.error && <div className="small" style={{ maxWidth: 420, textAlign: "center" }}>{st.error}</div>}
              <button className="btn sm" onClick={() => { setFailed(false); setNonce((n) => n + 1); }}><Icon name="refresh" size={14} />{tr("Réessayer")}</button></>
              : <>{resting && <div>{tr("Direct mis en pause après {0} min.", { 0: Math.round(restAfter / 60) })}</div>}
                <button className="btn primary" onClick={() => toggle(true)}><Icon name="play" size={15} />{resting ? tr("Reprendre le direct") : tr("Voir en direct")}</button></>}
          </div>
        )}
        {inCloud() && on && !failed && active && seen !== nonce && !st?.last_frame_at && !st?.error && <div className="camera-placeholder" style={{ position: "absolute" }}><span className="spinner" /><div className="small">{tr("Connexion à la caméra de l'atelier…")}</div></div>}
        {tl && <div className="rec-badge"><span className="dot err pulse" />{tr("REC · {0} img", { 0: tl.frames })}</div>}
        {on && !failed && st?.error && <div className="camera-error small">{tr("{0} — reconnexion…", { 0: st.error })}</div>}
      </div>
      <div className="row wrap">
        {on ? <button className="btn sm" onClick={() => toggle(false)}><Icon name="stop" size={14} />{tr("Arrêter le direct")}</button> : null}
        <button className="btn sm" onClick={() => box.current?.requestFullscreen?.()} disabled={!on || failed}><Icon name="eye" size={14} />{tr("Plein écran")}</button>
        <a className="btn sm" href={fileUrl(`/printers/${printerId}/camera/snapshot`)} download={`camera-${printerId}-${Date.now()}.jpg`}><Icon name="download" size={14} />{tr("Photo")}</a>
        {printing && can("workshop.write") && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/printers/${printerId}/camera/snapshot/save`), tr("Photo ajoutée à l'impression en cours"))}><Icon name="camera" size={14} />{tr("Ajouter à l'impression")}</button>}
        <span className="spacer" />
        <TimelapseButton printerId={printerId} recording={tl} onChange={refresh} />
      </div>
      <div className="faint small row wrap" style={{ gap: 10 }}>
        {st?.source && <span>{st.source}</span>}
        {st?.fps != null && <span>{n1(st.fps)} img/s</span>}
        {st?.viewers > 0 && <span>{trn("{0} personne regarde le flux", "{0} personnes regardent le flux", st.viewers)}</span>}
        {info?.settings?.timelapse?.auto && <span>{tr("Timelapse automatique activé")}</span>}
      </div>
    </div>
  );
}

/** Starts or stops the timelapse of one printer. In the cloud, the Bridge does it, if its owner shares them. */
function TimelapseButton({ printerId, recording, onChange }: { printerId: number; recording: any; onChange: () => unknown }) {
  const live = useStore((s) => s.printers[printerId]);
  const { busy, run } = useAsync();
  if (!has("timelapses") || !can("workshop.write") || live?.timelapse_locked) return null;
  return recording ? <button className="btn sm danger" disabled={busy} onClick={() => run(async () => { await post(`/timelapses/${recording.id}/stop`); await onChange(); }, tr("Timelapse arrêté — encodage en cours"))}><Icon name="stop" size={14} />{tr("Arrêter le timelapse")}</button>
    : <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printerId}/timelapses`, {}); await onChange(); }, tr("Timelapse démarré"))}><span className="dot err" />{tr("Timelapse")}</button>;
}

/** MJPEG <img> that always aborts its HTTP stream on unmount (browsers may keep it open otherwise). */
function LiveImg({ src, rotate, onLoad, onError }: { src: string; rotate: number; onLoad: () => void; onError: () => void }) {
  const ref = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.src = src;
    return () => { if (el) { el.removeAttribute("src"); el.src = "data:,"; } };
  }, [src]);
  return <img ref={ref} alt={tr("Caméra en direct")} style={{ transform: rotate ? `rotate(${rotate}deg)` : undefined }} onLoad={onLoad} onError={(e) => { if ((e.target as HTMLImageElement).src.startsWith("http")) onError(); }} />;
}

/** Source + timelapse settings and the timelapse gallery for one printer. */
export function CameraTab({ printer }: { printer: any }) {
  const live = useStore((s) => s.printers[printer.id]);
  // in the cloud: through a connected Bridge, for what its owner shares, by those who look after the printers
  const shown = has("camera setup") && (!inCloud() || (can("printers.manage") && !!live?.has_camera && !(live.timelapse_locked && live.watch_locked)));
  const { data: info, reload } = useLoad(() => (shown ? get(`/printers/${printer.id}/camera`) : Promise.resolve(null)), [printer.id, shown], false);
  if (!shown) return <TimelapseGallery printerId={printer.id} />;
  return (
    <div className="grid cols-3">
      <div className="stack">
        {info && <CameraSettingsCard printer={printer} settings={info.settings} layers={info.layers} live={live} onSaved={reload} />}
      </div>
      <div className="span-2"><TimelapseGallery printerId={printer.id} /></div>
    </div>
  );
}

/** Which camera, and how it films and watches. In the cloud, only the last two: the camera is chosen in the workshop. */
function CameraSettingsCard({ printer, settings, layers, live, onSaved }: { printer: any; settings: any; layers: boolean; live: any; onSaved: () => void }) {
  const cloud = inCloud(), films = !cloud || !live?.timelapse_locked, watched = !cloud || !live?.watch_locked;
  const [f, setF] = useState<any>(settings);
  const [devices, setDevices] = useState<any[] | null>(null);
  const { busy, run } = useAsync();
  const ct = printer.connection?.type || "none";
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const setT = (k: string, v: any) => setF((o: any) => ({ ...o, timelapse: { ...o.timelapse, [k]: v } }));
  const t = f.timelapse;
  const w = f.watch || {};
  const setW = (k: string, v: any) => setF((o: any) => ({ ...o, watch: { ...o.watch, [k]: v } }));
  const layerOk = layers;
  const save = () => put(`/printers/${printer.id}/camera`, cloud ? { ...(films && { timelapse: f.timelapse }), ...(watched && { watch: f.watch }) } : f);
  const loadDevices = () => run(async () => setDevices(await get("/camera/devices")));
  const autoHint: Record<string, string> = {
    sdcp: tr("Flux RTSP fourni par l'imprimante via SDCP (commande 386). La Saturn 4 Ultra accepte 2 flux à la fois : si « Invalid data found » apparaît, éteignez puis rallumez l'imprimante."),
    octoprint: tr("Webcam déclarée dans la connexion OctoPrint (URL caméra de la fiche imprimante)."),
    moonraker: tr("Webcam détectée par Moonraker (/server/webcams/list)."),
    none: tr("Cette imprimante n'a pas de connexion : choisissez une caméra réseau ou USB."),
  };
  return (
    <>
      {!cloud && <Card title={tr("Source vidéo")}>
        <div className="stack">
          <Field label={tr("Caméra")}><select value={f.source} onChange={(e) => set("source", e.target.value)}>
            <option value="auto">{tr("Caméra de l'imprimante (connexion)")}</option>
            <option value="url">{tr("Caméra réseau (RTSP / HTTP)")}</option>
            <option value="device">{tr("Webcam USB branchée sur ce PC")}</option>
          </select></Field>
          {f.source === "auto" && <div className="faint small">{autoHint[ct] || autoHint.none}</div>}
          {f.source === "url" && <>
            <Field label="URL" hint={tr("rtsp://… (caméra IP), http://…/stream (MJPEG) ou http://…/snapshot.jpg")}><input value={f.url || ""} onChange={(e) => set("url", e.target.value || null)} placeholder="rtsp://192.168.1.80:554/stream1" /></Field>
            <Field label={tr("Type (HTTP)")}><select value={f.url_kind} onChange={(e) => set("url_kind", e.target.value)}><option value="auto">{tr("Détection automatique")}</option><option value="stream">{tr("Flux MJPEG")}</option><option value="snapshot">{tr("Image fixe actualisée")}</option></select></Field>
          </>}
          {f.source === "device" && <Field label={tr("Webcam")} hint={pick({ windows: tr("Nom DirectShow (video=…)"), mac: tr("Numéro AVFoundation (0, 1…)"), linux: tr("Périphérique /dev/videoN") })}>
            <div className="row"><input value={f.device || ""} onChange={(e) => set("device", e.target.value || null)} list="cam-devices" />
              <button className="btn sm" onClick={loadDevices} disabled={busy}>{tr("Détecter")}</button></div>
            <datalist id="cam-devices">{(devices || []).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}</datalist>
            {devices && devices.length === 0 && <span className="hint">{tr("Aucune webcam détectée.")}</span>}
          </Field>}
          <div className="form-grid">
            <Field label={tr("Images / s max")}><NumInput value={f.max_fps} onChange={(v) => set("max_fps", Math.max(1, Math.min(30, Math.round(v || 10))))} step="1" /></Field>
            <Field label="Hauteur max (px)" hint={tr("RTSP/USB uniquement")}><NumInput value={f.max_height} onChange={(v) => set("max_height", v ? Math.round(v) : null)} step="1" /></Field>
            <Field label={tr("Transport RTSP")} hint={tr("Si l'image ne vient pas en TCP, essayez UDP")}><select value={f.rtsp_transport || "tcp"} onChange={(e) => set("rtsp_transport", e.target.value)}><option value="tcp">TCP</option><option value="udp">UDP</option></select></Field>
            <Field label={tr("Rotation")}><select value={f.rotate} onChange={(e) => set("rotate", Number(e.target.value))}><option value={0}>0°</option><option value={90}>90°</option><option value={180}>180°</option><option value={270}>270°</option></select></Field>
          </div>
        </div>
      </Card>}
      {films && <Card title={tr("Timelapse")}>
        <div className="stack">
          <label className="check"><input type="checkbox" checked={t.auto} onChange={(e) => setT("auto", e.target.checked)} />{tr("Enregistrer automatiquement chaque impression")}</label>
          <div className="form-grid">
            <Field label={tr("Déclenchement")}><select value={t.mode} onChange={(e) => setT("mode", e.target.value)}>
              <option value="interval">{tr("Intervalle de temps")}</option>
              <option value="layer" disabled={!layerOk}>{tr("Par couche{0}", { 0: layerOk ? "" : tr(" (l'imprimante ne donne pas sa couche)") })}</option>
            </select></Field>
            {t.mode === "interval" ? <Field label={tr("Une image toutes les (s)")}><NumInput value={t.interval_s} onChange={(v) => setT("interval_s", Math.max(1, v || 10))} /></Field>
              : <Field label={tr("Une image toutes les N couches")}><NumInput value={t.every_n_layers} onChange={(v) => setT("every_n_layers", Math.max(1, Math.round(v || 1)))} step="1" /></Field>}
            {t.mode === "layer" && <Field label={tr("Délai après changement de couche (s)")} hint={tr("Résine : laisser le plateau remonter")}><NumInput value={t.delay_s} onChange={(v) => setT("delay_s", Math.max(0, v || 0))} /></Field>}
            <Field label={tr("Images / s de la vidéo")}><NumInput value={t.fps} onChange={(v) => setT("fps", Math.max(1, Math.min(60, Math.round(v || 30))))} step="1" /></Field>
          </div>
          <label className="check small"><input type="checkbox" checked={t.keep_frames} onChange={(e) => setT("keep_frames", e.target.checked)} />{tr("Conserver les images individuelles après encodage")}</label>
          <div className="faint small">
            {t.mode === "interval" ? tr("Exemple : une impression de 4 h donne {0} images, soit {1} s de vidéo.", { 0: Math.round((4 * 3600) / (t.interval_s || 10)), 1: n1((4 * 3600) / (t.interval_s || 10) / (t.fps || 30)) })
              : tr("Exemple : 2 000 couches donnent {0} images, soit {1} s de vidéo.", { 0: Math.round(2000 / (t.every_n_layers || 1)), 1: n1(2000 / (t.every_n_layers || 1) / (t.fps || 30)) })}
          </div>
        </div>
      </Card>}
      {watched && <Card title={tr("Surveillance des échecs")}>
        <div className="stack">
          <label className="check"><input type="checkbox" checked={!!w.enabled} onChange={(e) => setW("enabled", e.target.checked)} />{tr("Surveiller chaque impression avec la caméra")}</label>
          <div className="faint small">{cloud ? tr("Alerte seulement (notification, et photo réservée à qui voit les caméras) : PRINT OS ne met jamais en pause tout seul. Indicateurs non validés sur de vrais échecs : fausses alertes et oublis possibles.")
            : tr("Alerte seulement (notification + photo dans la fiche) : PRINT OS ne met jamais en pause tout seul. Indicateurs non validés sur de vrais échecs : fausses alertes et oublis possibles.")}</div>
          {w.enabled && <>
            <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!w.local} onChange={(e) => setW("local", e.target.checked)} style={{ marginTop: 2 }} />
              <span>{tr("Contrôle local")} <span className="faint small">{tr("— gratuit : image noire, flux figé, image qui ne change plus alors que l'impression avance")}</span></span></label>
            <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!w.ai} disabled={cloud && !settings.watch.ai} onChange={(e) => setW("ai", e.target.checked)} style={{ marginTop: 2 }} />
              <span>{tr("Avis de l'IA")} <span className="faint small">{cloud && !settings.watch.ai ? tr("— s'active dans l'atelier : des images partent chez un fournisseur, à ses frais") : tr("— le fournisseur configuré regarde l'image ; une requête payante par contrôle")}</span></span></label>
            <div className="form-grid">
              {layerOk ? <>
                <Field label={tr("Contrôle toutes les N couches")}><NumInput value={w.every_n_layers} onChange={(v) => setW("every_n_layers", Math.max(1, Math.round(v || 20)))} step="1" /></Field>
                <Field label={tr("À partir de la couche")}><NumInput value={w.start_layer} onChange={(v) => setW("start_layer", Math.max(1, Math.round(v || 10)))} step="1" /></Field>
                <Field label={tr("Délai après la couche (s)")} hint={tr("Résine : plateau remonté")}><NumInput value={w.delay_s} onChange={(v) => setW("delay_s", Math.max(0, v || 0))} /></Field>
              </> : null}
              <Field label={layerOk ? tr("Écart minimal entre avis IA (s)") : tr("Contrôle toutes les (s)")}><NumInput value={w.interval_s} onChange={(v) => setW("interval_s", Math.max(30, v || 300))} /></Field>
              <Field label={tr("« Plus de changement » après N contrôles")}><NumInput value={w.still_checks} onChange={(v) => setW("still_checks", Math.max(2, Math.round(v || 4)))} step="1" /></Field>
              {w.ai && <Field label={tr("Confiance IA minimale")} hint={tr("0,3 à 1")}><NumInput value={w.ai_min_confidence} onChange={(v) => setW("ai_min_confidence", Math.min(1, Math.max(0.3, v || 0.7)))} /></Field>}
            </div>
          </>}
        </div>
      </Card>}
      <button className="btn primary" disabled={busy} onClick={() => run(async () => { await save(); onSaved(); }, tr("Réglages caméra enregistrés"))}>{tr("Enregistrer les réglages")}</button>
      {cloud && <div className="faint small">{tr("Le choix de la caméra et la rotation de l'image se règlent dans l'atelier.")}</div>}
    </>
  );
}

export function TimelapseGallery({ printerId, printId, compact }: { printerId?: number; printId?: number; compact?: boolean }) {
  const q = printId ? `print_id=${printId}` : `printer_id=${printerId}`;
  const { data, reload } = useLoad(() => get(`/timelapses?${q}`), [q]);
  const [play, setPlay] = useState<any>(null);
  const [deleting, setDeleting] = useState<any>(null);
  const [tick, setTick] = useState(0);
  const { run } = useAsync();
  const live = useStore((s) => (printerId ? s.printers[printerId] : undefined));
  const cloud = inCloud();
  const recording = data?.some((t: any) => t.status === "recording" || t.status === "encoding");
  useEffect(() => {
    if (!recording || cloud) return;          // the cloud says when something changes
    const i = setInterval(() => { setTick((x) => x + 1); reload(); }, 4000);
    return () => clearInterval(i);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recording]);
  if (!data) return null;
  if (compact && data.length === 0) return <div className="faint small">{tr("Aucun timelapse pour cette impression.")}</div>;
  const body = data.length === 0 ? <Empty icon="camera" title={tr("Aucun timelapse")} text={cloud ? tr("Le film est enregistré et encodé dans l'atelier, puis gardé ici. Il compte dans l'espace de stockage.") : tr("Lancez un enregistrement depuis la vue caméra, ou activez l'enregistrement automatique.")} /> : (
    <div className="grid" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${compact ? 180 : 220}px, 1fr))` }}>
      {data.map((t: any) => {
        const state = tlState(t), whole = state === "done";
        return <div key={t.id} className="card" style={{ overflow: "hidden" }}>
          <div className="thumb" style={{ cursor: whole ? "pointer" : "default", position: "relative" }} onClick={() => whole && setPlay(t)}>
            {t.poster_path ? <img src={fileUrl(`/timelapses/${t.id}/poster`)} alt="" loading="lazy" />
              : t.status === "recording" && t.frames > 0 && !cloud ? <img src={fileUrl(`/timelapses/${t.id}/frame?k=${tick}`)} alt="" />
              : <Icon name="camera" size={28} />}
            {whole && <span className="play-overlay"><Icon name="play" size={22} /></span>}
          </div>
          <div style={{ padding: "8px 10px" }} className="stack">
            <div className="row between" style={{ gap: 6 }}><span className="truncate small"><strong>{t.name}</strong></span><Badge tone={TL_STATUS[state]?.tone}>{TL_STATUS[state]?.label}</Badge></div>
            <div className="faint small">{cloud && !t.frames ? "" : trn("{0} image", "{0} images", t.frames) + " · "}{t.duration_s ? `${n1(t.duration_s)} s · ` : ""}{t.size ? `${bytes(t.size)} · ` : ""}{t.mode === "layer" ? trn("à chaque couche", "1 couche sur {0}", t.every_n_layers) : tr("toutes les {0} s", { 0: n1(t.interval_s) })}</div>
            <div className="faint small">{dateTime(t.started_at)}{t.print_id && !printId ? <> · <a href={`#/prints/${t.print_id}`}>{tr("impression")}</a></> : null}</div>
            {t.error && <div className="small" style={{ color: t.status === "failed" ? "var(--err)" : "var(--warn)" }}>{t.error}</div>}
            {state === "awaited" && <div className="muted small">{tr("Terminé. Le film arrive de l'atelier dès que son Bridge est connecté.")}</div>}
            {state === "full" && <div className="small" style={{ color: "var(--warn)" }}>{tr("L'espace de stockage est plein : le film attend dans l'atelier. Faites de la place, il arrivera dans le quart d'heure.")}</div>}
            <div className="row wrap">
              {t.status === "recording" && can("workshop.write") && <>
                <button className="btn sm" onClick={() => run(async () => { await post(`/timelapses/${t.id}/stop`); reload(); }, tr("Encodage lancé"))}><Icon name="stop" size={13} />{tr("Arrêter")}</button>
                <button className="btn ghost sm" onClick={() => run(async () => { await post(`/timelapses/${t.id}/stop?cancel=true`); reload(); }, tr("Timelapse annulé"))}>{tr("Annuler")}</button>
              </>}
              {whole && <a className="btn sm" href={fileUrl(`/timelapses/${t.id}/video?download=true`)}><Icon name="download" size={13} />MP4</a>}
              {t.status !== "recording" && t.status !== "encoding" && can("workshop.write") && <button className="btn ghost icon sm" aria-label={tr("Supprimer")} onClick={() => setDeleting(t)}><Icon name="trash" size={13} /></button>}
            </div>
          </div>
        </div>;
      })}
    </div>
  );
  const locked = !compact && live?.timelapse_locked;
  return (
    <>
      {compact ? body : <Card title={tr("Timelapses")} pad={true} actions={cloud && live?.has_camera ? <TimelapseButton printerId={printerId!} recording={data.find((t: any) => t.status === "recording")} onChange={reload} /> : undefined}>
        {locked && <div className="faint small" style={{ marginBottom: data.length ? 12 : 0 }}>{tr("Les timelapses ne sont pas partagés par ce Bridge. Cela se décide sur l'ordinateur du Bridge.")}</div>}
        {locked && !data.length ? null : body}</Card>}
      {play && <Modal title={play.name} onClose={() => setPlay(null)} wide footer={<a className="btn" href={fileUrl(`/timelapses/${play.id}/video?download=true`)}><Icon name="download" />{tr("Télécharger le MP4")}</a>}>
        <video src={fileUrl(`/timelapses/${play.id}/video`)} controls autoPlay loop style={{ width: "100%", borderRadius: 8, background: "#000" }} />
        <div className="faint small" style={{ marginTop: 8 }}>{tr("{0} images · {1} img/s · {2} s · {3}", { 0: play.frames, 1: play.fps, 2: n1(play.duration_s), 3: bytes(play.size) })}</div>
      </Modal>}
      {deleting && <Confirm title={tr("Supprimer le timelapse")} danger confirmLabel={tr("Supprimer")} text={cloud ? tr("« {0} » et son film seront supprimés de cet espace. Le film de l'atelier reste sur son ordinateur.", { 0: deleting.name }) : tr("« {0} » et sa vidéo seront supprimés.", { 0: deleting.name })}
        onConfirm={async () => { await del(`/timelapses/${deleting.id}`); reload(); }} onClose={() => setDeleting(null)} />}
    </>
  );
}

export function FfmpegSettings() {
  const { data, reload } = useLoad(() => get("/camera/ffmpeg"), [], false);
  const [path, setPath] = useState<string | null>(null);
  const { busy, run } = useAsync();
  if (!data) return null;
  const p = path ?? (data.ffmpeg_path_setting || "");
  return (
    <Card title={tr("Vidéo (FFmpeg)")}>
      <div className="stack">
        <dl className="kv small">
          <dt>FFmpeg</dt><dd>{data.available ? <Badge tone="ok">{data.version || tr("disponible")}</Badge> : <Badge tone="err">{tr("introuvable")}</Badge>}</dd>
          {data.available && <><dt>{tr("Emplacement")}</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{data.path}</dd>
            <dt>{tr("Lecture RTSP")}</dt><dd>{data.rtsp ? tr("oui") : tr("non")}</dd>
            <dt>{tr("Encodage H.264")}</dt><dd>{data.libx264 ? tr("oui") : tr("non (MPEG-4 utilisé)")}</dd>
            <dt>{tr("Webcams USB")}</dt><dd>{data.dshow || data.v4l2 ? tr("oui") : tr("non")}</dd></>}
        </dl>
        <div className="faint small">{tr("FFmpeg est fourni avec PRINT OS. Il sert aux flux RTSP, aux webcams USB et à l'encodage des timelapses. Les flux MJPEG HTTP n'en ont pas besoin.")}</div>
        <Field label={tr("Utiliser un autre FFmpeg (optionnel)")}><input value={p} onChange={(e) => setPath(e.target.value)} placeholder={pick({ windows: "C:\\ffmpeg\\bin\\ffmpeg.exe", mac: "/opt/homebrew/bin/ffmpeg", linux: "/usr/bin/ffmpeg" })} /></Field>
        <button className="btn" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={() => run(async () => { await put("/camera/ffmpeg", { ffmpeg_path: p || null }); setPath(null); reload(); }, tr("Enregistré"))}>{tr("Enregistrer")}</button>
      </div>
    </Card>
  );
}



const VERDICT: Record<string, { label: string; tone: string }> = {
  ok: { label: "OK", tone: "ok" }, suspect: { label: tr("Suspect"), tone: "warn" }, failed: { label: tr("Échec probable"), tone: "err" },
  unclear: { label: tr("Incertain"), tone: "" }, error: { label: tr("Erreur"), tone: "err" },
};

/** Failure watch status for the printer page: last checks, manual test, pause, false alarm. */
export function WatchCard({ printer, live }: { printer: any; live: any }) {
  const cloud = inCloud(), locked = !!live?.watch_locked;
  const { data, reload } = useLoad(() => (locked ? Promise.resolve(null) : get(`/printers/${printer.id}/watch?limit=12`)), [printer.id, locked]);
  const { busy, run } = useAsync();
  const [zoom, setZoom] = useState<string | null>(null);
  const [pausing, setPausing] = useState(false);
  if (locked) return <Card title={tr("Surveillance des échecs")}><div className="faint small">{tr("La surveillance des échecs n'est pas partagée par ce Bridge. Cela se décide sur l'ordinateur du Bridge.")}</div></Card>;
  if (!data) return null;
  const s = data.settings;
  const alert = data.checks.find((c: any) => c.alerted && !c.dismissed && data.active && c.print_id === data.active.print_id);
  const canPause = live?.commands?.includes("pause") && can("printers.command");
  return (
    <Card title={tr("Surveillance des échecs")} actions={can("workshop.write") && <div className="row">
      <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printer.id}/watch/test`); reload(); }, tr("Contrôle effectué"))}>{tr("Tester")}</button>
      {s.ai && !cloud && <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printer.id}/watch/test?ai=true`); reload(); }, tr("Avis IA reçu"))}>{tr("Tester avec l'IA")}</button>}
    </div>}>
      <div className="stack">
        {!s.enabled ? <div className="faint small">{tr("Désactivée. Réglages dans l'onglet « Caméra & timelapses ».")}</div>
          : <div className="small muted">{[s.local && tr("contrôle local"), s.ai && tr("avis IA")].filter(Boolean).join(" + ")} · {data.active ? trn("active sur l'impression en cours ({0} contrôle sans changement)", "active sur l'impression en cours ({0} contrôles sans changement)", data.active.still_count) : tr("en attente d'une impression")}</div>}
        {alert && <div className="callout err small row between" style={{ alignItems: "flex-start" }}>
          <span><strong>{tr("Échec possible.")}</strong> {alert.reason}</span>
          <span className="row" style={{ flex: "none" }}>
            {canPause && <button className="btn sm danger" onClick={() => setPausing(true)}><Icon name="pause" size={13} />{tr("Pause")}</button>}
            {can("workshop.write") && <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/watch/checks/${alert.id}/dismiss`); reload(); }, tr("Marquée comme fausse alerte"))}>{tr("Fausse alerte")}</button>}
          </span>
        </div>}
        {data.checks.length === 0 ? <div className="faint small">{tr("Aucun contrôle pour l'instant.")}</div> :
          <div className="stack" style={{ gap: 6 }}>{data.checks.slice(0, 6).map((c: any) => (
            <div key={c.id} className="row small" style={{ gap: 8 }}>
              {c.image ? <img src={fileUrl(`/watch/checks/${c.id}/image`)} alt="" onClick={() => setZoom(fileUrl(`/watch/checks/${c.id}/image`))} style={{ width: 56, height: 42, objectFit: "cover", borderRadius: 4, cursor: "zoom-in", flex: "none" }} /> : <span style={{ width: 56, flex: "none" }} />}
              <Badge tone={VERDICT[c.verdict]?.tone}>{c.method === "ai" ? tr("IA · ") : ""}{VERDICT[c.verdict]?.label}{c.confidence != null ? ` ${Math.round(c.confidence * 100)} %` : ""}</Badge>
              <span className="truncate" style={{ flex: 1 }} title={c.reason}>{c.reason}</span>
              <span className="faint nowrap">{c.layer ? `c. ${c.layer} · ` : ""}{new Date(c.ts * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" })}</span>
            </div>))}</div>}
      </div>
      {zoom && <div className="modal-back" onClick={() => setZoom(null)}><img src={zoom} alt="" style={{ maxWidth: "92vw", maxHeight: "86vh", borderRadius: 8 }} /></div>}
      {pausing && <Confirm title={tr("Mettre en pause")} confirmLabel={tr("Pause")} text={<>{tr("Mettre « {0} » en pause ? La commande est envoyée à l'imprimante et enregistrée dans le journal d'audit.", { 0: printer.name })}</>}
        onConfirm={async () => { await post(`/printers/${printer.id}/command/pause`); reload(); }} onClose={() => setPausing(false)} />}
    </Card>
  );
}
