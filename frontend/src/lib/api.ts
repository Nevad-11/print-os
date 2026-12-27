import { lang, tr } from "./i18n";
// Backend client. In the desktop app the Tauri shell starts the Python sidecar
// with a random port + token and exposes them through the `backend_info`
// command. In browser/dev mode they come from Vite env vars or the URL.

export interface BackendInfo {
  base: string;
  token: string;
  prefix: string;          // "/api", or "/api/w/<workspace>" in PRINT OS Cloud
  cloud?: boolean;         // signed in with a session cookie instead of the token
}

let info: BackendInfo | null = null;

/** PRINT OS Cloud: the engine paths below belong to one workspace, and the session cookie says who asks. */
export function openWorkspace(id: string) {
  info = { base: window.location.origin, token: "", prefix: `/api/w/${id}`, cloud: true };
}

/** What identifies a request. In the cloud, a header another site cannot add (protection against forged requests). */
function identity(b: BackendInfo): Record<string, string> {
  return b.cloud ? { "X-PrintOS-Request": "1", "X-PrintOS-Lang": lang } : { Authorization: `Bearer ${b.token}` };
}

/** The session ended, or access to the workspace was withdrawn (cloud/App.tsx starts again from the beginning). */
export const SIGNED_OUT = "printos:signed-out";

/** Paired phone or tablet: some settings can only be changed on the computer. */
export function isPhone(): boolean {
  return !!info && !isTauri() && info.token === localStorageGet("printos.key");
}

function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export async function initBackend(): Promise<BackendInfo> {
  if (info) return info;
  if (isTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    // The sidecar may still be starting: retry for ~20 s (a local call, so ask often: no wasted wait).
    for (let i = 0; i < 400; i++) {
      try {
        const r = await invoke<{ port: number; token: string; ready: boolean }>("backend_info");
        if (r.ready) {
          info = { base: `http://127.0.0.1:${r.port}`, token: r.token, prefix: "/api" };
          return info;
        }
      } catch {
        /* not ready */
      }
      await new Promise((res) => setTimeout(res, 50));
    }
    throw new Error(tr("Le moteur PRINT OS n'a pas démarré."));
  }
  const params = new URLSearchParams(window.location.search);
  const base = (import.meta.env.VITE_PRINTOS_API as string) || (import.meta.env.DEV ? "http://127.0.0.1:8765" : window.location.origin);
  // phone access: the QR code shown on the computer opens http://<PC>:<port>/?k=<access key>; the key is kept
  // on this device (paired until it is revoked) and removed from the address bar
  const key = params.get("k");
  if (key) {
    localStorageSafe("printos.key", key);
    params.delete("k");
    const q = params.toString();
    try { history.replaceState(null, "", window.location.pathname + (q ? `?${q}` : "") + window.location.hash); } catch { /* ignore */ }
  }
  const token = params.get("token") || (import.meta.env.VITE_PRINTOS_TOKEN as string) || "";
  if (params.get("token")) {
    sessionStorageSafe("printos.token", token);
  }
  info = { base, token: token || sessionStorageGet("printos.token") || localStorageGet("printos.key") || "", prefix: "/api" };
  const paired = localStorageGet("printos.key");
  if (paired && !import.meta.env.DEV) addManifest(paired);
  return info;
}

/** Lets a paired phone add PRINT OS to its home screen. The home-screen app keeps its own storage (iOS), so
 *  the engine's manifest starts it with the access key, which it then keeps like a QR code scan. */
function addManifest(key: string) {
  try {
    if (document.querySelector('link[rel="manifest"]')) return;
    const l = document.createElement("link");
    l.rel = "manifest";
    l.href = `/manifest.webmanifest?k=${encodeURIComponent(key)}`;
    document.head.appendChild(l);
  } catch { /* ignore */ }
}

function sessionStorageSafe(k: string, v: string) {
  try { sessionStorage.setItem(k, v); } catch { /* ignore */ }
}
function localStorageSafe(k: string, v: string) {
  try { localStorage.setItem(k, v); } catch { /* ignore */ }
}
function localStorageGet(k: string): string | null {
  try { return localStorage.getItem(k); } catch { return null; }
}
function sessionStorageGet(k: string): string | null {
  try { return sessionStorage.getItem(k); } catch { return null; }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function detail(body: unknown): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) return d.map((e) => `${(e.loc || []).slice(1).join(".")} : ${e.msg}`).join(" ; ");
  }
  return tr("Erreur inattendue");
}

interface Options { method?: string; body?: unknown; form?: FormData; raw?: BodyInit; signal?: AbortSignal }

export async function api<T = any>(path: string, opts: Options = {}): Promise<T> {
  return request<T>(await initBackend(), path, opts);
}

/** PRINT OS Cloud paths that belong to a person, not to a workspace: /auth/…, /me, /workspaces… */
export function account<T = any>(path: string, opts: Options = {}): Promise<T> {
  return request<T>({ base: window.location.origin, token: "", prefix: "/api", cloud: true }, path, opts);
}

