/**
 * "Restart or shut down" on Power and System > Restart (SET-31, Power stage 4). Each button is
 * confirmed by the server (428 until the person agrees), then restart-page.js shows how it goes; greyed
 * with the reason where nothing can restart or switch off this host, so nothing is stopped for a
 * command that cannot run. "Restart only Kiboto" shows on Kiboto OS, where Kiboto is a service.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { currentUser, hasScope } from '../../route-access.js';

/** Why Restart or Shut down cannot work here, in the reader's language when the server sent a key. */
export function whyNot(c) {
  const key = c && c.text && c.text.msg_key;
  return key ? t(key, c.why || '', c.text.params || {}) : (c && c.why) || '';
}

/**
 * Draws the section once per opening of Power.
 * @param {HTMLElement | null} mount
 */
export async function renderPowerSwitch(mount) {
  if (!mount || mount.dataset.drawn === '1') return;
  const user = currentUser();
  if (user && !hasScope(user.scopes || [], 'system:power')) {
    mount.hidden = true; // not this person's to do: no buttons that only answer "no permission"
    return;
  }
  let can;
  try {
    can = await api.get('/api/system/power-actions');
  } catch (_) {
    mount.hidden = true; // not this person's to do
    return;
  }
  mount.dataset.drawn = '1';
  const rowHtml = (action, label, line = '') => {
    const c = can?.[action] || { ok: false, why: '' };
    const key = escapeHtml(action);
    return `<div class="pwc-item">
      <button type="button" class="btn-pill-toggle${action === 'shutdown' ? ' is-danger is-danger-soft' : ''}" data-power-action="${key}"${c.ok ? '' : ` disabled aria-describedby="pws-why-${key}"`}>${escapeHtml(label)}</button>
      ${c.ok ? (line ? `<p class="pwc-line">${escapeHtml(line)}</p>` : '') : `<p class="pwc-line" id="pws-why-${key}">${escapeHtml(whyNot(c))}</p>`}
    </div>`;
  };
  mount.innerHTML = `
    <h3 class="pwc-title">${escapeHtml(t('pws.title', 'Restart or shut down'))}</h3>
    <p class="pwc-line">${escapeHtml(t('pws.desc', 'Running virtual machines are asked to shut down first. Everyone using this Kiboto loses their connection until it is back.'))}</p>
    <div class="pws-actions">
      ${rowHtml('reboot', t('pws.reboot', 'Restart this Kiboto'))}
      ${
        can?.kiboto?.ok
          ? rowHtml(
              'kiboto',
              t('pws.kiboto', 'Restart only Kiboto'),
              t('pws.kiboto_desc', 'The machine keeps running, with its apps and shared folders, except WebDAV.')
            )
          : ''
      }
      ${rowHtml('shutdown', t('pws.shutdown', 'Shut down this Kiboto'))}
    </div>`;
  mount.hidden = false;
  mount.querySelectorAll('[data-power-action]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const b = /** @type {HTMLButtonElement} */ (btn);
      b.disabled = true;
      try {
        const m = await import('../restart-page.js');
        await m.askPower(/** @type {any} */ (b.dataset.powerAction), { machines: Number(can.machines) || 0 });
      } finally {
        b.disabled = false;
      }
    });
  });
}

/** Whether this person may restart this machine from here, and how many virtual machines run on it. */
export async function restartHere() {
  const user = currentUser();
  if (user && !hasScope(user.scopes || [], 'system:power')) return null;
  const can = await api.get('/api/system/power-actions').catch(() => null);
  return can?.reboot?.ok ? { machines: Number(can.machines) || 0 } : null;
}

/** "Restart now" beside a notice: the same question and page as Restart this Kiboto. */
export async function askRestart(machines) {
  const [m, here] = await Promise.all([import('../restart-page.js'), machines ?? restartHere()]);
  return m.askPower('reboot', { machines: typeof here === 'number' ? here : here?.machines || 0 });
}
