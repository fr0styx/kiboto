/**
 * Kernel, ZFS and Docker (Updates), on a machine set up for Kiboto. ZFS and Docker are held: they
 * move only to the versions a Kiboto release was tested with. The kernel takes Debian's security
 * fixes by itself (held too when KIBOTO_SECURITY_UPDATES is off), and keeps starting the running
 * one until ZFS is built for a new one. The card shows what is installed,
 * whether the tested versions can be brought in, and when a restart finishes a new kernel. Where
 * Kiboto is a guest the card stays hidden: the host updates itself.
 */
import { api } from '../api.js';
import { formatDateTime } from '../format.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { askRestart, restartHere } from './management/power-switch.js';

const GROUPS = [
  { id: 'kernel', pkg: 'linux-image-amd64', name: () => t('hset.kernel', 'Kernel') },
  { id: 'zfs', pkg: 'zfs-dkms', name: () => 'ZFS' },
  { id: 'docker', pkg: 'docker.io', name: () => 'Docker' },
];

const follows = (st) => (st.follows_debian || []).includes('linux-image-amd64');

/** The sentence under the title. */
export function hostSetStatus(st) {
  if (st.running) return t('hset.running', 'Bringing them up to date… Apps keep running.');
  if (st.security?.from_copy)
    return t(
      'hset.from_copy',
      "This start is from a copy of the system from before an update, so Debian's security fixes wait until you restart into the current system."
    );
  const waits = st.security?.kernel_without_zfs;
  if (waits)
    return t(
      'hset.kernel_waits',
      'ZFS is not built for the new kernel {version} yet, so this machine keeps starting the kernel it runs now.',
      { version: waits }
    );
  if (st.security?.failed)
    return t(
      'hset.security_failed',
      "Debian's security fixes did not install at the last daily try. Kiboto tries again tomorrow."
    );
  const last = st.last || {};
  if (last.result === 'failed') return t('hset.failed', 'The last try did not work: {error}', { error: last.error });
  if (last.result === 'zfs_missing') return last.error;
  // a restart in the middle of an install is refused: it is asked for once that is done
  if (st.restart_needed && st.debian?.running) return t('hset.debian_running', "Installing Debian's updates…");
  if (st.restart_needed) return t('hset.restart', 'Restart this machine to finish: the new kernel starts then.');
  if (st.move?.length) return t('hset.can_move', 'Versions this Kiboto was tested with are ready to install.');
  if (st.waiting?.length)
    return t('hset.waiting', 'Debian offers newer versions. They come with a Kiboto update once they are tested.');
  return t('hset.ok', 'As tested with this Kiboto.');
}

/** What moves how: the paragraph under the status. */
export function hostSetHelp(st) {
  if (st.security && !st.security.on)
    return t(
      'hset.security_off',
      "Debian's security fixes are not installed by themselves on this machine. You can switch them on below."
    );
  if (follows(st))
    return t(
      'hset.help_follows',
      'Debian updates everything else on this machine and installs its security fixes by itself, the kernel included; Kiboto never restarts the machine for them. A new kernel starts only once ZFS is built for it. ZFS and Docker move only to versions a Kiboto release was tested with.'
    );
  return t(
    'hset.help',
    'Debian updates everything else on this machine. These three move only to versions a Kiboto release was tested with, so a new kernel never comes up without your pools.'
  );
}

function rows(st) {
  const by = Object.fromEntries((st.packages || []).map((p) => [p.name, p]));
  return GROUPS.map(({ id, pkg, name }) => {
    const p = by[pkg] || {};
    const moves = (st.move || []).includes(pkg);
    return html`<li id="hset-${id}">
      <strong>${name()}</strong>
      <span translate="no">${p.installed || '-'}</span>
      ${moves ? html`<span>${t('hset.to', 'to {version}', { version: p.tested })}</span>` : ''}
      ${id === 'kernel' && follows(st) ? html`<span>${t('hset.follows', "takes Debian's security fixes")}</span>` : ''}
    </li>`;
  });
}

