/**
 * A desktop inside a light machine (lxc_desktop): on its tile, the Remote Desktop address (a machine on
 * the home network) or that Screen opens it (the private network), the steps while it is added and why
 * it could not be; the "Add a desktop…" and "Remove the desktop…" items; the Add a desktop dialog; and
 * Screen, the same viewer full machines use (console.js), through Kiboto (lxc_screen).
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showConfirmToast, showToast } from '../../toast.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import { openVmConsole, openVmDialog } from '../vm-manager.js';

await loadTexts('lxcdesk');

const DISTROS = new Set(['debian', 'ubuntu']);
const DISTRO_WORDS = { debian: 'Debian', ubuntu: 'Ubuntu' };
const USER_RE = /^[a-z_][a-z0-9_-]{0,31}$/;

/** @param {any} ct */
export function desktopOf(ct) {
  return ct?.desktop && typeof ct.desktop === 'object' ? ct.desktop : { state: 'none' };
}

/** A machine whose desktop is there and that runs: Screen opens it. */
export function hasScreen(ct) {
  return ct?.state === 'running' && desktopOf(ct).state === 'on';
}

function addSteps() {
  return [
    t('lxcd.s_check', 'Checking space and network'),
    t('lxcd.s_lists', 'Reading package lists'),
    t('lxcd.s_install', 'Installing the desktop'),
    t('lxcd.s_user', 'Setting up the user'),
    t('lxcd.s_screen', 'Setting up the screen'),
    t('lxcd.s_start', 'Starting the desktop'),
  ];
}

function removeSteps() {
  return [t('lxcd.s_stop', 'Stopping the desktop'), t('lxcd.s_purge', 'Removing its packages')];
}

const CHECK = html`<svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l4 4 10-10"/></svg>`;

function progressHtml(d) {
  const adding = d.state === 'adding';
  const steps = adding ? addSteps() : removeSteps();
  const now = Math.min(Math.max(1, Number(d.step) || 1), steps.length);
  const title = adding ? t('lxcd.adding', 'Adding a desktop') : t('lxcd.removing', 'Removing the desktop');
  const pct = Math.round((100 * (now - 1)) / steps.length + 100 / steps.length / 2);
  return html`<div class="vmlxd-progress" role="status">
    <span class="vmlxd-phead"><span>${title}</span><span class="kb-n">${t('lxcd.step_of', 'Step {n} of {total}', { n: now, total: steps.length })}</span></span>
    <progress class="vmlxd-bar" max="100" value="${pct}" aria-label="${title}"></progress>
    <ol class="vmlxd-steps">${steps.map((s, i) => {
      const state = i + 1 < now ? 'done' : i + 1 === now ? 'now' : 'next';
      return html`<li data-state="${state}"${state === 'now' ? html` aria-current="step"` : ''}><span class="vmlxd-dot" aria-hidden="true">${state === 'done' ? CHECK : ''}</span>${s}</li>`;
    })}</ol>
  </div>`;
}

const WHY = {
  no_network: (n) =>
    t('lxcd.f_network', '{name} could not reach its package servers. Check its network and try again.', { name: n }),
  disk: (n) => t('lxcd.f_disk', '{name} has too little free space. It needs 1.5 GB free inside.', { name: n }),
  distro: () => t('lxcd.only_debian', 'Only Debian and Ubuntu machines can have one.'),
  not_running: (n) => t('lxcd.f_running', 'Start {name} first.', { name: n }),
};

/** Why adding or removing the desktop failed, in words. */
function failWords(ct, d) {
  const why = WHY[d.code]?.(ct.name) || d.error || t('lxcd.f_other', 'Something inside the machine went wrong.');
  return d.was === 'remove'
    ? t('lxcd.failed_remove', 'Could not remove the desktop: {why}', { why })
    : t('lxcd.failed', 'Could not add a desktop: {why}', { why });
}

/**
 * Under a running machine's line: the Remote Desktop address and Copy, or that Screen opens it; the steps
 * while it changes; why it failed, with Try again.
 * @param {any} ct
 */
