/**
 * Firewall, on its own page of Settings (audit A13): off by default. When it is on, the home network
 * reaches everything on this NAS and the outside reaches only what is ticked here. Where Kiboto
 * can't manage the NAS's firewall (in a container on Unraid or TrueNAS) it says why and the
 * switch stays off. The page's head says Firewall; the card's own title is there for a screen reader.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { serverSaid } from '../server-text.js';
import { escapeHtml } from '../utils.js';
import { homeWarningHtml, openHomeNetworkDialog } from './home-network.js';
import { cardTrouble } from './management/card-state.js';

const NAMES = () => ({
  web: t('fw.s_web', 'Kiboto (this page)'),
  ssh: t('fw.s_ssh', 'SSH sign-in'),
  smb: t('fw.s_smb', 'Shared folders (Windows and Mac)'),
  nfs: t('fw.s_nfs', 'Shared folders (NFS, Linux)'),
  webdav: 'WebDAV',
  sftp: 'SFTP',
  tailscale: 'Tailscale',
  apps: t('fw.s_apps', 'Apps (the ports they publish)'),
});

/** Why the switch is off here, in words, or "" where Kiboto can manage the firewall. */
export function whyNot(code) {
  if (code === 'host')
    return t(
      'fw.why_host',
      "Kiboto runs in a container here, so the host's own firewall applies (on Unraid or TrueNAS, set it there). Kiboto manages the firewall on its own system images."
    );
  if (code === 'no_nft') return t('fw.why_nft', 'The nft tool is missing, so Kiboto cannot load firewall rules here.');
  if (code === 'no_cap')
    return t('fw.why_cap', 'Kiboto lacks the network permission (NET_ADMIN) it needs to load firewall rules.');
  return '';
}

/** The one line under the title: what on and off mean. */
export function firewallStatus(st) {
  return st?.enabled
    ? t(
        'fw.on_home',
        'On: devices at home reach everything on this Kiboto. From outside your home, only what is ticked below.'
      )
    : t('fw.off_all', 'Off: anything that can reach this Kiboto can reach every service on it.');
}

let _trialTick = null;

/** The trial's sentence while `left` seconds remain, and after the machine turned it off again. */
export function trialLine(left) {
  if (left <= 0) return t('fw.trial_over', 'Nobody kept the firewall on, so it turned off again by itself.');
  return t(
    'fw.trial_keep_here',
    'The firewall is on for a trial. If this page still works, keep it on. Otherwise it turns off again by itself in {seconds} seconds.',
    { seconds: left }
  );
}

function pill(id, text, cls) {
  const b = document.createElement('button');
  b.type = 'button';
  b.id = id;
  b.className = cls;
  b.textContent = text;
  return b;
}

/** Turning the firewall on is a trial (like new network settings): kept from this page, or the
 *  machine turns it off again by itself. Returns the box, or null when nothing is being tried. */
export function drawTrial(mount, trial) {
  if (_trialTick) clearInterval(_trialTick);
  _trialTick = null;
  if (!trial) return null;
  const box = document.createElement('div');
  box.className = 'fw-trial';
  box.id = 'fw-trial';
  box.setAttribute('role', 'alert');
  const text = document.createElement('p');
  text.id = 'fw-trial-text';
  const keep = pill('fw-trial-keep', t('fw.trial_keep', 'Keep the firewall on'), 'btn-pill-toggle active is-primary');
  const back = pill('fw-trial-back', t('fw.trial_back', 'Turn it off again'), 'btn-pill-toggle');
  box.append(text, keep, back);
  (mount.querySelector('.fw-head') || mount.firstChild)?.after(box);
  const toggle = /** @type {HTMLButtonElement | null} */ (mount.querySelector('#fw-toggle'));
  if (toggle) toggle.disabled = true; // one change at a time: keep it or turn it off first
  const ends = Date.now() + (Number(trial.seconds_left) || 0) * 1000;
  const draw = () => {
    const left = Math.ceil((ends - Date.now()) / 1000);
    text.textContent = trialLine(left);
    if (left > 0) return;
    if (_trialTick) clearInterval(_trialTick);
    _trialTick = null;
    keep.hidden = true;
    back.textContent = t('diagnostics.close_btn', 'Close');
    back.onclick = () => renderFirewallCard(mount);
  };
  const decide = async (path, focus) => {
    let refused = '';
    try {
      await api.post(path, {});
    } catch (e) {
      refused = serverSaid(e?.body, e instanceof Error ? e.message : String(e));
    }
    await renderFirewallCard(mount);
    const err = /** @type {HTMLElement | null} */ (mount.querySelector('#fw-error'));
    if (refused && err) {
      err.textContent = refused;
      err.hidden = false;
    }
    /** @type {HTMLElement | null} */ (mount.querySelector(focus))?.focus();
  };
  keep.onclick = () => decide('/api/security/firewall/keep', '#fw-toggle');
  back.onclick = () => decide('/api/security/firewall/back', '#fw-toggle');
  draw();
  _trialTick = setInterval(draw, 1000);
  return box;
}