/** Debian's point releases waiting (A10): what the card says about them. */
export function debianLines(d) {
  if (!d || !d.managed) return [];
  const out = [];
  if (d.running) out.push(t('hset.debian_running', "Installing Debian's updates…"));
  else if (d.count > 0)
    out.push(
      t('hset.debian_waiting', '{n} updates from Debian are waiting. They are not security fixes.', { n: d.count })
    );
  else if (d.error)
    out.push(t('hset.debian_error', 'Debian could not say what is waiting: {error}', { error: d.error }));
  else out.push(t('hset.debian_none', 'Nothing from Debian is waiting.'));
  if (d.removes?.length)
    out.push(
      t('hset.debian_removes', 'Kiboto leaves them waiting, because installing them would remove {names}.', {
        names: d.removes.slice(0, 5).join(', '),
      })
    );
  const last = d.last;
  if (last && last.result === 'installed') {
    const when = last.at ? formatDateTime(new Date(last.at * 1000)) : '';
    out.push(t('hset.debian_done', 'Installed {n} on {when}.', { n: last.count, when }));
  } else if (last && last.result === 'failed') {
    out.push(t('hset.debian_failed', 'The last install did not finish: {error}', { error: last.error || '' }));
  }
  return out;
}

const NAMES_FIRST = 6;
/** Which updates wait, by name: the first few, then "and n more", which opens the rest. The server sends
 * at most 200 names; `count` is all of them. */
function debianNames(d) {
  const names = d.running ? [] : d.packages || [];
  if (!names.length) return '';
  const rest = names.slice(NAMES_FIRST);
  const all = Math.max(d.count || 0, names.length);
  const more = (n) => t('hset.names_more', 'and {n} more', { n });
  return html`<p class="fw-why hset-names">
    <span translate="no">${names.slice(0, NAMES_FIRST).join(', ')}</span
    >${
      rest.length
        ? html`<span id="hset-names-rest" hidden
              ><span translate="no">, ${rest.join(', ')}</span>${all > names.length ? ` ${more(all - names.length)}` : ''}</span
            >
            <button type="button" class="hset-more" id="hset-names-more" aria-expanded="false" aria-controls="hset-names-rest">${more(all - NAMES_FIRST)}</button>`
        : ''
    }
  </p>`;
}

/** "Restart now" beside a line that asks for a restart, for who may restart this machine. */
const restartButton = (here) =>
  here
    ? html`<button type="button" class="btn-pill-toggle is-small" data-hset-restart>${t('hset.restart_now', 'Restart now')}</button>`
    : '';

