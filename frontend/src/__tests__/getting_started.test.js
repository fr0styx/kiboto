import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('qrcode', () => ({ default: { toString: async () => '<svg></svg>' } }));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  auth: {},
  ApiError: class extends Error {},
}));
import { api } from '../api.js';
import { showGettingStarted, openChecklist } from '../components/getting-started.js';
import { signIn } from './helpers/signed-in.js';
import { initWizardStepper, passwordStepProblem, saveSetupAlert } from '../components/setup-wizard.js';

describe('Getting started checklist', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
  });

  it('lists what is left with a button to the right place, and hides', async () => {
    api.get.mockResolvedValueOnce({
      items: [
        { id: 'password', open: 'system', done: true },
        { id: 'share', open: 'mgmt-pane-storage-shares', done: false },
      ],
      done: 1,
      total: 2,
      complete: false,
    });
    window.openManagementSection = vi.fn();
    await showGettingStarted();
    const card = document.getElementById('getting-started-card');
    expect(card.textContent).toContain('1 of 2 done');
    card.querySelector('[data-gs-open]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-storage-shares');
    card.querySelector('[data-gs-hide]').click();
    expect(card.hidden).toBe(true);
    api.get.mockClear();
    await showGettingStarted();
    expect(api.get).not.toHaveBeenCalled(); // stays hidden until reopened
  });
});

describe('first-run alerts', () => {
  beforeEach(() => vi.clearAllMocks());
  it('keeps every existing channel and tests the selected one alone', async () => {
    api.get.mockResolvedValueOnce({ apprise_urls: ['previous'], email_enabled: true });
    api.post.mockResolvedValueOnce({ status: 'ok' }).mockResolvedValueOnce({ tested_channels: { apprise: true } });
    expect(await saveSetupAlert('example')).toBe('');
    expect(api.post).toHaveBeenCalledWith('/api/notifications/config', {
      apprise_urls: ['previous', 'example'],
      email_enabled: true,
      enabled: true,
      apprise_enabled: true,
    });
    expect(api.post).toHaveBeenCalledWith('/api/notifications/test', {
      apprise_urls: ['example'],
      apprise_enabled: true,
      unraid_notify: false,
    });
  });
  it('never resets existing settings when their read failed', async () => {
    api.get.mockRejectedValueOnce(new Error('offline'));
    expect(await saveSetupAlert('example')).toContain('could not be saved');
    expect(api.post).not.toHaveBeenCalled();
  });
  it('reports an unsuccessful test even when the server replies ok', async () => {
    api.get.mockResolvedValueOnce({ apprise_urls: [] });
    api.post
      .mockResolvedValueOnce({ status: 'ok' })
      .mockResolvedValueOnce({ status: 'ok', tested_channels: { apprise: false } });
    expect(await saveSetupAlert('example')).toContain('unconfirmed');
  });
});

