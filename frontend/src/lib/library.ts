// Sending files to the library: one way for the Library and the 3D Studio.
import { api, upload } from "./api";
import { can, inCloud, maxModel } from "./features";
import { bytes } from "./format";
import { tr } from "./i18n";

export async function sendModel(f: File, fields: Record<string, string>) {
  if (f.size > maxModel()) throw new Error(tr("{0} : la limite est de {1} par fichier.", { 0: bytes(f.size), 1: bytes(maxModel()) }));
  return upload("/models", f, fields);
}

/** The picture of a model is drawn here, by the viewer (its code is loaded only when needed). Optional: never an error. */
export async function sendThumbnail(id: number, content: ArrayBuffer, format: string) {
  if (!can("workshop.write")) return;
  try {
    const { Viewer } = await import("../three/Viewer");
    await api(`/models/${id}/thumbnail`, { method: "PUT", raw: await Viewer.thumbnail(content, format) });
  } catch { /* the model works without it */ }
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