export function desktopHtml(ct) {
  const d = desktopOf(ct);
  if (d.state === 'adding' || d.state === 'removing') return progressHtml(d);
  if (d.state === 'failed')
    return html`<div class="vmlxd-fail" role="alert"><p>${failWords(ct, d)}</p>
      <button type="button" class="vmlxd-retry" data-ct-act="desktop-add">${t('lxcd.try_again', 'Try again')}</button></div>`;
  if (!hasScreen(ct)) return '';
  if (d.rdp)
    return html`<div class="vmlxd-rdp"><span class="vmlxd-rdp-text">${t('lxcd.rdp_a', 'Remote Desktop:')} <b class="kb-mono">${d.rdp}</b> ${t('lxcd.rdp_b', 'from your home network')}</span>
      <button type="button" class="btn-pill-toggle is-small is-soft" data-ct-act="desktop-copy" aria-label="${t('lxcd.copy_aria', 'Copy the Remote Desktop address')}">${t('lxcd.copy', 'Copy')}</button></div>`;
  return html`<p class="vmlxd-nat">${t('lxcd.nat', "Desktop: open it with Screen. Remote Desktop apps on your home network can't reach the private network.")}</p>`;
}

/** The main buttons of a running machine with a desktop: Screen, then Open terminal. */
export function screenButtonsHtml() {
  return html`<button type="button" class="btn-pill-toggle is-small is-primary vmx-act vmx-main" data-ct-act="screen">${t('lxcd.screen', 'Screen')}</button>
    <button type="button" class="btn-pill-toggle is-small is-soft vmx-act" data-ct-act="terminal">${t('lxcm.terminal', 'Open terminal')}</button>`;
}

/**
 * The "⋯" items: Add a desktop… on a running machine without one (not offered on other systems: why),
 * Remove the desktop… on one with it.
 * @returns {import('./menu.js').MenuItem[]}
 */
export function desktopItems(ct) {
  const d = desktopOf(ct);
  if (ct?.state !== 'running' || d.state === 'adding' || d.state === 'removing') return [];
  if (d.state === 'on' || d.state === 'failed') {
    const items = [];
    if (d.state === 'failed') items.push({ cmd: 'desktop-add', label: t('lxcd.add_item', 'Add a desktop…') });
    items.push({ cmd: 'desktop-remove', label: t('lxcd.remove_item', 'Remove the desktop…') });
    return items;
  }
  if (!DISTROS.has(String(ct.distro || '')))
    return [
      {
        cmd: 'desktop-why',
        label: t('lxcd.add_item', 'Add a desktop…'),
        hint: t('lxcd.only_debian', 'Only Debian and Ubuntu machines can have one.'),
        disabled: true,
      },
    ];
  return [{ cmd: 'desktop-add', label: t('lxcd.add_item', 'Add a desktop…') }];
}

