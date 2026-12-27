import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";
import { ThreeMFLoader } from "three/examples/jsm/loaders/3MFLoader.js";
import { tr } from "../lib/i18n";

export interface SceneModel {
  id: string;
  name: string;
  group: THREE.Group;        // positioned on the plate
  meshRoot: THREE.Object3D;  // loaded geometry (model coordinates, Z-up)
  overlay: THREE.Group;
  field: THREE.Group;
  bbox: THREE.Box3;          // in model coordinates
  triangles: number;
  visible: boolean;
}

export interface Measurement { id: number; a: THREE.Vector3; b: THREE.Vector3; distance: number; line: THREE.Line; label: HTMLDivElement }

export const OVERLAY_STYLE: Record<string, { color: string; label: string; kind: "lines" | "tris" }> = {
  open_edges: { color: "#e5484d", label: tr("Arêtes ouvertes"), kind: "lines" },
  non_manifold: { color: "#f76b15", label: tr("Non-manifold"), kind: "lines" },
  inconsistent_normals: { color: "#8e4ec6", label: tr("Normales incohérentes"), kind: "tris" },
  self_intersections: { color: "#e5484d", label: tr("Auto-intersections"), kind: "tris" },
  thin_walls: { color: "#ffb224", label: tr("Parois fines"), kind: "tris" },
  degenerate_faces: { color: "#0090ff", label: tr("Faces dégénérées"), kind: "tris" },
};

