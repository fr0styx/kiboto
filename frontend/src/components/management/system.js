/**
 * Mission Control: System info, updates, revert, diagnostics bundle.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import { drawUpdateSummary, keepRevertReachable, notReadyReason } from './update-status.js';
import { bringToFront, makeDraggable } from '../dock.js';
import { api } from '../../api.js';
import { postWithOwnPassword } from '../admin-password.js';
import { showToast, showConfirmToast, showPromptToast } from '../../toast.js';
import { escapeHtml, copyTextToClipboard } from '../../utils.js';
import { applyTranslations, loadTexts, t } from '../../i18n.js';
import { resolveParams, serverSaid } from '../../server-text.js';
import { collectClientEnvironment, getClientLogs } from '../../client-logger.js';
import { formatDateTime, formatTime, formatUptime } from '../../format.js';
import { setIconLabel } from '../../ui/primitives.js';
import { openCanvasDialog, closeCanvasDialog } from '../kb-dialog.js';
import { addLateIcons } from '../../icons/late-icons.js';

addLateIcons();

await loadTexts('mgmtsys');

const UPDATE_CHANNELS = ['stable', 'preview', 'edge'];
/** A channel's name, Beta (before Preview replaced it) read as Preview; '' for anything else. */
/** Preview's notes with the day the change landed, in the same local time as the line above them. */
function withDate(notes, landed) {
  if (!notes || !landed) return notes;
  const lines = notes.split('\n');
  const at = lines.findIndex((line) => line.startsWith('Commit:')) + 1;
  lines.splice(at, 0, `${t('sysu.preview_date', 'Date')}: ${landed}`);
  return lines.join('\n');
}

export function channelName(name) {
  const said = name === 'beta' ? 'preview' : name;
  return UPDATE_CHANNELS.includes(said) ? said : '';
}
/** Preview and Edge are builds of main: a machine that installs only releases (Kiboto OS) follows Stable. */
const MAIN_BUILDS = ['preview', 'edge'];
let _currentUpdateChannel = 'stable';
try {
  const saved = channelName(localStorage.getItem('kiboto_update_channel'));
  if (saved) _currentUpdateChannel = saved;
} catch (e) {}

let _lastUpdateData = null;
let updateCheck = 0;
let _onKibotoOs = false; // from /api/system/about: no container there, so the update's words are others

/** What an update is doing now: a container is swapped for a new one; Kiboto OS has none. */
export function updateSteps(onOs) {
  if (onOs)
    return {
      getting: t('updates.os_getting', 'Downloading the new version and making it ready beside the one that runs now…'),
      restarting: t(
        'updates.os_restarting',
        'Kiboto is starting with the new version. Shared folders and apps keep running.'
      ),
      slow: t('ui.please_refresh_the_page_once', 'Please refresh the page once Kiboto has restarted.'),
    };
  return {
    getting: t('ui.pulling_container_image_layers_from', 'Pulling container image layers from GHCR…'),
    restarting: t('ui.container_restarting_with_updated_image', 'Container restarting with updated image…'),
    slow: t('ui.please_refresh_the_page_once_2', 'Please refresh the page once the container has restarted.'),
  };
}

/** What an update would cut off, in the reader's language (OS9-UI-18); the server's sentence when it
 *  sent no items (an older server). */
export function busyList(body) {
  const items = Array.isArray(body?.busy) ? body.busy : null;
  if (!items || !items.length) return body?.detail || '';
  const names = items.map((it) => serverSaid(it.text ? { text: it.text } : null, String(it.name || '')));
  return t('updates.busy_list', 'Still running: {items}.', { items: names.join('; ') });
}

/** Starts the update; when work is still running (a backup, a restore, a sync), asks first and
 *  only then updates anyway (NREL-14). A version older than this one on Kiboto OS asks for your
 *  password first (OS10-DOOR-7): null when it was not given. */
export async function postUpdate(channel, confirmed = {}) {
  // the server picks the image: the new name once it has the tag, the old one until then
  const body = { channel, ...confirmed };
  try {
    return await postWithOwnPassword('/api/system/updates/apply', body, { confirmed: true });
  } catch (err) {
    if (!err || err.error !== 'busy_jobs') throw err;
    const go = await new Promise((resolve) =>
      showConfirmToast(
        t('updates.busy_title', 'Some work is still running'),
        t('updates.busy_msg', '{list} Updating now cuts it off. Update anyway?', { list: busyList(err.body) }),
        () => resolve(true),
        () => resolve(false)
      )
    );
    if (!go)
      throw new Error(t('updates.busy_later', 'Update postponed: try again when it has finished.'), { cause: err });
    return postWithOwnPassword('/api/system/updates/apply', { ...body, anyway: true }, { confirmed: true });
  }
}

function keepChannelHere(channel) {
  _currentUpdateChannel = channelName(channel) || 'stable';
  try {
    localStorage.setItem('kiboto_update_channel', _currentUpdateChannel); // only for the first paint
  } catch (e) {}
  import('../../edition-badge.js').then((m) => m.syncEditionBadge()).catch(() => {});
}

// Serialize writes (including the releases-only reset) so the server ends on the last choice.
// A refused write leaves the previous successful choice in place.
let channelSave = null;
function saveUpdateChannel(channel) {
  const save = async () => {
    await api.put('/api/system/update-watch', { channel });
    keepChannelHere(channel);
  };
  const pending = channelSave ? channelSave.then(save, save) : save();
  channelSave = pending;
  return pending.finally(() => {
    if (channelSave === pending) channelSave = null;
  });
}

export function setUpdateChannel(channel) {
  return renderSystemAbout(true, channelName(channel) || 'stable');
}