/** Draws the card into mount and wires it; returns the state shown (null when there is none). */
export async function renderHostSetCard(mount = document.getElementById('host-set-card'), shown = null) {
  if (!mount) return null;
  let st = shown;
  if (!st) {
    try {
      st = await api.get('/api/system/host-set');
    } catch {
      st = null; // an older server, or no right to see it: no card
    }
  }
  if (!st || !st.managed) {
    mount.hidden = true;
    mount.innerHTML = '';
    return st;
  }
  // the kernel's own notice stands in the status line unless something more urgent does
  // while something installs no restart is offered: it would stop that in the middle, and is refused
  const installing = Boolean(st.running || st.debian?.running);
  const kernelWaits = !installing && st.restart_needed && hostSetStatus(st) === hostSetStatus({ restart_needed: true });
  const debianWaits = !installing && Boolean(st.debian?.managed && st.debian.restart_needed);
  const here = kernelWaits || debianWaits ? await restartHere() : null;
  // not from a copy of the system: what it installs there is gone at the next start (OS10-OS-4)
  const canMove = Boolean(st.move?.length) && !st.running && !st.security?.from_copy;
  mount.innerHTML = html`<div class="fw-head">
      <div>
        <h3 class="account-h" id="hset-title">${t('hset.title', 'Kernel, ZFS and Docker')}</h3>
        <p class="fw-status" id="hset-status" aria-live="polite">${hostSetStatus(st)}</p>
      </div>
      ${kernelWaits ? restartButton(here) : ''}
    </div>
    <p class="fw-why" id="hset-help">${hostSetHelp(st)}</p>
    <ul class="pcopy-list" aria-labelledby="hset-title">
      ${rows(st)}
    </ul>
    ${
      st.security
        ? html`<div class="kb-row mw-between hset-security">
            <span id="hset-security-label">${t('hset.security_switch', "Install Debian's security fixes by themselves")}</span>
            <button type="button" class="btn-pill-toggle${st.security.on ? ' active' : ''}" id="hset-security" aria-pressed="${st.security.on ? 'true' : 'false'}" aria-labelledby="hset-security-label hset-security">
              ${st.security.on ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off')}
            </button>
          </div>`
        : ''
    }
    ${
      st.debian?.managed
        ? html`<div class="hset-debian" id="hset-debian">
            <h4 class="account-h" id="hset-debian-title" tabindex="-1">${t('hset.debian_title', "Debian's other updates")}</h4>
            ${debianLines(st.debian).map((line, i) => html`<p class="fw-why">${line}</p>${i ? '' : debianNames(st.debian)}`)}
            ${
              debianWaits
                ? html`<div class="hset-restart">
                    <p class="fw-why">${t('hset.debian_restart', 'Restart this machine to finish them. Kiboto never does that by itself.')}</p>
                    ${restartButton(here)}
                  </div>`
                : ''
            }
          </div>`
        : ''
    }
    <div class="ddns-actions">
      <button type="button" class="btn-pill-toggle" id="hset-check">${t('hset.check', 'Check Debian')}</button>
      ${
        st.debian?.managed && st.debian.count > 0 && !st.debian.running && !st.debian.removes?.length
          ? html`<button type="button" class="btn-pill-toggle" id="hset-debian-install">${t('hset.debian_install', 'Install them')}</button>`
          : ''
      }
      ${
        canMove
          ? html`<button type="button" class="btn-pill-toggle is-primary" id="hset-apply">${t('hset.apply', 'Install the tested versions')}</button>`
          : ''
      }
    </div>
    <div class="fw-error" id="hset-error" role="alert" hidden></div>`;
  mount.hidden = false;
  const $ = (id) => /** @type {any} */ (mount.querySelector(`#${id}`));
  const send = async (path, button) => {
    button.disabled = true;
    try {
      await renderHostSetCard(mount, await api.post(path, {}));
    } catch (e) {
      if (/** @type {any} */ (e)?.error === 'cancelled') {
        button.disabled = false;
        return;
      }
      $('hset-error').textContent = e instanceof Error ? e.message : String(e);
      $('hset-error').hidden = false;
      button.disabled = false;
    }
  };
  mount
    .querySelectorAll('[data-hset-restart]')
    .forEach((b) => b.addEventListener('click', () => askRestart(here?.machines)));
  $('hset-names-more')?.addEventListener('click', () => {
    const rest = $('hset-names-rest');
    rest.hidden = false;
    $('hset-names-more').remove();
    $('hset-debian-title').focus(); // the button that had the focus is gone
  });
  $('hset-check').addEventListener('click', () => send('/api/system/host-set/check', $('hset-check')));
  // B6d: the setting KIBOTO_SECURITY_UPDATES, as a switch; turning it off asks first (the server's confirmation)
  $('hset-security')?.addEventListener('click', async () => {
    const button = $('hset-security');
    button.disabled = true;
    try {
      await renderHostSetCard(mount, await api.put('/api/system/host-set/security', { on: !st.security.on }));
    } catch (e) {
      button.disabled = false;
      if (/** @type {any} */ (e)?.error === 'cancelled') return;
      $('hset-error').textContent = e instanceof Error ? e.message : String(e);
      $('hset-error').hidden = false;
    }
  });
  $('hset-apply')?.addEventListener('click', () => send('/api/system/host-set/apply', $('hset-apply')));
  // A10: the server asks first (its confirmation), then a unit installs them; no restart
  $('hset-debian-install')?.addEventListener('click', () =>
    send('/api/system/host-set/debian', $('hset-debian-install'))
  );
  return st;
}
