// Who is signed in, and what they may open.
import { createContext, useContext, useEffect, useState } from "react";
import { account } from "../lib/api";
import { toast } from "../lib/store";

export interface Plan { key: string; name: string; limits: Record<"workspaces" | "members" | "bridges" | "printers" | "storage_mb" | "assistant_messages", number | null> }
export interface Space {
  id: string; name: string; timezone: string; role: "admin" | "operator" | "viewer"; permissions: string[];
  /** Closed to me until I turn the second factor on, which its organisation asks for. */ locked: boolean;
  organization: { id: string; name: string }; plan: Plan;
}
export interface OpenSpace extends Space { usage: Record<keyof Plan["limits"], number>; modules: string[]; max_model: number; max_print: number;
  /** The automations of this workspace may write to me. */ emails: boolean }
export interface Organization { id: string; name: string; kind: "personal" | "business"; role: string; permissions: string[]; plan: Plan; workspaces: number; /** Asked of every member. */ factor_required: boolean;
  /** State of the paid subscription, for those who manage it; null: none. */ subscription: string | null }
export interface Me {
  user: { id: string; email: string; name: string; lang: string; verified: boolean; second_factor: { /** This service offers it. */ available: boolean; on: boolean; /** Recovery codes left. */ codes: number } };
  organizations: Organization[];
  workspaces: Space[];
  /** Subscriptions can be bought on this service. */ billing: boolean;
}

export const Session = createContext<{ me: Me; space: OpenSpace; reload: () => Promise<void> }>(null as never);
export const useSession = () => useContext(Session);

const KEY = "printos.cloud.workspace";

/** The workspace opened last on this browser, if it is still accessible. */
export function lastSpace(me: Me): Space | undefined {
  let id: string | null = null;
  try { id = localStorage.getItem(KEY); } catch { /* storage unavailable */ }
  return me.workspaces.find((w) => w.id === id) || me.workspaces.find((w) => !w.locked) || me.workspaces[0];
}

/** Changes workspace. The page starts again, so nothing of the previous one stays on screen or in memory. */
export function openSpace(id: string, page = "dashboard") {
  try { localStorage.setItem(KEY, id); } catch { /* storage unavailable */ }
  history.replaceState(null, "", `/#/${page}`);
  window.location.reload();
}

/** What the service says to everybody, signed in or not. The links are those that whoever runs it has given. */
export interface PublicConfig { signup: "open" | "invite" | "closed"; password_min: number; /** Subscriptions can be bought on this service. */ billing: boolean; links: Partial<Record<"download" | "terms" | "privacy" | "contact", string>> }
let config: Promise<PublicConfig> | null = null;
export function usePublicConfig(): PublicConfig | null {
  const [c, setC] = useState<PublicConfig | null>(null);
  useEffect(() => {
    config ??= account<PublicConfig>("/auth/config");
    config.then(setC).catch((e) => { config = null; toast("error", e.message); });
  }, []);
  return c;
}

export const timezone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } };
