import { Children, isValidElement, useState, type ReactNode } from "react";
import { preference, save } from "../lib/preferences";
import { tr } from "../lib/i18n";
import { Icon } from "./Icon";

export function Board({ children }: { children: ReactNode }) {
  const widgets = Children.toArray(children).filter(isValidElement);
  const keys = widgets.map((w) => String(w.key).replace(/^\.\$/, ""));
  const [editing, setEditing] = useState(false);
  const [stored, setStored] = useState(() => preference("board") || "");
  const [hidden, setHidden] = useState(() => (preference("hidden") || "").split(",").filter(Boolean));
  const order = Array.from(new Set([...stored.split(","), ...keys])).filter((k) => keys.includes(k));
  function move(key: string, index: number) {
    if (!order.includes(key) || index < 0 || index >= order.length) return;
    const next = order.filter((k) => k !== key);
    next.splice(index, 0, key);
    setStored(next.join(","));
    save("board", next.join(","));
  }
  return (
    <>
      <div className="board-tools row">
        {editing && (
          <button
            className="btn sm"
            onClick={() => {
              setStored("");
              setHidden([]);
              save("board", "");
              save("hidden", "");
            }}
          >
            {tr("Réinitialiser")}
          </button>
        )}
        <button className="btn sm ghost" aria-pressed={editing} onClick={() => setEditing(!editing)}>
          <Icon name="settings" size={14} />
          {editing ? tr("Terminer") : tr("Personnaliser")}
        </button>
      </div>
      <div className="board">
        {order.map((key, index) => {
          const widget = widgets[keys.indexOf(key)];
          const visible = !hidden.includes(key);
          if (!editing && !visible) return null;
          return (
            <section
              key={key}
              draggable={editing}
              onDragStart={(e) => e.dataTransfer.setData("text/printos", key)}
              onDragOver={(e) => {
                if (editing) e.preventDefault();
              }}
              onDrop={(e) => {
                if (editing) move(e.dataTransfer.getData("text/printos"), index);
              }}
            >
              {editing && (
                <div className="row board-edit">
                  <label className="check">
                    <input
                      type="checkbox"
                      checked={visible}
                      onChange={() => {
                        const next = visible ? hidden.concat(key) : hidden.filter((k) => k !== key);
                        setHidden(next);
                        save("hidden", next.join(","));
                      }}
                    />
                    {tr("Afficher")}
                  </label>
                  <span className="spacer" />
                  <button className="btn sm" disabled={!index} onClick={() => move(key, index - 1)}>
                    {tr("Monter")}
                  </button>
                  <button className="btn sm" disabled={index === order.length - 1} onClick={() => move(key, index + 1)}>
                    {tr("Descendre")}
                  </button>
                </div>
              )}
              {widget}
            </section>
          );
        })}
      </div>
    </>
  );
}
