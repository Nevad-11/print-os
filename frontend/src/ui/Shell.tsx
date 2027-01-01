// Parts of the application's frame shared by the desktop (App.tsx) and PRINT OS Cloud (cloud/App.tsx).
import { useEffect, useState } from "react";
import { ACCENTS, type Accent, type Glass } from "../lib/appearance";
import { brand } from "../lib/i18n";
import { useStore } from "../lib/store";
import type { Theme } from "./Palette";

/** The logo and the name of the product, its last word in the lighter colour. */
export function Brand() {
  const cut = brand.lastIndexOf(" ") + 1;
  return <><Logo /> <span>{brand.slice(0, cut)}{cut ? <span className="os">{brand.slice(cut)}</span> : brand}</span></>;
}

/** The logo (public/logo.svg) drawn inline, so that its gradient follows the main colour. */
export function Logo() {
  return (
    <svg viewBox="18 13 28 38" width="20" height="26" aria-hidden="true">
      <defs>
        <linearGradient id="brand-logo-g" gradientUnits="userSpaceOnUse" x1="0" y1="14" x2="0" y2="50">
          <stop offset="0" style={{ stopColor: "var(--brand-1)" }} /><stop offset="1" style={{ stopColor: "var(--brand-2)" }} />
        </linearGradient>
        <mask id="brand-logo-k" maskUnits="userSpaceOnUse" x="0" y="0" width="64" height="64">
          <rect width="64" height="64" fill="#fff" /><circle cx="32" cy="27" r="4.6" fill="#000" />
        </mask>
      </defs>
      <g fill="url(#brand-logo-g)" mask="url(#brand-logo-k)">
        <path d="M19 14H29V45a5 5 0 0 1-10 0Z" />
        <path d="M19 14H32A13 13 0 0 1 45 27A13 13 0 0 1 32 40A13 13 0 0 1 19 27Z" />
      </g>
    </svg>
  );
}


/** Main colour (Settings › General): accents, gradients, background tint and logo. */
function applyAccent(a: Accent) {
  if (a === "blue") document.documentElement.removeAttribute("data-accent");
  else document.documentElement.setAttribute("data-accent", a);
  window.dispatchEvent(new Event("printos-theme"));   // 3D views read the accent colour
}

/** Glass effect of the panels (Settings › General): none, light (default) or strong. */
function applyGlass(g: Glass) {
  document.documentElement.setAttribute("data-glass", g);
}

function applyTheme(t: Theme) {
  if (t === "system") document.documentElement.removeAttribute("data-theme");
  else document.documentElement.setAttribute("data-theme", t);
  window.dispatchEvent(new Event("printos-theme"));
}

/** Theme, main colour and glass effect: read from this browser, applied on <html>, and changed from anywhere
 *  through the printos:set-* events (Settings, palette). */
export function useAppearance() {
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("printos.theme") as Theme) || "system"; } catch { return "system"; }
  });
  const [glass, setGlass] = useState<Glass>(() => {
    try { return (localStorage.getItem("printos.glass") as Glass) || "light"; } catch { return "light"; }
  });
  const [accent, setAccent] = useState<Accent>(() => {
    try { const a = localStorage.getItem("printos.accent") as Accent; return ACCENTS.includes(a) ? a : "blue"; } catch { return "blue"; }
  });
  useEffect(() => { applyTheme(theme); try { localStorage.setItem("printos.theme", theme); } catch { /* ignore */ } }, [theme]);
  useEffect(() => { applyAccent(accent); try { localStorage.setItem("printos.accent", accent); } catch { /* ignore */ } }, [accent]);
  useEffect(() => { applyGlass(glass); try { localStorage.setItem("printos.glass", glass); } catch { /* ignore */ } }, [glass]);
  // theme and glass effect chosen in Settings › General: applied at once
  useEffect(() => {
    const on = (e: Event) => setTheme((e as CustomEvent<Theme>).detail);
    const onGlass = (e: Event) => setGlass((e as CustomEvent<Glass>).detail);
    const onAccent = (e: Event) => setAccent((e as CustomEvent<Accent>).detail);
    window.addEventListener("printos:set-theme", on);
    window.addEventListener("printos:set-glass", onGlass);
    window.addEventListener("printos:set-accent", onAccent);
    return () => {
      window.removeEventListener("printos:set-theme", on); window.removeEventListener("printos:set-glass", onGlass);
      window.removeEventListener("printos:set-accent", onAccent);
    };
  }, []);
  return { theme, setTheme, glass, setGlass, accent, setAccent };
}

export function Toasts() {
  const toasts = useStore((s) => s.toasts);
  return <div className="toasts" aria-live="polite">{toasts.map((t) => <div key={t.id} className={`toast ${t.level}`}><div className="t">{t.title}</div>{t.body && <div className="b">{t.body}</div>}</div>)}</div>;
}
