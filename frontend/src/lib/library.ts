// Sending files to the library: one way for the Library and the 3D Studio.
import { api, fetchBuffer, upload } from "./api";
import { can, inCloud, maxModel } from "./features";
import { bytes } from "./format";
import { tr } from "./i18n";

export async function sendModel(f: File, fields: Record<string, string>) {
  if (f.size > maxModel()) throw new Error(tr("{0} : la limite est de {1} par fichier.", { 0: bytes(f.size), 1: bytes(maxModel()) }));
  return upload("/models", f, fields);
}

const tried = new Set<number>();

/** The picture of a model is drawn here, by the viewer (its code is loaded only when needed). Optional: never an error. */
export async function sendThumbnail(id: number, content: ArrayBuffer, format: string): Promise<boolean> {
  if (!can("workshop.write")) return false;
  tried.add(id);
  try {
    const { Viewer } = await import("../three/Viewer");
    await api(`/models/${id}/thumbnail`, { method: "PUT", raw: await Viewer.thumbnail(content, format) });
    return true;
  } catch { return false; }          // the model works without it
}

const MOST_TO_DRAW = 30 << 20;

/** Models that did not come through this page (copied by a Bridge, sent to the API) have no picture yet: drawn one after
 *  the other, each once per visit and without downloading more than MOST_TO_DRAW. */
export async function drawMissing(models: any[], drawn: (id: number) => void, stopped: () => boolean) {
  if (!can("workshop.write")) return;
  let left = MOST_TO_DRAW;
  for (const m of models) {
    if (m.thumbnail_path || tried.has(m.id) || !m.file_size || m.file_size > left) continue;
    if (stopped()) return;
    tried.add(m.id);                 // before the download: the list may be read again meanwhile
    left -= m.file_size;
    try { if (await sendThumbnail(m.id, await fetchBuffer(`/models/${m.id}/file`), m.file_format)) drawn(m.id); } catch { /* its file cannot be read: the model says so when opened */ }
  }
}

const LARGEST_SIDE = 2560;

/** In PRINT OS Cloud a photo is redrawn before it leaves: smaller, and without what a phone writes in it (place,
 *  date, device). On the desktop it stays in the workshop: the original file is kept. */
export async function preparePhoto(f: File): Promise<File> {
  if (!inCloud() || f.type === "image/gif") return f;
  let image: ImageBitmap;
  try { image = await createImageBitmap(f); } catch { return f; }        // unknown format: the server says which it accepts
  const scale = Math.min(1, LARGEST_SIDE / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(image.width * scale);
  canvas.height = Math.round(image.height * scale);
  const g = canvas.getContext("2d")!;
  g.fillStyle = "#fff";
  g.fillRect(0, 0, canvas.width, canvas.height);
  g.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  const blob = await new Promise<Blob | null>((done) => canvas.toBlob(done, "image/jpeg", 0.9));
  if (!blob) throw new Error(tr("Préparation de la photo impossible"));
  return new File([blob], f.name.replace(/\.[^.]*$/, "") + ".jpg", { type: "image/jpeg" });
}
