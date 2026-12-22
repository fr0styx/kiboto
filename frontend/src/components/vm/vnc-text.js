/**
 * Text sent to a machine's clipboard over its console (VNC) arrives exactly as it was sent.
 *
 * noVNC 1.7 follows the extended clipboard's wording: it turns line ends into CR LF and adds a NUL
 * at the end of the text it provides. QEMU's VNC server passes the bytes on to the machine's
 * clipboard agent as they are (and sends the machine's text without either), so a trial found
 * 'text\0' in the machine's clipboard. This puts noVNC's Provide message together the same way,
 * without the NUL and with the text's own line ends, in a whole zlib stream of stored blocks (the
 * text is at most 256 KB; QEMU reads it to its end). Only Kiboto's consoles use noVNC, and their
 * server is always QEMU.
 */
/** noVNC's (and the protocol's) number for plain text in the extended clipboard. */
const TEXT = 1;
/** The Provide action, as noVNC's flags builder takes it. */
const PROVIDE = 1 << 28;

/** The text's UTF-8 bytes after a 4-byte big-endian length: what a Provide carries for text. */
export function provideBody(text) {
  const bytes = new TextEncoder().encode(String(text ?? ''));
  const out = new Uint8Array(4 + bytes.length);
  new DataView(out.buffer).setUint32(0, bytes.length);
  out.set(bytes, 4);
  return out;
}

/** A complete zlib stream holding `bytes` in stored (uncompressed) blocks. */
export function zlibStored(bytes) {
  const BLOCK = 65535;
  const blocks = Math.max(1, Math.ceil(bytes.length / BLOCK));
  const out = new Uint8Array(2 + blocks * 5 + bytes.length + 4);
  out.set([0x78, 0x01]); // deflate, 32 KB window, no dictionary, fastest
  let at = 2;
  for (let b = 0; b < blocks; b++) {
    const part = bytes.subarray(b * BLOCK, (b + 1) * BLOCK);
    out[at] = b === blocks - 1 ? 1 : 0; // the last block, stored
    out[at + 1] = part.length & 0xff;
    out[at + 2] = part.length >> 8;
    out[at + 3] = ~part.length & 0xff;
    out[at + 4] = (~part.length >> 8) & 0xff;
    out.set(part, at + 5);
    at += 5 + part.length;
  }
  let a = 1;
  let z = 0;
  for (const byte of bytes) {
    a = (a + byte) % 65521;
    z = (z + a) % 65521;
  }
  new DataView(out.buffer).setUint32(at, ((z << 16) | a) >>> 0); // Adler-32
  return out;
}

/**
 * Makes noVNC's clipboard Provide send the text exactly (once per page). `RFB`: the noVNC class.
 * Returns whether it is in place.
 * @param {any} RFB
 */
export function sendTextExactly(RFB) {
  const m = RFB?.messages;
  if (!m || typeof m.clientCutText !== 'function' || typeof m._buildExtendedClipboardFlags !== 'function') return false;
  if (m.kibotoExactText) return true;
  m.extendedClipboardProvide = (sock, formats, inData) => {
    if (formats.length !== 1 || formats[0] !== TEXT) throw new Error('Only text goes to the machine.');
    const deflated = zlibStored(provideBody(inData[0]));
    const data = new Uint8Array(4 + deflated.length);
    data.set(m._buildExtendedClipboardFlags([PROVIDE], formats));
    data.set(deflated, 4);
    m.clientCutText(sock, data, true);
  };
  m.kibotoExactText = true;
  return true;
}
