// The update status on Settings → About (SET-10).
// A check that failed (no internet, GitHub refusing) read "Kiboto is up to date". And "Revert to
// previous version" sat inside the box that is hidden when Kiboto is up to date, so after an
// update it could not be reached.

import { t } from '../../i18n.js';
import { resolveParams } from '../../server-text.js';

/**
 * Whether the answer of the update check is a failed check.
 * @param {any} data the answer of GET /api/system/updates
 */
export const checkFailed = (data) => Boolean(data?.error);

/**
 * What the status line says after a failed check.
 * @param {any} data
 * @returns {{ icon: string, title: string, desc: string }}
 */
export function checkFailedText(data) {
  if (data?.error === 'release_unavailable') {
    return {
      icon: '⏳',
      title: t('sysu.check_failed', 'Could not check for updates'),
      desc:
        data.channel === 'preview'
          ? t('sysu.no_preview', 'Preview has no build that passed every check yet. Check again later.')
          : t('sysu.no_release', 'No published release matches this channel yet. Check again later.'),
    };
  }
  return {
    icon: '⚠️',
    title: t('sysu.check_failed', 'Could not check for updates'),
    desc: t(
      'sysu.check_failed_desc',
      'Kiboto {version} is running. The check did not get an answer ({error}), so a newer version may exist.',
      {
        version: data?.current_version ? `v${data.current_version}` : '',
        error: String(data?.error || '').slice(0, 120),
      }
    ),
  };
}

// About and Updates share a pane. Its live check may finish before About's lazy markup arrives.
// The daily watch's "available: false" alone cannot distinguish failure, staging or no check yet.
const summaries = new WeakMap();

function updateSummary(data) {
  if (data?.checking) return { kind: 'checking', text: t('ui.checking', 'Checking…') };
  if (data?.unreachable)
    return { kind: 'unreachable', text: t('ui.unable_to_check_for_updates', 'Unable to check for updates') };
  // On Edge a changed registry digest can accompany a failed version lookup.
  if (checkFailed(data)) {
    const { title, icon, desc } = checkFailedText(data);
    return { kind: 'failed', text: title, icon, desc };
  }
  if (data?.update_available === true) {
    return {
      kind: 'ready',
      text: t('updates.mark_title', 'Version {version} is ready', {
        version: data.latest_version || data.latest_tag || '',
      }),
    };
  }
  if (data?.update_basis === 'staged' && data.rollout_at) {
    return { kind: 'staged', text: t('sysu.staged', 'Stable release pending') };
  }
  if (data?.update_available !== false) return { kind: 'unchecked', text: t('vmset.kvm_unknown', 'Not checked yet') };
  return {
    kind: 'current',
    text:
      data.channel === 'preview'
        ? t('sysu.uptodate_preview', 'Kiboto is up to date with Preview')
        : data.channel === 'edge'
          ? t('sysu.uptodate_main', 'Kiboto is up to date with main')
          : t('sysu.uptodate', 'Kiboto is up to date'),
  };
}

export function updateWords(data) {
  return updateSummary(data).text;
}

export function drawUpdateSummary(root, data = undefined) {
  const pane = root.getElementById('mgmt-pane-about');
  const summary = data === undefined ? summaries.get(pane) || updateSummary(null) : updateSummary(data);
  if (!pane) return summary;
  if (data !== undefined) summaries.set(pane, summary);
  const line = root.getElementById('about-upd');
  if (!line) return summary;
  line.classList.toggle('is-ready', summary.kind === 'ready');
  const dot = line.querySelector('.about-upd-dot');
  if (dot) dot.hidden = summary.kind !== 'current' && summary.kind !== 'ready';
  const text = root.getElementById('about-upd-text');
  if (text) text.textContent = summary.text;
  return summary;
}

/**
 * Moves the Revert button out of the box that is hidden when no update is waiting.
 * @param {HTMLElement | null} button
 * @param {HTMLElement | null} hiddenBox
 * @returns {boolean} whether it was moved
 */
export function keepRevertReachable(button, hiddenBox) {
  if (!button || !hiddenBox || !hiddenBox.contains(button)) return false;
  hiddenBox.insertAdjacentElement('afterend', button);
  return true;
}

/**
 * Why an update that Kiboto was still getting ready was not applied after all, from
 * GET /api/system/updates/last-result; '' while there is no such result yet.
 * @param {any} r the last result
 * @param {number} since the server's time when the update was asked for
 */
export function notReadyReason(r, since) {
  if (!r || r.result !== 'not_applied' || !(Number(r.at) >= Number(since))) return '';
  return (
    resolveParams({ reason: r.reason_text || r.reason || '' }).reason ||
    t('sysu.not_ready', 'it could not be made ready')
  );
}
