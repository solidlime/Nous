/** Astral Observatory の線画アイコン。1.5px stroke・currentColor・aria-hidden。 */
import { h, type VNode } from "preact";

export const ICONS: Record<string, string> = {
  overview: "M12 3a9 9 0 109 9M12 12l5-5M12 3v2M3 12h2",
  memory: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zm0 0v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6m-16 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
  equipment: "M12 3l7.8 4.5v9L12 21l-7.8-4.5v-9L12 3z",
  wiki: "M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3V4zm0 13a3 3 0 013-3h11",
  config: "M4 7h10M18 7h2M4 17h2M10 17h10M4 12h6M14 12h6M14 5v4M10 10v4M18 15v4",
  search: "M10.5 18a7.5 7.5 0 100-15 7.5 7.5 0 000 15zM16 16l4.5 4.5",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6L6 18",
  x: "M6 6l12 12M18 6L6 18",
  caretDown: "M6 9l6 6 6-6",
  caretRight: "M9 6l6 6-6 6",
  edit: "M17 3a2.8 2.8 0 114 4L7.5 20.5 2 22l1.5-5.5L17 3z",
  pencil: "M17 3a2.8 2.8 0 114 4L7.5 20.5 2 22l1.5-5.5L17 3z",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6",
  check: "M5 13l4 4L19 7",
  warning: "M12 4l9 16H3L12 4zm0 6v4M12 17h.01",
  refresh: "M20 11a8 8 0 10-2.3 5.7M20 4v7h-7",
  panelRight: "M4 5h16v14H4zM15 5v14",
  user: "M12 12a4 4 0 100-8 4 4 0 000 8M5 20.5a7 7 0 0114 0",
  spark: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3z",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1.5 1.5M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1.5-1.5",
  externalLink: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 01-1 1H5a1 1 0 01-1-1V7a1 1 0 011-1h5",
  terminal: "M4 5h16v14H4zM8 9l3 3-3 3M13 15h4",
  menu: "M4 7h16M4 12h16M4 17h16",
  send: "M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z",
  stop: "M6 6h12v12H6z",
  attach: "M21.44 11.05l-9.19 9.19a6 6 0 01-8.49-8.49l9.19-9.19a4 4 0 015.66 5.66l-9.2 9.19a2 2 0 01-2.83-2.83l8.49-8.48",
  copy: "M10 8h10a2 2 0 012 2v10a2 2 0 01-2 2H10a2 2 0 01-2-2V10a2 2 0 012-2zM4 16a2 2 0 01-2-2V4a2 2 0 012-2h10a2 2 0 012 2",
  arrowLeft: "M14 6l-6 6 6 6",
  arrowRight: "M10 6l6 6-6 6",
  arrowDown: "M12 5v14M6 13l6 6 6-6",
  branch: "M6 3v12M18 3a3 3 0 100 6 3 3 0 100-6M6 15a3 3 0 100 6 3 3 0 100-6M18 9a9 9 0 01-9 9",
  volume: "M4 9v6h4l5 4V5L8 9H4zM16.5 8.5a5 5 0 010 7M19 6a8 8 0 010 12",
};

export interface IconProps {
  name: string;
  size?: number;
  class?: string;
  title?: string;
}

export function Icon({ name, size = 16, class: cls, title }: IconProps): VNode<any> {
  return h(
    "svg",
    {
      class: cls ? `icon ${cls}` : "icon",
      "data-icon": name,
      viewBox: "0 0 24 24",
      width: size,
      height: size,
      fill: "none",
      stroke: "currentColor",
      "stroke-width": 1.5,
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      "aria-hidden": title ? undefined : "true",
      "aria-label": title,
      focusable: "false",
    },
    h("path", { d: ICONS[name] || "" }),
  );
}

export default Icon;
