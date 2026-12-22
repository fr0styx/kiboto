/**
 * Rename… on System › About and name (setcv-c, owner 14 Dec): the NAS's network name, through the
 * same path and checks as "Find this NAS by name" (PUT /api/network/nas-name). Administrators only;
 * the sheet says first that the network name and the links with it change, and that the old name
 * keeps answering for a while so bookmarks still work.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { sheetHeadHtml, wireSheetX } from '../sheet-head.js';

// the server's rule (backend/services/nas_name.py _NAME), checked here first so a bad name is never sent
const NAME = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

/** The name as the server keeps it: small letters, without ".local". */
export function cleanName(text) {
  return String(text || '')
    .trim()
    .toLowerCase()
    .replace(/\.local$/, '');
}

/** Why a name can't be used, or '' when it can. "Same" is a reason too: nothing would change. */
export function renameProblem(text, now) {
  const name = cleanName(text);
  if (!NAME.test(name))
    return t('setcv.name_rule', 'Use letters, digits and dashes (up to 63), not starting or ending with a dash.');
  if (name === cleanName(now)) return t('setcv.name_same', 'That is already its name.');
  return '';
}

function sheetHtml(now) {
  return html`<form method="dialog" class="kb-sheet-form nr-form" id="nas-rename-form" novalidate>
    ${sheetHeadHtml({ icon: 'globe', id: 'nas-rename-title', title: t('setcv.rename_title', 'Rename this Kiboto'), sub: t('fmwho.admins', 'Administrators only') })}
    <label class="oa-field" for="nas-rename-name">${t('setcv.network_name', 'Network name')}
      <input id="nas-rename-name" class="oa-input" type="text" autocomplete="off" spellcheck="false" maxlength="70" value="${now}" aria-describedby="nas-rename-what nas-rename-msg" required></label>
    <p class="nr-what" id="nas-rename-what">${t('setcv.rename_what', 'Its network name and the links with it change: {old} becomes {new}. The old name keeps answering for a while, so bookmarks still work.', { old: `${now}.local`, new: `${now}.local` })}</p>
    <p class="nr-msg" id="nas-rename-msg" role="alert"></p>
    <div class="kb-sheet-acts">
      <button type="button" class="btn-pill-toggle" id="nas-rename-cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="submit" class="btn-pill-toggle is-primary" id="nas-rename-go">${t('mw.rename', 'Rename')}</button>
    </div>
  </form>`;
}

/**
 * Opens the sheet for the name the NAS has now; resolves the new status after a rename.
 * @param {string} now
 * @param {{ done?: (st: any) => unknown }} [opts]
 */
export function openRenameNas(now, opts = {}) {
  document.getElementById('nas-rename-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'nas-rename-dialog';
  dlg.className = 'nr-dialog kb-sheet';
  dlg.setAttribute('aria-labelledby', 'nas-rename-title');
  dlg.innerHTML = sheetHtml(cleanName(now));
  document.body.appendChild(dlg);
  const $ = (id) => /** @type {any} */ (dlg.querySelector(`#${id}`));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  wireSheetX(dlg, shut);
  dlg.addEventListener('close', () => dlg.remove()); // Escape
  $('nas-rename-cancel').addEventListener('click', shut);
  const field = $('nas-rename-name');
  field.addEventListener('input', () => {
    const name = cleanName(field.value) || cleanName(now);
    $('nas-rename-what').textContent = t(
      'setcv.rename_what',
      'Its network name and the links with it change: {old} becomes {new}. The old name keeps answering for a while, so bookmarks still work.',
      { old: `${cleanName(now)}.local`, new: `${name}.local` }
    );
    $('nas-rename-msg').textContent = '';
  });
  $('nas-rename-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const problem = renameProblem(field.value, now);
    $('nas-rename-msg').textContent = problem;
    if (problem) return; // a bad name or the same one: nothing is sent
    $('nas-rename-go').disabled = true;
    try {
      const st = await api.put('/api/network/nas-name', { name: cleanName(field.value) });
      showToast(t('setcv.renamed', 'Now called {name}', { name: st.address || '' }), 'success');
      shut();
      await opts.done?.(st);
    } catch (err) {
      $('nas-rename-msg').textContent =
        err instanceof Error ? err.message : t('nas_name.failed', 'The name could not be changed.');
      $('nas-rename-go').disabled = false;
    }
  });
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  field.focus();
  field.select?.();
  return dlg;
}
