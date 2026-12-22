/**
 * The Machines settings page's Light machines card (settings-page.js loads this module only when the
 * card has something to say, so these words are the light machines' own, not the machines' part).
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('lxc');

/** Where Companion (Kiboto in a Docker container) is told how to let light machines run. */
const LIGHT_HOW = 'https://github.com/fr0styx/kiboto/blob/main/docs/INSTALLATION.md#light-machines-in-companion';

/** A Companion self-check in plain words (GET /api/vms/household containers_checks). */
function checkName(id) {
  const names = {
    userns: t('lxcm.ck_userns', 'User namespaces'),
    cgroup: t('lxcm.ck_cgroup', 'Control groups'),
    apparmor: t('lxcm.ck_apparmor', 'AppArmor profile'),
    idmap_tools: t('lxcm.ck_idmap', 'User ID mapping tools'),
    lxc_tools: t('lxcm.ck_lxc', 'Light machine tools'),
    image: t('lxcm.ck_image', 'System images'),
    net_admin: t('lxcm.ck_net', 'Making network devices'),
    pivot_root: t('lxcm.ck_pivot', 'Switching into a machine’s own files (pivot_root)'),
  };
  return names[id] || id;
}

/**
 * Light machines (LXC containers): the switch where they can run (Kiboto OS, or Companion whose
 * self-check passed), off by default; on Companion without the extra lines, what is missing and
 * how to add them (administrators only); on Kiboto OS without the tools, that they come with the
 * next update. Anywhere else nothing, as before.
 * @param {any} house GET /api/vms/household
 * @param {boolean} admin may change it (system:config)
 * @param {{ switchRow: Function, card: Function }} parts the settings page's switch row and card
 */
export function lightCard(house, admin, { switchRow, card }) {
  const companion = house.containers_edition === 'companion';
  let body = '';
  if (house.containers_here)
    body = html`${switchRow(
      'containers',
      t('lxcm.set_switch', 'Light machines (containers)'),
      !!house.settings?.containers,
      t(
        'lxcm.set_note',
        'Linux systems that share this Kiboto’s own core: they start in seconds and need little memory. Administrators make them under New machine.'
      ),
      admin
    )}${
      companion
        ? html`<span class="vmx-hint">${t('lxcm.companion_note', 'The lines that let Companion run light machines loosen the isolation of its own container from its host.')}</span>`
        : ''
    }`;
  else if (companion && admin) {
    const failed = (Array.isArray(house.containers_checks) ? house.containers_checks : []).filter((c) => c && !c.ok);
    body = html`<span class="vmx-hint">${t('lxcm.companion_setup', 'Light machines need extra lines in your compose file.')}
        <a class="vmx-link" href="${LIGHT_HOW}" target="_blank" rel="noopener">${t('lxcm.how', 'How to turn them on')}</a></span>
      ${
        failed.length
          ? html`<ul class="vmlx-checks">${failed.map((c) => html`<li>${t('lxcm.check_bad', '{check}: not working', { check: checkName(c.id) })}</li>`)}</ul>`
          : ''
      }`;
  } else if (house.containers_edition === 'os' && house.containers_why === 'tools_missing')
    body = html`<span class="vmx-hint">${t('lxcm.tools_missing', 'The light machine tools are not installed yet. They come with the next update.')}</span>`;
  return body ? card('light', t('lxcm.set_title', 'Light machines'), body) : '';
}
