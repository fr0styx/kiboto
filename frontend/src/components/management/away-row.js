/**
 * Away from home's cards as compact rows (lookfix-8, the SettingsAway board): a row shows its title,
 * a status line and one control; a card's details wait behind a button at the row's right
 * ("Change…", "Add an app…", "Invite…") and open under its words. A card drawn again (after an
 * action, or the next look) keeps what was open.
 */
import { escapeHtml } from '../../utils.js';

const opened = new Set();

/** Whether the part with this id is open. */
export function isMoreOpen(id) {
  return opened.has(id);
}

/** The button that shows or hides the part with this id. */
export function moreButton(id, label) {
  const on = opened.has(id);
  return `<button type="button" class="btn-pill-toggle is-small" data-away-more="${escapeHtml(id)}" aria-expanded="${on ? 'true' : 'false'}" aria-controls="${escapeHtml(id)}">${escapeHtml(label)}</button>`;
}

/** The part's opening tag: hidden until its button is pressed. */
export function morePart(id) {
  return `<div class="away-more" id="${escapeHtml(id)}"${opened.has(id) ? '' : ' hidden'}>`;
}

/** One listener on the card for its buttons. */
export function bindMore(card) {
  if (!card || card.dataset.awayMore) return;
  card.dataset.awayMore = '1';
  card.addEventListener('click', (e) => {
    const b = e.target instanceof Element ? e.target.closest('[data-away-more]') : null;
    if (!b) return;
    const id = b.getAttribute('data-away-more') || '';
    const show = b.getAttribute('aria-expanded') !== 'true';
    b.setAttribute('aria-expanded', String(show));
    const part = card.ownerDocument.getElementById(id);
    if (part) part.hidden = !show;
    if (show) opened.add(id);
    else opened.delete(id);
  });
}
