/**
 * Settings › Hardware & power › Graphics (mkt-m): "Use NVIDIA's own driver (closed-source)", off by
 * default, on Kiboto OS with an NVIDIA card. The switch asks first, then the server installs or
 * removes Kiboto's fixed list of packages (driver + container toolkit) through the host door's
 * packages.nvidia; the commands to do it by hand and the docs stay on the page. Kiboto never
 * restarts the machine itself. On Kiboto Companion the host owns its drivers.
 */
import { api } from '../../api.js';
import { t } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { showConfirmToast } from '../../toast.js';

const URL = '/api/system/machine/nvidia';
const POLL_MS = 15000;

/** The line under the switch. */
export function driverStatus(st) {
  if (st.busy) return t('nvd.busy', "Installing or removing NVIDIA's driver. This takes a few minutes.");
  if (st.in_use) return t('nvd.on', "On: the card runs on NVIDIA's own driver.");
  if (st.restart)
    return t('nvd.restart', 'Installed. Restart this Kiboto to start on it: Kiboto never restarts it by itself.');
  return t('nvd.off', "Off: the card runs on Debian's built-in open driver, which cannot convert videos or run AI.");
}

/** What Secure Boot means for the driver; "" when it is off. */
export function secureBootNote(state) {
  if (state === 'on')
    return t(
      'nvd.sb_on',
      "Secure Boot is on: Kiboto signs the driver with this machine's own key and asks you to confirm it on screen at the next restart if needed."
    );
  if (state === 'waiting')
    return t('nvd.sb_waiting', "Secure Boot is on and its key waits to be enrolled at this Kiboto's screen first.");
  return '';
}

/** Friendly label for the kernel driver bound to an NVIDIA card. */
export function driverLabel(driver) {
  if (driver === 'nvidia') return t('nvd.driver_nvidia', 'NVIDIA');
  if (driver === 'nouveau') return t('nvd.driver_open', 'Debian open driver');
  return driver || t('nvd.no_driver', 'none');
}

/** The page's markup for what /api/system/machine/nvidia said (null: it could not be read). */
export function graphicsHtml(st) {
  const p = (text, cls = 'nsv-xs-muted') => `<p class="${cls}">${escapeHtml(text)}</p>`;
  if (!st) return p(t('nvd.failed', 'The graphics driver could not be read.'));
  if (!st.managed) return p(t('nvd.host', 'On Kiboto Companion, the host system installs graphics drivers.'));
  const cards = Array.isArray(st.cards) ? st.cards : [];
  if (!cards.length) return p(t('nvd.none', 'No NVIDIA card found. Intel and AMD graphics need nothing installed.'));
  const on = Boolean(st.installed);
  const label = on ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off');
  const list = cards
    .map((c) => {
      const tip = [c.pci_id, c.slot].filter(Boolean).join(' · ');
      const titleAttr = tip ? ` title="${escapeHtml(tip)}"` : '';
      return `<li${titleAttr}>${escapeHtml(t('nvd.card', 'NVIDIA graphics card — active driver: {driver}', { driver: driverLabel(c.driver) }))}</li>`;
    })
    .join('');
  const sb = secureBootNote(st.secure_boot);
  const steps =
    !on && Array.isArray(st.commands)
      ? `<details class="nvd-hand"><summary>${escapeHtml(t('nvd.by_hand', "Or install it by hand at this Kiboto's command line (SSH), then restart this Kiboto"))}</summary>
      <pre class="nvd-cmds" tabindex="0">${escapeHtml(st.commands.join('\n'))}</pre></details>`
      : '';
  const failed = st.failed
    ? p(t('nvd.last_failed', 'The last try did not finish: {error}', { error: st.failed }), 'nsv-xs-muted nvd-err')
    : '';
  return `<div class="nsv-row-3">
      <div>
        <div class="nsv-fs13-bold-strong" id="nvd-title">${escapeHtml(t('nvd.use', "Use NVIDIA's own driver (closed-source)"))}</div>
        <div class="nsv-xs-muted" id="nvd-status">${escapeHtml(driverStatus(st))}</div>
      </div>
      <button type="button" class="btn-pill-toggle nvd-toggle${on ? ' active' : ''}" aria-pressed="${on}" aria-labelledby="nvd-title" aria-describedby="nvd-status"${st.can_switch ? '' : ' disabled'}>${escapeHtml(label)}</button>
    </div>
    <div class="ddns-error nvd-error" role="alert" hidden></div>
    ${failed}
    <ul class="nvd-cards">${list}</ul>
    ${steps}
    ${sb ? p(sb) : ''}
    ${p(t('nvd.uses', "Used by Cinema's “Use the graphics chip” and by apps that ask for an NVIDIA card, such as Kib's AI server."))}
    <a class="nvd-docs" href="${escapeHtml(String(st.docs || ''))}" target="_blank" rel="noopener noreferrer">${escapeHtml(t('nvd.docs', "How to install NVIDIA's driver"))}</a>`;
}

/** Reads the state and draws it into the Graphics mount; returns the state (null when unread). */
export async function renderGraphics(mount = document.getElementById('hw-gpu-mount')) {
  if (!mount) return null;
  let st = null;
  try {
    st = await api.get('/api/system/machine/nvidia');
  } catch {
    st = null; // an older server, or no right to read it
  }
  mount.innerHTML = graphicsHtml(st);
  if (st?.busy) setTimeout(() => mount.isConnected && renderGraphics(mount), POLL_MS); // until the unit ends
  const btn = /** @type {HTMLButtonElement | null} */ (mount.querySelector('.nvd-toggle'));
  if (st && btn && !btn.disabled) btn.addEventListener('click', () => askAndSwitch(mount, !st.installed));
  return st;
}

/** Asks first, then installs (on) or removes NVIDIA's driver; the page follows the unit. */
export function askAndSwitch(mount, on) {
  const title = on
    ? t('nvd.ask_on_title', "Install NVIDIA's driver")
    : t('nvd.ask_off_title', "Remove NVIDIA's driver");
  const msg = on
    ? t(
        'nvd.ask_on',
        "Install NVIDIA's own driver and container runtime support? It takes a few minutes, and the driver loads at the next restart, which you start yourself."
      )
    : t(
        'nvd.ask_off',
        "Remove NVIDIA's own driver? The card goes back to Debian's built-in open driver at the next restart."
      );
  showConfirmToast(title, msg, async () => {
    try {
      await api.put(URL, { on });
    } catch (e) {
      const err = /** @type {HTMLElement | null} */ (mount.querySelector('.nvd-error'));
      if (err) {
        err.textContent =
          e instanceof Error && e.message ? e.message : t('machine.failed', 'The machine did not take the change.');
        err.hidden = false;
      }
      return;
    }
    await renderGraphics(mount);
  });
}