/** The channel the server keeps, read when Settings opens (an older server has none: keep ours). */
async function readServerChannel(check) {
  try {
    const st = await api.get('/api/system/update-watch');
    if (check === updateCheck && st && channelName(st.channel)) keepChannelHere(st.channel);
  } catch {
    /* someone who may not see it, or no answer: the browser's last choice stays */
  }
}

function syncUpdateChannelUI() {
  for (const ch of UPDATE_CHANNELS) {
    const btn = document.getElementById(`btn-channel-${ch}`);
    if (!btn) continue;
    const on = ch === _currentUpdateChannel;
    btn.classList.toggle('active', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  }
}

/** This server's card is titled with the name the household gave it (SET-23); "Kiboto" until it has one. */
export function showServerName(el = document.getElementById('about-server-name')) {
  if (!el) return Promise.resolve(null);
  return Promise.resolve()
    .then(() => api.get('/api/system/identity'))
    .then((id) => {
      const name = String(id?.server_name || '').trim();
      if (name) el.textContent = name;
      return name || null;
    })
    .catch(() => null);
}

/** Which edition this is, for the About line: Kiboto OS, Kiboto Companion, or a native host. */
export function whereItRuns(about) {
  if (about?.edition === 'os') return t('sysu.kiboto_os', 'Kiboto OS');
  if (about?.edition === 'companion' || about?.containerized)
    return t('sysu.companion', 'Kiboto Companion (container)');
  return t('sysu.native', 'Native host');
}

/** The words for a container started from the image's old name, or "" for any other install. */
export function oldImageNotice(about) {
  if (!about?.old_image_name) return '';
  return t(
    'sysu.old_image',
    "This Kiboto was started from the image's old name. Kiboto 2.2 stops publishing it: change {old} to {new} in Unraid's template or in your Compose file.",
    { old: String(about.old_image_name), new: 'ghcr.io/fr0styx/kiboto' }
  );
}

/** The words for Secure Boot's one step left at the machine's screen, or "" when nothing waits. */
export function secureBootNotice(about) {
  if (about?.secure_boot !== 'waiting') return '';
  return t(
    'sysu.secure_boot_waiting',
    'One step is left at this machine\'s own screen: restart it, and when a blue screen asks to "Perform MOK management", choose Enroll MOK and type the code shown on that screen. Storage pools are ready after that.'
  );
}

/** Shows or hides the Secure Boot line in About. */
export function showSecureBootNotice(about) {
  const box = document.getElementById('about-secure-boot-box');
  const text = document.getElementById('about-secure-boot');
  const said = secureBootNotice(about);
  if (text) text.textContent = said;
  if (box) box.hidden = !said;
  return said;
}

/** Shows or hides the old image name's line in About. */
export function showOldImageNotice(about) {
  const box = document.getElementById('about-old-image-box');
  const text = document.getElementById('about-old-image');
  const said = oldImageNotice(about);
  if (text) text.textContent = said;
  if (box) box.hidden = !said;
  return said;
}

export async function fetchAndRenderSystemAbout(force = false) {
  // The saving check will refresh the pane. A read now could see the old channel.
  if (!channelSave) return renderSystemAbout(force);
}

async function renderSystemAbout(force, choice = null) {
  const check = ++updateCheck;
  _lastUpdateData = null;
  const versionBadge = document.getElementById('about-version-badge');
  const chassisEl = document.getElementById('about-chassis-model');
  const hostEl = document.getElementById('about-host-platform');
  const runtimeEl = document.getElementById('about-runtime-env');
  const uptimeEl = document.getElementById('about-system-uptime');

  const statusIcon = document.getElementById('update-status-icon');
  const statusTitle = document.getElementById('update-status-title');
  const statusDesc = document.getElementById('update-status-desc');
  const lastCheckedEl = document.getElementById('update-last-checked');
  const detailsBox = document.getElementById('update-details-box');
  const applyBtn = document.getElementById('btn-apply-system-update');
  // Withdraw the previous offer while we check, including its optional stop-and-update action.
  if (detailsBox) detailsBox.style.display = 'none';
  if (applyBtn) applyBtn.style.display = 'none';
  if (lastCheckedEl) lastCheckedEl.textContent = '';
  const held = document.getElementById('update-held');
  if (held) {
    held.hidden = true;
    held.replaceChildren();
  }
  const releaseTitle = document.getElementById('update-release-title');
  const releaseLink = /** @type {HTMLAnchorElement} */ (document.getElementById('update-release-link'));
  const releaseNotes = document.getElementById('update-release-notes');

  const btnCheck = /** @type {HTMLButtonElement} */ (document.getElementById('btn-check-updates'));
  const btnIcon = document.getElementById('btn-check-updates-icon');
  const btnText = document.getElementById('btn-check-updates-text');

  // Lock button width to prevent horizontal layout shift, keeping Stable/Edge toggle static in place
  if (btnCheck && btnCheck.offsetWidth > 0) {
    btnCheck.style.minWidth = `${Math.max(152, btnCheck.offsetWidth)}px`;
  }

  const setSvgIcon = (el, id) => {
    if (!el) return;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'ic ic-14');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', id);
    svg.appendChild(use);
    el.replaceChildren(svg);
  };
  const checking = drawUpdateSummary(document, { checking: true });
  setSvgIcon(statusIcon, '#i-clock');
  if (statusTitle) {
    statusTitle.textContent = checking.text;
    statusTitle.style.color = '';
  }
  if (statusDesc) statusDesc.textContent = '';
  if (btnIcon && btnText) {
    setSvgIcon(btnIcon, '#i-clock');
    btnText.textContent = checking.text;
  }
  if (btnCheck) {
    btnCheck.disabled = true;
  }

  if (choice) {
    try {
      await saveUpdateChannel(choice);
    } catch (e) {
      if (check !== updateCheck) return;
      keepChannelHere(_currentUpdateChannel);
      syncUpdateChannelUI();
      showToast(t('updates.daily_failed', "That wasn't changed: {error}", { error: e?.message || '' }), 'error');
      showCheckError(e);
      finishCheck();
      return null;
    }
  } else await readServerChannel(check);
  if (check !== updateCheck) return;
  showServerName();
  const selectedChannel = _currentUpdateChannel;
  let channel = selectedChannel;
  syncUpdateChannelUI();

  // 1. Fetch system about telemetry
  try {
    const about = await api.get('/api/system/about');
    if (check !== updateCheck) return;
    if (about) {
      const releasesOnly = about.releases_only === true;
      _onKibotoOs = about.edition === 'os';
      const onHost = document.getElementById('update-on-host'); // updating from the host's own Docker page
      if (onHost) onHost.hidden = _onKibotoOs;
      for (const ch of MAIN_BUILDS) {
        const btn = document.getElementById(`btn-channel-${ch}`);
        if (btn) btn.hidden = releasesOnly;
      }
      // the line under "every day" names the channels shown: on Kiboto OS, why only Stable is
      const sub = document.getElementById('update-channel-sub');
      const osNote = document.getElementById('update-channel-os-note');
      if (sub) sub.hidden = releasesOnly;
      if (osNote) osNote.hidden = !releasesOnly;
      // Kiboto OS installs only releases; a channel choice kept from before goes back to Stable
      if (releasesOnly && MAIN_BUILDS.includes(channel)) channel = 'stable';
      const commitTag = about.commit ? ` (${about.commit})` : '';
      const channelLabel =
        channel === 'edge'
          ? t('updates.channel_edge', 'Edge (Latest Commits)')
          : channel === 'preview'
            ? t('updates.channel_preview', 'Preview')
            : t('updates.channel_stable', 'Stable');
      if (versionBadge) versionBadge.textContent = `${about.tag || 'v' + about.version}${commitTag} • ${channelLabel}`;
      if (chassisEl)
        chassisEl.textContent =
          (about.chassis_known !== false && about.chassis_model) ||
          t('sysu.chassis_diy', 'Your own PC (no known model)');
      if (hostEl) hostEl.textContent = `${about.hostname || 'NAS'} (${about.platform || 'Linux'})`;
      if (runtimeEl)
        runtimeEl.textContent = t('sysu.runtime', '{where} (Python {version})', {
          where: whereItRuns(about),
          version: about.python_version || '3.12',
        });
      if (uptimeEl && about.uptime_secs != null) uptimeEl.textContent = formatUptime(about.uptime_secs);
      showOldImageNotice(about);
      showSecureBootNotice(about);
    }
  } catch (err) {
    console.warn('[Kiboto] Failed to fetch system about info:', err);
  }

  if (check !== updateCheck) return;
  // 2. How the last update ended: a rollback is shown until the next successful update (OPS-7)
  showLastUpdateResult();
  import('../host-set-card.js').then((m) => m.renderHostSetCard()).catch(() => {}); // a machine of its own
  import('../start-keep.js').then((m) => m.renderStartKeep()).catch(() => {}); // browsers keep the start page
  import('./restored-settings.js').then((m) => m.renderRestoredSettings()).catch(() => {}); // after a restore (A2)

  // 3. Fetch update status
  try {
    // Keep the automatic reset inside this check so a refused save also restores the retry button.
    const reset = channel !== selectedChannel;
    if (reset) {
      await saveUpdateChannel(channel);
      if (check !== updateCheck) return;
      syncUpdateChannelUI();
    }
    const answer = await api.get(`/api/system/updates?channel=${channel}${force || reset ? '&force=true' : ''}`);
    if (check !== updateCheck) return;
    if (!answer) throw new Error(t('sysu.offline', 'Offline or network request failed.'));
    // A version alone cannot pin the image shown in the confirmation dialog.
    const data =
      !answer.error && answer.update_available === true && answer.digest_checked && !answer.registry_digest
        ? { ...answer, update_available: false, error: 'release_unavailable' }
        : answer;
    const summary = drawUpdateSummary(document, data);
    _lastUpdateData = summary.kind === 'ready' ? data : null;
    refreshPreviousVersions();
    if (statusTitle) statusTitle.textContent = summary.text;
    // Until a check completes, keep the neutral clock and leave the description and time blank.
    if (summary.kind !== 'unchecked' && summary.kind !== 'checking' && summary.kind !== 'unreachable') {
      const isEdge = data.channel === 'edge';
      const isPreview = data.channel === 'preview';
      const landed = data.published_at ? formatDateTime(data.published_at, undefined, '') : '';
      const applyText = document.getElementById('btn-apply-update-text');

      if (summary.kind === 'ready') {
        if (statusIcon) statusIcon.textContent = '🚀';
        if (statusTitle) {
          statusTitle.textContent = isPreview
            ? t('sysu.avail_preview', 'Update available (Preview): {version}', { version: data.latest_version })
            : isEdge
              ? t('sysu.avail_edge', 'Update Available (Edge): {version}', { version: data.latest_version })
              : t('sysu.avail', 'Update Available: {version}', {
                  version: data.latest_tag || 'v' + data.latest_version,
                });
          statusTitle.style.color = 'var(--warn, #f5a623)';
        }
        if (statusDesc) {
          statusDesc.textContent = isPreview
            ? [
                t(
                  'sysu.newer_preview',
                  "Each day's newest change that passed every check, including the install tests."
                ),
                landed ? t('sysu.preview_from', 'This one is from {when}.', { when: landed }) : '',
              ]
                .filter(Boolean)
                .join(' ')
            : isEdge
              ? t('sysu.newer_commit', 'Newer commit features are available on the main branch.')
              : t('sysu.newer_release', 'A newer release of Kiboto is available on GitHub.');
        }
        if (detailsBox) detailsBox.style.display = 'block';
        if (releaseTitle)
          releaseTitle.textContent = data.release_name || t('sysu.release', 'Release {tag}', { tag: data.latest_tag });
        if (releaseLink) releaseLink.href = data.release_url || 'https://github.com/fr0styx/kiboto/releases';
        if (releaseNotes)
          releaseNotes.textContent =
            (isPreview ? withDate(data.release_notes, landed) : data.release_notes) ||
            t('sysu.no_notes', 'No release notes provided.');

        if (applyBtn && applyText) {
          applyBtn.style.display = 'flex';
          applyText.textContent = isPreview
            ? t('sysu.install_preview', 'Install Preview ({version})', { version: data.latest_version })
            : isEdge
              ? t('sysu.install_commit', 'Install Latest Commit ({version})', { version: data.latest_version })
              : t('sysu.install_release', 'Install Release {version}', {
                  version: data.latest_tag || 'v' + data.latest_version,
                });
        }
        showUpdateHeld(data);
      } else if (summary.kind === 'staged') {
        if (statusIcon) statusIcon.textContent = '⏳';
        if (statusDesc)
          statusDesc.textContent = t(
            'sysu.staged_desc',
            'Kiboto {version} will be offered after {when}. Installation still needs your approval.',
            { version: data.latest_tag, when: formatDateTime(data.rollout_at * 1000, undefined, '') }
          );
      } else if (summary.kind === 'failed') {
        // the check got no answer: that is not "up to date" (SET-10)
        if (statusIcon) statusIcon.textContent = summary.icon;
        if (statusTitle) statusTitle.style.color = 'var(--warn, #f5a623)';
        if (statusDesc) statusDesc.textContent = summary.desc;
      } else if (summary.kind === 'current') {
        if (statusIcon) statusIcon.textContent = '✅';
        if (statusTitle) statusTitle.style.color = 'var(--ok2, #33cdb8)';
        if (statusDesc) {
          const commit = data.latest_version || data.current_commit || 'latest';
          statusDesc.textContent =
            isPreview && data.running_newer
              ? t('sysu.newer_than_preview', "This version is newer than Preview's newest build ({version}).", {
                  version: commit,
                })
              : isPreview
                ? t('sysu.latest_preview', 'You are running the newest change that passed every check ({version}).', {
                    version: commit,
                  })
                : isEdge
                  ? t('sysu.latest_commit', 'You are running the latest commit on the main branch ({version}).', {
                      version: commit,
                    })
                  : t('sysu.latest_release', 'You are running the latest stable release ({version}).', {
                      version: data.latest_tag || 'v' + data.current_version,
                    });
        }
      }
      if (lastCheckedEl && data.checked_at) {
        const timeStr = formatTime(data.checked_at);
        lastCheckedEl.textContent = t('sysu.checked', 'Checked: {time}', { time: timeStr });
      }
    }
  } catch (err) {
    if (check === updateCheck) showCheckError(err);
  } finally {
    if (check === updateCheck) finishCheck();
  }

  function showCheckError(err) {
    _lastUpdateData = null;
    if (detailsBox) detailsBox.style.display = 'none';
    if (applyBtn) applyBtn.style.display = 'none';
    const unreachable = drawUpdateSummary(document, { unreachable: true });
    if (statusIcon) statusIcon.textContent = '⚠️';
    if (statusTitle) {
      statusTitle.textContent = unreachable.text;
      statusTitle.style.color = 'var(--crit, #ff6b6b)';
    }
    if (statusDesc) statusDesc.textContent = err.message || t('sysu.offline', 'Offline or network request failed.');
  }

  function finishCheck() {
    if (btnIcon && btnText) {
      setSvgIcon(btnIcon, '#i-refresh');
      btnText.textContent = t('updates.check_btn', 'Check for Updates');
    }
    if (btnCheck) {
      btnCheck.disabled = false;
    }
  }
}

/** Running light machines that hold the offered update (Companion): their names in place of the
 *  install bar, with "Stop them and update" (update-held.js, loaded only when it has something to show). */
function showUpdateHeld(data) {
  const bar = document.getElementById('update-apply-bar');
  if (!data?.held_by?.length && !bar?.dataset.held) return;
  import('./update-held.js')
    .then((m) => {
      if (_lastUpdateData !== data) return;
      m.renderUpdateHeld(data, (names) =>
        applySystemUpdate(null, { stop_light_machines: true }, m.stopQuestion(names))
      );
    })
    .catch(() => {});
}

// The newest version this install can go back to (a pre-update snapshot whose image is still on the host).
let _previousVersion = null;

/** Backup job form: a settings backup (OPS-8) has a passphrase and a folder or remote, no source share. */
export function syncBackupJobForm() {
  const kind = /** @type {HTMLSelectElement} */ (document.getElementById('backup-job-kind'))?.value || 'data';
  const isConfig = kind === 'config';
  const dest = /** @type {HTMLSelectElement} */ (document.getElementById('backup-job-dest-type'));
  const sub = /** @type {HTMLInputElement} */ (document.getElementById('backup-job-subvolume'));
  const subWrap = document.getElementById('backup-subvolume-wrap');
  const cfg = document.getElementById('backup-config-fields');
  const local = document.getElementById('backup-local-fields');
  const remote = document.getElementById('backup-remote-fields');
  if (subWrap) subWrap.hidden = isConfig;
  if (sub) sub.required = !isConfig;
  if (cfg) cfg.hidden = !isConfig;
  if (dest) {
    const folderOpt = dest.querySelector('option[value="local_folder"]');
    const snapOpt = dest.querySelector('option[value="local_snapshot"]');
    const remoteOpt = dest.querySelector('option[value="remote"]');
    if (folderOpt) folderOpt.hidden = !isConfig;
    if (snapOpt) snapOpt.hidden = isConfig;
    // A new copy of a folder to a cloud is an off-site backup; the server refuses it as a job.
    // It was this form's default, so the first try always ended in a long refusal (SET-06).
    if (remoteOpt) remoteOpt.hidden = !isConfig;
    if (isConfig && dest.value === 'local_snapshot') dest.value = 'local_folder';
    if (!isConfig) dest.value = 'local_snapshot';
  }
  const hint = document.getElementById('backup-dest-cloud-hint');
  if (hint) hint.hidden = isConfig;
  const value = dest ? dest.value : 'local_snapshot';
  if (local) local.hidden = !(isConfig && value === 'local_folder');
  if (remote) remote.style.display = value === 'remote' ? 'flex' : 'none';
}