describe('Setup wizard steps', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="setup-wizard-modal"><div class="smart-modal-body">
        <div id="b-welcome"></div><div id="b-hw"></div>
        <div id="b-pwd"><input id="setup-current-pwd"><input id="setup-new-pwd"><input id="setup-confirm-pwd"><div id="setup-wizard-err"></div></div>
        <div id="b-ups"></div><div id="b-alerts"></div>
        <div id="b-footer"><button id="setup-wizard-skip"></button><button id="setup-wizard-submit"></button></div>
      </div></div>`;
  });

  it('shows one step at a time and checks the password before moving on', () => {
    const s = initWizardStepper(document.getElementById('setup-wizard-modal'));
    expect(document.getElementById('b-pwd').hidden).toBe(true);
    expect(document.getElementById('setup-wizard-submit').hidden).toBe(true);
    document.getElementById('setup-wizard-next').click();
    expect(s.current).toBe(2);
    document.getElementById('setup-wizard-next').click();
    expect(s.current).toBe(2); // blocked: no password yet
    expect(document.getElementById('setup-wizard-err').textContent).not.toBe('');
    document.getElementById('setup-current-pwd').value = 'first-time-pass';
    document.getElementById('setup-new-pwd').value = 'My-New-Pass-1';
    document.getElementById('setup-confirm-pwd').value = 'My-New-Pass-1';
    expect(passwordStepProblem()).toBe('');
    document.getElementById('setup-wizard-next').click();
    expect(s.current).toBe(3);
    expect(document.getElementById('setup-wizard-submit').hidden).toBe(false);
  });

  it('keeps a space at the end of a password, as sign-in sends it (OS9-UI-9)', () => {
    document.body.innerHTML = `
      <input id="setup-current-pwd" value="first-time-pass">
      <input id="setup-new-pwd"><input id="setup-confirm-pwd">`;
    const set = (id, v) => (/** @type {HTMLInputElement} */ (document.getElementById(id)).value = v);
    set('setup-new-pwd', 'correct horse ');
    set('setup-confirm-pwd', 'correct horse');
    expect(passwordStepProblem()).toContain('do not match'); // the space is part of the password
    set('setup-confirm-pwd', 'correct horse ');
    expect(passwordStepProblem()).toBe('');
    set('setup-new-pwd', '         ');
    set('setup-confirm-pwd', '         ');
    expect(passwordStepProblem()).toContain('enter a new password');
  });
});

describe('Getting started on a host that makes shares (UX-17)', () => {
  it('names the host in the share row', async () => {
    const { checklistHtml } = await import('../components/getting-started.js');
    const html = checklistHtml({
      items: [
        { id: 'share_host', open: 'mgmt-pane-storage-shares', done: false, host: 'truenas' },
        { id: 'share_host', open: 'x', done: true, host: 'unraid' },
      ],
      done: 1,
      total: 2,
    });
    expect(html).toContain('Make a shared folder in TrueNAS');
    expect(html).toContain('Unraid creates shared folders');
  });
});

describe('a forgotten password on the sign-in screen (OS9-UI-12)', () => {
  it('says who to ask and gives the console command for both editions', async () => {
    const { readIndexHtml } = await import('./helpers/read-index-html.js');
    const html = readIndexHtml();
    const box = html.slice(html.indexOf('id="login-forgot"'), html.indexOf('</details>'));
    expect(box).toContain('data-i18n="login.forgot"');
    expect(box).toContain('data-i18n="login.forgot_person"');
    expect(box).toContain('sudo kiboto reset-admin');
    expect(box).toContain('docker exec -it kiboto python -m backend.reset_admin');
  });
});

describe('household setup', () => {
  const item = (id, done = false) => ({ id, done, open: id });
  beforeEach(() => {
    document.body.innerHTML = '';
    localStorage.clear();
  });
  it('guides by pending step, opens My account and refreshes without adding hidden tasks', async () => {
    const items = [item('app'), item('invite'), item('backup'), item('two_factor'), item('share', true)];
    api.get.mockResolvedValueOnce({ items, done: 1, total: 5 });
    window.openManagementSection = vi.fn();
    await showGettingStarted();
    const card = document.getElementById('getting-started-card');
    expect(card.querySelectorAll('.is-primary')).toHaveLength(1);
    card.querySelector('.is-primary').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('settings/you/account');
    api.get.mockResolvedValueOnce({ items: [item('app'), item('backup'), item('invite')], done: 0, total: 3 });
    card.querySelector('[data-gs-check]').click();
    await vi.waitFor(() => expect(card.querySelector('.is-primary').dataset.gsOpen).toBe('invite'));
    expect(Array.from(card.querySelectorAll('[data-gs-open]'), (b) => b.dataset.gsOpen)).toEqual([
      'invite',
      'backup',
      'app',
    ]);
    expect(document.activeElement).toBe(card.querySelector('[data-gs-check]'));
  });
  it('opens a phone sheet where a family member can set up their own phone without entering Backup settings', async () => {
    document.body.classList.add('phone-shell');
    signIn({ username: 'sam', role: 'share_user', scopes: ['shares:read', 'shares:user_write'] });
    try {
      window.openManagementSection = vi.fn();
      let done = false;
      api.get.mockImplementation(async (url) => {
        if (url === '/api/setup/checklist')
          return { items: [{ id: 'phone_backup', open: 'settings/backup/devices' }], total: 1, done: 0 };
        if (url === '/api/immich') return { url: 'http://example.invalid', phone_done: done };
        return {};
      });
      api.put.mockImplementation(async (url, body) => {
        if (url === '/api/immich/phone') done = body.done;
        return { done };
      });
      await openChecklist();
      const dlg = document.querySelector('dialog.gs-phone[open]');
      dlg.querySelector('[data-gs-open]').click();
      expect(dlg.querySelector('[data-gs-guide]')).not.toBeNull();
      await vi.waitFor(() => expect(dlg.querySelector('[data-phone-done]'), dlg.textContent).not.toBeNull());
      dlg.querySelector('[data-phone-done]').click();
      await vi.waitFor(() => expect(dlg.textContent).toContain('You said your phone backs up here'));
      expect(window.openManagementSection).not.toHaveBeenCalled();
      expect(api.put).toHaveBeenCalledWith('/api/immich/phone', { done: true });
      dlg.querySelector('[data-gs-hide]').click();
      expect(dlg.open).toBe(false);
    } finally {
      signIn(null);
      api.get.mockReset();
      api.put.mockReset();
      document.body.classList.remove('phone-shell');
    }
  });
  it('keeps the last list after a failed check and allows retry', async () => {
    api.get
      .mockResolvedValueOnce({ items: [item('invite')], done: 0, total: 1 })
      .mockRejectedValueOnce(new Error('offline'));
    await showGettingStarted();
    const check = document.querySelector('[data-gs-check]');
    check.click();
    await vi.waitFor(() => expect(check.disabled).toBe(false));
    expect(document.querySelector('[data-gs-status]').textContent).toContain('try again');
    expect(document.querySelector('[data-gs-open]').dataset.gsOpen).toBe('invite');
  });

  it('renders the pool-first step before share and points to settings/storage/storage', async () => {
    const { checklistHtml } = await import('../components/getting-started.js');
    const markup = checklistHtml({
      items: [
        { id: 'share', open: 'mgmt-pane-storage-shares', done: false },
        { id: 'pool', open: 'settings/storage/storage', done: false },
      ],
      done: 0,
      total: 2,
      complete: false,
    });
    expect(markup).toContain('Create a storage pool');
    expect(markup).toContain('data-gs-open="settings/storage/storage"');
    expect(markup.indexOf('Create a storage pool')).toBeLessThan(markup.indexOf('Create a share'));
  });
});