/** The Add a desktop dialog: the user's name and (for a new user) a password, twice. */
export function openAddDesktop(ct, onDone) {
  const name = String(ct.name);
  const distro = DISTRO_WORDS[ct.distro] || 'Debian';
  const old = desktopOf(ct);
  const { modal, close } = openVmDialog({
    id: 'vmlxd-add',
    title: t('lxcd.add_title', 'Add a desktop to {name}', { name }),
    body: html`<form class="vmlxd-form" novalidate>
      <p>${t('lxcd.add_body', 'Installs the Xfce desktop, a screen server (TigerVNC) and Remote Desktop (xrdp) inside {name}, from its own {distro} packages. Nothing is added to this Kiboto. It downloads about 400 MB and needs 1.5 GB free inside the machine.', { name, distro })}</p>
      <label class="vmlxd-field vmlxd-user"><span>${t('lxcd.user', 'User name')}</span>
        <input class="vmx-input" name="user" autocomplete="off" autocapitalize="off" spellcheck="false" maxlength="32" value="${old.user || ''}" required></label>
      <p class="vmx-hint">${t('lxcd.user_hint', 'Sign in with this user on Screen and over Remote Desktop. A new user is made, or the one that exists is used. Never root.')}</p>
      <div class="vmlxd-pair">
        <label class="vmlxd-field"><span>${t('lxcd.pw', 'Password')}</span>
          <input class="vmx-input" name="pw" type="password" autocomplete="new-password" maxlength="128"></label>
        <label class="vmlxd-field"><span>${t('lxcd.pw2', 'Password again')}</span>
          <input class="vmx-input" name="pw2" type="password" autocomplete="new-password" maxlength="128"></label>
      </div>
      <p class="vmx-hint">${t('lxcd.pw_hint', 'For a user that exists already, leave both empty to keep its password.')}</p>
      <p class="vmx-note is-crit" role="alert" hidden></p>
    </form>`,
    footer: html`<button type="button" class="btn-pill-toggle is-ghost" data-act="cancel">${t('lxcd.cancel', 'Cancel')}</button>
      <button type="button" class="btn-pill-toggle is-primary" data-act="add">${t('lxcd.add_btn', 'Add the desktop')}</button>`,
  });
  const form = /** @type {HTMLFormElement} */ (modal.querySelector('form'));
  const err = /** @type {HTMLElement} */ (modal.querySelector('[role="alert"]'));
  const say = (words) => {
    err.textContent = words;
    err.hidden = !words;
  };
  modal.querySelector('[data-act="cancel"]')?.addEventListener('click', close);
  const add = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-act="add"]'));
  const send = async () => {
    const user = String(/** @type {HTMLInputElement | null} */ (form.elements.namedItem('user'))?.value || '').trim();
    const pw = String(/** @type {HTMLInputElement | null} */ (form.elements.namedItem('pw'))?.value || '');
    const pw2 = String(/** @type {HTMLInputElement | null} */ (form.elements.namedItem('pw2'))?.value || '');
    if (!USER_RE.test(user) || user === 'root')
      return say(t('lxcd.bad_user', 'Use small letters, digits, - and _ (not root).'));
    if (pw !== pw2) return say(t('lxcd.pw_differ', 'The two passwords are not the same.'));
    say('');
    add.disabled = true;
    try {
      await api.post(`/api/containers/${encodeURIComponent(name)}/desktop`, { user, password: pw });
      close();
      onDone?.();
    } catch (e) {
      add.disabled = false;
      say(/** @type {any} */ (e)?.message || t('lxcd.add_failed', 'The desktop could not be started.'));
    }
  };
  add.addEventListener('click', () => void send());
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    void send();
  });
  /** @type {HTMLInputElement | null} */ (form.elements.namedItem('user'))?.focus();
}

/** Remove the desktop: asked first; the user and their files stay. */
export function removeDesktop(ct, onDone) {
  const name = String(ct.name);
  showConfirmToast(
    t('lxcd.remove_title', 'Remove the desktop from {name}?', { name }),
    t(
      'lxcd.remove_msg',
      'Stops Screen and Remote Desktop and uninstalls their packages inside {name}. The user {user} and their files stay.',
      { name, user: desktopOf(ct).user || '' }
    ),
    async () => {
      try {
        await api.delete(`/api/containers/${encodeURIComponent(name)}/desktop`);
        onDone?.();
      } catch (e) {
        showToast(
          /** @type {any} */ (e)?.message || t('lxcd.remove_failed', 'The desktop could not be removed.'),
          'error'
        );
      }
    },
    null,
    { okText: t('lxcd.remove_ok', 'Remove the desktop'), destructive: true }
  );
}

/** Copies the Remote Desktop address. */
export async function copyRdp(ct) {
  const addr = desktopOf(ct).rdp || '';
  if (!addr) return;
  try {
    await navigator.clipboard.writeText(addr);
    showToast(t('lxcd.copied', 'Copied {addr}', { addr }), 'success');
  } catch {
    showToast(addr, 'info');
  }
}

/** Screen: the machine's desktop in the console viewer. */
export function openScreen(ct) {
  openVmConsole(`lxc-${ct.name}`, String(ct.name), 'gui', { light: String(ct.name) });
}
