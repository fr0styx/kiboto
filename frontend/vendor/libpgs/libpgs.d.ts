// Kiboto's declarations for libpgs-js 0.9.0 (MIT), which draws Blu-ray PGS picture subtitles over the
// video player. libpgs.js beside this file is the library as published on npm, unchanged. With this
// file next to it, the type check reads these declarations instead of the library. Only
// frontend/src/components/player/picture-subs.js uses it, through a lazy import.

export interface PgsRendererOptions {
  video?: HTMLVideoElement;
  canvas?: HTMLCanvasElement;
  timeOffset?: number;
  aspectRatio?: 'contain' | 'cover' | 'fill';
  subUrl?: string;
  workerUrl?: string;
  mode?: 'worker' | 'workerWithoutOffscreenCanvas' | 'mainThread';
}

export class PgsRenderer {
  constructor(options: PgsRendererOptions);
  ready: Promise<void>;
  timeOffset: number;
  loadFromUrl(url: string): Promise<void>;
  renderAtTimestamp(time: number): void;
  dispose(): void;
}
