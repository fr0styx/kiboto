// My account, step 3: one renderer draws a person's picture wherever their initial was (top bar,
// user menu, the lock card, Start, People); with no picture, the initial in the colour the person
// picked. Addresses are signed with the page key; a picture that fails to load falls back to the letter.
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api, apiFetch: vi.fn(), setSessionUserProvider: vi.fn() };
});

const avatar = await import('../components/avatar.js');
const session = await import('../components/session.js');
const { personRowHtml } = await import('../components/people-rows.js');

const PIC = { id: 'u1', username: 'robin', display_name: 'Robin', avatar_url: '/api/auth/avatar/u1?v=17' };
const PLAIN = { id: 'u2', username: 'sam', display_name: '  émile', avatar_color: 'violet' };

beforeEach(() => {
  localStorage.clear();
  document.body.innerHTML = `
    <div id="topbar-user-avatar" class="topbar-user-avatar"><span id="topbar-user-avatar-initial">A</span><span class="topbar-user-status-dot"></span></div>
    <span id="topbar-user-display-name"></span>
    <div id="lock-avatar" class="lck-avatar">A</div><div id="lock-display-name"></div><div id="lock-role-badge"></div>
    <div id="user-flyout-avatar" class="ufl-avatar">A</div>`;
});

describe('the letter and the colour', () => {
  it('takes the first letter or digit of the name, else a question mark', () => {
    expect(avatar.avatarLetter(PLAIN)).toBe('É');
    expect(avatar.avatarLetter({ username: '_7up' })).toBe('7');
    expect(avatar.avatarLetter({})).toBe('?');
  });

  it('knows only the token colours', () => {
    expect(avatar.avatarColor(PLAIN)).toBe('violet');
    expect(avatar.avatarColor({ preferences: { avatar_color: 'teal' } })).toBe('teal');
    expect(avatar.avatarColor({ avatar_color: 'red;background:url(x)' })).toBe('');
    expect(avatar.AVATAR_COLORS).toHaveLength(8);
  });
});

describe('the picture', () => {
  it('is only ever a Kiboto picture address, signed with the page key, small when asked', () => {
    expect(avatar.avatarSrc({ avatar_url: 'https://elsewhere.example/x.png' })).toBe('');
    expect(avatar.avatarSrc({ avatar_url: 'javascript:alert(1)' })).toBe('');
    expect(avatar.avatarSrc(PIC)).toBe('/api/auth/avatar/u1?v=17'); // no key: as it was
    localStorage.setItem('kiboto_page_key', 'k1');
    const small = avatar.avatarSrc(PIC, true);
    expect(small).toMatch(/^\/api\/auth\/avatar\/u1\?v=17&size=64&kv=\d+\.[0-9a-f]{32}$/);
  });

  it('fills the circle, and a picture that fails shows the initial', () => {
    const el = document.getElementById('lock-avatar');
    avatar.paintAvatar(el, PIC);
    const img = el.querySelector('img.kb-avatar-img');
    expect(img.getAttribute('src')).toBe('/api/auth/avatar/u1?v=17');
    expect(img.alt).toBe('');
    expect(el.classList.contains('has-picture')).toBe(true);
    img.dispatchEvent(new Event('error'));
    expect(el.querySelector('img')).toBeNull();
    expect(el.textContent).toBe('R');
    expect(el.classList.contains('has-picture')).toBe(false);
  });

  it('a person without a picture gets their letter in their colour, on the circle around it', () => {
    const span = document.getElementById('topbar-user-avatar-initial');
    const circle = document.getElementById('topbar-user-avatar');
    avatar.paintAvatar(span, PLAIN, { colorEl: circle });
    expect(span.textContent).toBe('É');
    expect(circle.dataset.avatarColor).toBe('violet');
    avatar.paintAvatar(span, PIC, { colorEl: circle });
    expect(circle.dataset.avatarColor).toBeUndefined();
    expect(circle.querySelector('.topbar-user-status-dot')).not.toBeNull(); // the dot stays
  });

  it('as markup it escapes the name and the class', () => {
    const out = avatar.avatarHtml({ display_name: '<b>x', avatar_color: 'teal' }, 'a" onclick="x');
    expect(out).toContain('class="a&quot; onclick=&quot;x kb-avatar"');
    expect(out).toContain('>B</span>'); // the first letter, never markup
    expect(out).toContain('data-avatar-color="teal"');
    const pic = avatar.avatarHtml(PIC, 'person-avatar');
    expect(pic).toContain('<img class="kb-avatar-img" src="/api/auth/avatar/u1?v=17&amp;size=64"');
    expect(pic).toContain('data-letter="R"');
  });
});

describe('every place the initial was', () => {
  it('the top bar, the lock card and the user menu show the signed-in person', () => {
    session.setCurrentUser({ ...PIC, role_id: 'share_user', scopes: [] });
    for (const id of ['topbar-user-avatar-initial', 'lock-avatar', 'user-flyout-avatar']) {
      expect(document.querySelector(`#${id} img.kb-avatar-img`), id).not.toBeNull();
    }
    expect(document.querySelector('#lock-avatar img').getAttribute('src')).toContain('size=64');
    session.setCurrentUser({ ...PLAIN, role_id: 'kid', scopes: [] });
    expect(document.getElementById('lock-avatar').textContent).toBe('É');
    expect(document.getElementById('lock-avatar').dataset.avatarColor).toBe('violet');
  });

  it('a row in People shows the picture or the coloured letter', () => {
    const opts = { me: null, roleName: 'Family member', quotaText: '' };
    const row = document.createElement('ul');
    row.innerHTML = personRowHtml({ ...PIC, status: 'active' }, opts);
    expect(row.querySelector('.person-avatar img.kb-avatar-img')).not.toBeNull();
    row.innerHTML = personRowHtml({ ...PLAIN, status: 'active' }, opts);
    expect(row.querySelector('.person-avatar').textContent).toBe('É');
    expect(row.querySelector('.person-avatar').dataset.avatarColor).toBe('violet');
  });
});
