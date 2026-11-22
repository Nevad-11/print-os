import { tr } from "./i18n";

/** Where a search result (or any record kind) opens, and how its kind is named. */
export const KIND_LINK: Record<string, (id: number) => string> = {
  printer: (id) => `printers/${id}`,
  material: () => "inventory/materials",
  consumable: () => "inventory/consumables",
  profile: () => "inventory/profiles",
  print: (id) => `prints/${id}`,
  model: (id) => `studio?model=${id}`,
  conversation: (id) => `assistant/${id}`,
  memory: () => "assistant?memory=1",
  queue: () => "queue",
};

export const KIND_LABEL: Record<string, string> = {
  printer: tr("Imprimante"), material: tr("Matériau"), consumable: tr("Consommable"), profile: tr("Profil"), print: tr("Impression"),
  model: tr("Modèle 3D"), conversation: tr("Conversation"), memory: tr("Mémoire"), queue: tr("File d'attente"),
};

export const linkOf = (r: { kind: string; id: number }) => KIND_LINK[r.kind]?.(r.id) || "dashboard";

/** Printer commands as announced by the engine. */
export type Cmd = "pause" | "resume" | "stop" | "camera_on" | "camera_off";
export const CMD_ICON: Record<Cmd, string> = { pause: "pause", resume: "play", stop: "stop", camera_on: "camera", camera_off: "camera" };
export const cmdLabel = (c: string) => ({
  pause: tr("Pause"), resume: tr("Reprendre"), stop: tr("Arrêter l'impression"),
  camera_on: tr("Activer le flux caméra"), camera_off: tr("Couper le flux caméra"),
} as Record<string, string>)[c] || c;