export async function showLastUpdateResult() {
  const box = document.getElementById('update-last-result');
  if (!box) return;
  try {
    const r = await api.get('/api/system/updates/last-result');
    if (r && (r.result === 'rolled_back' || r.result === 'not_applied')) {
      const when = r.at ? formatDateTime(r.at * 1000, undefined, '') : '';
      const key = r.result === 'rolled_back' ? 'updates.last_rolled_back' : 'updates.last_not_applied';
      const fallback =
        r.result === 'rolled_back'
          ? 'The last update ({when}) did not start cleanly and was rolled back: {reason}'
          : 'The last update ({when}) was not applied: {reason}';
      box.textContent = t(key, fallback, {
        when,
        reason: resolveParams({ reason: r.reason_text || r.reason || '' }).reason,
      });
      box.hidden = false;
    } else {
      box.hidden = true;
    }
  } catch (e) {
    box.hidden = true;
  }
}

export async function refreshPreviousVersions() {
  const btn = document.getElementById('btn-revert-system-update');
  const label = document.getElementById('btn-revert-update-text');
  if (!btn) return null;
  try {
    const res = await api.get('/api/system/updates/previous');
    _previousVersion = (res?.previous || []).find((p) => p.image_available) || null;
  } catch (e) {
    _previousVersion = null;
  }
  keepRevertReachable(btn, document.getElementById('update-details-box'));
  btn.style.display = _previousVersion ? 'flex' : 'none';
  if (_previousVersion && label) {
    // an edge build's version is its channel ("edge"): "Revert to vedge" said nothing
    label.textContent = /^\d+\.\d+/.test(String(_previousVersion.version || ''))
      ? t('sysu.revert_to', 'Revert to v{version}', { version: _previousVersion.version })
      : t('sysu.revert_prev', 'Revert to previous version');
  }
  return _previousVersion;
}

