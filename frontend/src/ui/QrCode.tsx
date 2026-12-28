import { useMemo } from "react";
import qrcode from "qrcode-generator";
import { tr } from "../lib/i18n";

/** QR code (SVG) of a text, drawn with qrcode-generator. */
export function QrCode({ text, size = 200 }: { text: string; size?: number }) {
  const svg = useMemo(() => {
    const q = qrcode(0, "M");
    q.addData(text);
    q.make();
    const n = q.getModuleCount(), m = 4;   // quiet zone of 4 modules
    let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) d += `M${c + m} ${r + m}h1v1h-1z`;
    return { d, n: n + 2 * m };
  }, [text]);
  return (
    <svg width={size} height={size} viewBox={`0 0 ${svg.n} ${svg.n}`} shapeRendering="crispEdges" role="img" aria-label={tr("QR code")}
      style={{ background: "#fff", borderRadius: 10, display: "block" }}>
      <path d={svg.d} fill="#000" />
    </svg>
  );
}
