// Kib's face in the empty chat is the mascot the person picked in Settings › Look › Kib, the dock's own
// drawing in the same style and season, and it changes with Look (lookfix-6).
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { KibotoEventBus } = await import('../event-bus.js');
const { drawKibChatFace, followKibChatFace, KIB_CHAT_FACE_CLASS } = await import('../components/kib-chat-face.js');
const { renderKibSvg } = await import('../components/kib-buddy-skins.js');

const w = /** @type {any} */ (globalThis);
const JULY = new Date(2026, 6, 15); // no seasonal prop in the middle of July
const face = () => /** @type {SVGElement | null} */ (document.querySelector('.kib-chat-empty-face svg'));
const pick = (kib) => {
  w.kibotoUser = { id: 'u1', username: 'sam', preferences: { kib } };
};

beforeEach(() => {
  document.body.innerHTML =
    '<div id="kib-window"><div class="kib-chat-empty"><span class="kib-chat-empty-face" aria-hidden="true"></span><strong>Ask Kib</strong></div></div>';
});

describe('Kib’s face in the empty chat', () => {
  it('two saved styles give two different faces, each the dock’s drawing of that style', () => {
    pick({ style: 'neo-flat', season: 'off' });
    drawKibChatFace(document, undefined, JULY);
    const first = face()?.outerHTML || '';
    expect(face()?.getAttribute('data-style')).toBe('neo-flat');
    pick({ style: 'holo-prism', season: 'off' });
    drawKibChatFace(document, undefined, JULY);
    const second = face()?.outerHTML || '';
    expect(face()?.getAttribute('data-style')).toBe('holo-prism');
    expect(second).not.toBe(first);
    // the same artwork the dock draws, only with its own class so no dock animation applies
    const dock = renderKibSvg('holo-prism', 'off', { prefix: 'kbchat', className: KIB_CHAT_FACE_CLASS, now: JULY });
    expect(second).toBe(new DOMParser().parseFromString(dock, 'text/html').body.firstElementChild?.outerHTML);
    expect(face()?.classList.contains('kib-buddy-art')).toBe(false);
    expect(face()?.classList.contains(KIB_CHAT_FACE_CLASS)).toBe(true);
  });

  it('carries the seasonal prop the person chose, as the dock does', () => {
    pick({ style: 'soft-vinyl', season: 'winter' });
    drawKibChatFace(document, undefined, JULY);
    expect(face()?.getAttribute('data-style')).toBe('soft-vinyl');
    expect(face()?.getAttribute('data-season')).toBe('winter');
  });

  it('follows the style with the dock mascot switched off', () => {
    pick({ style: 'pixel-oled', season: 'off', buddy: false });
    drawKibChatFace(document, undefined, JULY);
    expect(face()?.getAttribute('data-style')).toBe('pixel-oled');
  });

  it('a change in Look › Kib redraws the open chat’s face, on the event the dock follows', () => {
    pick({ style: 'neo-flat', season: 'off' });
    followKibChatFace(document);
    expect(face()?.getAttribute('data-style')).toBe('neo-flat');
    pick({ style: 'liquid-glass', season: 'off' });
    KibotoEventBus.emit('kib:look-changed', { style: 'liquid-glass' });
    expect(face()?.getAttribute('data-style')).toBe('liquid-glass');
  });
});
