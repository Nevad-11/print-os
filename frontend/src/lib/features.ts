// What exists in this copy of the interface. The desktop has everything; PRINT OS Cloud says at start-up which
// modules it serves and what the person may do there (cloud/App.tsx), so that no button leads nowhere.
// Hiding is only for comfort: the server checks every request.

/** Parts that are not everywhere. Names shared with backend/printos_cloud/modules.py when served there. */
export type Module = "library" | "queue" | "slicing" | "cameras" | "assistant" | "machine" | "files" | "automations" | "discovery"
  | "analysis" | "simulation";
export type Permission = "workshop.write" | "printers.command" | "printers.manage" | "devices.manage" | "members.manage" | "workspace.manage";

let served: Set<string> | null = null;
let rights: Set<string> | null = null;
let largest = Infinity;

export function setFeatures(modules: string[], permissions: string[], maxModel: number) {
  served = new Set(modules);
  rights = new Set(permissions);
  largest = maxModel;
}

/** Largest 3D file accepted, in bytes: said before sending rather than after. */
export const maxModel = () => largest;

export const inCloud = () => served !== null;
export const has = (m: Module) => !served || served.has(m);
export const can = (p: Permission) => !rights || rights.has(p);
