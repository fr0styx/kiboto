// My account, step 5: the page in four groups (Profile, Sign-in and security, My activity and data,
// Connected services) under the profile card, with an index that stays in view; the password as a
// row whose form opens in place; Sign out in the card. Everything that was there still is.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, signedUrl: (u) => u, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const HTML = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
const PANE = HTML.slice(HTML.indexOf('<div id="mgmt-pane-account"'), HTML.indexOf('<div id="mgmt-pane-security"'));
const session = await import('../components/session.js');
const profile = await import('../components/my-profile.js');
const { goToPassword } = await import('../components/my-activity.js');
const search = await import('../components/settings-search/settings-index.js');

const ADULT = {
  id: 'u1',
  username: 'robin',
  display_name: 'Robin',
  email: '',
  role_id: 'share_user',
  created_at: 1767225600,
  password_changed_at: 0,
  scopes: [],
};
const $ = (id) => document.getElementById(id);
const tick = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  document.body.innerHTML = PANE;
  $('mgmt-pane-account').style.display = 'block'; // the page is open
  Element.prototype.scrollIntoView = vi.fn();
});

describe('the page', () => {
  it('has the card on top, then the index and the four groups in order', () => {
    const pane = $('mgmt-pane-account');
    const order = [...pane.querySelectorAll('#acc-profile-card, #acc-index, .acc-group')].map((e) => e.id);
    expect(order).toEqual([
      'acc-profile-card',
      'acc-index',
      'acc-g-profile',
      'acc-g-security',
      'acc-g-data',
      'acc-g-services',
    ]);
    session.setCurrentUser(ADULT);
    profile.renderProfileCard(); // the index is drawn from the groups' headings
    const links = [...pane.querySelectorAll('#acc-index [data-acc-go]')];
    expect(links.map((b) => b.dataset.accGo)).toEqual(order.slice(2));
    expect(links.map((b) => b.textContent)).toEqual([
      'Profile',
      'Sign-in and security',
      'My activity and data',
      'Connected services',
    ]);
    profile.renderProfileCard(); // drawn again on the next visit, not twice
    expect(pane.querySelectorAll('#acc-index [data-acc-go]')).toHaveLength(4);
    expect(pane.querySelector('#acc-index').tagName).toBe('NAV'); // an index, not tabs
    expect(pane.querySelector('[role="tab"]')).toBeNull();
  });

  it('puts Sign out in the card and every earlier part in its group, unchanged', () => {
    expect($('sec-logout-btn').closest('#acc-profile-card')).not.toBeNull();
    const inGroup = {
      'acc-g-security': [
        'sec-cur-pwd',
        'sec-new-pwd',
        'sec-confirm-pwd',
        'sec-save-btn',
        'mfa-status-card',
        'btn-enable-2fa',
        'btn-disable-2fa',
        'sessions-table-body',
        'btn-revoke-all-sessions',
      ],
      'acc-g-data': ['my-activity-mount', 'account-data-mount', 'account-photos-mount'],
      'acc-g-services': ['acc-open-video-settings', 'acc-open-connections'],
    };
    for (const [group, ids] of Object.entries(inGroup)) {
      for (const id of ids) expect($(id)?.closest(`#${group}`), id).not.toBeNull();
    }
    expect($('acc-open-connections').closest('[data-admin-only]')).not.toBeNull();
    expect(new Set([...document.querySelectorAll('[id]')].map((e) => e.id)).size).toBe(
      document.querySelectorAll('[id]').length
    ); // no id twice
  });

  it('asks for the current password first, then the new one twice', () => {
    const fields = [...$('acc-pwd-form').querySelectorAll('input')].map((i) => i.id);
    expect(fields).toEqual(['sec-cur-pwd', 'sec-new-pwd', 'sec-confirm-pwd']);
    expect($('acc-pwd-form').hidden).toBe(true);
    expect($('acc-pwd-form').hasAttribute('data-unfold')).toBe(true);
  });

  it('says nothing about two-step sign-in until its status has come', () => {
    // it said "Off" first, also to someone who has it on, until the answer replaced it
    expect($('mfa-status-badge').textContent).toBe('');
    expect($('mfa-status-badge').hasAttribute('data-i18n')).toBe(false);
    expect($('mfa-status-desc').textContent).toBe('');
    expect($('mfa-status-desc').hasAttribute('data-i18n')).toBe(false);
  });
});

