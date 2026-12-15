import { useEffect, useState } from "react";
import { get, fetchBuffer } from "../lib/api";
import { Box3, Vector3 } from "three";
import { Viewer, type SceneModel } from "../three/Viewer";
import { arrange } from "../three/layout";
import { tr } from "../lib/i18n";
import { toast } from "../lib/store";

const finishes = [
  ["PLA", 0xbfc6ce, 0.7, 0.02],
  ["PETG", 0x228789, 0.22, 0.03],
  ["ABS", 0x3e4655, 0.45, 0.05],
  ["Silk", 0xc79a54, 0.28, 0.52],
  ["Resin", 0x889eb9, 0.25, 0.07],
] as const;
const snapshot = (v: Viewer) =>
  Array.from(v.models.values(), (m) => ({ id: m.id, position: m.group.position.clone(), angle: m.group.rotation.z }));
type Pose = ReturnType<typeof snapshot>;
function bounds(m: SceneModel): Box3 {
  m.group.updateMatrix();
  return m.bbox.clone().applyMatrix4(m.group.matrix);
}

export function SceneTools({ v, id, volume }: { v: Viewer; id: string; volume: any }) {
  const [undo, setUndo] = useState<Pose[]>([]),
    [redo, setRedo] = useState<Pose[]>([]);
  const [step, setStep] = useState(5);
  const model = v.models.get(id);
  if (!model) return null;
  function refresh() {
    v.clearMeasurements();
    v.invalidate();
  }
  function change(fn: () => void) {
    const before = snapshot(v);
    setUndo((history) => history.slice(-39).concat([before]));
    fn();
    setRedo([]);
    refresh();
  }
  function restore(back: boolean) {
    const before = snapshot(v);
    const stack = back ? undo : redo;
    const pose = stack[stack.length - 1];
    if (!pose) return;
    (back ? setUndo : setRedo)(stack.slice(0, -1));
    (back ? setRedo : setUndo)((h) => h.concat([before]));
    pose.forEach((p) => {
      const m = v.models.get(p.id);
      if (m) {
        m.group.position.copy(p.position);
        m.group.rotation.z = p.angle;
      }
    });
    refresh();
  }
  function pack() {
    const parts = Array.from(v.models.values())
      .filter((m) => m.visible)
      .map((m) => {
        const size = bounds(m).getSize(new Vector3());
        return { id: m.id, width: size.x, depth: size.y, height: size.z };
      });
    const layout = arrange(parts, volume.build_x, volume.build_y, volume.build_z);
    if (!layout) return toast("warning", tr("Placement impossible sur ce plateau."));
    change(() =>
      layout.forEach(([x, y], key) => {
        const m = v.models.get(key)!;
        m.group.position.add(new Vector3(x, y, 0).sub(bounds(m).min));
      }),
    );
    v.frame();
  }
  async function exportPlate() {
    const { STLExporter } = await import("three/examples/jsm/exporters/STLExporter.js");
    const { Group } = await import("three");
    const plate = new Group();
    for (const m of v.models.values()) {
      if (!m.visible) continue;
      const pose = m.group.clone(false);
      pose.add(m.meshRoot.clone());
      plate.add(pose);
    }
    if (!plate.children.length) return;
    plate.updateMatrixWorld(true);
    const stl = new STLExporter().parse(plate, { binary: true });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([stl.buffer as ArrayBuffer], { type: "model/stl" }));
    link.download = "PrintOS.stl";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  const g = model.group;
  return (
    <section className="stack scene-tools">
      <h3>{tr("Placement")}</h3>
      <div className="row wrap">
        <select style={{ width: 86 }} value={step} onChange={(e) => setStep(Number(e.target.value))}>
          {[1, 5, 10, 25].map((x) => (
            <option key={x} value={x}>
              {x} mm
            </option>
          ))}
        </select>
        <button
          className="btn sm"
          onClick={() =>
            change(() => {
              const center = bounds(model).getCenter(new Vector3());
              g.rotation.z += Math.PI / 2;
              g.position.add(center.sub(bounds(model).getCenter(new Vector3())));
            })
          }
        >
          Z +90°
        </button>
      </div>
      <div className="row wrap">
        {["X−", "X+", "Y−", "Y+"].map((label, i) => (
          <button
            className="btn sm"
            key={label}
            onClick={() =>
              change(() => {
                g.position[i < 2 ? "x" : "y"] += (i % 2 ? 1 : -1) * step;
              })
            }
          >
            {label}
          </button>
        ))}
      </div>
      <button className="btn sm" disabled={!volume} onClick={pack}>
        {tr("Placement automatique")}
      </button>
      <div className="row wrap">
        <button className="btn sm" disabled={!undo.length} onClick={() => restore(true)}>
          {tr("Annuler")}
        </button>
        <button className="btn sm" disabled={!redo.length} onClick={() => restore(false)}>
          {tr("Rétablir")}
        </button>
      </div>
      <button className="btn sm" onClick={() => exportPlate().catch(() => toast("error", tr("Export impossible")))}>
        {tr("Exporter le plateau STL")}
      </button>
      <div className="small muted">
        {tr("Le STL conserve le placement des objets visibles. Le tranchage direct utilise les originaux.")}
      </div>
      <div className="row wrap">
        {finishes.map(([label, color, roughness, metalness]) => (
          <button
            className="btn sm"
            key={label}
            onClick={() => {
              model.meshRoot.traverse((child: any) => {
                if (child.isMesh) child.material.setValues({ color, roughness, metalness });
              });
              v.invalidate();
            }}
          >
            <i className="dot" style={{ background: "#" + color.toString(16).padStart(6, "0") }} />
            {label}
          </button>
        ))}
      </div>
    </section>
  );
}

export function Comparison({ ids }: { ids: [number, number] }) {
  const [images, setImages] = useState<string[]>([]);
  useEffect(() => {
    let cancelled = false;
    const urls: string[] = [];
    (async () => {
      for (const mid of ids) {
        const { file_format } = await get(`/models/${mid}`);
        if (cancelled) return;
        const buffer = await fetchBuffer(`/models/${mid}/file`);
        if (cancelled) return;
        const png = await Viewer.thumbnail(buffer, file_format);
        if (cancelled) return;
        urls.push(URL.createObjectURL(png));
      }
      setImages(urls);
    })().catch(() => {
      if (!cancelled) toast("warning", tr("Aperçu indisponible"));
    });
    return () => {
      cancelled = true;
      urls.forEach((url) => URL.revokeObjectURL(url));
    };
  }, [ids[0], ids[1]]);
  return (
    <div className="grid cols-2">
      {images.map((url, i) => (
        <div key={url}>
          <h3>{i ? tr("Après") : tr("Avant")}</h3>
          <img style={{ width: "100%" }} src={url} alt="" />
        </div>
      ))}
    </div>
  );
}
