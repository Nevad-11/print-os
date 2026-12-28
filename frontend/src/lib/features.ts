// What exists in this copy of the interface. The desktop has everything; PRINT OS Cloud says at start-up which
// modules it serves and what the person may do there (cloud/App.tsx), so that no button leads nowhere.
// Hiding is only for comfort: the server checks every request.

/** Parts that are not everywhere ("files": a file sent straight to a printer; "storage": those a printer keeps). Names shared with backend/printos_cloud/modules.py when served there. */
export type Module = "library" | "queue" | "planner" | "slicing" | "cameras" | "assistant" | "timelapses" | "machine" | "files" | "storage" | "automations" | "discovery"
  | "analysis" | "reports" | "simulation" | "camera setup" | "failure watch";
export type Permission = "workshop.write" | "printers.command" | "cameras.view" | "printers.manage" | "devices.manage" | "members.manage" | "workspace.manage" | "automations.manage" | "assistant.use";

let served: Set<string> | null = null;
let rights: Set<string> | null = null;
let largest = { model: Infinity, print: Infinity };
let zone: string | null = null;

export function setFeatures(space: { modules: string[]; permissions: string[]; max_model: number; max_print: number; timezone: string }) {
  served = new Set(space.modules);
  rights = new Set(space.permissions);
  largest = { model: space.max_model, print: space.max_print };
  zone = space.timezone;
}

/** Largest file accepted, in bytes: said before sending rather than after. */
export const maxModel = () => largest.model;
export const maxPrint = () => largest.print;

/** Time zone of the workshop, when it is not the one of this device. */
export const workshopZone = () => (zone && zone !== Intl.DateTimeFormat().resolvedOptions().timeZone ? zone : undefined);

/** Modules that are nothing without a right. */
const ASKS: Partial<Record<Module, Permission>> = { assistant: "assistant.use", machine: "printers.command", storage: "printers.command" };

export const inCloud = () => served !== null;
export const has = (m: Module) => !served || (served.has(m) && (!ASKS[m] || can(ASKS[m])));
export const can = (p: Permission) => !rights || rights.has(p);
