import { useState } from "react";

export function preference(key: string) {
  try {
    return localStorage.getItem("printos." + key);
  } catch {
    return null;
  }
}

export function save(key: string, value: string) {
  try {
    localStorage.setItem("printos." + key, value);
  } catch {
    /* Private browsing */
  }
}

export function useSwitch(key: string) {
  const [value, set] = useState(() => preference(key) === "1");
  return [
    value,
    (v: boolean) => {
      set(v);
      save(key, v ? "1" : "0");
    },
  ] as const;
}

export function applyDensity(dense: boolean) {
  document.documentElement.classList.toggle("dense", dense);
}

export function applyHex(hex: string) {
  const root = document.documentElement;
  const valid = /^#[0-9a-f]{6}$/i.test(hex);
  root.toggleAttribute("data-custom", valid);
  if (!valid) return;
  const rgb = hex
    .slice(1)
    .match(/../g)!
    .map((x) => parseInt(x, 16));
  const luminance = (v: number[]) =>
    v.reduce(
      (sum, n, i) => sum + [0.2126, 0.7152, 0.0722][i] * (n <= 10 ? n / 3294.6 : ((n / 255 + 0.055) / 1.055) ** 2.4),
      0,
    );
  // Keep the exact choice for the logo and adapt text contrasts to the surface.
  for (const dark of [false, true]) {
    const v = [...rgb];
    while (dark ? luminance(v) < 0.35 : luminance(v) > 0.155)
      v.forEach((n, i) => (v[i] = Math.min(255, Math.max(0, n + (dark ? 4 : -4)))));
    root.style.setProperty(dark ? "--custom-dark" : "--custom-light", "rgb(" + v.join(",") + ")");
  }
  root.style.setProperty("--custom", hex);
}