function html(st) {
  const names = NAMES();
  const lock = !st.possible;
  const outside = st.outside || {};
  const rows = Object.keys(names)
    .map(
      (id) => `
      <label class="fw-row"><input type="checkbox" class="sth-switch" role="switch" data-fw-svc="${id}"${outside[id] ? ' checked' : ''}${lock ? ' disabled' : ''}>
        <span>${escapeHtml(names[id])}</span></label>`
    )
    .join('');
  return `
    <div class="fw-head">
      <div>
        <h3 class="sr-only" id="fw-title">${escapeHtml(t('fw.title', 'Firewall'))}</h3>
        <p class="fw-status" id="fw-status">${escapeHtml(firewallStatus(st))}</p>
      </div>
      <button type="button" class="btn-pill-toggle${st.enabled ? ' active' : ''}" id="fw-toggle" aria-pressed="${st.enabled ? 'true' : 'false'}" aria-labelledby="fw-title fw-toggle"${lock ? ' disabled' : ''}>${escapeHtml(st.enabled ? t('nas_name.btn_on', 'On') : t('nas_name.btn_off', 'Off'))}</button>
    </div>
    ${lock ? `<p class="fw-why" id="fw-why">${escapeHtml(whyNot(st.why_not))}</p>` : ''}
    ${homeWarningHtml(st.home_question)}
    <div class="fw-set" role="group" aria-labelledby="fw-outside-legend"${lock ? ' data-disabled="true"' : ''}>
      <div class="fw-set-legend" id="fw-outside-legend">${escapeHtml(t('fw.outside', 'Reachable from outside your home'))}</div>${rows}
    </div>
    <p class="fw-note" id="fw-home-note">${escapeHtml(t('fw.home_note', 'Your home network is: private addresses, Tailscale, and the IPv6 network this Kiboto is on.'))}</p>
    <details class="fw-rules"><summary>${escapeHtml(t('fw.show_rules', 'Show the rules'))}</summary><pre translate="no">${escapeHtml(st.rules || '')}</pre></details>
    <div class="fw-error" id="fw-error" role="alert" hidden></div>`;
}

/** Draws the card into mount; returns the state shown. */
export async function renderFirewallCard(mount = document.getElementById('firewall-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/security/firewall');
  } catch (err) {
    cardTrouble(mount, err, () => renderFirewallCard(mount), t('fw.title', 'Firewall'));
    return null;
  }
  mount.innerHTML = html(st);
  mount.hidden = false;
  drawTrial(mount, st.trial);
  // U10: the card is drawn again from what the server holds after every change, refused or not, so a
  // refused tick does not stay ticked; focus goes back to the control that was used, not to the page.
  const send = async (enabled, focus) => {
    const outside = {};
    mount.querySelectorAll('[data-fw-svc]').forEach((b) => {
      outside[/** @type {HTMLInputElement} */ (b).dataset.fwSvc] = /** @type {HTMLInputElement} */ (b).checked;
    });
    let refused = '';
    try {
      await api.put('/api/security/firewall', { enabled, outside });
    } catch (e) {
      // a refusal comes in the reader's language where the server said how it was made
      refused = serverSaid(e?.body, e instanceof Error ? e.message : String(e));
    }
    await renderFirewallCard(mount);
    const err = /** @type {HTMLElement | null} */ (mount.querySelector('#fw-error'));
    if (refused && err) {
      err.textContent = refused;
      err.hidden = false;
    }
    /** @type {HTMLElement | null} */ (mount.querySelector(focus))?.focus();
  };
  mount.querySelector('#fw-toggle')?.addEventListener('click', () => send(!st.enabled, '#fw-toggle'));
  // a public network is home without the owner choosing it (OSIMAGE-9): the question, then the card again
  mount.querySelector('#fw-home-choose')?.addEventListener('click', async () => {
    if (await openHomeNetworkDialog(st.home_question)) await renderFirewallCard(mount);
  });
  mount.querySelectorAll('.fw-set input').forEach((i) => {
    const id = /** @type {HTMLInputElement} */ (i).dataset.fwSvc;
    i.addEventListener('change', () => send(st.enabled, `[data-fw-svc="${id}"]`));
  });
  return st;
}