async function request<T>(b: BackendInfo, path: string, opts: Options): Promise<T> {
  const headers = identity(b);
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.raw !== undefined) body = opts.raw;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  let res: Response;
  try {
    res = await fetch(b.base + b.prefix + path, { method: opts.method || (body ? "POST" : "GET"), headers, body, signal: opts.signal });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, b.cloud ? tr("PRINT OS Cloud injoignable. Vérifiez votre connexion Internet.") : tr("Moteur PRINT OS injoignable."));
  }
  if (b.cloud && res.status === 401 && b.prefix !== "/api") window.dispatchEvent(new Event(SIGNED_OUT));
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) throw new ApiError(res.status, typeof data === "string" ? data : detail(data));
  return data as T;
}

export const get = <T = any>(p: string) => api<T>(p);
export const post = <T = any>(p: string, body?: unknown) => api<T>(p, { method: "POST", body: body ?? {} });
export const patch = <T = any>(p: string, body: unknown) => api<T>(p, { method: "PATCH", body });
export const put = <T = any>(p: string, body: unknown) => api<T>(p, { method: "PUT", body });
export const del = <T = any>(p: string) => api<T>(p, { method: "DELETE" });

/** URL usable in <img src>, <a href> (token passed as query parameter). */
export function fileUrl(path: string): string {
  if (!info) return "";
  if (info.cloud) return info.base + info.prefix + path;          // the session cookie goes with it
  const sep = path.includes("?") ? "&" : "?";
  return `${info.base}/api${path}${sep}token=${encodeURIComponent(info.token)}`;
}

export async function fetchBuffer(path: string): Promise<ArrayBuffer> {
  const b = await initBackend();
  const res = await fetch(b.base + b.prefix + path, { headers: identity(b) });
  if (!res.ok) throw new ApiError(res.status, tr("Téléchargement impossible"));
  return res.arrayBuffer();
}

export function upload<T = any>(path: string, file: File | Blob, fields: Record<string, string> = {}, name = "file"): Promise<T> {
  const fd = new FormData();
  fd.append(name, file, (file as File).name || "file");
  for (const [k, v] of Object.entries(fields)) fd.append(k, v);
  return api<T>(path, { method: "POST", form: fd });
}

/** Multipart upload with progress (fetch has no upload progress events). */
export async function uploadWithProgress<T = any>(path: string, file: File, fields: Record<string, string>,
  onProgress: (fraction: number) => void, signal?: { abort?: () => void }): Promise<T> {
  const b = await initBackend();
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", b.base + b.prefix + path);
    for (const [k, v] of Object.entries(identity(b))) xhr.setRequestHeader(k, v);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let data: any = xhr.responseText;
      try { data = JSON.parse(xhr.responseText); } catch { /* text */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data);
      else reject(new ApiError(xhr.status, typeof data === "string" ? data : detail(data)));
    };
    xhr.onerror = () => reject(new ApiError(0, tr("Moteur PRINT OS injoignable.")));
    xhr.onabort = () => reject(new ApiError(499, tr("Envoi annulé")));
    if (signal) signal.abort = () => xhr.abort();
    const fd = new FormData();
    fd.append("file", file, file.name);
    for (const [k, v] of Object.entries(fields)) fd.append(k, v);
    xhr.send(fd);
  });
}

export async function waitJob(id: string, onProgress?: (p: number, msg: string) => void): Promise<any> {
  const pause = info?.cloud ? 2000 : 400;
  for (;;) {
    const j = await get(`/jobs/${id}`);
    onProgress?.(j.progress, j.message);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new ApiError(500, j.error || tr("Échec de la tâche"));
    if (j.status === "cancelled") throw new ApiError(499, tr("Tâche annulée"));
    await new Promise((r) => setTimeout(r, pause));
  }
}

export async function openEventStream(onMessage: (m: any) => void, onLost?: () => void): Promise<() => void> {
  const b = await initBackend();
  let es: EventSource | null = null;
  let closed = false;
  const connect = () => {
    es = new EventSource(fileUrl("/events"));
    es.onmessage = (ev) => {
      try { onMessage(JSON.parse(ev.data)); } catch { /* ignore malformed */ }
    };
    es.onerror = () => {
      es?.close();
      if (closed) return;
      onLost?.();
      // an event stream does not say why it was refused: this request does (session ended, access withdrawn)
      if (b.cloud) request(b, "/cloud", {}).catch((e) => { if (e.status === 404) window.dispatchEvent(new Event(SIGNED_OUT)); });
      setTimeout(connect, 3000);
    };
  };
  connect();
  return () => { closed = true; es?.close(); };
}

export async function desktopNotify(title: string, body: string) {
  if (!isTauri()) return;
  try {
    const n = await import("@tauri-apps/plugin-notification");
    let ok = await n.isPermissionGranted();
    if (!ok) ok = (await n.requestPermission()) === "granted";
    if (ok) n.sendNotification({ title, body });
  } catch {
    /* plugin unavailable */
  }
}

export { isTauri };
