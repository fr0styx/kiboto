// Kiboto: JASSUB's frame-rate overlay (dist/debug.js, which needs the CommonJS package "throughput")
// is left out. Kiboto never turns on JASSUB's debug option, so this class is never made.
export class Debug {
  constructor() {
    throw new Error('JASSUB debug output is not included in Kiboto');
  }
}
