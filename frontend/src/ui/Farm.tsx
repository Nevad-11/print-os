import { PrinterArt } from "./PrinterArt";
import { useEffect, useState } from "react";
import { CameraLive } from "../pages/Camera";
import { get } from "../lib/api";
import { dateTime, n1, unitOf } from "../lib/format";
import { tr } from "../lib/i18n";
import { useLoad, toast } from "../lib/store";
import { Icon } from "./Icon";

// Store photos on this device only. Scale before saving so large phone photos do not fill storage.
function photoKey(id: number) {
  return "printer-" + id;
}
async function photos(id: number, image?: Blob | null): Promise<Blob | undefined> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const req = indexedDB.open("printos.photos", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("images");
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction("images", image === undefined ? "readonly" : "readwrite");
      const store = tx.objectStore("images"),
        key = photoKey(id);
      const req = image === undefined ? store.get(key) : image ? store.put(image, key) : store.delete(key);
      tx.oncomplete = () => resolve(image === undefined ? req.result : image || undefined);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

function Events({ id }: { id: number }) {
  const { data } = useLoad(() => get(`/printers/${id}/events?limit=10`), [id]);
  return (
    <div className="stack small">
      {data?.map((e: any) => (
        <div key={e.id}>
          <span className="faint">{dateTime(e.ts)} · </span>
          {e.message || e.kind}
        </div>
      ))}
      {!data?.length && "—"}
    </div>
  );
}

export function Farm({ id, resin, printing, usage }: { id: number; resin: boolean; printing: boolean; usage: any[] }) {
  const [blob, setBlob] = useState<Blob>();
  const [url, setUrl] = useState("");
  const [live, setLive] = useState(false);
  const [events, setEvents] = useState(false);
  useEffect(() => {
    let current = true;
    photos(id)
      .then((b) => {
        if (current) setBlob(b);
      })
      .catch(() => {});
    return () => {
      current = false;
    };
  }, [id]);
  useEffect(() => {
    const next = blob ? URL.createObjectURL(blob) : "";
    setUrl(next);
    return () => {
      if (next) URL.revokeObjectURL(next);
    };
  }, [blob]);
  async function change(file?: File) {
    try {
      if (!file) {
        await photos(id, null);
        setBlob(undefined);
        return;
      }
      const bitmap = await createImageBitmap(file);
      const canvas = document.createElement("canvas");
      const k = Math.min(1, 900 / Math.max(bitmap.width, bitmap.height));
      canvas.width = Math.max(1, bitmap.width * k);
      canvas.height = Math.max(1, bitmap.height * k);
      canvas.getContext("2d")!.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      const image = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
      if (!image) throw Error();
      await photos(id, image);
      setBlob(image);
    } catch {
      toast("error", tr("Photo indisponible"));
    }
  }
  return (
    <>
      {live ? (
        <CameraLive printerId={id} printing={printing} />
      ) : (
        <div className="machine-photo">{url ? <img src={url} alt="" /> : <PrinterArt resin={resin} />}</div>
      )}
      <div className="row wrap">
        <button className="btn sm" aria-pressed={live} onClick={() => setLive(!live)}>
          <Icon name="camera" />
          {live ? tr("Fermer") : tr("Caméra")}
        </button>
        <label className="btn sm">
          {tr("Photo")}
          <input
            hidden
            type="file"
            accept="image/*"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void change(f);
              e.target.value = "";
            }}
          />
        </label>
        {url && (
          <button className="btn sm ghost" aria-label={tr("Supprimer la photo")} onClick={() => change()}>
            ×
          </button>
        )}
        <button className="btn sm ghost" aria-expanded={events} onClick={() => setEvents(!events)}>
          {tr("Historique")}
        </button>
      </div>
      {events && <Events id={id} />}
      <div className="small muted">
        {tr("Consommation")} · {tr("7 jours")} ·{" "}
        {usage.map((m) => n1(m.used) + " " + unitOf(m.kind)).join(" / ") || "—"}
      </div>
    </>
  );
}