export async function revertSystemUpdate() {
  const prev = _previousVersion || (await refreshPreviousVersions());
  if (!prev) {
    showToast(
      t('toast.no_previous_version_is_available_on', 'No previous version is available on this host.'),
      'error'
    );
    return;
  }
  const name = /^\d+\.\d+/.test(String(prev.version || ''))
    ? `v${prev.version}`
    : t('sys.revert_prev', 'the previous version');
  showPromptToast(
    t('sys.revert_title', 'Revert to previous version'),
    t(
      'sys.revert_msg',
      'Go back to {name}? Settings and other data return to how they were before the last update, so changes made since then are lost (a snapshot of the current data is kept). People and their passwords stay as they are today. Enter your password to confirm.',
      { name }
    ),
    '',
    async (password) => {
      if (!password) return;
      const overlay = document.getElementById('update-progress-overlay');
      const title = document.getElementById('update-progress-title');
      const desc = document.getElementById('update-progress-desc');
      try {
        await api.post(
          '/api/system/updates/revert',
          { snapshot_id: prev.id, current_password: password },
          { confirmed: true }
        );
        if (overlay) overlay.style.display = 'block';
        if (title) title.textContent = t('sysu.reverting', 'Reverting to {name}…', { name });
        if (desc) desc.textContent = t('sysu.restoring', 'Restoring the previous version and reconnecting…');
        let attempts = 0;
        let wentDown = false;
        const timer = setInterval(async () => {
          attempts++;
          try {
            const h = await fetch('/api/health', { cache: 'no-store' });
            if (h.ok && (wentDown || attempts >= 8)) {
              clearInterval(timer);
              setTimeout(() => window.location.reload(), 1200);
            }
          } catch (e) {
            wentDown = true;
            if (attempts >= 80) {
              clearInterval(timer);
              if (desc)
                desc.textContent = t(
                  'ui.please_refresh_the_page_once',
                  'Please refresh the page once Kiboto has restarted.'
                );
            }
          }
        }, 1500);
      } catch (err) {
        showToast(t('toast.revert_failed', 'Revert failed: {error}', { error: err.message }), 'error');
      }
    },
    null,
    { inputType: 'password', okText: t('sysu.revert', 'Revert'), placeholder: t('sysu.your_pw', 'Your password') }
  );
}

/**
 * @param {unknown} [_event] the button's click
 * @param {Record<string, unknown>} [extra] more of the request: stop_light_machines from update-held.js
 * @param {string} [question] what the confirmation asks instead of the usual words
 */
