// A RAW + JPEG (or HEIC) pair of one shot is one photo in Photos (backend/services/photo_raw_pairs.py):
// the JPEG or HEIC leads and names its RAW file (`raw`). Here: what the leading file is called, the
// files a Delete choice moves, and Delete's question "Both files / Only the JPEG / Only the RAW",
// Both by default. Every file still goes to the Recycle Bin of its folder, and the server checks
// each file's rights on its own.
import { html } from '../../html.js';
import { t } from '../../i18n.js';

/** @typedef {{path: string, name?: string, raw?: {path: string, name: string}|null}} PairPhoto */

/** "HEIC" or "JPEG": what the leading file of a pair is called. */
export const kindOf = (/** @type {string} */ name) => (/\.(heic|heif)$/i.test(String(name || '')) ? 'HEIC' : 'JPEG');

const nameOf = (/** @type {string} */ p) => String(p).split('/').pop() || p;

/**
 * The paths a Delete choice moves to the Recycle Bin: a photo with one file goes whatever the choice.
 * @param {PairPhoto[]} items @param {'both'|'lead'|'raw'} choice
 */
export function pathsFor(items, choice) {
  /** @type {string[]} */
  const out = [];
  for (const p of items) {
    if (!p.raw) out.push(p.path);
    else if (choice === 'both') out.push(p.path, p.raw.path);
    else out.push(choice === 'raw' ? p.raw.path : p.path);
  }
  return out;
}

/**
 * Asks which files of the pairs go to the Recycle Bin. Answers 'both', 'lead', 'raw', or null
 * (Cancel, Escape).
 * @param {PairPhoto[]} items the photos to delete (some of them pairs)
 * @param {HTMLElement} [host] where the question is drawn (the Photos window or its viewer)
 * @returns {Promise<'both'|'lead'|'raw'|null>}
 */
export function askPairDelete(items, host = document.body) {
  const pairs = items.filter((p) => p.raw);
  const kinds = [...new Set(pairs.map((p) => kindOf(p.name || p.path)))].join('/');
  const one = items.length === 1 && pairs.length === 1 ? pairs[0] : null;
  const text = one
    ? t(
        'rawp.del_one',
        'This photo is kept as two files: {lead} and {raw}. Which should go to the Recycle Bin? They can be restored there.',
        {
          lead: nameOf(one.path),
          raw: one.raw?.name || nameOf(one.raw?.path || ''),
        }
      )
    : t(
        'rawp.del_many',
        'Photos kept as two files (a RAW file beside each): {n}. Which should go to the Recycle Bin? They can be restored there.',
        {
          n: pairs.length,
        }
      );
  const back = /** @type {HTMLElement|null} */ (document.activeElement);
  const wrap = document.createElement('div');
  wrap.className = 'pa-rawask-back';
  const choice = (/** @type {string} */ value, /** @type {string} */ words, on = false) =>
    html`<label class="pa-rawask-opt"><input type="radio" name="pa-rawask" value="${value}"${on ? html` checked` : ''} /><span>${words}</span></label>`;
  wrap.innerHTML = html`<form class="pa-rawask" role="alertdialog" aria-modal="true" aria-labelledby="pa-rawask-title" aria-describedby="pa-rawask-text">
    <h2 class="pa-rawask-title" id="pa-rawask-title">${t('phb.sel_bin_title', 'Move to the Recycle Bin?')}</h2>
    <p class="pa-rawask-text" id="pa-rawask-text">${text}</p>
    <fieldset class="pa-rawask-opts">
      <legend class="sr-only">${t('phb.sel_bin_title', 'Move to the Recycle Bin?')}</legend>
      ${choice('both', t('rawp.del_both', 'Both files'), true)}
      ${choice('lead', t('rawp.del_lead', 'Only the {kind}', { kind: kinds || 'JPEG' }))}
      ${choice('raw', t('rawp.del_raw', 'Only the RAW'))}
    </fieldset>
    <div class="pa-rawask-btns">
      <button type="button" class="btn-pill-toggle is-ghost" data-rawask-cancel>${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-danger">${t('vm.delete', 'Delete')}</button>
    </div>
  </form>`;
  host.appendChild(wrap);
  const form = /** @type {HTMLFormElement} */ (wrap.querySelector('form'));
  /** @type {HTMLInputElement|null} */ (form.querySelector('input:checked'))?.focus();
  return new Promise((resolve) => {
    const done = (/** @type {'both'|'lead'|'raw'|null} */ value) => {
      wrap.remove();
      if (back?.isConnected) back.focus();
      resolve(value);
    };
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const picked = /** @type {HTMLInputElement|null} */ (form.querySelector('input:checked'));
      done(/** @type {any} */ (picked?.value || 'both'));
    });
    form.querySelector('[data-rawask-cancel]')?.addEventListener('click', () => done(null));
    wrap.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation(); // the question closes, not the viewer behind it
      done(null);
    });
    wrap.addEventListener('click', (e) => {
      if (e.target === wrap) done(null);
    });
  });
}
