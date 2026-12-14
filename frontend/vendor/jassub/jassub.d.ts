// Kiboto's declarations for JASSUB 2.5.38 (MIT), which draws styled ASS/SSA subtitles over the video
// player. jassub.js beside this file is the library as published on npm with the changes its NOTICE
// lists. With this file next to it, the type check reads these declarations instead of the library.
// Only frontend/src/components/player/styled-subs.js uses it, through a lazy import.

export interface JassubOptions {
  video?: HTMLVideoElement;
  canvas?: HTMLCanvasElement;
  subUrl?: string;
  subContent?: string;
  fonts?: Array<string | Uint8Array>;
  availableFonts?: Record<string, string | Uint8Array>;
  defaultFont?: string;
  queryFonts?: 'local' | 'localandremote' | false;
  timeOffset?: number;
  [option: string]: unknown;
}

export default class JASSUB {
  constructor(options: JassubOptions);
  ready: Promise<void>;
  timeOffset: number;
  resize(forceRepaint?: boolean, width?: number, height?: number): Promise<void>;
  destroy(err?: unknown): Promise<void>;
}
