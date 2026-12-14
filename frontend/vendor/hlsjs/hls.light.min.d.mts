// Kiboto's declarations for hls.js 1.7.5 (Apache-2.0), the HLS player for browsers that don't play
// HLS themselves (Firefox, older Chromium). hls.light.min.mjs beside this file is the library's light ES
// module build as published (npm hls.js 1.7.5, dist/hls.light.min.mjs), unchanged; LICENSE is the
// project's and NOTICE names its authors. With this file next to it, the type check reads these
// declarations instead of the library itself. Only frontend/src/components/player/hls-engine.js
// uses it, through a lazy import, when such a browser plays a film the NAS converts.

declare const Hls: any;
export default Hls;
