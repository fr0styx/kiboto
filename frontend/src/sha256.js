/**
 * SHA-256 and HMAC-SHA256, synchronous: the page signs the addresses it puts in markup (a picture's
 * src, a download link) as it builds them (ADR 0025), and WebCrypto only answers later.
 */

const ror = (x, n) => (x >>> n) | (x << (32 - n));
const frac = (x) => ((x % 1) * 2 ** 32) >>> 0;
const PRIMES = [];
for (let n = 2; PRIMES.length < 64; n++) if (PRIMES.every((p) => n % p)) PRIMES.push(n);
// the first 32 bits of the fractional parts of the cube roots (K) and square roots (H0) of the primes
const K = PRIMES.map((p) => frac(Math.cbrt(p)));
const H0 = PRIMES.slice(0, 8).map((p) => frac(Math.sqrt(p)));

/** @param {Uint8Array} bytes @returns {Uint8Array} */
export function sha256(bytes) {
  const n = bytes.length;
  const words = (((n + 8) >> 6) + 1) << 4;
  const w = new Uint32Array(words);
  for (let i = 0; i < n; i++) w[i >> 2] |= bytes[i] << (24 - (i & 3) * 8);
  w[n >> 2] |= 0x80 << (24 - (n & 3) * 8);
  w[words - 2] = Math.floor(n / 0x20000000);
  w[words - 1] = n * 8;
  const h = Uint32Array.from(H0);
  const m = new Uint32Array(64);
  for (let off = 0; off < words; off += 16) {
    for (let t = 0; t < 64; t++) {
      if (t < 16) m[t] = w[off + t];
      else {
        const a = m[t - 15];
        const b = m[t - 2];
        m[t] = m[t - 16] + (ror(a, 7) ^ ror(a, 18) ^ (a >>> 3)) + m[t - 7] + (ror(b, 17) ^ ror(b, 19) ^ (b >>> 10));
      }
    }
    let [a, b, c, d, e, f, g, k] = h;
    for (let t = 0; t < 64; t++) {
      const t1 = (k + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[t] + m[t]) | 0;
      const t2 = ((ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
      k = g;
      g = f;
      f = e;
      e = (d + t1) | 0;
      d = c;
      c = b;
      b = a;
      a = (t1 + t2) | 0;
    }
    [a, b, c, d, e, f, g, k].forEach((v, i) => (h[i] += v));
  }
  const out = new Uint8Array(32);
  for (let i = 0; i < 32; i++) out[i] = h[i >> 2] >>> (24 - (i & 3) * 8);
  return out;
}

const utf8 = (s) => new TextEncoder().encode(s);

/** HMAC-SHA256 of `message` under `key` (both text, as UTF-8), in lowercase hex. */
export function hmacSha256Hex(key, message) {
  /** @type {Uint8Array} */
  let k = utf8(key);
  if (k.length > 64) k = sha256(k);
  const inner = new Uint8Array(64);
  const outer = new Uint8Array(64);
  for (let i = 0; i < 64; i++) {
    inner[i] = (k[i] || 0) ^ 0x36;
    outer[i] = (k[i] || 0) ^ 0x5c;
  }
  const msg = utf8(message);
  const first = new Uint8Array(64 + msg.length);
  first.set(inner);
  first.set(msg, 64);
  const second = new Uint8Array(96);
  second.set(outer);
  second.set(sha256(first), 64);
  return Array.from(sha256(second), (b) => b.toString(16).padStart(2, '0')).join('');
}
