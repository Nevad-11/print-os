// Notifications on this device, the page closed: the browser's own push service, asked for here, workspace by workspace.
import { useEffect, useState } from "react";
import { del, get, post, put } from "../lib/api";
import { tr } from "../lib/i18n";
import { go } from "../lib/router";
import { toast, useLoad } from "../lib/store";
import { Modal, Seg, useAsync } from "../ui/kit";
import { Icon } from "../ui/Icon";
import { targetOf } from "../pages/Notifications";
import { openSpace, useSession } from "./session";

interface State { /** Of the service; null: it does not offer them. */ key: string | null; /** Of this browser, if it is told. */ endpoint: string | null; alerts_only: boolean }

const able = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
/** Safari on a telephone only gives them to a site put on the home screen. */
const onApple = () => /iPhone|iPad/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const bytes = (key: string) => Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const same = (a: ArrayBuffer | null | undefined, b: Uint8Array) => !!a && new Uint8Array(a).join() === b.join();

async function subscribe(key: string): Promise<PushSubscription> {
  await navigator.serviceWorker.register("/sw.js");
  const { pushManager } = await navigator.serviceWorker.ready;
  const wanted = bytes(key), old = await pushManager.getSubscription();
  if (old && same(old.options.applicationServerKey, wanted)) return old;
  await old?.unsubscribe();                     // the key of the service changed
  return pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: wanted });
}

const tell = async (s: PushSubscription, alerts_only: boolean) => {
  const { endpoint, keys } = s.toJSON();
  return put<State>("/cloud/push", { endpoint, keys, alerts_only });
};

/** A browser sometimes changes its address, and the service its key: said again when the page opens, if it was on. */
export async function keepPush() {
  if (!able() || Notification.permission !== "granted") return;
  const now = await get<State>("/cloud/push");
  if (!now.key || !now.endpoint) return;
  const s = await subscribe(now.key);
  if (s.endpoint !== now.endpoint) await tell(s, now.alerts_only);
}

/** A click on a notification: its workspace, then its page (#/open/<workspace>[/<notification>]). */
export function useOpened(path: string[]) {
  const { me, space } = useSession();
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return undefined;
    const on = (e: MessageEvent) => { if (typeof e.data?.page === "string") go(e.data.page); };
    navigator.serviceWorker.addEventListener("message", on);
    return () => navigator.serviceWorker.removeEventListener("message", on);
  }, []);
  useEffect(() => {
    if (path[0] !== "open") return;
    const [, ws, id] = path;
    if (ws !== space.id && me.workspaces.some((w) => w.id === ws)) return openSpace(ws, path.join("/"));
    const show = (page: string) => window.location.replace(`#/${page}`);      // in its place: "back" does not come through here
    if (ws !== space.id || !id) return show("notifications");
    get("/notifications?limit=300").then(({ items }) => {
      const n = items.find((x: any) => String(x.id) === id), page = n && targetOf(n.data);
      if (page && !n.read) post(`/notifications/${n.id}/read`).catch(() => undefined);
      show(page || "notifications");
    }, () => show("notifications"));
  }, [path.join("/")]);
}

export function OnThisDevice() {
  const { data, reload } = useLoad<State>(() => get("/cloud/push"), [], false);
  const [open, setOpen] = useState(false);
  if (!data?.key) return null;
  return <>
    <button className="btn" aria-pressed={!!data.endpoint} onClick={() => setOpen(true)}><Icon name="phone" size={16} />{data.endpoint ? tr("Cet appareil est prévenu") : tr("Prévenir cet appareil")}</button>
    {open && <Ask now={data} onChange={reload} onClose={() => setOpen(false)} />}
  </>;
}

function Ask({ now, onChange, onClose }: { now: State; onChange: () => void; onClose: () => void }) {
  const { space } = useSession();
  const [which, setWhich] = useState<"all" | "alerts">(now.alerts_only ? "alerts" : "all");
  const [refused, setRefused] = useState(able() && Notification.permission === "denied");
  const { busy, run } = useAsync();
  const on = !!now.endpoint;
  const start = () => run(async () => {
    if (await Notification.requestPermission() !== "granted") { setRefused(Notification.permission === "denied"); return; }      // first: a browser wants it to follow the click
    await tell(await subscribe(now.key!), which === "alerts");
    toast("success", on ? tr("Enregistré") : tr("Notifications activées sur cet appareil"));
    onChange(); onClose();
  });
  const stop = () => run(async () => { await del("/cloud/push"); onChange(); onClose(); }, tr("Cet appareil n'est plus prévenu"));
  const why = !able() ? (onApple() ? tr("Sur un iPhone ou un iPad, ajoutez d'abord PRINT OS à l'écran d'accueil (Partager › Sur l'écran d'accueil), ouvrez-le depuis là et connectez-vous : ce bouton y fonctionne.")
    : tr("Ce navigateur ne sait pas recevoir de notifications quand la page est fermée."))
    : refused ? tr("Ce navigateur refuse les notifications de ce site. Autorisez-les dans ses réglages (l'icône à gauche de l'adresse), puis recommencez.") : null;
  return (
    <Modal title={tr("Notifications sur cet appareil")} onClose={onClose} footer={<>
      {on && <button className="btn" disabled={busy} onClick={stop}>{tr("Ne plus prévenir")}</button>}
      <span className="spacer" />
      <button className="btn" onClick={onClose}>{why ? tr("Fermer") : tr("Annuler")}</button>
      {!why && <button className="btn primary" disabled={busy || (on && (which === "alerts") === now.alerts_only)} onClick={start}>{busy && <span className="spinner" />}{on ? tr("Enregistrer") : tr("Activer")}</button>}
    </>}>
      {why ? <div>{why}</div> : <div className="stack" style={{ gap: 14 }}>
        <div>{tr("Ce qui se passe dans « {0} » s'affiche sur cet appareil, même quand PRINT OS est fermé.", { 0: space.name })}</div>
        <Seg value={which} onChange={setWhich} items={[["all", tr("Toutes")], ["alerts", tr("Alertes et erreurs seulement")]]} />
        <div className="muted small">{tr("Elles passent chiffrées par le service du fabricant de votre navigateur, et cessent quand vous vous déconnectez.")}</div>
      </div>}
    </Modal>
  );
}
