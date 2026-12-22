/**
 * Copy files out of a running machine onto the NAS ("Copy files out…" in a machine's "⋯" menu): the
 * path of a file (or, in Linux, a folder) inside it, the NAS folder to copy into (the folder picker),
 * then the copy's progress, which the Jobs centre shows too. The server reads through the machine's
 * guest tools (GET and POST /api/vms/<id>/copy-out). While they can't, the dialog says what to do
 * and Copy stays off, saying why.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { openVmDialog } from './dialog.js';
import { followVmJob, progressHtml, showProgress } from './jobs.js';
import { refusalText } from './words.js';

/** @typedef {{ ready: boolean, reason: string, system: string, folders: boolean }} CopyState */

/** What the dialog says about the machine's guest tools: why it can't copy, or what it copies. */
export function stateWords(/** @type {CopyState | null} */ s) {
  if (!s) return t('vmcp.checking', 'Checking the guest tools…');
  if (s.reason === 'off') return t('vmcp.e_off', 'Start the machine and install its guest tools to copy files out.');
  if (s.reason === 'no_file_access')
    return t(
      'vmcp.e_no_files',
      'The guest tools in this machine don’t allow reading files. Turn on their file commands, then try again.'
    );
  if (!s.ready)
    return t(
      'vmcp.no_agent_how',
      'Install the guest tools in the machine to copy files out of it. The Overview shows how.'
    );
  return s.folders
    ? t('vmcp.ready_folders', 'Kiboto copies a file or a whole folder through the machine’s guest tools.')
    : t('vmcp.ready_files', 'Kiboto copies one file at a time through the machine’s guest tools.');
}

/** An example path in the machine's own form. */
export const examplePath = (/** @type {CopyState | null} */ s) =>
  s?.system === 'windows' ? 'C:\\Users\\sam\\Documents\\report.pdf' : '/home/sam/Documents';

/** Why Copy can't be pressed yet, or '' when it can. */
export function whyNotYet(/** @type {CopyState | null} */ s, path = '', dest = '') {
  if (!s) return t('vmcp.checking', 'Checking the guest tools…');
  if (!s.ready) return stateWords(s);
  if (!path.trim()) return t('vmcp.need_path', 'Type the path inside the machine first.');
  if (!dest) return t('vmcp.need_dest', 'Choose the folder to copy into first.');
  return '';
}

/** The dialog. `browse(start, picked)`: the folder picker (window.openFolderBrowser). */
export function openCopyOutDialog(vm, browse = /** @type {any} */ (window).openFolderBrowser) {
  /** @type {CopyState | null} */
  let state = null;
  let dest = '';
  let busy = false;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-copy-out',
    title: t('vmcp.title', 'Copy files out of {name}', { name: vm.name }),
    body: html`<p class="vmx-hint" data-x="state" role="status">${stateWords(null)}</p>
      <label class="vmx-label" for="vmcp-path">${t('vmcp.path', 'Path inside the machine')}</label>
      <input id="vmcp-path" class="vmx-input" type="text" maxlength="4096" spellcheck="false" autocomplete="off" translate="no" aria-describedby="vmcp-path-hint" />
      <p class="vmx-hint" id="vmcp-path-hint"></p>
      <label class="vmx-label" for="vmcp-dest">${t('vmcp.dest', 'Copy into')}</label>
      <div class="vmgt-row">
        <input id="vmcp-dest" class="vmx-input" type="text" readonly placeholder="${t('vmcp.dest_none', 'A folder on this Kiboto')}" translate="no" />
        <button type="button" class="btn-pill-toggle is-small" data-x="pick">${t('vmcp.choose', 'Choose…')}</button>
      </div>
      ${progressHtml()}`,
    footer: html`<button type="button" class="btn-pill-toggle is-small" data-x="cancel">${t('common.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-x="go">${t('vmcp.go', 'Copy')}</button>`,
  });
  const $ = (/** @type {string} */ sel) => /** @type {HTMLElement} */ (modal.querySelector(sel));
  const path = /** @type {HTMLInputElement} */ ($('#vmcp-path'));
  const go = /** @type {HTMLButtonElement} */ ($('[data-x="go"]'));
  const sync = () => {
    const why = busy ? t('vmcp.working', 'Copying…') : whyNotYet(state, path.value, dest);
    go.disabled = !!why;
    go.title = why;
    $('[data-x="state"]').textContent = stateWords(state);
    path.placeholder = examplePath(state);
    $('#vmcp-path-hint').textContent =
      state?.folders || !state
        ? t('vmcp.path_hint', 'The full path of a file or folder, for example {path}.', { path: examplePath(state) })
        : t('vmcp.path_hint_file', 'The full path of one file, for example {path}.', {
            path: state.system === 'windows' ? examplePath(state) : '/home/sam/Documents/report.pdf',
          });
  };
  path.addEventListener('input', sync);
  const pick = () =>
    typeof browse === 'function' &&
    browse(dest || '', (/** @type {string} */ p) => {
      if (!p) return;
      dest = p;
      /** @type {HTMLInputElement} */ ($('#vmcp-dest')).value = p;
      sync();
    });
  $('[data-x="pick"]').addEventListener('click', pick);
  $('#vmcp-dest').addEventListener('click', pick);
  $('[data-x="cancel"]').addEventListener('click', close);
  go.addEventListener('click', async () => {
    if (whyNotYet(state, path.value, dest) || busy) return;
    busy = true;
    sync();
    try {
      const res = await api.post(`/api/vms/${encodeURIComponent(vm.id)}/copy-out`, {
        path: path.value.trim(),
        destination_dir: dest,
      });
      const end = await followVmJob(res.job_id, (job) => showProgress(modal, job, t('vmcp.working', 'Copying…')));
      if (end.status === 'error') throw new Error(end.error || t('vmx.err_generic', 'It stopped with an error.'));
      if (end.status === 'done') {
        showToast(
          t('vmcp.done', '{name} was copied into {folder}.', { name: res.name, folder: dest.split('/').pop() || dest }),
          'success'
        );
        close();
      }
    } catch (err) {
      showToast(t('vmcp.failed', 'The copy did not finish: {error}', { error: refusalText(err) }), 'error');
    } finally {
      busy = false;
      if (modal.isConnected) sync();
    }
  });
  sync();
  api
    .get(`/api/vms/${encodeURIComponent(vm.id)}/copy-out`)
    .then((/** @type {any} */ s) => {
      state = {
        ready: !!s?.ready,
        reason: String(s?.reason || ''),
        system: String(s?.system || ''),
        folders: !!s?.folders,
      };
    })
    .catch(() => {
      state = { ready: false, reason: 'no_agent', system: '', folders: false };
    })
    .finally(() => {
      if (modal.isConnected) sync();
    });
  path.focus();
  return modal;
}
