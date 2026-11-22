import { useEffect, useState } from "react";

export interface Route { path: string[]; query: URLSearchParams }

function parse(): Route {
  const h = window.location.hash.replace(/^#\/?/, "");
  const [p, q] = h.split("?");
  return { path: (p || "dashboard").split("/").filter(Boolean), query: new URLSearchParams(q || "") };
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
    const r = parse();
    if (r.query.get("do") === id) {
      r.query.delete("do");
      const qs = r.query.toString();
      history.replaceState(null, "", "#/" + r.path.join("/") + (qs ? "?" + qs : ""));
      fire();
    }
    const on = (e: Event) => { if ((e as CustomEvent).detail === id) fire(); };
    window.addEventListener(INTENT_EVENT, on);
    return () => window.removeEventListener(INTENT_EVENT, on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
}

export function runIntent(page: string, id: string) {
  if (parse().path[0] === page) window.dispatchEvent(new CustomEvent(INTENT_EVENT, { detail: id }));
  else go(`${page}?do=${id}`);
}
