// Live state pushed by the backend (SSE): printer status, notifications, jobs.
import { useEffect, useState, useSyncExternalStore } from "react";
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
}

let state: State = { printers: {}, unread: 0, jobs: {}, toasts: [], connected: false, version: 0, lastEvent: null };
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
    } else if (m.type === "job") {
      set({ jobs: { ...state.jobs, [m.job.id]: m.job } });
    } else if (m.type === "timelapse") {
      set({ version: state.version + 1 });
    } else if (m.type === "event") {
      set({ version: state.version + 1, lastEvent: m });
    }
  });
}

/** Re-run a loader whenever deps change or the backend reports data changes. */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[] = [], live = true): { data: T | undefined; error: string | null; loading: boolean; reload: () => void } {
  const version = useStore((s) => (live ? s.version : 0));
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
