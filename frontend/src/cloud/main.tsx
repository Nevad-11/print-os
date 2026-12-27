// Entry point of PRINT OS Cloud (cloud.html): the dictionary first, then the application (see src/main.tsx).
import "../styles.css";
import "./cloud.css";
import { loadDictionary } from "../lib/i18n";

loadDictionary().finally(() => import("./boot"));
