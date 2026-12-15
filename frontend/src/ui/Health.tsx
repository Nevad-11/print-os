import { useState } from "react";
import { get, isTauri } from "../lib/api";
import { bytes } from "../lib/format";
import { tr } from "../lib/i18n";
import { useLoad } from "../lib/store";
import { Badge, useAsync } from "./kit";

export function Health() {
  const { data } = useLoad(() => get("/diagnostics"), [], false);
  const [release, setRelease] = useState<{ latest: string; available: boolean }>();
  const { busy, run } = useAsync();
  return (
    <div className="stack">
      <strong>{tr("Diagnostic au démarrage")}</strong>
      {data && (
        <div className="row wrap">
          <Badge tone={data.database ? "ok" : "err"}>SQLite {data.database ? "✓" : "!"}</Badge>
          <Badge tone={data.folders ? "ok" : "err"}>
            {tr("Sauvegardes")} {data.folders ? "✓" : "!"}
          </Badge>
          <Badge tone={data.free < 512 * 1024 ** 2 ? "warn" : "ok"}>
            {tr("Espace libre")} · {bytes(data.free)}
          </Badge>
        </div>
      )}
      <div className="row wrap">
        <button
          className="btn sm"
          disabled={busy}
          onClick={() => run(async () => setRelease(await get("/updates/latest")))}
        >
          {tr("Vérifier les mises à jour")}
        </button>
        {release &&
          (release.available ? (
            <button
              className="btn primary sm"
              onClick={() =>
                run(async () => {
                  if (isTauri()) await (await import("@tauri-apps/api/core")).invoke("open_releases");
                  else
                    window.open(
                      "https://github.com/Nevad-11/print-os/releases/latest",
                      "_blank",
                      "noopener,noreferrer",
                    );
                })
              }
            >
              {tr("Télécharger")} {release.latest}
            </button>
          ) : (
            <Badge tone="ok">{tr("À jour")}</Badge>
          ))}
      </div>
      <a href="#/automations">{tr("Sauvegarde quotidienne et rapport hebdomadaire")}</a>
    </div>
  );
}