export async function applySystemUpdate(_event = null, extra = {}, question = '') {
  const applyBtn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-apply-system-update'));
  const progressOverlay = document.getElementById('update-progress-overlay');
  const progressTitle = document.getElementById('update-progress-title');
  const progressDesc = document.getElementById('update-progress-desc');

  const channel = _currentUpdateChannel || 'stable';
  const offer = _lastUpdateData;
  if (!offer || (offer.channel && offer.channel !== channel)) return;
  const targetTag = offer?.latest_tag || offer?.latest_version || 'latest';
  const confirmed = {
    ...(offer?.latest_version
      ? { confirmed_version: offer.latest_version, confirmed_digest: offer.registry_digest || '' }
      : {}),
    ...extra,
  };

  showConfirmToast(
    `${t('updates.confirm_title', 'Confirm system update')} · ${targetTag}`,
    question ||
      t(
        'updates.confirm_msg',
        `Update Kiboto to ${targetTag} now? The container will pull the updated image and restart. Your data and settings are safely preserved.`
      ),
    async () => {
      // A recheck may have withdrawn the offer while confirmation was open.
      if (!_lastUpdateData || channel !== _currentUpdateChannel) return;
      if (applyBtn) applyBtn.disabled = true;
      if (progressOverlay) progressOverlay.style.display = 'block';
      if (progressTitle) progressTitle.textContent = t('updates.installing', 'Downloading & applying update…');
      if (progressDesc) progressDesc.textContent = updateSteps(_onKibotoOs).getting;

      try {
        const res = await postUpdate(channel, confirmed);
        if (res === null) {
          // the password for an older version was not given: nothing was started
          if (progressOverlay) progressOverlay.style.display = 'none';
          if (applyBtn) applyBtn.disabled = false;
          return;
        }
        showToast(t('updates.started', 'The update has started. Kiboto reconnects when it is back.'), 'info');

        if (res && res.auto_restarting === false) {
          if (progressTitle) setIconLabel(progressTitle, '📦', t('ui.image_pulled', 'Image pulled'));
          if (progressDesc) {
            progressDesc.innerHTML = `${escapeHtml(t('updates.image_downloaded', 'The new version is downloaded.'))}<br><br><span style="color:var(--lt-ink-brand, var(--brand, #33cdb8));font-weight:600;">${escapeHtml(t('sysu.restart_to_finish', 'Please restart the container in Unraid or Docker to finalize.'))}</span>`;
          }
          if (applyBtn) applyBtn.disabled = false;
          return;
        }

        // the root service is still making the new version ready (its answer took too long): it
        // goes on there, so this keeps watching for the restart, or for the result saying it was not
        const preparing = res?.status === 'preparing';
        if (progressDesc)
          progressDesc.textContent = preparing
            ? t(
                'sysu.still_preparing',
                'Kiboto is still getting the update ready. This page keeps watching and reconnects when Kiboto restarts.'
              )
            : _onKibotoOs
              ? updateSteps(true).restarting
              : t('sysu.restarting', 'Restarting container and reconnecting…');

        // Poll health endpoint until back online
        let attempts = 0;
        let hasGoneDown = false;
        const maxAttempts = preparing ? 1600 : 60; // making a version ready can take 20 minutes or more
        const interval = setInterval(async () => {
          attempts++;
          if (preparing && !hasGoneDown && attempts % 4 === 0) {
            const why = notReadyReason(await api.get('/api/system/updates/last-result').catch(() => null), res.since);
            if (why) {
              clearInterval(interval);
              showToast(t('toast.update_failed', 'Update failed: {error}', { error: why }), 'error');
              if (progressOverlay) progressOverlay.style.display = 'none';
              if (applyBtn) applyBtn.disabled = false;
              return;
            }
          }
          try {
            const h = await fetch('/api/health', { cache: 'no-store' });
            // Only declare update complete after the old container has dropped offline, or after grace period
            if (h.ok && (hasGoneDown || (!preparing && attempts >= 8))) {
              clearInterval(interval);
              setIconLabel(progressTitle, '🎉', t('ui.update_complete', 'Update Complete!'));
              if (progressDesc) progressDesc.textContent = t('ui.reloading_kiboto_workbench', 'Reloading Kiboto…');
              showToast(t('updates.updated_success', 'Kiboto updated successfully!'), 'success');
              setTimeout(() => window.location.reload(), 1200);
            }
          } catch (e) {
            hasGoneDown = true;
            if (progressDesc) progressDesc.textContent = updateSteps(_onKibotoOs).restarting;
            if (attempts >= maxAttempts) {
              clearInterval(interval);
              if (progressDesc) progressDesc.textContent = updateSteps(_onKibotoOs).slow;
              if (applyBtn) applyBtn.disabled = false;
            }
          }
        }, 1500);
      } catch (err) {
        showToast(t('toast.update_failed', 'Update failed: {error}', { error: err.message }), 'error');
        if (progressOverlay) progressOverlay.style.display = 'none';
        if (applyBtn) applyBtn.disabled = false;
      }
    },
    null,
    { isUpdate: true }
  );
}

