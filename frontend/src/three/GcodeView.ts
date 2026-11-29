// Layer-by-layer preview of a sliced plate (extrusion moves coloured by feature), drawn in the
// same 3D scene as the 3D Studio (Viewer). Data: binary preview built by the engine
// (backend/printos/slicing/preview.py).
import * as THREE from "three";
import { Viewer } from "./Viewer";

export interface PreviewHeader {
  version: number; segments: number; types: string[]; simplified: boolean;
  layers: { z: number; start: number; count: number }[];
  bounds: [number, number, number, number, number, number] | null;
  bed: { x0: number; y0: number; x1: number; y1: number; z: number | null } | null;
}

/** OrcaSlicer's usual feature colours, so the preview reads like the slicer's own. */
export const FEATURE_COLOR: Record<string, string> = {
  "Outer wall": "#ff8c00", "Inner wall": "#ffd24a", "Overhang wall": "#2f6ff5", "Sparse infill": "#b03029",
  "Internal solid infill": "#9d4fd1", "Top surface": "#e5484d", "Bottom surface": "#6f8fdf", "Bridge": "#4fb3d9",
  "Internal Bridge": "#7fc6e0", "Gap infill": "#f2f2f2", "Support": "#21a050", "Support interface": "#137a3b",
  "Support transition": "#5fbf7f", "Skirt": "#16a3a3", "Brim": "#16a3a3", "Prime tower": "#9a9a9a",
  "Custom": "#8c8c8c", "Ironing": "#ff5ad9", "Other": "#8c8c8c",
};
const colorOf = (t: string) => new THREE.Color(FEATURE_COLOR[t] || "#8c8c8c");

export type ColorMode = "type" | "layer";

/** Colour of a height in [0, 1] for the "by layer" mode: blue (first layer) -> cyan -> green -> yellow -> red (top). */
export function heightColor(f: number, out = new THREE.Color()): THREE.Color {
  return out.setHSL((1 - Math.max(0, Math.min(1, f))) * 0.66, 0.85, 0.55);
}
/** CSS gradient matching heightColor, for the legend. */
export const HEIGHT_GRADIENT = "linear-gradient(90deg, hsl(238 85% 55%), hsl(178 85% 55%), hsl(118 85% 55%), hsl(58 85% 55%), hsl(0 85% 55%))";

export function parsePreview(buf: ArrayBuffer): { header: PreviewHeader; positions: Float32Array; types: Uint8Array } {
  const n = new DataView(buf).getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))) as PreviewHeader;
  const off = 4 + n;
  const positions = new Float32Array(buf, off, header.segments * 6);
  const types = new Uint8Array(buf, off + header.segments * 24, header.segments);
  return { header, positions, types };
}

export class GcodeView {
  viewer: Viewer;
  header: PreviewHeader;
  private types: Uint8Array;
  private col!: THREE.BufferAttribute;
  private below: THREE.LineSegments;
  private current: THREE.LineSegments;
  private group = new THREE.Group();
  private ends: Uint32Array = new Uint32Array(0);   // index count up to the end of each layer
  private hidden = new Set<number>();
  layer = 0;
  only = false;
  colorMode: ColorMode = "type";

