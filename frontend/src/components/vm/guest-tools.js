/**
 * Putting the guest tools in from a machine's page, in one click, when they don't run inside: for
 * Linux, Copy the one line for its family of systems (apt, dnf, zypper, apk or pacman, chosen by the server:
 * GET /api/vms/<id>/guest-tools) that installs them and turns them on; for Windows, "Insert the guest
 * tools disc" puts the virtio-win disc in its second CD drive (POST …/guest-tools/disc), downloading
 * it through the catalog first when it is not on the NAS, and says which file to run from it.
 *
 * Only for those who look after the machines (vms:manage); everyone else keeps the plain list of
 * commands. What the server said is kept per machine, so the Overview, drawn again every few
 * seconds, shows the same panel without asking again.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { formatPercent } from '../../format.js';
import { showToast } from '../../toast.js';
import { copyToClipboard } from './console.js';
import { agentInstallLines } from './details.js';
import { mayManageVms } from './rights.js';
import { agentOf, isRunning } from './words.js';

/** @typedef {{system: string, family: string, command: string, commands: string[], disc: string, disc_in?: boolean, exe: string}} ToolsHow */

/** @type {Map<string, {how: ToolsHow | null, said: string, busy: boolean, asked: boolean}>} */
const seen = new Map();
const DISC_ID = 'virtio-win';
const EXE = 'virtio-win-guest-tools.exe';

const slot = (id) => {
  let s = seen.get(id);
  if (!s) seen.set(id, (s = { how: null, said: '', busy: false, asked: false }));
  return s;
};

/** Forgets what was read (tests, and a machine whose tools came up). */
export function forgetTools(id = '') {
  if (id) seen.delete(id);
  else seen.clear();
}

/** Whether the panel shows: the machine runs and its guest tools don't answer. */
export const toolsMissing = (vm) => isRunning(vm) && !agentOf(vm)?.connected;

/** The plain list of commands, folded, as it was before (for those who can't change machines). */
function plainHtml(vm) {
  return html`<details class="vmov-how"><summary>${t('vmcv.tools_how', 'How to install the guest tools')}</summary>
    <p>${t('vmx.agent_missing', 'The guest tools are not running inside. Install them for clean shutdowns, consistent snapshots and a shared clipboard:')}</p>
    <ul class="vmx-cmds">${agentInstallLines(vm).map((line) => html`<li><code translate="no">${line}</code></li>`)}</ul></details>`;
}

function linuxHtml(how) {
  const lines = how.command ? [how.command] : how.commands;
  return html`<p>${
    how.command
      ? t('vmgt.linux_one', 'Copy this line, paste it into the machine’s terminal and press Enter:')
      : t('vmgt.linux_any', 'Copy the line for the machine’s system, paste it into its terminal and press Enter:')
  }</p>
    <ul class="vmx-cmds vmgt-lines">${lines.map(
      (line, i) => html`<li><code translate="no">${line}</code>
        <button type="button" class="btn-pill-toggle is-small${i === 0 && how.command ? ' is-primary' : ''}" data-tools="copy" data-line="${i}">${t('vmcv.copy', 'Copy')}</button></li>`
    )}</ul>
    <p class="vmx-hint">${t('vmgt.linux_after', 'The page sees the guest tools a few seconds after they start.')}</p>`;
}

function windowsHtml(how, s) {
  const exe = how.exe || EXE;
  const done = s.said || (how.disc_in ? t('vmgt.disc_set', 'The guest tools disc is in its second CD drive.') : '');
  return html`<p>${t('vmgt.win_line', 'Kiboto puts the guest tools disc in the machine. Then, in Windows, open the CD drive and run {file}.', { file: exe })}</p>
    ${done ? html`<p class="vmgt-said" role="status">${done}</p>` : ''}
    <div class="vmgt-row">
      <button type="button" class="btn-pill-toggle is-small is-primary" data-tools="disc" ${s.busy ? 'disabled' : ''}
        title="${s.busy ? t('vmgt.disc_busy', 'Putting the disc in…') : ''}">${t('vmgt.disc', 'Insert the guest tools disc')}</button>
      ${how.disc ? '' : html`<span class="vmx-hint">${t('vmgt.disc_dl', 'Downloads it first from the catalog (about 700 MB).')}</span>`}
    </div>`;
}

/**
 * The guest tools part of the Overview: "" while it does not apply, the plain commands for those who
 * can't change machines, else the one-click panel (a placeholder until the server has answered).
 */
export function toolsPanelHtml(vm, manage = mayManageVms()) {
  if (!toolsMissing(vm)) return '';
  if (!manage) return plainHtml(vm);
  const s = slot(vm.id);
  const how = s.how;
  const body = !how
    ? html`<p class="vmx-hint">${t('vmgt.reading', 'Looking up how the guest tools go into this machine…')}</p>`
    : how.system === 'windows'
      ? windowsHtml(how, s)
      : linuxHtml(how);
  return html`<section class="vmgt" data-tools-panel="${vm.id}" aria-labelledby="vmgt-h-${vm.id}">
    <h4 class="vmgt-h" id="vmgt-h-${vm.id}">${t('vmgt.title', 'Install the guest tools')}</h4>
    <p class="vmx-hint">${t('vmgt.why', 'They let Kiboto shut the machine down cleanly, hold its disk still for snapshots and share the clipboard.')}</p>
    ${body}
  </section>`;
}