function cssVar(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export function colormap(t: number): [number, number, number] {
  // blue -> cyan -> green -> yellow -> red
  const stops: [number, number, number][] = [[0.17, 0.29, 0.85], [0.1, 0.71, 0.79], [0.22, 0.76, 0.35], [0.91, 0.82, 0.23], [0.89, 0.25, 0.17]];
  const x = Math.min(0.9999, Math.max(0, t)) * (stops.length - 1);
  const i = Math.floor(x), f = x - i;
  const a = stops[i], b = stops[i + 1];
  return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
}

export class Viewer {
  renderer: THREE.WebGLRenderer;
  scene = new THREE.Scene();
  camera: THREE.PerspectiveCamera;
  controls: OrbitControls;
  world = new THREE.Group(); // Z-up content rotated into three's Y-up frame
  models = new Map<string, SceneModel>();
  measurements: Measurement[] = [];
  buildVolume: THREE.LineSegments | null = null;
  selected: string | null = null;
  measureMode = false;
  onChange: () => void = () => {};
  private container: HTMLElement;
  private raf = 0;
  private ro: ResizeObserver;
  private pending: THREE.Vector3 | null = null;
  private pendingMarker: THREE.Mesh | null = null;
  private grid: THREE.GridHelper;
  private mid = 1;
  private disposed = false;
  // the scene is drawn only when something changed (camera moved, model added, colours…), not 60 times a
  // second: an idle 3D view costs no CPU / GPU
  private dirty = true;

  /** Asks for one new frame (call after changing the scene from outside). */
  invalidate() { this.dirty = true; }

  constructor(container: HTMLElement) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    container.appendChild(this.renderer.domElement);
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.1, 100000);
    this.camera.position.set(180, 160, 220);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    // the wheel zoom moves the camera inside the controls' own event handler: the next controls.update()
    // in the loop then sees no movement, so every camera change asks for a frame here
    this.controls.addEventListener("change", () => { this.dirty = true; });
    this.world.rotation.x = -Math.PI / 2;
    this.scene.add(this.world);
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0x8a8f99, 1.6));
    const d1 = new THREE.DirectionalLight(0xffffff, 1.6);
    d1.position.set(1, 2, 1.5);
    const d2 = new THREE.DirectionalLight(0xffffff, 0.6);
    d2.position.set(-1.5, 0.5, -1);
    this.scene.add(d1, d2);
    this.grid = new THREE.GridHelper(400, 40, 0x888888, 0xbbbbbb);
    (this.grid.material as THREE.Material).transparent = true;
    (this.grid.material as THREE.Material).opacity = 0.35;
    this.scene.add(this.grid);
    this.applyTheme();
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(container);
    this.resize();
    this.renderer.domElement.addEventListener("pointerdown", this.onDown);
    this.renderer.domElement.addEventListener("pointerup", this.onUp);
    const loop = () => {
      if (this.disposed) return;
      this.raf = requestAnimationFrame(loop);
      if (!this.container.clientWidth) return;  // hidden (page on another tab): skip the frame
      const moved = this.controls.update();  // true while the camera moves (drag, zoom, damping)
      if (!moved && !this.dirty) return;
      this.dirty = false;
      this.renderer.render(this.scene, this.camera);
      this.updateLabels();
    };
    loop();
  }

  applyTheme() {
    this.dirty = true;
    this.scene.background = new THREE.Color(cssVar("--viewer-bg", "#eceae6"));
    // the build volume is drawn in the main colour
    if (this.buildVolume) (this.buildVolume.material as THREE.LineBasicMaterial).color.set(cssVar("--accent", "#2f5bd3"));
  }

  dispose() {
    this.disposed = true;
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.renderer.domElement.removeEventListener("pointerdown", this.onDown);
    this.renderer.domElement.removeEventListener("pointerup", this.onUp);
    this.clearMeasurements();
    this.models.forEach((m) => this.disposeObject(m.group));
    this.renderer.dispose();
    this.renderer.domElement.remove();
  }

  private disposeObject(o: THREE.Object3D) {
    o.traverse((c: any) => {
      c.geometry?.dispose?.();
      if (Array.isArray(c.material)) c.material.forEach((m: THREE.Material) => m.dispose());
      else c.material?.dispose?.();
    });
  }

  resize() {
    this.dirty = true;
    if (!this.container.clientWidth) return;  // hidden: keep the size it had, resized again when shown
    const w = this.container.clientWidth || 1, h = this.container.clientHeight || 1;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  // ------------------------------------------------------------------ models
  static parse(buffer: ArrayBuffer, ext: string): { root: THREE.Object3D; triangles: number } {
    const material = new THREE.MeshStandardMaterial({ color: 0x9aa3b2, metalness: 0.05, roughness: 0.6, side: THREE.DoubleSide, flatShading: false });
    let root: THREE.Object3D;
    ext = ext.toLowerCase();
    if (ext === "stl") {
      const g = new STLLoader().parse(buffer);
      g.computeVertexNormals();
      root = new THREE.Mesh(g, material);
    } else if (ext === "obj") {
      root = new OBJLoader().parse(new TextDecoder().decode(buffer));
      root.traverse((c: any) => { if (c.isMesh) { c.material = material; if (!c.geometry.attributes.normal) c.geometry.computeVertexNormals(); } });
    } else if (ext === "3mf") {
      // 3MF build-item transforms are applied by the loader; coordinates stay Z-up like STL/OBJ.
      root = new ThreeMFLoader().parse(buffer);
      root.traverse((c: any) => { if (c.isMesh) { c.material = material; c.geometry.computeVertexNormals(); } });
    } else {
      throw new Error(tr("Format non supporté : {0}", { 0: ext }));
    }
    let triangles = 0;
    root.traverse((c: any) => {
      if (c.isMesh) {
        const g = c.geometry as THREE.BufferGeometry;
        triangles += g.index ? g.index.count / 3 : g.attributes.position.count / 3;
      }
    });
    return { root, triangles };
  }

  addModel(name: string, buffer: ArrayBuffer, ext: string, id?: string): SceneModel {
    this.dirty = true;
    const { root, triangles } = Viewer.parse(buffer, ext);
    const group = new THREE.Group();
    const overlay = new THREE.Group();
    const field = new THREE.Group();
    group.add(root, overlay, field);
    root.updateMatrixWorld(true);
    const bbox = new THREE.Box3().setFromObject(root);
    const key = id || `m${this.mid++}`;
    // Place on the plate (z min = 0) and next to existing models along X.
    let offsetX = -bbox.min.x;
    for (const m of this.models.values()) offsetX = Math.max(offsetX, m.group.position.x + m.bbox.max.x + 10 - bbox.min.x);
    if (this.models.size === 0) offsetX = -(bbox.min.x + bbox.max.x) / 2;
    group.position.set(offsetX, -(bbox.min.y + bbox.max.y) / 2, -bbox.min.z);
    this.world.add(group);
    const m: SceneModel = { id: key, name, group, meshRoot: root, overlay, field, bbox, triangles, visible: true };
    this.models.set(key, m);
    this.selected = key;
    this.frame();
    this.onChange();
    return m;
  }

  removeModel(id: string) {
    this.dirty = true;
    const m = this.models.get(id);
    if (!m) return;
    this.world.remove(m.group);
    this.disposeObject(m.group);
    this.models.delete(id);
    if (this.selected === id) this.selected = this.models.keys().next().value ?? null;
    this.onChange();
  }

  setVisible(id: string, v: boolean) {
    this.dirty = true;
    const m = this.models.get(id);
    if (m) { m.visible = v; m.group.visible = v; this.onChange(); }
  }

  setWireframe(on: boolean) {
    this.dirty = true;
    this.models.forEach((m) => m.meshRoot.traverse((c: any) => { if (c.isMesh) c.material.wireframe = on; }));
  }

  /** Size in model units (mm) of a model's bounding box. */
  dims(id: string): [number, number, number] | null {
    const m = this.models.get(id);
    if (!m) return null;
    const s = m.bbox.getSize(new THREE.Vector3());
    return [s.x, s.y, s.z];
  }

  /** Point the camera at the visible models and the build volume, or at the given box (world coordinates). */
  frame(target?: THREE.Box3) {
    this.dirty = true;
    const box = target ? target.clone() : new THREE.Box3();
    if (!target) {
      this.models.forEach((m) => { if (m.visible) box.expandByObject(m.group); });
      if (this.buildVolume) box.expandByObject(this.buildVolume);
    }
    if (box.isEmpty()) return;
    const size = box.getSize(new THREE.Vector3()).length() || 100;
    const center = box.getCenter(new THREE.Vector3());
    this.controls.target.copy(center);
    const dir = new THREE.Vector3(0.8, 0.7, 1).normalize();
    this.camera.position.copy(center).addScaledVector(dir, size * 1.7);
    this.camera.near = size / 1000;
    this.camera.far = size * 100;
    this.camera.updateProjectionMatrix();
    const g = Math.max(100, Math.ceil(size / 50) * 50);
    this.scene.remove(this.grid);
    this.grid = new THREE.GridHelper(g * 2, 40, 0x888888, 0xbbbbbb);
    (this.grid.material as THREE.Material).transparent = true;
    (this.grid.material as THREE.Material).opacity = 0.35;
    this.scene.add(this.grid);
  }

  setBuildVolume(x: number | null, y: number | null, z: number | null) {
    this.dirty = true;
    if (this.buildVolume) { this.world.remove(this.buildVolume); this.disposeObject(this.buildVolume); this.buildVolume = null; }
    if (!x || !y || !z) return;
    const geo = new THREE.EdgesGeometry(new THREE.BoxGeometry(x, y, z));
    this.buildVolume = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: cssVar("--accent", "#2f5bd3") }));
    this.buildVolume.position.set(0, 0, z / 2);
    this.world.add(this.buildVolume);
  }

  /** Does the model's bounding box fit the build volume (no rotation considered)? */
  fits(id: string, x: number, y: number, z: number): boolean | null {
    const d = this.dims(id);
    if (!d) return null;
    return d[0] <= x && d[1] <= y && d[2] <= z;
  }

  // ------------------------------------------------------------------ analysis overlays
  setOverlays(id: string, data: Record<string, number[]>, enabled: Set<string>) {
    this.dirty = true;
    const m = this.models.get(id);
    if (!m) return;
    m.overlay.clear();
    for (const [type, coords] of Object.entries(data)) {
      const st = OVERLAY_STYLE[type];
      if (!st || !enabled.has(type) || !coords?.length) continue;
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(coords, 3));
      if (st.kind === "lines") {
        const mat = new THREE.LineBasicMaterial({ color: st.color, depthTest: false, transparent: true });
        const l = new THREE.LineSegments(geo, mat);
        l.renderOrder = 10;
        m.overlay.add(l);
      } else {
        const mat = new THREE.MeshBasicMaterial({ color: st.color, side: THREE.DoubleSide, transparent: true, opacity: 0.85, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
        const t = new THREE.Mesh(geo, mat);
        t.renderOrder = 5;
        m.overlay.add(t);
      }
    }
  }

  // ------------------------------------------------------------------ FEA field
  setField(id: string, field: { positions: number[]; indices: number[]; von_mises: number[]; displacement: number[] } | null, quantity: "von_mises" | "displacement" = "von_mises", range?: [number, number]) {
    this.dirty = true;
    const m = this.models.get(id);
    if (!m) return;
    m.field.clear();
    m.meshRoot.visible = !field;
    if (!field) return;
    const vals = field[quantity];
    let lo = Infinity, hi = -Infinity;
    for (const v of vals) { if (v < lo) lo = v; if (v > hi) hi = v; }
    if (range) [lo, hi] = range;
    const colors = new Float32Array(vals.length * 3);
    vals.forEach((v, i) => { const c = colormap(hi > lo ? (v - lo) / (hi - lo) : 0); colors.set(c, i * 3); });
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(field.positions, 3));
    geo.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));
    geo.setIndex(field.indices);
    geo.computeVertexNormals();
    m.field.add(new THREE.Mesh(geo, new THREE.MeshStandardMaterial({ vertexColors: true, side: THREE.DoubleSide, roughness: 0.7 })));
  }

  // ------------------------------------------------------------------ measurements
  private down = { x: 0, y: 0 };
  private onDown = (e: PointerEvent) => { this.down = { x: e.clientX, y: e.clientY }; };
  private onUp = (e: PointerEvent) => {
    this.dirty = true;
    if (Math.hypot(e.clientX - this.down.x, e.clientY - this.down.y) > 4) return; // it was a drag
    const hit = this.pick(e);
    if (!hit) return;
    if (!this.measureMode) {
      const id = [...this.models.values()].find((m) => { let f = false; m.group.traverse((c) => { if (c === hit.object) f = true; }); return f; })?.id;
      if (id) { this.selected = id; this.onChange(); }
      return;
    }
    const p = this.world.worldToLocal(hit.point.clone()); // Z-up mm coordinates
    if (!this.pending) {
      this.pending = p;
      this.pendingMarker = new THREE.Mesh(new THREE.SphereGeometry(1, 12, 12), new THREE.MeshBasicMaterial({ color: 0xe5484d, depthTest: false }));
      this.pendingMarker.position.copy(p);
      this.pendingMarker.scale.setScalar(this.markerSize());
      this.pendingMarker.renderOrder = 20;
      this.world.add(this.pendingMarker);
    } else {
      this.addMeasurement(this.pending, p);
      this.pending = null;
      if (this.pendingMarker) { this.world.remove(this.pendingMarker); this.disposeObject(this.pendingMarker); this.pendingMarker = null; }
    }
  };

  private markerSize() {
    const box = new THREE.Box3();
    this.models.forEach((m) => box.expandByObject(m.group));
    return Math.max(0.2, box.getSize(new THREE.Vector3()).length() / 300);
  }

  private pick(e: PointerEvent): THREE.Intersection | null {
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(ndc, this.camera);
    const targets: THREE.Object3D[] = [];
    this.models.forEach((m) => { if (m.visible) targets.push(m.meshRoot.visible ? m.meshRoot : m.field); });
    const hits = ray.intersectObjects(targets, true);
    return hits[0] || null;
  }

  private addMeasurement(a: THREE.Vector3, b: THREE.Vector3) {
    this.dirty = true;
    const geo = new THREE.BufferGeometry().setFromPoints([a, b]);
    const line = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0xe5484d, depthTest: false }));
    line.renderOrder = 20;
    this.world.add(line);
    const label = document.createElement("div");
    label.className = "badge err";
    label.style.position = "absolute";
    label.style.pointerEvents = "none";
    label.style.transform = "translate(-50%, -50%)";
    const distance = a.distanceTo(b);
    label.textContent = `${distance.toFixed(2)} mm`;
    this.container.appendChild(label);
    this.measurements.push({ id: this.mid++, a, b, distance, line, label });
    this.onChange();
  }

  clearMeasurements() {
    this.dirty = true;
    this.measurements.forEach((m) => { this.world.remove(m.line); this.disposeObject(m.line); m.label.remove(); });
    this.measurements = [];
    this.pending = null;
    if (this.pendingMarker) { this.world.remove(this.pendingMarker); this.pendingMarker = null; }
    this.onChange();
  }

  private updateLabels() {
    if (!this.measurements.length) return;
    const w = this.container.clientWidth, h = this.container.clientHeight;
    for (const m of this.measurements) {
      const mid = m.a.clone().add(m.b).multiplyScalar(0.5);
      const p = this.world.localToWorld(mid).project(this.camera);
      m.label.style.left = `${((p.x + 1) / 2) * w}px`;
      m.label.style.top = `${((1 - p.y) / 2) * h}px`;
      m.label.style.display = p.z < 1 ? "" : "none";
    }
  }

  // ------------------------------------------------------------------ thumbnails
  static async thumbnail(buffer: ArrayBuffer, ext: string, w = 480, h = 360): Promise<Blob> {
    const { root } = Viewer.parse(buffer, ext);
    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#e9e7e3");
    const g = new THREE.Group();
    g.rotation.x = -Math.PI / 2;
    g.add(root);
    scene.add(g, new THREE.HemisphereLight(0xffffff, 0x8a8f99, 1.7));
    const dl = new THREE.DirectionalLight(0xffffff, 1.6);
    dl.position.set(1, 2, 1.5);
    scene.add(dl);
    const box = new THREE.Box3().setFromObject(g);
    const size = box.getSize(new THREE.Vector3()).length() || 1;
    const center = box.getCenter(new THREE.Vector3());
    const cam = new THREE.PerspectiveCamera(35, w / h, size / 100, size * 20);
    // as close as possible with the eight corners of the part in the picture
    const from = new THREE.Vector3(0.8, 0.6, 1).normalize();
    const right = new THREE.Vector3(0, 1, 0).cross(from).normalize(), up = from.clone().cross(right);
    const tan = Math.tan(THREE.MathUtils.degToRad(cam.fov / 2));
    let distance = 0;
    for (let i = 0; i < 8; i++) {
      const v = new THREE.Vector3(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z).sub(center);
      distance = Math.max(distance, v.dot(from) + Math.max(Math.abs(v.dot(up)), Math.abs(v.dot(right)) / cam.aspect) / tan);
    }
    cam.position.copy(center).addScaledVector(from, (distance || size) * 1.1);
    cam.lookAt(center);
    const r = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
    r.setSize(w, h, false);
    r.render(scene, cam);
    const blob: Blob = await new Promise((res, rej) => r.domElement.toBlob((b) => (b ? res(b) : rej(new Error("toBlob"))), "image/png"));
    r.dispose();
    r.forceContextLoss();
    root.traverse((c: any) => { c.geometry?.dispose?.(); });
    return blob;
  }
}
