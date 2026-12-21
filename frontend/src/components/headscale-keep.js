/**
 * This NAS's own remote access server (Headscale, batch H5): its copy in the settings backup and the
 * pinned upgrade, shown in the setup window's server step and on its card. The server checks the new
 * version first, keeps the old one, and goes back by itself when the new one does not start: these
 * lines say which happened and why. Administrators who may change settings only. Its words are a part
 * of their own (locale-parts.mjs "hskeep"); it imports no module of the windows that use it.
 */
import { api } from '../api.js';
import { formatTime } from '../format.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('hskeep');

// the new version is downloaded, the old one copied, and the new one has 90 seconds to answer
const UPDATE_TIMEOUT_MS = 300000;

function when(at) {
  return formatTime(new Date((at || 0) * 1000));
}

/** The last update's outcome in words ('' when there was none). */
export function upgradeWords(up) {
  if (!up || !up.at) return '';
  const words = { from: up.from || '?', to: up.to || '?', why: up.error || '', time: when(up.at) };
  if (!up.error) return t('hskp.up_done', 'Updated from Headscale {from} to {to} at {time}.', words);
  if (up.back)
    return t(
      'hskp.up_back',
      'The update to Headscale {to} did not start, so the server went back to {from}. {why}',
      words
    );
  return t(
    'hskp.up_stuck',
    'The update to Headscale {to} did not start, and going back to {from} did not work either. {why}',
    words
  );
}

/** The sealed copy's line: when the last one was made, or why not. */
export function copyWords(s) {
  const copy = s?.copy || {};
  if (copy.error)
    return t('hskp.copy_error', 'The last copy for the settings backup could not be made: {why}', { why: copy.error });
  if (copy.at)
    return t('hskp.copy_at', 'Each settings backup carries a sealed copy of the server. Last copy: {time}.', {
      time: when(copy.at),
    });
  return t('hskp.copy_none', 'Each settings backup carries a sealed copy of the server.');
}

/** The lines for the setup window's server step (an empty string while the server is off). */
export function keepHtml(s) {
  if (!s || !s.enabled) return '';
  const up = s.upgrade || {};
  const failed = Boolean(up.at && up.error);
  return html`<div data-hsk>
    ${
      s.update
        ? html`<div class="hbe-notice" data-hsk-update>
            <p>
              ${t(
                'hskp.update_ready',
                'Headscale {to} is ready (this server runs {from}). Updating stops the server for a moment; if the new version doesn’t start, the server goes back by itself.',
                { to: s.version || '?', from: s.running_version || '?' }
              )}
            </p>
            <div class="kb-row remote-actions">
              <button type="button" class="btn-pill-toggle is-small is-primary" data-hs="update">${t('hskp.update', 'Update the server')}</button>
            </div>
          </div>`
        : ''
    }
    ${
      !up.at
        ? ''
        : failed
          ? html`<p class="drive-guide-who fw-error" role="alert" data-hsk-upgrade>${upgradeWords(up)}</p>`
          : html`<p class="drive-guide-who" data-hsk-upgrade>${upgradeWords(up)}</p>`
    }
    ${
      s.restore_error
        ? html`<p class="drive-guide-who fw-error" role="alert" data-hsk-restore>
            ${t('hskp.restore_error', 'The copy from the restored settings backup was not put in place: {why}', {
              why: s.restore_error,
            })}
          </p>`
        : ''
    }
    <p class="drive-guide-who" data-hsk-copy>${copyWords(s)}</p>
  </div>`;
}

/** The card's extra line ('' when there is nothing to say). */
export function cardNote(s) {
  return s && s.update ? t('hskp.card_update', 'An update of the server is ready: open setup.') : '';
}

/** Update: the pinned version (on Kiboto OS after an admin's password). The server's answer. */
export async function runUpdate() {
  const { withElevationPassword } = await import('./elevation-password.js');
  return withElevationPassword((extra) =>
    api.post('/api/network/headscale/upgrade', { ...extra }, { timeout: UPDATE_TIMEOUT_MS })
  );
}