  constructor(container: HTMLElement, buf: ArrayBuffer) {
    this.viewer = new Viewer(container);
    const { header, positions, types } = parsePreview(buf);
    this.header = header;
    this.types = types;
    // no feature information in the file (every move "Other"): colour by layer instead of a grey model
    this.colorMode = header.types.every((t) => t === "Other") ? "layer" : "type";
    const pos = new THREE.BufferAttribute(positions, 3);
    const col = this.col = new THREE.BufferAttribute(new Float32Array(header.segments * 6), 3);
    this.paint();
    const g1 = new THREE.BufferGeometry(), g2 = new THREE.BufferGeometry();
    for (const g of [g1, g2]) { g.setAttribute("position", pos); g.setAttribute("color", col); }
    this.below = new THREE.LineSegments(g1, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.55 }));
    this.current = new THREE.LineSegments(g2, new THREE.LineBasicMaterial({ vertexColors: true }));
    this.below.frustumCulled = this.current.frustumCulled = false;
    this.group.add(this.below, this.current);
    const bed = header.bed, b = header.bounds;
    const cx = bed ? (bed.x0 + bed.x1) / 2 : b ? (b[0] + b[3]) / 2 : 0;
    const cy = bed ? (bed.y0 + bed.y1) / 2 : b ? (b[1] + b[4]) / 2 : 0;
    this.group.position.set(-cx, -cy, 0);
    this.viewer.world.add(this.group);
    if (bed) this.viewer.setBuildVolume(bed.x1 - bed.x0, bed.y1 - bed.y0, bed.z || Math.max(10, (b?.[5] || 0) + 10));
    else if (b) this.viewer.setBuildVolume(b[3] - b[0] + 20, b[4] - b[1] + 20, b[5] + 10);
    this.rebuild();
    // camera on the printed parts (with some margin), the build volume stays drawn around them;
    // purge lines, skirt and prime tower of the start G-code left out when the file names the features
    this.viewer.world.updateMatrixWorld(true);
    const box = this.partsBox(positions) ?? new THREE.Box3().setFromObject(this.below);
    if (!box.isEmpty()) box.expandByScalar(Math.max(5, box.getSize(new THREE.Vector3()).length() * 0.15));
    this.viewer.frame(box.isEmpty() ? undefined : box);
    this.setLayer(header.layers.length - 1);
  }

  /** Bounding box (world coordinates) of the moves that belong to the parts, null when there is no such move. */
  private partsBox(p: Float32Array): THREE.Box3 | null {
    const aside = new Set(["Custom", "Other", "Skirt", "Brim", "Prime tower"]);
    const keep = this.header.types.map((t) => !aside.has(t));
    const box = new THREE.Box3(), v = new THREE.Vector3();
    for (let i = 0; i < this.types.length; i++) {
      if (!keep[this.types[i]]) continue;
      box.expandByPoint(v.set(p[i * 6], p[i * 6 + 1], p[i * 6 + 2]));
      box.expandByPoint(v.set(p[i * 6 + 3], p[i * 6 + 4], p[i * 6 + 5]));
    }
    return box.isEmpty() ? null : box.applyMatrix4(this.group.matrixWorld);
  }

  /** Vertex colours: by feature, or by layer (height gradient, every other layer a little darker so
   *  that the layers read one by one). */
  private paint() {
    const a = this.col.array as Float32Array;
    const fill = (i: number, c: THREE.Color) => { a[i * 6] = a[i * 6 + 3] = c.r; a[i * 6 + 1] = a[i * 6 + 4] = c.g; a[i * 6 + 2] = a[i * 6 + 5] = c.b; };
    if (this.colorMode === "type") {
      const palette = this.header.types.map(colorOf);
      for (let i = 0; i < this.types.length; i++) fill(i, palette[this.types[i]] || palette[0]);
    } else {
      const L = this.header.layers, c = new THREE.Color(), last = Math.max(1, L.length - 1);
      L.forEach((layer, li) => {
        heightColor(li / last, c);
        if (li % 2) c.multiplyScalar(0.78);
        for (let s = layer.start; s < layer.start + layer.count; s++) fill(s, c);
      });
    }
    this.col.needsUpdate = true;
  }

  setColorMode(m: ColorMode) {
    if (m === this.colorMode) return;
    this.colorMode = m;
    this.paint();
    this.viewer.invalidate();
  }

  /** Index of the visible segments (feature filter), ordered by layer. */
  private rebuild() {
    const L = this.header.layers;
    let n = 0;
    for (let i = 0; i < this.types.length; i++) if (!this.hidden.has(this.types[i])) n++;
    const idx = new Uint32Array(n * 2);
    this.ends = new Uint32Array(L.length);
    let k = 0;
    L.forEach((layer, li) => {
      for (let s = layer.start; s < layer.start + layer.count; s++) {
        if (this.hidden.has(this.types[s])) continue;
        idx[k++] = s * 2; idx[k++] = s * 2 + 1;
      }
      this.ends[li] = k;
    });
    const index = new THREE.BufferAttribute(idx, 1);
    this.below.geometry.setIndex(index);
    this.current.geometry.setIndex(index);
    this.apply();
  }

  private apply() {
    const li = this.layer;
    const start = li > 0 ? this.ends[li - 1] : 0, end = this.ends[li] ?? 0;
    this.below.geometry.setDrawRange(0, this.only ? 0 : start);
    this.current.geometry.setDrawRange(start, end - start);
    this.viewer.invalidate();
  }

  setLayer(i: number) {
    this.layer = Math.max(0, Math.min(this.header.layers.length - 1, i));
    this.apply();
  }

  setOnly(v: boolean) { this.only = v; this.apply(); }

  toggleType(t: number, visible: boolean) {
    if (visible) this.hidden.delete(t); else this.hidden.add(t);
    this.rebuild();
  }

  /** Segments of each feature (all layers). */
  counts(): number[] {
    const c = new Array(this.header.types.length).fill(0);
    for (let i = 0; i < this.types.length; i++) c[this.types[i]]++;
    return c;
  }

  dispose() {
    this.below.geometry.dispose(); this.current.geometry.dispose();
    (this.below.material as THREE.Material).dispose(); (this.current.material as THREE.Material).dispose();
    this.viewer.dispose();
  }
}
