/** The lock screen holds on the server: a locked answer shows it in any tab, a tab opened on a locked
 * session opens on it, the desktop is not drawn behind it (eco mode and reduced transparency too),
 * and the lock card names the person's own role. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { api, apiFetch } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { fetchCurrentProfile, getCurrentUser, setCurrentUser } from '../components/session.js';

const css = (name) => readFileSync(resolve(__dirname, '../styles', name), 'utf8');
const answer = (status, body, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });

describe('a locked answer from the server', () => {
  let heard;
  let off;
  beforeEach(() => {
    heard = vi.fn();
    off = KibotoEventBus.on('auth:session-locked', heard);
  });
  afterEach(() => {
    if (typeof off === 'function') off();
    else KibotoEventBus.off('auth:session-locked', heard);
    vi.restoreAllMocks();
  });

  it('a 423 marked as the session lock brings the lock screen up', async () => {
    window.fetch = vi.fn(async () => answer(423, { error: 'session_locked' }, { 'X-Session-Locked': '1' }));
    await expect(api.get('/api/stats')).rejects.toBeTruthy();
    expect(heard.mock.calls[0][0]).toEqual({ url: '/api/stats' });
  });

  it('the ransomware write freeze (a 423 without the mark) does not', async () => {
    window.fetch = vi.fn(async () => answer(423, { error: 'frozen' }));
    const res = await apiFetch('/api/fs/write', { method: 'POST', body: {} });
    expect(res.status).toBe(423);
    expect(heard).not.toHaveBeenCalled();
  });

  it('a tab opened on a locked session opens on the lock screen', async () => {
    document.body.innerHTML = '<div id="lock-display-name"></div><div id="lock-role-badge"></div>';
    setCurrentUser(null);
    window.fetch = vi.fn(async () =>
      answer(200, { id: 'u9', username: 'owner', display_name: 'Owner', role: 'superadmin', session_locked: true })
    );
    await fetchCurrentProfile();
    expect(document.getElementById('lock-display-name').textContent).toBe('Owner');
    expect(document.getElementById('lock-role-badge').textContent).toBe('Administrator');
    expect(getCurrentUser().id).toBe('u9');
    expect(heard.mock.calls[0][0]).toEqual({ url: '/api/auth/me' });
  });

  it('a person already known on the page keeps their full profile while locked', async () => {
    setCurrentUser({ id: 'u1', username: 'owner', role_id: 'superadmin', scopes: ['*'] });
    window.fetch = vi.fn(async () =>
      answer(200, { id: 'u1', username: 'owner', role: 'superadmin', scopes: [], session_locked: true })
    );
    await fetchCurrentProfile();
    expect(getCurrentUser().scopes).toEqual(['*']);
  });

  it('an unlocked session does not', async () => {
    window.fetch = vi.fn(async () => answer(200, { id: 'u1', username: 'owner', role_id: 'superadmin' }));
    await fetchCurrentProfile();
    expect(heard).not.toHaveBeenCalled();
  });
});

describe('the lock card names the role', () => {
  it('from role when the answer has no role_id (the profile read at page load)', () => {
    document.body.innerHTML = '<div id="lock-role-badge"></div><div id="user-flyout-role"></div>';
    setCurrentUser({ id: 'u1', username: 'owner', display_name: 'Owner', role: 'superadmin' });
    expect(document.getElementById('lock-role-badge').textContent).toBe('Administrator');
    expect(document.getElementById('user-flyout-role').textContent).toBe('Administrator');
    setCurrentUser({ id: 'u2', username: 'kid', role_id: 'kid', role: 'kid' });
    expect(document.getElementById('lock-role-badge').textContent).toBe('Kid');
  });

  it('the page does not overwrite it with a fixed translation', () => {
    const page = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
    const badge = page.match(/<div id="lock-role-badge"[^>]*>/)[0];
    expect(badge).not.toContain('data-i18n');
  });
});

describe('the desktop is hidden while locked, without relying on blur', () => {
  const lock = css('30-users-lock-screen.css');
  const perf = css('03-performance-a11y.css');
  const page = readFileSync(resolve(__dirname, '../../index.html'), 'utf8');
  const cover = () => page.match(/@layer desktop-locked \{([\s\S]*?)\n {2}\}/);

  it('nothing but the lock and sign-in screens is drawn under either lock class', () => {
    const layer = cover();
    expect(layer).toBeTruthy();
    const body = layer[1];
    expect(body).toContain('html.is-desktop-locked body > :not(#lock-overlay):not(#login-overlay)');
    expect(body).toContain('body.desktop-locked > :not(#lock-overlay):not(#login-overlay)');
    expect(body).toMatch(/opacity: 0 !important/);
    expect(body).toMatch(/visibility: hidden !important/);
    expect(body).not.toMatch(/backdrop-filter|@media|performance-mode/); // the same in eco mode and every preference
  });

  it('the lock overlay is opaque on its own, and shown by the lock class before any script runs', () => {
    expect(page).toMatch(/html\.is-desktop-locked #lock-overlay \{\s*display: flex;/);
    expect(page).toContain('<div id="lock-overlay">');
    const rules = [...lock.matchAll(/#lock-overlay \{([^}]*)\}/g)].map((m) => m[1]);
    expect(rules.length).toBe(2);
    for (const rule of rules) {
      expect(rule).toContain('background-color: var(--lt-b-080e10ff, #080e10)'); // alpha ff: solid
      expect(rule).not.toMatch(/backdrop-filter/);
      expect(rule).not.toMatch(/background:\s*var\(--lt-b-[0-9a-f]{6}(?!ff)[0-9a-f]{2}/);
    }
  });

  it('eco mode and reduced transparency only drop blur; they never show what the lock hides', () => {
    const noBlur = perf.slice(perf.indexOf('@layer no-blur'));
    expect(noBlur).not.toMatch(/opacity|visibility|desktop-locked|lock-overlay/);
    expect(perf).not.toMatch(/desktop-locked|lock-overlay/);
  });

  it('applied in the page, the desktop parts are not drawn while locked', () => {
    document.body.innerHTML =
      '<div id="lock-overlay"></div><div id="login-overlay"></div><div class="studio-viewport-wrapper"></div><div id="desktop-wallpaper"></div>';
    const style = document.createElement('style');
    // jsdom has no cascade layers: the rule is applied as it is inside the layer
    style.textContent = cover()[1];
    document.head.appendChild(style);
    document.documentElement.setAttribute('data-performance-mode', 'eco');
    document.documentElement.classList.add('is-desktop-locked');
    try {
      const desk = document.querySelector('.studio-viewport-wrapper');
      expect(getComputedStyle(desk).opacity).toBe('0');
      expect(getComputedStyle(desk).visibility).toBe('hidden');
      expect(getComputedStyle(document.getElementById('desktop-wallpaper')).visibility).toBe('hidden');
      expect(getComputedStyle(document.getElementById('lock-overlay')).visibility).not.toBe('hidden');
      document.documentElement.classList.remove('is-desktop-locked');
      expect(getComputedStyle(desk).visibility).not.toBe('hidden');
    } finally {
      style.remove();
      document.documentElement.classList.remove('is-desktop-locked');
      document.documentElement.removeAttribute('data-performance-mode');
    }
  });
});
