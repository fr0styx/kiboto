// Files Vite imports that are not JavaScript: the type check only needs to know they exist.
declare module '*?raw' {
  const content: string;
  export default content;
}
declare module '*.css';

declare module 'virtual:mgmt-shell' {
  const html: string;
  export default html;
}
declare module 'virtual:mgmt-section/*' {
  const html: string;
  export default html;
}
// "Search settings": the index read from management-window.html (frontend/scripts/settings-index-build.mjs)
declare module 'virtual:settings-index' {
  /** [section, pane, page key, page English, tab key, tab English, route, flags, group key, group English] */
  export const places: Array<[string, string, string, string, string, string, string, number, string, string]>;
  /** [kind, key, English, description key, description English, place, anchor, flags] */
  export const entries: Array<[string, string, string, string, string, number, string, number]>;
  /** mount id -> [place, flags] */
  export const mounts: Record<string, [number, number]>;
}
// Each window's words by language (frontend/scripts/build-en-boot.mjs localePartsPlugin, langsplit-a)
declare module 'virtual:locale-part/*' {
  const words: Record<string, string>;
  export default words;
}
declare module 'virtual:locale-parts' {
  /** 'de-files' -> its words */
  export const PARTS: Record<string, () => Promise<{ default: Record<string, string> }>>;
}
