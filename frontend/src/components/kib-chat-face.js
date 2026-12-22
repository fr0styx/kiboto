/**
 * Kib's face in the empty chat: the mascot the person picked in Settings › Look › Kib, in its style and
 * with its seasonal prop, drawn by the dock mascot's own renderer so the two always match. It follows the
 * style even when the dock mascot is turned off, and redraws on the change the dock mascot follows
 * (kib:look-changed) and when another person signs in. Lazy: imported by Kib's window only.
 */
import { KibotoEventBus } from '../event-bus.js';
import { renderKibSvg, resolveSeasonalProp } from './kib-buddy-skins.js';
import { currentKibLookPrefs } from './kib-look-card.js';

/** The class the face's SVG gets: not the dock's kib-buddy-art, so none of the dock's animations or states apply. */
export const KIB_CHAT_FACE_CLASS = 'kib-chat-face-art';

/**
 * Draws the face into every .kib-chat-empty-face under root; redraws only when the style or season changed.
 * @param {ParentNode} [root]
 * @param {{ style: string, season: string }} [look]
 * @param {Date} [now]
 */
export function drawKibChatFace(root = document, look = currentKibLookPrefs(), now = new Date()) {
  const season = resolveSeasonalProp(look.season, now) || '';
  for (const box of root.querySelectorAll('.kib-chat-empty-face')) {
    const cur = box.querySelector(`svg.${KIB_CHAT_FACE_CLASS}`);
    if (cur && cur.getAttribute('data-style') === look.style && (cur.getAttribute('data-season') || '') === season)
      continue;
    box.innerHTML = renderKibSvg(look.style, look.season, { prefix: 'kbchat', className: KIB_CHAT_FACE_CLASS, now });
  }
}

let following = false;

/**
 * Draws the face now and keeps it in step with Look › Kib (once per page).
 * @param {ParentNode} [root]
 */
export function followKibChatFace(root = document) {
  drawKibChatFace(root);
  if (following) return;
  following = true;
  const redraw = () => drawKibChatFace(root);
  KibotoEventBus.on?.('kib:look-changed', redraw);
  KibotoEventBus.on?.('session:user', redraw);
  KibotoEventBus.on?.('desktop_theme:changed', redraw);
}