/** Reads how the tools go in, once per machine; resolves true when there is something new to draw. */
export async function loadTools(vm) {
  if (!toolsMissing(vm) || !mayManageVms()) return false;
  const s = slot(vm.id);
  if (s.asked) return false;
  s.asked = true;
  const fallback = () => ({
    system: vm.os_family || 'linux',
    family: '',
    command: '',
    commands: agentLinesOnly(vm),
    disc: '',
    exe: EXE,
  });
  try {
    s.how = toolsHow(await api.get(`/api/vms/${encodeURIComponent(vm.id)}/guest-tools`)) || fallback();
  } catch {
    s.how = fallback();
  }
  return true;
}

/** The server's answer as the panel uses it, or null when it is not one. */
function toolsHow(/** @type {any} */ a) {
  if (!a || typeof a !== 'object' || Array.isArray(a) || !a.system) return null;
  const commands = Array.isArray(a.commands) ? a.commands.map(String) : [];
  const command = String(a.command || '');
  if (a.system !== 'windows' && !command && !commands.length) return null;
  const exe = String(a.exe || EXE);
  return {
    system: String(a.system),
    family: String(a.family || ''),
    command,
    commands,
    disc: String(a.disc || ''),
    disc_in: !!a.disc_in,
    exe,
  };
}

/** Without an answer from the server: the lines the page always knew (Linux), so Copy still works. */
const agentLinesOnly = (vm) => agentInstallLines(vm).map((l) => String(l).replace(/^[^:]+:\s*/, ''));

/** Follows a catalog download until it ends; resolves when the file is on the NAS. */
async function followDownload(taskId, onPct, wait = (ms) => new Promise((r) => setTimeout(r, ms))) {
  for (let i = 0; i < 2400; i += 1) {
    const tasks = await api.get('/api/vms/catalog/tasks').catch(() => []);
    const task = (Array.isArray(tasks) ? tasks : []).find((x) => x.task_id === taskId);
    if (task?.status === 'completed') return;
    if (task && ['failed', 'checksum_mismatch', 'cancelled'].includes(task.status))
      throw new Error(task.error || task.status);
    if (task) onPct(Number(task.progress_pct) || 0);
    await wait(1500);
  }
  throw new Error(t('vmx.dl_slow', 'The download did not finish.'));
}

/** Insert the guest tools disc: downloads it through the catalog when it is missing, then puts it in. */
export async function insertDisc(vm, redraw = () => {}, wait = undefined) {
  const s = slot(vm.id);
  if (s.busy) return false;
  s.busy = true;
  s.said = t('vmgt.disc_busy', 'Putting the disc in…');
  redraw();
  const id = encodeURIComponent(vm.id);
  try {
    let res;
    try {
      res = await api.post(`/api/vms/${id}/guest-tools/disc`, {});
    } catch (err) {
      if (/** @type {any} */ (err)?.error !== 'vm_tools_disc_missing') throw err;
      const dl = await api.post(`/api/vms/catalog/${DISC_ID}/download`, {});
      if (dl?.task_id && !dl?.path) {
        await followDownload(
          dl.task_id,
          (pct) => {
            s.said = t('vmgt.disc_dl_now', 'Downloading the guest tools disc… {done}', { done: formatPercent(pct) });
            redraw();
          },
          wait
        );
      }
      res = await api.post(`/api/vms/${id}/guest-tools/disc`, {});
    }
    const file = res?.exe || EXE;
    s.said = res?.inserted_now
      ? t('vmgt.disc_now', 'The disc is in. In Windows, open the CD drive and run {file}.', { file })
      : t(
          'vmgt.disc_next',
          'The disc goes in at the machine’s next start. Restart it, then run {file} from the CD drive.',
          { file }
        );
    if (s.how) s.how = { ...s.how, disc: res?.disc || s.how.disc, disc_in: true };
    return true;
  } catch (err) {
    s.said = '';
    showToast(
      t('vmgt.disc_failed', 'The disc did not go in: {error}', { error: /** @type {any} */ (err)?.message || '' }),
      'error'
    );
    return false;
  } finally {
    s.busy = false;
    redraw();
  }
}

/** @type {WeakMap<HTMLElement, () => void>} */
const redraws = new WeakMap();

/** Wires the panel's buttons inside `root` (the Overview's body, which keeps its element while its
 *  markup is drawn again), once; `redraw` draws the panel again (the newest one given is used). */
export function bindGuestTools(root, redraw) {
  const bound = redraws.has(root);
  redraws.set(root, redraw);
  if (bound) return;
  root.addEventListener('click', (e) => {
    const btn = /** @type {HTMLElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-tools]'));
    const panel = /** @type {HTMLElement | null} */ (btn?.closest('[data-tools-panel]') || null);
    if (!btn || !panel) return;
    const id = panel.dataset.toolsPanel || '';
    const how = seen.get(id)?.how;
    if (btn.dataset.tools === 'disc') return void insertDisc({ id }, () => redraws.get(root)?.());
    if (btn.dataset.tools === 'copy' && how) {
      const lines = how.command ? [how.command] : how.commands;
      const line = lines[Number(btn.dataset.line) || 0] || '';
      return void copyToClipboard(line).then((ok) =>
        showToast(
          ok
            ? t('vmgt.copied', 'Copied. Paste it into the machine’s terminal.')
            : t('vmx.copy_failed', 'This browser did not allow copying. Select the text and copy it.'),
          ok ? 'info' : 'warning'
        )
      );
    }
  });
}
