import { useEffect, useRef, useState } from "react";
import { del, fileUrl, get, post, put } from "../lib/api";
import { bytes, dateTime, n1 } from "../lib/format";
import { useLoad } from "../lib/store";
import { Badge, Card, Confirm, Empty, Field, Modal, NumInput, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";

const PREF_KEY = (id: number) => `printos.camera.live.${id}`;
function prefGet(k: string): string | null { try { return localStorage.getItem(k); } catch { return null; } }
function prefSet(k: string, v: string) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

const TL_STATUS: Record<string, { label: string; tone: string }> = {
  recording: { label: "Enregistrement", tone: "err" },
  encoding: { label: "Encodage…", tone: "info" },
  done: { label: "Prêt", tone: "ok" },
  failed: { label: "Échec", tone: "warn" },
  cancelled: { label: "Annulé", tone: "" },
};

/** Live camera view (MJPEG relayed by the engine) with snapshot and timelapse controls. */
export function CameraLive({ printerId, printing }: { printerId: number; printing: boolean }) {
  const [on, setOn] = useState(() => prefGet(PREF_KEY(printerId)) === "1");
  const [nonce, setNonce] = useState(0);
  const [failed, setFailed] = useState(false);
  const [info, setInfo] = useState<any>(null);
  const box = useRef<HTMLDivElement>(null);
  const { busy, run } = useAsync();

  const refresh = () => get(`/printers/${printerId}/camera`).then(setInfo).catch(() => {});
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, on ? 2500 : 8000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printerId, on]);

  const toggle = (v: boolean) => { setOn(v); setFailed(false); prefSet(PREF_KEY(printerId), v ? "1" : "0"); if (v) setNonce((n) => n + 1); };
  const st = info?.stream;
  const tl = info?.timelapse;
  const rotate = info?.settings?.rotate || 0;
  const cssRotate = rotate && st?.source_kind && st.source_kind !== "ffmpeg" ? rotate : 0;  // FFmpeg sources are rotated server-side

  return (
    <div className="stack">
      <div ref={box} className="camera-box" style={{ position: "relative" }}>
        {on && !failed ? (
          <LiveImg key={nonce} src={`${fileUrl(`/printers/${printerId}/camera/stream`)}&n=${nonce}`} rotate={cssRotate}
            onError={() => { setFailed(true); refresh(); }} />
        ) : (
          <div className="camera-placeholder">
            <Icon name="camera" size={34} />
            {failed ? <><div>Flux indisponible</div>{st?.error && <div className="small" style={{ maxWidth: 420, textAlign: "center" }}>{st.error}</div>}
              <button className="btn sm" onClick={() => { setFailed(false); setNonce((n) => n + 1); }}><Icon name="refresh" size={14} />Réessayer</button></>
              : <button className="btn primary" onClick={() => toggle(true)}><Icon name="play" size={15} />Voir en direct</button>}
          </div>
        )}
        {tl && <div className="rec-badge"><span className="dot err pulse" />REC · {tl.frames} img</div>}
        {on && !failed && st?.error && <div className="camera-error small">{st.error} — reconnexion…</div>}
      </div>
      <div className="row wrap">
        {on ? <button className="btn sm" onClick={() => toggle(false)}><Icon name="stop" size={14} />Arrêter le direct</button> : null}
        <button className="btn sm" onClick={() => box.current?.requestFullscreen?.()} disabled={!on || failed}><Icon name="eye" size={14} />Plein écran</button>
        <a className="btn sm" href={fileUrl(`/printers/${printerId}/camera/snapshot`)} download={`camera-${printerId}-${Date.now()}.jpg`}><Icon name="download" size={14} />Photo</a>
        {printing && <button className="btn sm" disabled={busy} onClick={() => run(() => post(`/printers/${printerId}/camera/snapshot/save`), "Photo ajoutée à l'impression en cours")}><Icon name="camera" size={14} />Ajouter à l'impression</button>}
        <span className="spacer" />
        {tl ? <button className="btn sm danger" disabled={busy} onClick={() => run(async () => { await post(`/timelapses/${tl.id}/stop`); await refresh(); }, "Timelapse arrêté — encodage en cours")}><Icon name="stop" size={14} />Arrêter le timelapse</button>
          : <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printerId}/timelapses`, {}); await refresh(); }, "Timelapse démarré")}><span className="dot err" />Timelapse</button>}
      </div>
      <div className="faint small row wrap" style={{ gap: 10 }}>
        {st?.source && <span>{st.source}</span>}
        {st?.fps != null && <span>{n1(st.fps)} img/s</span>}
        {st?.viewers > 0 && <span>{st.viewers} utilisateur(s) du flux</span>}
        {info?.settings?.timelapse?.auto && <span>Timelapse automatique activé</span>}
      </div>
    </div>
  );
}

/** MJPEG <img> that always aborts its HTTP stream on unmount (browsers may keep it open otherwise). */
function LiveImg({ src, rotate, onError }: { src: string; rotate: number; onError: () => void }) {
  const ref = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (el) el.src = src;
    return () => { if (el) { el.removeAttribute("src"); el.src = "data:,"; } };
  }, [src]);
  return <img ref={ref} alt="Caméra en direct" style={{ transform: rotate ? `rotate(${rotate}deg)` : undefined }} onError={(e) => { if ((e.target as HTMLImageElement).src.startsWith("http")) onError(); }} />;
}

/** Source + timelapse settings and the timelapse gallery for one printer. */
export function CameraTab({ printer }: { printer: any }) {
  const { data: info, reload } = useLoad(() => get(`/printers/${printer.id}/camera`), [printer.id], false);
  return (
    <div className="grid cols-3">
      <div className="stack">
        {info && <CameraSettingsCard printer={printer} settings={info.settings} onSaved={reload} />}
      </div>
      <div className="span-2"><TimelapseGallery printerId={printer.id} /></div>
    </div>
  );
}

function CameraSettingsCard({ printer, settings, onSaved }: { printer: any; settings: any; onSaved: () => void }) {
  const [f, setF] = useState<any>(settings);
  const [devices, setDevices] = useState<any[] | null>(null);
  const { busy, run } = useAsync();
  const ct = printer.connection?.type || "none";
  const set = (k: string, v: any) => setF((o: any) => ({ ...o, [k]: v }));
  const setT = (k: string, v: any) => setF((o: any) => ({ ...o, timelapse: { ...o.timelapse, [k]: v } }));
  const t = f.timelapse;
  const w = f.watch || {};
  const setW = (k: string, v: any) => setF((o: any) => ({ ...o, watch: { ...o.watch, [k]: v } }));
  const layerOk = ct === "sdcp" || ct === "moonraker";
  const loadDevices = () => run(async () => setDevices(await get("/camera/devices")));
  const autoHint: Record<string, string> = {
    sdcp: "Flux RTSP fourni par l'imprimante via SDCP (commande 386). La Saturn 4 Ultra accepte 2 flux à la fois : si « Invalid data found » apparaît, éteignez puis rallumez l'imprimante.",
    octoprint: "Webcam déclarée dans la connexion OctoPrint (URL caméra de la fiche imprimante).",
    moonraker: "Webcam détectée par Moonraker (/server/webcams/list).",
    none: "Cette imprimante n'a pas de connexion : choisissez une caméra réseau ou USB.",
  };
  return (
    <>
      <Card title="Source vidéo">
        <div className="stack">
          <Field label="Caméra"><select value={f.source} onChange={(e) => set("source", e.target.value)}>
            <option value="auto">Caméra de l'imprimante (connexion)</option>
            <option value="url">Caméra réseau (RTSP / HTTP)</option>
            <option value="device">Webcam USB branchée sur ce PC</option>
          </select></Field>
          {f.source === "auto" && <div className="faint small">{autoHint[ct] || autoHint.none}</div>}
          {f.source === "url" && <>
            <Field label="URL" hint="rtsp://… (caméra IP), http://…/stream (MJPEG) ou http://…/snapshot.jpg"><input value={f.url || ""} onChange={(e) => set("url", e.target.value || null)} placeholder="rtsp://192.168.1.80:554/stream1" /></Field>
            <Field label="Type (HTTP)"><select value={f.url_kind} onChange={(e) => set("url_kind", e.target.value)}><option value="auto">Détection automatique</option><option value="stream">Flux MJPEG</option><option value="snapshot">Image fixe actualisée</option></select></Field>
          </>}
          {f.source === "device" && <Field label="Webcam" hint="Windows : nom DirectShow (video=…) · Linux : /dev/videoN">
            <div className="row"><input value={f.device || ""} onChange={(e) => set("device", e.target.value || null)} list="cam-devices" />
              <button className="btn sm" onClick={loadDevices} disabled={busy}>Détecter</button></div>
            <datalist id="cam-devices">{(devices || []).map((d) => <option key={d.id} value={d.id}>{d.label}</option>)}</datalist>
            {devices && devices.length === 0 && <span className="hint">Aucune webcam détectée.</span>}
          </Field>}
          <div className="form-grid">
            <Field label="Images / s max"><NumInput value={f.max_fps} onChange={(v) => set("max_fps", Math.max(1, Math.min(30, Math.round(v || 10))))} step="1" /></Field>
            <Field label="Hauteur max (px)" hint="RTSP/USB uniquement"><NumInput value={f.max_height} onChange={(v) => set("max_height", v ? Math.round(v) : null)} step="1" /></Field>
            <Field label="Transport RTSP" hint="Si l'image ne vient pas en TCP, essayez UDP"><select value={f.rtsp_transport || "tcp"} onChange={(e) => set("rtsp_transport", e.target.value)}><option value="tcp">TCP</option><option value="udp">UDP</option></select></Field>
            <Field label="Rotation"><select value={f.rotate} onChange={(e) => set("rotate", Number(e.target.value))}><option value={0}>0°</option><option value={90}>90°</option><option value={180}>180°</option><option value={270}>270°</option></select></Field>
          </div>
        </div>
      </Card>
      <Card title="Timelapse">
        <div className="stack">
          <label className="check"><input type="checkbox" checked={t.auto} onChange={(e) => setT("auto", e.target.checked)} />Enregistrer automatiquement chaque impression</label>
          <div className="form-grid">
            <Field label="Déclenchement"><select value={t.mode} onChange={(e) => setT("mode", e.target.value)}>
              <option value="interval">Intervalle de temps</option>
              <option value="layer" disabled={!layerOk}>Par couche{layerOk ? "" : " (connexion SDCP/Moonraker requise)"}</option>
            </select></Field>
            {t.mode === "interval" ? <Field label="Une image toutes les (s)"><NumInput value={t.interval_s} onChange={(v) => setT("interval_s", Math.max(1, v || 10))} /></Field>
              : <Field label="Une image toutes les N couches"><NumInput value={t.every_n_layers} onChange={(v) => setT("every_n_layers", Math.max(1, Math.round(v || 1)))} step="1" /></Field>}
            {t.mode === "layer" && <Field label="Délai après changement de couche (s)" hint="Résine : laisser le plateau remonter"><NumInput value={t.delay_s} onChange={(v) => setT("delay_s", Math.max(0, v || 0))} /></Field>}
            <Field label="Images / s de la vidéo"><NumInput value={t.fps} onChange={(v) => setT("fps", Math.max(1, Math.min(60, Math.round(v || 30))))} step="1" /></Field>
          </div>
          <label className="check small"><input type="checkbox" checked={t.keep_frames} onChange={(e) => setT("keep_frames", e.target.checked)} />Conserver les images individuelles après encodage</label>
          <div className="faint small">
            {t.mode === "interval" ? `Exemple : une impression de 4 h donne ${Math.round((4 * 3600) / (t.interval_s || 10))} images, soit ${n1((4 * 3600) / (t.interval_s || 10) / (t.fps || 30))} s de vidéo.`
              : `Exemple : 2 000 couches donnent ${Math.round(2000 / (t.every_n_layers || 1))} images, soit ${n1(2000 / (t.every_n_layers || 1) / (t.fps || 30))} s de vidéo.`}
          </div>
        </div>
      </Card>
      <Card title="Surveillance des échecs">
        <div className="stack">
          <label className="check"><input type="checkbox" checked={!!w.enabled} onChange={(e) => setW("enabled", e.target.checked)} />Surveiller chaque impression avec la caméra</label>
          <div className="faint small">Alerte seulement (notification + photo dans la fiche) : PRINT OS ne met jamais en pause tout seul. Indicateurs non validés sur de vrais échecs : fausses alertes et oublis possibles.</div>
          {w.enabled && <>
            <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!w.local} onChange={(e) => setW("local", e.target.checked)} style={{ marginTop: 2 }} />
              <span>Contrôle local <span className="faint small">— gratuit : image noire, flux figé, image qui ne change plus alors que l'impression avance</span></span></label>
            <label className="check" style={{ alignItems: "flex-start" }}><input type="checkbox" checked={!!w.ai} onChange={(e) => setW("ai", e.target.checked)} style={{ marginTop: 2 }} />
              <span>Avis de l'IA <span className="faint small">— le fournisseur configuré regarde l'image ; une requête payante par contrôle</span></span></label>
            <div className="form-grid">
              {layerOk ? <>
                <Field label="Contrôle toutes les N couches"><NumInput value={w.every_n_layers} onChange={(v) => setW("every_n_layers", Math.max(1, Math.round(v || 20)))} step="1" /></Field>
                <Field label="À partir de la couche"><NumInput value={w.start_layer} onChange={(v) => setW("start_layer", Math.max(1, Math.round(v || 10)))} step="1" /></Field>
                <Field label="Délai après la couche (s)" hint="Résine : plateau remonté"><NumInput value={w.delay_s} onChange={(v) => setW("delay_s", Math.max(0, v || 0))} /></Field>
              </> : null}
              <Field label={layerOk ? "Écart minimal entre avis IA (s)" : "Contrôle toutes les (s)"}><NumInput value={w.interval_s} onChange={(v) => setW("interval_s", Math.max(30, v || 300))} /></Field>
              <Field label="« Plus de changement » après N contrôles"><NumInput value={w.still_checks} onChange={(v) => setW("still_checks", Math.max(2, Math.round(v || 4)))} step="1" /></Field>
              {w.ai && <Field label="Confiance IA minimale" hint="0,3 à 1"><NumInput value={w.ai_min_confidence} onChange={(v) => setW("ai_min_confidence", Math.min(1, Math.max(0.3, v || 0.7)))} /></Field>}
            </div>
          </>}
        </div>
      </Card>
      <button className="btn primary" disabled={busy} onClick={() => run(async () => { await put(`/printers/${printer.id}/camera`, f); onSaved(); }, "Réglages caméra enregistrés")}>Enregistrer les réglages</button>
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
  const recording = data?.some((t: any) => t.status === "recording" || t.status === "encoding");
  useEffect(() => {
    if (!recording) return;
    const i = setInterval(() => { setTick((x) => x + 1); reload(); }, 4000);
    return () => clearInterval(i);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recording]);
  if (!data) return null;
  if (compact && data.length === 0) return <div className="faint small">Aucun timelapse pour cette impression.</div>;
  const body = data.length === 0 ? <Empty icon="camera" title="Aucun timelapse" text="Lancez un enregistrement depuis la vue caméra, ou activez l'enregistrement automatique." /> : (
    <div className="grid" style={{ gridTemplateColumns: `repeat(auto-fill, minmax(${compact ? 180 : 220}px, 1fr))` }}>
      {data.map((t: any) => (
        <div key={t.id} className="card" style={{ overflow: "hidden" }}>
          <div className="thumb" style={{ cursor: t.status === "done" ? "pointer" : "default", position: "relative" }} onClick={() => t.status === "done" && setPlay(t)}>
            {t.status === "done" ? <img src={fileUrl(`/timelapses/${t.id}/poster`)} alt="" loading="lazy" />
              : t.status === "recording" && t.frames > 0 ? <img src={`${fileUrl(`/timelapses/${t.id}/frame`)}&k=${tick}`} alt="" />
              : <Icon name="camera" size={28} />}
            {t.status === "done" && <span className="play-overlay"><Icon name="play" size={22} /></span>}
          </div>
          <div style={{ padding: "8px 10px" }} className="stack">
            <div className="row between" style={{ gap: 6 }}><span className="truncate small"><strong>{t.name}</strong></span><Badge tone={TL_STATUS[t.status]?.tone}>{TL_STATUS[t.status]?.label}</Badge></div>
            <div className="faint small">{t.frames} images{t.duration_s ? ` · ${n1(t.duration_s)} s` : ""}{t.size ? ` · ${bytes(t.size)}` : ""} · {t.mode === "layer" ? `1/${t.every_n_layers} couche(s)` : `toutes les ${n1(t.interval_s)} s`}</div>
            <div className="faint small">{dateTime(t.started_at)}{t.print_id && !printId ? <> · <a href={`#/prints/${t.print_id}`}>impression</a></> : null}</div>
            {t.error && <div className="small" style={{ color: t.status === "failed" ? "var(--err)" : "var(--warn)" }}>{t.error}</div>}
            <div className="row wrap">
              {t.status === "recording" && <>
                <button className="btn sm" onClick={() => run(async () => { await post(`/timelapses/${t.id}/stop`); reload(); }, "Encodage lancé")}><Icon name="stop" size={13} />Arrêter</button>
                <button className="btn ghost sm" onClick={() => run(async () => { await post(`/timelapses/${t.id}/stop?cancel=true`); reload(); }, "Timelapse annulé")}>Annuler</button>
              </>}
              {t.status === "done" && <a className="btn sm" href={fileUrl(`/timelapses/${t.id}/video?download=true`)}><Icon name="download" size={13} />MP4</a>}
              {t.status !== "recording" && t.status !== "encoding" && <button className="btn ghost icon sm" aria-label="Supprimer" onClick={() => setDeleting(t)}><Icon name="trash" size={13} /></button>}
            </div>
          </div>
        </div>
      ))}
    </div>
  );
  return (
    <>
      {compact ? body : <Card title="Timelapses" pad={true}>{body}</Card>}
      {play && <Modal title={play.name} onClose={() => setPlay(null)} wide footer={<a className="btn" href={fileUrl(`/timelapses/${play.id}/video?download=true`)}><Icon name="download" />Télécharger le MP4</a>}>
        <video src={fileUrl(`/timelapses/${play.id}/video`)} controls autoPlay loop style={{ width: "100%", borderRadius: 8, background: "#000" }} />
        <div className="faint small" style={{ marginTop: 8 }}>{play.frames} images · {play.fps} img/s · {n1(play.duration_s)} s · {bytes(play.size)}</div>
      </Modal>}
      {deleting && <Confirm title="Supprimer le timelapse" danger confirmLabel="Supprimer" text={`« ${deleting.name} » et sa vidéo seront supprimés.`}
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
    <Card title="Vidéo (FFmpeg)">
      <div className="stack">
        <dl className="kv small">
          <dt>FFmpeg</dt><dd>{data.available ? <Badge tone="ok">{data.version || "disponible"}</Badge> : <Badge tone="err">introuvable</Badge>}</dd>
          {data.available && <><dt>Emplacement</dt><dd className="mono" style={{ wordBreak: "break-all" }}>{data.path}</dd>
            <dt>Lecture RTSP</dt><dd>{data.rtsp ? "oui" : "non"}</dd>
            <dt>Encodage H.264</dt><dd>{data.libx264 ? "oui" : "non (MPEG-4 utilisé)"}</dd>
            <dt>Webcams USB</dt><dd>{data.dshow || data.v4l2 ? "oui" : "non"}</dd></>}
        </dl>
        <div className="faint small">FFmpeg est fourni avec PRINT OS. Il sert aux flux RTSP, aux webcams USB et à l'encodage des timelapses. Les flux MJPEG HTTP n'en ont pas besoin.</div>
        <Field label="Utiliser un autre FFmpeg (optionnel)"><input value={p} onChange={(e) => setPath(e.target.value)} placeholder="C:\\ffmpeg\\bin\\ffmpeg.exe" /></Field>
        <button className="btn" style={{ alignSelf: "flex-start" }} disabled={busy} onClick={() => run(async () => { await put("/camera/ffmpeg", { ffmpeg_path: p || null }); setPath(null); reload(); }, "Enregistré")}>Enregistrer</button>
      </div>
    </Card>
  );
}



