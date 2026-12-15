// Entry point: loads the interface dictionary of the chosen language first (only that one), then the app,
// so texts translated at module level (menus, labels) are already in the right language.
import "@fontsource-variable/inter";
import "./styles.css";
import { loadDictionary } from "./lib/i18n";

loadDictionary().finally(() => import("./boot"));
