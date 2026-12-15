/**
 * Video settings' small parts (the VideosSettings board): a card of the grid, a line with its words
 * on the left and its control on the right, a switch, the "New" badge and a button that shows or
 * hides a part of a card. videos-settings.js, -library.js, -online.js, -gpu.js and -offline.js draw
 * their cards with them, so every card looks and reads the same.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const newBadge = () => html`<span class="vset-new">${t('dhe.new_badge', 'New')}</span>`;

/** A card: its title (and badge), then its body in a box that can be drawn again on its own. */
export function card(id, title, body, badge = '') {
  return html`<section class="vset-card" data-vset-sec="${id}" aria-labelledby="vset-${id}-h">
    <h4 class="vset-h" id="vset-${id}-h">${title}${badge}</h4>
    <div class="vset-body" data-vset-body="${id}">${body}</div>
  </section>`;
}

/** The words of a line: a bold label, a badge, and a note under it. */
export function words(label, note = '', badge = '') {
  return html`<span class="vset-l"><b>${label}${badge}</b>${note ? html`<small>${note}</small>` : ''}</span>`;
}

/**
 * A line whose control is a switch (or another control inside the same label, so a click on the
 * words works it too). control: the html`` of the input or select.
 */
export function line(label, note, control, badge = '') {
  return html`<label class="vset-line">${words(label, note, badge)}${control}</label>`;
}

/** A line whose right side is not a form control (a value, a link, a button). */
export function plainLine(label, note, end, badge = '') {
  return html`<div class="vset-line">${words(label, note, badge)}${end}</div>`;
}

/**
 * A button that shows or hides the part `id` of the page (aria-expanded follows it); bindSettings
 * does the showing. `cls` adds the button's look.
 */
export function toggleButton(id, label, cls = 'vset-link') {
  return html`<button type="button" class="${cls}" data-vset-toggle="${id}" aria-controls="${id}" aria-expanded="false">${label}</button>`;
}
