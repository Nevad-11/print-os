// Live state pushed by the backend (SSE): printer status, notifications, jobs.
import { useContext, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { PageActive } from "./active";
import { desktopNotify, get, openEventStream } from "./api";

type Listener = () => void;

export interface Toast { id: number; level: string; title: string; body?: string }

interface State {
  printers: Record<number, any>;
  unread: number;
  jobs: Record<string, any>;
  toasts: Toast[];
  connected: boolean;
  version: number; // bumped on any data-changing event so pages can refetch
  lastEvent: any;
  talk: { id: number } | null; // conversation with the assistant that has something new
}

let state: State = { printers: {}, unread: 0, jobs: {}, toasts: [], connected: false, version: 0, lastEvent: null, talk: null };
const listeners = new Set<Listener>();
let desktopEnabled = true;

function set(patch: Partial<State>) {
  state = { ...state, ...patch };
  listeners.forEach((l) => l());
}

export function useStore<T>(sel: (s: State) => T): T {
  return useSyncExternalStore(
    (l) => { listeners.add(l); return () => listeners.delete(l); },
    () => sel(state),
  );
}

let tid = 1;
export function toast(level: string, title: string, body?: string) {
  const t = { id: tid++, level, title, body };
  set({ toasts: [...state.toasts, t] });
  setTimeout(() => set({ toasts: state.toasts.filter((x) => x.id !== t.id) }), level === "error" ? 8000 : 4500);
}

export function setDesktopNotifications(v: boolean) { desktopEnabled = v; }

/** Short audible signal (end of a wash / cure timer). No audio file needed. */
function chime() {
  try {
    const Ctx = window.AudioContext || (window as any).webkitAudioContext;
    if (!Ctx) return;
    const ctx = new Ctx();
    [0, 0.35, 0.7].forEach((t, i) => {
      const o = ctx.createOscillator(), g = ctx.createGain();
      o.frequency.value = i === 2 ? 1046 : 880;
      g.gain.setValueAtTime(0.0001, ctx.currentTime + t);
      g.gain.exponentialRampToValueAtTime(0.25, ctx.currentTime + t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + t + 0.3);
      o.connect(g).connect(ctx.destination);
      o.start(ctx.currentTime + t);
      o.stop(ctx.currentTime + t + 0.32);
    });
    setTimeout(() => ctx.close(), 1500);
  } catch { /* audio unavailable */ }
}

export async function refreshUnread() {
  try {
    const r = await get("/notifications?unread=true&limit=1");
    set({ unread: r.unread });
  } catch { /* backend not ready */ }
}

export async function startLive() {
  await refreshUnread();
  return openEventStream((m) => {
    if (m.type === "hello") {
      set({ connected: true, printers: { ...state.printers, ...m.printers } });
    } else if (m.type === "printer") {
      set({ printers: { ...state.printers, [m.printer_id]: m.status } });
    } else if (m.type === "notification") {
      const n = m.notification;
      set({ unread: state.unread + 1, version: state.version + 1 });
      toast(n.level, n.title, n.body);
      if (desktopEnabled) desktopNotify(n.title, n.body || "");
      if (n.source === "postprocess") chime();
    } else if (m.type === "job") {
      set({ jobs: { ...state.jobs, [m.job.id]: m.job } });
    } else if (m.type === "timelapse" || m.type === "watch" || m.type === "bridge" || m.type === "copy") {
      set({ version: state.version + 1 });
    } else if (m.type === "assistant") {
      set({ talk: { id: m.conversation_id } });
    } else if (m.type === "event") {
      set({ version: state.version + 1, lastEvent: m });
    }
  }, () => set({ connected: false }));
}

/** Re-run a loader whenever deps change or the backend reports data changes. */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = [], live = true): { data: T | undefined; error: string | null; loading: boolean; reload: () => void } {
  const latest = useStore((s) => (live ? s.version : 0));
  // a hidden page does not refetch on every engine event; it catches up once when shown again
  const active = useContext(PageActive);
  const seen = useRef(latest);
  if (active) seen.current = latest;
  const version = seen.current;
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    loader()
      .then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError(e.message || String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, version, nonce]);
  return { data, error, loading, reload: () => setNonce((n) => n + 1) };
}