const VERDICT: Record<string, { label: string; tone: string }> = {
  ok: { label: "OK", tone: "ok" }, suspect: { label: "Suspect", tone: "warn" }, failed: { label: "Échec probable", tone: "err" },
  unclear: { label: "Incertain", tone: "" }, error: { label: "Erreur", tone: "err" },
};

/** Failure watch status for the printer page: last checks, manual test, pause, false alarm. */
export function WatchCard({ printer, live }: { printer: any; live: any }) {
  const { data, reload } = useLoad(() => get(`/printers/${printer.id}/watch?limit=12`), [printer.id]);
  const { busy, run } = useAsync();
  const [zoom, setZoom] = useState<string | null>(null);
  const [pausing, setPausing] = useState(false);
  if (!data) return null;
  const s = data.settings;
  const alert = data.checks.find((c: any) => c.alerted && !c.dismissed && data.active);
  const canPause = live?.commands?.includes("pause");
  return (
    <Card title="Surveillance des échecs" actions={<div className="row">
      <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printer.id}/watch/test`); reload(); }, "Contrôle effectué")}>Tester</button>
      {s.ai && <button className="btn sm" disabled={busy} onClick={() => run(async () => { await post(`/printers/${printer.id}/watch/test?ai=true`); reload(); }, "Avis IA reçu")}>Tester avec l'IA</button>}
    </div>}>
      <div className="stack">
        {!s.enabled ? <div className="faint small">Désactivée. Réglages dans l'onglet « Caméra & timelapses ».</div>
          : <div className="small muted">{[s.local && "contrôle local", s.ai && "avis IA"].filter(Boolean).join(" + ")} · {data.active ? `active sur l'impression en cours (${data.active.still_count} contrôle(s) sans changement)` : "en attente d'une impression"}</div>}
        {alert && <div className="callout err small row between" style={{ alignItems: "flex-start" }}>
          <span><strong>Échec possible.</strong> {alert.reason}</span>
          <span className="row" style={{ flex: "none" }}>
            {canPause && <button className="btn sm danger" onClick={() => setPausing(true)}><Icon name="pause" size={13} />Pause</button>}
            <button className="btn sm" onClick={() => run(async () => { await post(`/watch/checks/${alert.id}/dismiss`); reload(); }, "Marquée comme fausse alerte")}>Fausse alerte</button>
          </span>
        </div>}
        {data.checks.length === 0 ? <div className="faint small">Aucun contrôle pour l'instant.</div> :
          <div className="stack" style={{ gap: 6 }}>{data.checks.slice(0, 6).map((c: any) => (
            <div key={c.id} className="row small" style={{ gap: 8 }}>
              {c.image ? <img src={fileUrl(`/watch/checks/${c.id}/image`)} alt="" onClick={() => setZoom(fileUrl(`/watch/checks/${c.id}/image`))} style={{ width: 56, height: 42, objectFit: "cover", borderRadius: 4, cursor: "zoom-in", flex: "none" }} /> : <span style={{ width: 56, flex: "none" }} />}
              <Badge tone={VERDICT[c.verdict]?.tone}>{c.method === "ai" ? "IA · " : ""}{VERDICT[c.verdict]?.label}{c.confidence != null ? ` ${Math.round(c.confidence * 100)} %` : ""}</Badge>
              <span className="truncate" style={{ flex: 1 }} title={c.reason}>{c.reason}</span>
              <span className="faint nowrap">{c.layer ? `c. ${c.layer} · ` : ""}{new Date(c.ts * 1000).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}</span>
            </div>))}</div>}
      </div>
      {zoom && <div className="modal-back" onClick={() => setZoom(null)}><img src={zoom} alt="" style={{ maxWidth: "92vw", maxHeight: "86vh", borderRadius: 8 }} /></div>}
      {pausing && <Confirm title="Mettre en pause" confirmLabel="Pause" text={<>Mettre « {printer.name} » en pause ? La commande est envoyée à l'imprimante et enregistrée dans le journal d'audit.</>}
        onConfirm={async () => { await post(`/printers/${printer.id}/command/pause`); reload(); }} onClose={() => setPausing(false)} />}
    </Card>
  );
}
