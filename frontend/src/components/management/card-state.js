/**
 * A Settings card that could not read what it shows (setui-c). A refusal of this account is a calm
 * sentence, never an error; any other failure says what went wrong, with Try again. The card stays:
 * a card that hid itself on any error looked the same as one the person may not see.
 * Not imported by the first load: the cards that use it are their own chunks.
 */
import { t } from '../../i18n.js';
import { currentUser, hasScope } from '../../route-access.js';

/** Whether the server refused this account (not a failure: the person may not see or change it). */
export const refused = (/** @type {any} */ err) => err?.status === 403;

/**
 * Shows the card with a sentence in place of its content.
 * @param {HTMLElement | null} box the card, or the part of it that holds the content
 * @param {any} err what the read threw
 * @param {(() => unknown) | null} [retry] reads again (a real failure only)
 * @param {string} [title] the card's name, when `box` is the whole card and its heading goes too
 * @returns {HTMLElement | null}
 */
export function cardTrouble(box, err, retry = null, title = '') {
  if (!box) return null;
  const no = refused(err);
  const block = document.createElement('div');
  block.className = `state-block ${no ? 'is-readonly' : 'is-failed'}`;
  block.setAttribute('role', no ? 'note' : 'alert');
  const said = document.createElement('p');
  said.className = 'state-block-text';
  said.textContent = no
    ? t('setc.not_allowed', 'Only an administrator can see and change this.')
    : t('setc.load_failed', 'This could not be read: {reason}', {
        reason: err?.message || t('setc.no_answer', 'no answer'),
      });
  block.append(said);
  if (!no && typeof retry === 'function') {
    const again = document.createElement('button');
    again.type = 'button';
    again.className = 'btn-pill-toggle is-small';
    again.setAttribute('data-try-again', '');
    again.textContent = t('common.try_again', 'Try again');
    again.addEventListener('click', () => retry());
    block.append(again);
  }
  const parts = [];
  if (title) {
    const head = document.createElement('div');
    head.className = 'sec-row';
    const name = document.createElement('span');
    name.className = 'sec-row-sm-bold-strong';
    name.textContent = title;
    head.append(name);
    parts.push(head);
  }
  box.replaceChildren(...parts, block);
  box.hidden = false;
  return block;
}

/**
 * A card someone may read but not change (setui-c: the Power page opens for who may read the
 * hardware; its switches need system:power): its controls are drawn switched off, under a calm
 * sentence, so nothing offers what the server refuses.
 * @param {HTMLElement | null} mount the drawn card
 * @param {string} scope what changing it needs (the route's write scope)
 * @returns {boolean} true when the card is only for looking at
 */
export function lookOnly(mount, scope, user = currentUser()) {
  if (!mount || !user || hasScope(user.scopes || [], scope)) return false;
  mount.querySelectorAll('input, select, textarea, button').forEach((el) => {
    /** @type {HTMLInputElement} */ (el).disabled = true;
  });
  if (!mount.querySelector(':scope > .state-block.is-readonly')) {
    const note = document.createElement('p');
    note.className = 'state-block is-readonly state-block-text';
    note.setAttribute('role', 'note');
    note.textContent = t('state.readonly', 'You can look at this, but only an administrator can change it.');
    mount.prepend(note);
  }
  return true;
}
