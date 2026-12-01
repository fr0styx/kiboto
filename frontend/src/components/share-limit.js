// A shared folder's size limit, changed after it was made (B14). The filesystem holds the limit
// where it can (btrfs, ZFS, XFS, ext4 with project quotas); elsewhere Kiboto keeps it for its own
// uploads, and the answer says so.
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showToast, showPromptToast } from '../toast.js';

/** What to say after a limit was saved, from the server's answer. */
export function limitSavedText(name, res) {
  const gb = res?.limit_gb || 0;
  if (!gb) return t('slim.cleared', '{name} has no size limit now.', { name });
  if (res.enforced) return t('slim.enforced', '{name} is limited to {gb} GB.', { name, gb });
  return t('slim.advisory', "{name}: {gb} GB, kept for Kiboto's own uploads only. {reason}", {
    name,
    gb,
    reason: res.reason || '',
  }).trim();
}

/** A number of GB as typed, or null when it is not one. */
export function typedGb(value) {
  const text = String(value ?? '').trim();
  if (!/^\d{1,7}$/.test(text)) return null;
  return parseInt(text, 10);
}

export async function askShareLimit(name) {
  const url = `/api/storage/shares/${encodeURIComponent(name)}/limit`;
  let now;
  try {
    now = (await api.get(url))?.limit_gb || 0;
  } catch (err) {
    showToast(/** @type {Error} */ (err)?.message || String(err), 'error');
    return;
  }
  showPromptToast(
    t('slim.title', 'Size limit: {name}', { name }),
    t('slim.msg', 'In GB; 0 for no limit. Files already there stay.'),
    String(now),
    async (value) => {
      const gb = typedGb(value);
      if (gb === null) {
        showToast(t('slim.bad', 'Type a whole number of GB, or 0 for no limit.'), 'error');
        return;
      }
      try {
        const res = await api.put(url, { limit_gb: gb });
        showToast(limitSavedText(name, res), res?.enforced || !gb ? 'success' : 'info');
      } catch (err) {
        showToast(/** @type {Error} */ (err)?.message || String(err), 'error');
      }
    }
  );
}
