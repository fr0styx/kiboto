/**
 * A share made before FM-25a that opens people's private folders to everyone who may use it.
 * Kiboto keeps serving it as it is; the Shares page shows a warning and these two fixes for an
 * administrator: point the share at a folder inside its own that holds no private folder, or
 * stop opening its files as one account (each person then opens only what their own may).
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';

/** Sends one fix; resolves true when the share no longer opens private folders. */
export async function sendSharePrivateFix(name, action, path = '') {
  try {
    const res = await api.post(`/api/storage/shares/${encodeURIComponent(name)}/private-fix`, { action, path });
    const still = Array.isArray(res?.opens_private) && res.opens_private.length > 0;
    showToast(
      still
        ? t('shpriv.still', 'Share {name} changed, but it still opens private folders.', { name })
        : t('shpriv.fixed', 'Share {name} no longer opens private folders.', { name }),
      still ? 'error' : 'success'
    );
    return !still;
  } catch (err) {
    showToast(/** @type {Error} */ (err)?.message || t('shpriv.failed', "The share wasn't changed."), 'error');
    return false;
  }
}

/** "Stop opening files as one account": asks first, then sends. */
export function askUnforce(name, onDone) {
  showConfirmToast(
    t('shpriv.unforce_title', 'Stop opening files as one account?'),
    t(
      'shpriv.unforce_msg',
      'Each person then opens in {name} only what their own account may, so private folders stay closed to others. Files someone could open before through the shared account may now be closed to them.',
      { name }
    ),
    async () => {
      if (await sendSharePrivateFix(name, 'unforce')) onDone?.();
    },
    null,
    { okText: t('shpriv.unforce', 'Stop opening as one account') }
  );
}

/** "Point at a folder inside it": picks a folder inside the share's own, then sends. */
export function askNarrow(name, path, onDone) {
  const browse = /** @type {any} */ (window).openFolderBrowser;
  if (typeof browse !== 'function') {
    showToast(t('shpriv.no_browser', 'The folder picker is not available here.'), 'error');
    return false;
  }
  browse(String(path || '/'), async (picked) => {
    const clean = String(picked || '').replace(/\/+$/, '');
    if (!clean) return;
    if (await sendSharePrivateFix(name, 'narrow', clean)) onDone?.();
  });
  return true;
}
