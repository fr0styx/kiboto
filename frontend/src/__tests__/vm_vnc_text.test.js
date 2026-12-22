/** Text sent to a machine's clipboard over its console arrives exactly: noVNC's Provide added a NUL
 *  (and CR LF line ends) that QEMU passed on to the machine (trial: 'TO-GUEST-688066\0'). */
import { describe, it, expect } from 'vitest';
import zlib from 'node:zlib';
import RFB from '@novnc/novnc';
import { provideBody, sendTextExactly, zlibStored } from '../components/vm/vnc-text.js';

/** A stand-in for noVNC's socket: the bytes of each message flushed. */
function fakeSock() {
  const out = [];
  let q = [];
  return {
    out,
    sQpush8: (b) => q.push(b & 0xff),
    sQpush32: (n) => q.push((n >>> 24) & 0xff, (n >>> 16) & 0xff, (n >>> 8) & 0xff, n & 0xff),
    sQpushBytes: (bytes) => q.push(...bytes),
    flush: () => {
      out.push(Uint8Array.from(q));
      q = [];
    },
  };
}

/** The text a Provide message carries, read as QEMU reads it (length, then that many bytes). */
function providedText(msg) {
  expect(msg[0]).toBe(6); // client cut text
  const view = new DataView(msg.buffer);
  expect(view.getInt32(4)).toBe(-(msg.length - 8)); // extended: the length is negative
  expect(view.getUint32(8) >>> 24).toBe(0x10); // the Provide action
  expect(msg[11]).toBe(1); // text
  const body = zlib.inflateSync(msg.subarray(12), { finishFlush: zlib.constants.Z_SYNC_FLUSH });
  const size = body.readUInt32BE(0);
  return body.subarray(4, 4 + size).toString('utf8');
}

describe('text to the machine over VNC', () => {
  const text = 'TO-GUEST-688066\nzweite Zeile: äöü 你好';

  it('noVNC alone ends the text with a NUL and CR LF line ends', () => {
    const sock = fakeSock();
    RFB.messages.extendedClipboardProvide(sock, [1], [text]);
    expect(providedText(sock.out[0])).toBe(`${text.replace('\n', '\r\n')}\0`);
  });

  it('sends exactly the text once Kiboto puts the message together', () => {
    expect(sendTextExactly(RFB)).toBe(true);
    expect(sendTextExactly(RFB)).toBe(true); // once per page
    const sock = fakeSock();
    RFB.messages.extendedClipboardProvide(sock, [1], [text]);
    expect(sock.out).toHaveLength(1);
    expect(providedText(sock.out[0])).toBe(text);
    expect(() => RFB.messages.extendedClipboardProvide(sock, [2], ['x'])).toThrow();
  });

  it('carries the length and bytes of the text, and leaves a library without messages alone', () => {
    expect([...provideBody('é')]).toEqual([0, 0, 0, 2, 0xc3, 0xa9]);
    expect([...provideBody(undefined)]).toEqual([0, 0, 0, 0]);
    expect(sendTextExactly(class {})).toBe(false);
    expect(sendTextExactly(null)).toBe(false);
  });

  it('packs any size into whole zlib streams', () => {
    for (const n of [0, 1, 65535, 65536, 256 * 1024 + 3]) {
      const bytes = Uint8Array.from({ length: n }, (_, i) => (i * 7) % 256);
      expect(Buffer.compare(zlib.inflateSync(zlibStored(bytes)), Buffer.from(bytes))).toBe(0);
    }
  });
});