describe('the rows', () => {
  it('say when the password was chosen; Change password opens the form in place, Cancel closes it', async () => {
    session.setCurrentUser(ADULT);
    profile.renderProfileCard();
    expect($('acc-pwd-when').textContent).toBe('Not changed since the account was made');
    const button = $('acc-pwd-change');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    button.click();
    await tick();
    expect($('acc-pwd-form').hidden).toBe(false);
    expect(button.getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement.id).toBe('sec-cur-pwd');
    $('sec-new-pwd').value = 'typed';
    $('acc-pwd-cancel').click();
    await tick();
    expect($('acc-pwd-form').hidden).toBe(true);
    expect($('sec-new-pwd').value).toBe('');
    expect(button.getAttribute('aria-expanded')).toBe('false');
    session.setCurrentUser({ ...ADULT, password_changed_at: 1767312000 });
    profile.renderProfileCard();
    expect($('acc-pwd-when').textContent).toMatch(/^Changed /);
  });

  it('whatever leads to the password (Activity, a search) opens the form', async () => {
    session.setCurrentUser(ADULT);
    profile.renderProfileCard();
    expect(goToPassword()).toBe(true);
    await tick();
    expect($('acc-pwd-form').hidden).toBe(false);
    expect($('acc-pwd-change').getAttribute('aria-expanded')).toBe('true');
    expect(document.activeElement.id).toBe('sec-cur-pwd');
    $('acc-pwd-form').hidden = true;
    const field = $('sec-new-pwd');
    expect(search.isDrawn(field)).toBe(true); // a search waits for nothing
    expect(search.highlight(field)).not.toBeNull();
    expect($('acc-pwd-form').hidden).toBe(false);
    // the "Change password" result opens the form too, not only scrolls to the button (trial 41)
    $('acc-pwd-form').hidden = true;
    expect(search.highlight($('acc-pwd-change'))).not.toBeNull();
    expect($('acc-pwd-form').hidden).toBe(false);
    await tick();
    expect($('acc-pwd-change').getAttribute('aria-expanded')).toBe('true');
    // a control naming a part that is not one that opens by itself leaves it alone
    const other = document.createElement('div');
    other.id = 'not-unfold';
    other.hidden = true;
    document.body.append(other);
    const opener = document.createElement('button');
    opener.setAttribute('aria-controls', 'not-unfold');
    document.body.append(opener);
    search.highlight(opener);
    expect(other.hidden).toBe(true);
    expect(search.isDrawn($('acc-card-guest'))).toBe(false); // other hidden parts stay hidden
  });

  it('the profile rows show the names; Change only where the person may change it', () => {
    session.setCurrentUser(ADULT);
    profile.renderProfileCard();
    expect($('acc-row-name').textContent).toBe('Robin');
    expect($('acc-row-email').textContent).toBe('None');
    expect($('acc-row-user').textContent).toBe('@robin');
    const changes = () => [...document.querySelectorAll('#acc-g-profile [data-acc-edit]')].map((b) => b.hidden);
    expect(changes()).toEqual([false, false, false]);
    session.setCurrentUser({ ...ADULT, role_id: 'kid' });
    profile.renderProfileCard();
    expect(changes()).toEqual([false, true, false]); // a kid's e-mail address is an adult's to change
    session.setCurrentUser({ ...ADULT, role_id: 'guest' });
    profile.renderProfileCard();
    expect(changes()).toEqual([true, true, true]);
  });

  it('the index jumps to a group and marks it', () => {
    session.setCurrentUser(ADULT);
    profile.renderProfileCard();
    const link = document.querySelector('[data-acc-go="acc-g-data"]');
    link.click();
    expect($('acc-g-data').scrollIntoView).toHaveBeenCalled();
    expect(link.getAttribute('aria-current')).toBe('true');
    expect(document.querySelectorAll('#acc-index [aria-current]')).toHaveLength(1);
    expect(document.activeElement.id).toBe('acc-g-data-h');
  });

  it('a new password closes the form', async () => {
    session.setCurrentUser(ADULT);
    profile.renderProfileCard();
    $('acc-pwd-form').hidden = false;
    await profile.passwordChanged();
    expect($('acc-pwd-form').hidden).toBe(true);
  });
});

describe('Settings search', () => {
  it('finds My account by picture, photo, name and e-mail, in every language', async () => {
    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const words = (await import(`../locales/${lang}.js`)).default['sp.kw_account'].split(', ');
      expect(words.length, lang).toBeGreaterThanOrEqual(11);
    }
    const en = (await import('../locales/en.js')).default['sp.kw_account'];
    for (const w of ['picture', 'photo', 'name', 'email']) expect(en.split(', ')).toContain(w);
  });
});
