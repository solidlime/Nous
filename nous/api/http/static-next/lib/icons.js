/* 文字アイコン（☰ / ▾ / × 等）はフォントに字形が無い環境で豆腐（⊠）になる（#302）。
 * 線画はインラインSVGで描く。stroke=currentColor なので色は CSS の color に従う。
 * 情報を持つアイコンは呼び出し側が aria-label / title を持つ（svg は aria-hidden）。 */
const NS = "http://www.w3.org/2000/svg";

export const ICONS = {
  menu: "M4 7h16M4 12h16M4 17h16", // ☰
  caretDown: "M6 9l6 6 6-6", // ▾
  caretRight: "M9 6l6 6-6 6", // ▸
  x: "M6 6l12 12M18 6L6 18", // ×
  check: "M5 13l4 4L19 7", // ✓
  arrowLeft: "M14 6l-6 6 6 6", // ←
  arrowRight: "M10 6l6 6-6 6", // →
  arrowDown: "M12 5v14M6 13l6 6 6-6", // ↓
  pencil: "M17 3a2.8 2.8 0 114 4L7.5 20.5 2 22l1.5-5.5L17 3z", // ✎
  user: "M12 12a4 4 0 100-8 4 4 0 000 8M5 20.5a7 7 0 0114 0", // 頭と肩（利用者アバター）
  volume: "M4 9v6h4l5 4V5L8 9H4zM16.5 8.5a5 5 0 010 7M19 6a8 8 0 010 12", // スピーカー（ボイス）
  branch: "M6 3v12M18 3a3 3 0 100 6 3 3 0 100-6M6 15a3 3 0 100 6 3 3 0 100-6M18 9a9 9 0 01-9 9",
  panelRight: "M4 5h16v14H4zM15 5v14", // 右サイドバー
  send: "M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z", // 送信（紙飛行機）
  stop: "M6 6h12v12H6z", // 停止（四角）
  attach: "M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48", // 添付（クリップ）
  copy: "M10 8h10a2 2 0 012 2v10a2 2 0 01-2 2H10a2 2 0 01-2-2V10a2 2 0 012-2zM4 16a2 2 0 01-2-2V4a2 2 0 012-2h10a2 2 0 012 2",
};

/** 名前 → 24x24 の線画。size は px（既定16）。未知の名前は空の path を返す
 *  （豆腐を出すより空白のほうがまし。呼び出し側のラベルは残る）。 */
export function icon(name, size = 16) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("data-icon", name);
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", ICONS[name] || "");
  svg.append(path);
  return svg;
}
