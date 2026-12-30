// "Your folders and their copies" on Backup (Backup 5): each shared folder with the copies outside
// this Kiboto that hold it, "No copy outside this Kiboto" where none does, and a way to say that a folder
// is left out on purpose (a scratch or download folder), so it stops counting as unprotected.
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatDateTime } from '../format.js';

/** One folder's state in words. */
export function folderLine(f) {
  const names = (list) => list.map((c) => c.name).join(', ');
  if (f.left_out) return { key: 'left', text: t('bkf.left_out', 'Left out on purpose') };
  if ((f.copies || []).length) {
    const last = Math.max(...f.copies.map((c) => Number(c.last_ok || 0)));
    return {
      key: 'ok',
      text: last
        ? t('bkf.copied_when', 'Copied by {names}, last {when}', {
            names: names(f.copies),
            when: formatDateTime(last * 1000, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }),
          })
        : t('bkf.copied', 'Copied by {names}', { names: names(f.copies) }),
    };
  }
  if ((f.partly || []).length)
    return { key: 'part', text: t('bkf.partly', 'Partly copied by {names}', { names: names(f.partly) }) };
  return { key: 'none', text: t('bkf.none', 'No copy outside this Kiboto') };
}

const TONE = { ok: 'ok', part: 'warn', none: 'warn', left: 'idle' };

/** The line under the page's name (the SettingsBackupSafe board): how many folders have no copy elsewhere. */
export function foldersSummary(folders) {
  const missing = folders.filter((f) => folderLine(f).key === 'none').length;
  return missing
    ? t('bkf.page_missing', '{n, plural, one {# folder} other {# folders}} without a copy elsewhere', { n: missing })
    : t('bkf.page_ok', 'Every folder has a copy elsewhere');
}

/** The section: a small heading, then one row per folder (name, a dot and its state, Leave out at the end). */
export function foldersHtml(folders, canChange) {
  const rows = folders
    .map((f) => {
      const line = folderLine(f);
      const box =
        canChange && (line.key === 'none' || line.key === 'left')
          ? `<label class="bkf-left"><span class="bkf-left-full">${escapeHtml(t('bkf.skip_check', 'Skip safety check'))}</span><span class="bkf-left-short">${escapeHtml(t('bkf.skip_check_short', 'Skip check'))}</span><input type="checkbox" role="switch" class="sth-switch" data-bkf-left="${escapeHtml(f.name)}"${f.left_out ? ' checked' : ''}></label>`
          : '';
      return `<li class="bkf-row is-${line.key}"><span class="bkf-what"><strong class="bkf-name">${escapeHtml(f.name)}</strong><span class="bkf-state" data-tone="${TONE[line.key]}">${escapeHtml(line.text)}</span></span>${box}</li>`;
    })
    .join('');
  return `<section class="bkf" aria-labelledby="bkf-title"><h3 class="bkf-title" id="bkf-title">${escapeHtml(t('bkf.title', 'Your folders and their copies'))}</h3><ul class="bkf-list">${rows}</ul></section>`;
}

/** Puts the summary on the page's line, now and whenever the page opens again (settings-nav.js reads data-page-line). */
function setPageLine(text, root = document) {
  const entry = root.querySelector('.mgmt-sidebar-item[data-settings-page="backup/safe"]');
  if (!entry) return;
  const before = entry.getAttribute('data-page-line') || '';
  if (text) entry.setAttribute('data-page-line', text);
  else entry.removeAttribute('data-page-line');
  // the page is open: its line already holds the group's words, with or without the old summary
  const line = /** @type {HTMLElement | null} */ (root.querySelector('#mgmt-page-head .mgmt-page-line'));
  if (!line || entry.getAttribute('aria-current') !== 'page') return;
  const parts = (line.textContent || '').split(' · ').filter((x) => x && x !== before);
  line.textContent = [...parts, text].filter(Boolean).join(' · ');
  line.hidden = !line.textContent;
}

/**
 * Draws the section after the verdict.
 * @param {HTMLElement | null} after the verdict's mount
 * @param {boolean} [canChange] whether this person may change backups
 */
export async function renderFolders(after, canChange = true) {
  if (!after) return;
  let data;
  try {
    data = await api.get('/api/system/protection/folders');
  } catch {
    return; // not someone who may see backups
  }
  const folders = Array.isArray(data?.folders) ? data.folders : [];
  // under the verdict's card, not inside it (the board's own section)
  const card = /** @type {HTMLElement} */ (after.closest('section') || after);
  let box = /** @type {HTMLElement | null} */ (card.parentElement?.querySelector('#backup-folders') || null);
  setPageLine(folders.length ? foldersSummary(folders) : '');
  if (!folders.length) {
    box?.remove();
    return;
  }
  if (!box) {
    box = document.createElement('div');
    box.id = 'backup-folders';
    card.insertAdjacentElement('afterend', box);
  }
  box.innerHTML = foldersHtml(folders, canChange);
  box.querySelectorAll('[data-bkf-left]').forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    input.addEventListener('change', async () => {
      try {
        await api.put('/api/system/protection/folders/left-out', {
          name: input.dataset.bkfLeft,
          left_out: input.checked,
        });
      } catch (err) {
        showToast(/** @type {Error} */ (err).message, 'error');
      }
      await renderFolders(after, canChange);
    });
  });
}
