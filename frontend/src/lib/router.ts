import { useEffect, useState } from "react";

export interface Route { path: string[]; query: URLSearchParams }

function parse(): Route {
  const h = window.location.hash.replace(/^#\/?/, "");
  const [p, q] = h.split("?");
  const path = (p || "dashboard").split("/").filter(Boolean);
  const query = new URLSearchParams(q || "");
  if (path[0] === "control") path[0] = "printers"; // saved links from 2.0.0
  return { path, query };
}

export function useRoute(): Route {
  const [r, setR] = useState(parse);
  useEffect(() => {
    const on = () => setR(parse());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return r;
}

export function go(path: string) {
  window.location.hash = "#/" + path.replace(/^\//, "");
}

/**
 * One-shot actions reachable from anywhere (command palette, shortcuts): "open the new-part form",
 * "open the send dialog"… A page registers the action with useIntent; runIntent navigates to the page
 * (with ?do=<id>) or, if it is already shown, triggers the action directly.
 */
const INTENT_EVENT = "printos:intent";

export function useIntent(id: string, fire: () => void) {
  useEffect(() => {
    // on mount, and on navigation: the page may already be mounted (pages stay alive on other tabs)
    const check = () => {
      const r = parse();
      if (r.query.get("do") !== id) return;
      r.query.delete("do");
      const qs = r.query.toString();
      history.replaceState(null, "", "#/" + r.path.join("/") + (qs ? "?" + qs : ""));
      fire();
    };
    check();
    const on = (e: Event) => { if ((e as CustomEvent).detail === id) fire(); };
    window.addEventListener(INTENT_EVENT, on);
    window.addEventListener("hashchange", check);
    return () => { window.removeEventListener(INTENT_EVENT, on); window.removeEventListener("hashchange", check); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
}

export function runIntent(page: string, id: string) {
  if (parse().path[0] === page) window.dispatchEvent(new CustomEvent(INTENT_EVENT, { detail: id }));
  else go(`${page}?do=${id}`);
}