export async function downloadDiagnosticsBundle() {
  const btn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-download-diagnostics'));
  const btnIcon = document.getElementById('btn-download-diagnostics-icon');
  const btnText = document.getElementById('btn-download-diagnostics-text');

  if (btn) btn.disabled = true;
  if (btnIcon) btnIcon.textContent = '⏳';
  if (btnText) btnText.textContent = t('diagnostics.generating', 'Generating archive…');

  showToast(t('diagnostics.toast_generating', 'Generating diagnostics bundle (scrubbing secrets)…'), 'info');

  try {
    const clientEnv = collectClientEnvironment();
    const frontendLogs = getClientLogs();
    const payload = {
      client_environment: clientEnv,
      frontend_logs: frontendLogs,
    };

    let filename;
    try {
      filename = await api.downloadBlob('/api/system/diagnostics-bundle', 'kiboto_diagnostics.zip', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch (postErr) {
      // Graceful fallback to GET if POST route is rejected by proxy
      filename = await api.downloadBlob('/api/system/diagnostics-bundle', 'kiboto_diagnostics.zip');
    }
    showToast(
      t('diagnostics.download_success', 'Diagnostics bundle downloaded successfully') + ` (${filename}).`,
      'success'
    );
  } catch (err) {
    showToast(t('diagnostics.download_failed', 'Failed to download diagnostics') + `: ${err.message}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
    if (btnIcon) btnIcon.innerHTML = '<svg class="ic ic-14" aria-hidden="true"><use href="#i-save"/></svg>';
    if (btnText) btnText.textContent = t('diagnostics.download_btn', 'Download Diagnostics Bundle');
  }
}

let _diagPreviewDom = null;

function bindDiagnosticsPreviewModal() {
  const overlay = document.getElementById('diagnostics-preview-modal-overlay');
  if (!overlay || overlay.dataset.kbDiagBound) return;
  overlay.dataset.kbDiagBound = '1';
  document.getElementById('diagnostics-preview-close')?.addEventListener('click', closeDiagnosticsPreviewModal);
  document.getElementById('btn-diag-preview-close')?.addEventListener('click', closeDiagnosticsPreviewModal);
  document.getElementById('btn-diag-preview-copy')?.addEventListener('click', copySupportMarkdown);
  document.getElementById('btn-diag-preview-download')?.addEventListener('click', () => downloadDiagnosticsBundle());
  if (!(typeof HTMLDialogElement !== 'undefined' && overlay instanceof HTMLDialogElement)) {
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) closeDiagnosticsPreviewModal();
    });
  }
  const diagWin = overlay.querySelector('.smart-modal-window');
  const diagHeader = document.getElementById('diagnostics-preview-header');
  if (diagWin && diagHeader && typeof makeDraggable === 'function') {
    makeDraggable(diagWin, diagHeader, 'diagnostics-preview');
  }
}

export function ensureDiagnosticsPreviewDom() {
  if (document.getElementById('diagnostics-preview-modal-overlay')) {
    bindDiagnosticsPreviewModal();
    return Promise.resolve();
  }
  _diagPreviewDom ||= import('../../windows/diagnostics-preview.html?raw').then(
    ({ default: markup }) => markup,
    (err) => {
      _diagPreviewDom = null;
      throw err;
    }
  );
  return _diagPreviewDom.then((markup) => {
    if (!document.getElementById('diagnostics-preview-modal-overlay')) {
      const slot = document.getElementById('diagnostics-preview-slot');
      if (slot) slot.insertAdjacentHTML('beforebegin', markup);
      else document.body.insertAdjacentHTML('beforeend', markup);
      slot?.remove();
      applyTranslations(document.getElementById('diagnostics-preview-modal-overlay') || document);
    }
    bindDiagnosticsPreviewModal();
  });
}

export function closeDiagnosticsPreviewModal() {
  const overlay = document.getElementById('diagnostics-preview-modal-overlay');
  if (!overlay) return;
  overlay.classList.remove('open');
  if (typeof HTMLDialogElement !== 'undefined' && overlay instanceof HTMLDialogElement) {
    closeCanvasDialog(overlay);
  } else {
    overlay.style.display = 'none';
  }
}

export function openDiagnosticsPreviewModal(data) {
  if (!data) return;
  const overlay = document.getElementById('diagnostics-preview-modal-overlay');
  if (!overlay) {
    ensureDiagnosticsPreviewDom()
      .then(() => openDiagnosticsPreviewModal(data))
      .catch(() => {});
    return;
  }
  bindDiagnosticsPreviewModal();
  const banner = document.getElementById('diagnostics-preview-banner');
  const grid = document.getElementById('diagnostics-preview-grid');
  const mdEl = document.getElementById('diagnostics-preview-md');
  if (!overlay || !data) return;

  if (mdEl) {
    mdEl.textContent = data.support_markdown || t('sysu.no_summary', 'No summary generated.');
  }

  if (banner) {
    const status = data.executive_status || 'HEALTHY';
    const alerts = Array.isArray(data.alerts) ? data.alerts : [];

    let noteClass = 'kb-note--ok';
    let title = t('diagnostics.status_healthy', 'Everything is healthy');
    let desc = t(
      'diagnostics.status_healthy_desc',
      'All hardware parameters, storage arrays, and containers are operating normally.'
    );

    if (status === 'CRITICAL') {
      noteClass = 'kb-note--crit';
      title = t('diagnostics.status_critical', 'Problems need attention now');
      desc = t(
        'diagnostics.status_critical_desc',
        'Hardware failure, degraded drive arrays, or thermal clamp thresholds reached.'
      );
    } else if (status === 'ATTENTION_REQUIRED') {
      noteClass = 'kb-note--warn';
      title = t('diagnostics.status_attention', 'Needs attention');
      desc = t(
        'diagnostics.status_attention_desc',
        'Non-critical system warnings, restarting containers, or hardware bus notices.'
      );
    }

    let alertItemsHtml = '';
    if (alerts.length > 0) {
      alertItemsHtml = `
        <div class="syj-col-box">
          ${alerts
            .map(
              (a) => `
            <div class="syj-row-xs">
              <span class="kib-dot ${a.level === 'critical' ? 'is-crit' : 'is-warn'}" aria-hidden="true"></span>
              <span>${escapeHtml(a.message || '')}</span>
            </div>
          `
            )
            .join('')}
        </div>
      `;
    }

    banner.innerHTML = `
      <div class="kb-box dgp-status-banner ${noteClass}">
        <div class="syj-row">
          <div class="syj-row-2">
            <span class="dgp-status-dot" aria-hidden="true"></span>
            <span class="dgp-status-title">${escapeHtml(title)}</span>
          </div>
          <span class="syj-xs-muted-mono">${escapeHtml(data.platform || '')}</span>
        </div>
        <div class="syj-xs-muted">${escapeHtml(desc)}</div>
        ${alertItemsHtml}
      </div>
    `;
    banner.hidden = false;
    banner.style.display = 'block';
  }

  if (grid) {
    const memory = data.memory || {};
    const storage = data.storage || {};
    const docker = data.docker || {};
    const vms = data.vms || {};

    const memPct = memory.pct !== undefined ? memory.pct : memory.used_percent || 0;
    const memTotalGb =
      memory.total_gb !== undefined ? memory.total_gb : Math.round((memory.total_bytes || 0) / 1024 ** 3);
    const memUsedGb = memory.used_gb !== undefined ? memory.used_gb : Math.round((memory.used_bytes || 0) / 1024 ** 3);

    grid.innerHTML = `
      <div class="syj-box">
        <div class="syj-xs-bold-muted">${t('dgx.host', 'Host & OS')}</div>
        <div class="syj-xs-bold-strong">${escapeHtml(data.chassis || t('dgx.this_nas', 'This Kiboto'))}</div>
        <div class="syj-xs-muted-2">${t('dgx.uptime', 'Uptime: {h}h', { h: data.uptime_hours || 0 })}</div>
      </div>
      <div class="syj-box">
        <div class="syj-xs-bold-muted">${t('dgx.memory', 'Memory')}</div>
        <div class="syj-xs-bold-strong">${memPct}% Used</div>
        <div class="syj-xs-muted-2">${memUsedGb} / ${memTotalGb} GB RAM</div>
      </div>
      <div class="syj-box">
        <div class="syj-xs-bold-muted">${t('dgx.storage', 'Storage')}</div>
        <div class="syj-xs-bold-strong">${t('dgx.pools', '{count, plural, one {# Pool} other {# Pools}}', { count: storage.pools_count || 0 })}</div>
        <div style="font-size:var(--kb-fs-xs); color:${(storage.degraded_disks?.length || 0) > 0 ? 'var(--crit)' : 'var(--muted)'}; margin-top:1px;">${escapeHtml(t('sys.drives_standby', '{count, plural, one {# drive} other {# drives}} ({standby} asleep)', { count: storage.disks_count || 0, standby: storage.standby_count || 0 }))}</div>
      </div>
      <div class="syj-box">
        <div class="syj-xs-bold-muted">${t('dgx.apps_vms', 'Apps & VMs')}</div>
        <div class="syj-xs-bold-strong">${escapeHtml(t('dgx.running_n', '{n} Running', { n: (docker.running || 0) + (vms.active_vm_count || 0) }))}</div>
        <div class="syj-xs-muted-2" style="color:${(docker.restarting || 0) + (docker.dead || 0) > 0 ? 'var(--crit)' : 'var(--muted)'};">${escapeHtml(t('sys.restarting_dead', '{restarting} restarting, {dead} failed', { restarting: docker.restarting || 0, dead: docker.dead || 0 }))} · ${t('dgx.headroom', 'Headroom: Safe')}</div>
      </div>
    `;
  }

  overlay.classList.remove('window-minimized');
  overlay.classList.add('open');
  if (typeof HTMLDialogElement !== 'undefined' && overlay instanceof HTMLDialogElement) {
    openCanvasDialog(overlay, { onClose: () => overlay.classList.remove('open') });
  } else {
    overlay.style.display = 'flex';
    const win = overlay.querySelector('.smart-modal-window');
    if (win && typeof bringToFront === 'function') {
      bringToFront(win);
    }
  }
}

export async function previewDiagnosticsSummary() {
  const btn = /** @type {HTMLButtonElement} */ (document.getElementById('btn-preview-diagnostics'));
  const origHtml = btn ? btn.innerHTML : '';
  try {
    if (btn) {
      btn.disabled = true;
      btn.innerHTML = `<span class="ci-spinner" style="display:inline-block; width:12px; height:12px; border:2px solid var(--lt-r-ffffff4c, rgba(255,255,255,0.3)); border-top-color:#fff; border-radius:50%; animation:spin 0.8s linear infinite;"></span> <span>${t('diagnostics.loading_preview', 'Loading preview…')}</span>`;
    }
    const [data] = await Promise.all([api.get('/api/system/diagnostics-summary'), ensureDiagnosticsPreviewDom()]);
    openDiagnosticsPreviewModal(data);
  } catch (err) {
    showToast(
      t('toast.failed_to_load_diagnostics_preview', 'Failed to load diagnostics preview: {error}', {
        error: err.message,
      }),
      'error'
    );
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }
}

export async function copySupportMarkdown() {
  const btn = document.getElementById('btn-copy-support-md');
  const previewCopyBtn = document.getElementById('btn-diag-preview-copy');
  const targetBtn = previewCopyBtn && document.activeElement === previewCopyBtn ? previewCopyBtn : btn;
  const origHtml = targetBtn ? targetBtn.innerHTML : '';
  try {
    const mdEl = document.getElementById('diagnostics-preview-md');
    let md = '';
    if (
      mdEl &&
      mdEl.textContent &&
      mdEl.textContent.trim().length > 0 &&
      mdEl.textContent !== t('sysu.no_summary', 'No summary generated.')
    ) {
      md = mdEl.textContent;
    } else {
      if (targetBtn) {
        targetBtn.disabled = true;
        targetBtn.innerHTML = `<span class="ci-spinner" style="display:inline-block; width:12px; height:12px; border:2px solid var(--lt-r-ffffff4c, rgba(255,255,255,0.3)); border-top-color:#fff; border-radius:50%; animation:spin 0.8s linear infinite;"></span> <span>${t('diagnostics.copying_md', 'Copying…')}</span>`;
      }
      const data = await api.get('/api/system/diagnostics-summary');
      md = data?.support_markdown || '';
    }
    if (!md) throw new Error(t('diagnostics.no_summary', 'the server sent no summary'));

    const copied = await copyTextToClipboard(md);
    if (copied) {
      showToast(t('diagnostics.copied', 'Support markdown copied to clipboard!'), 'success');
    } else {
      throw new Error(t('diagnostics.clipboard_refused', 'the clipboard did not accept it'));
    }
  } catch (err) {
    showToast(
      t('toast.failed_to_copy_support_markdown', 'Failed to copy support markdown: {error}', { error: err.message }),
      'error'
    );
  } finally {
    if (targetBtn) {
      targetBtn.disabled = false;
      targetBtn.innerHTML = origHtml;
    }
  }
}
