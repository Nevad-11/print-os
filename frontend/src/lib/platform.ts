// The computer PRINT OS runs on (the engine is always local): texts and examples follow it.
const ua = typeof navigator !== "undefined" ? navigator.userAgent : "";
export const OS: "windows" | "mac" | "linux" = /Windows/i.test(ua) ? "windows" : /Mac OS X|Macintosh/i.test(ua) ? "mac" : "linux";
export const pick = <T,>(v: { windows: T; mac: T; linux: T }): T => v[OS];
