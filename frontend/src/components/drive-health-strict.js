/**
 * Drive Health settings: how strict Drive Health is, one choice for the whole machine. Home keeps
 * the usual thresholds; Careful warns earlier (any replaced sector, any media error, wear past
 * 80%, any rise of an error count; docs/STORAGE.md has the full list). Kept on the server
 * (/api/drives/strictness); a person who may not change it is told so by the server's refusal.
 * A server without the setting shows nothing here.
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';

export const STRICT_URL = '/api/drives/strictness';
export const MODES = ['home', 'careful'];

function option(mode, current, label, hint) {
  return `<label class="dhk-opt"><input type="radio" name="dh-strict" value="${mode}"${mode === current ? ' checked' : ''}> <span><strong>${escapeHtml(label)}</strong> <span class="dhk-hint">${escapeHtml(hint)}</span></span></label>`;
}

/** The two choices, the saved one ticked. */
export function strictHtml(mode) {
  const current = mode === 'careful' ? 'careful' : 'home';
  return `<fieldset class="dhk"><legend>${escapeHtml(t('dhk.title', 'How strict Drive Health is'))}</legend>
    ${option('home', current, t('dhk.home', 'Home'), t('dhk.home_hint', 'The usual thresholds: it warns when a drive shows real trouble.'))}
    ${option('careful', current, t('dhk.careful', 'Careful'), t('dhk.careful_hint', 'Warns earlier: any replaced sector, any media error, wear past 80% and any rise of an error count.'))}
  </fieldset>`;
}

/** Reads the setting into `host` and saves a change at once; `onSaved(mode)` after it was kept. */
export async function mountStrictness(host, onSaved) {
  if (!host) return;
  const cfg = await api.get(STRICT_URL).catch(() => null);
  if (!cfg || !MODES.includes(cfg.mode)) {
    host.hidden = true;
    return;
  }
  let current = cfg.mode;
  host.hidden = false;
  host.innerHTML = strictHtml(current);
  host.querySelectorAll('input[name="dh-strict"]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    input.addEventListener('change', async () => {
      if (!input.checked || input.value === current) return;
      try {
        const saved = await api.put(STRICT_URL, { mode: input.value });
        current = saved && MODES.includes(saved.mode) ? saved.mode : input.value;
        showToast(t('dhk.saved', 'Saved. The drives are judged again.'), 'success');
        onSaved?.(current);
      } catch (err) {
        showToast(
          t('dhk.failed', "That didn't save: {error}", { error: /** @type {Error} */ (err)?.message || '' }),
          'error'
        );
        const back = /** @type {HTMLInputElement | null} */ (host.querySelector(`input[value="${current}"]`));
        if (back) back.checked = true;
      }
    });
  });
}
