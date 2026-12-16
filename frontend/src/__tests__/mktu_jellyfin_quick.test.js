// mkt-u: sign in on a TV with Kiboto (Jellyfin's own Quick Connect). Video settings › TV: the household
// switch for administrators (off by default; off leaves the accounts, which can then be removed after a
// second click). My account › TV: "Use codes for TVs" once, then the box for the 6 digits the TV shows,
// checked for shape before anything is sent. Activity names each of these.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../components/management/docker.js', () => ({ openAppDeployModal: vi.fn(async () => {}) }));

const tvMod = await import('../components/videos/videos-tv.js');
const myTv = await import('../components/my-tv.js');
const quick = await import('../components/jellyfin-quick.js');
const { signinSentence } = await import('../components/history-signins.js');

const TV = {
  installed: true,
  running: true,
  connected: true,
  version: '10.11.0',
  address: 'http://192.0.2.10:8096',
  web_port: 8096,
  sso_plugin: false,
  signin: false,
  problem: '',
  admin: true,
  people: [],
  quick: false,
  quick_left: 0,
};

function mountCard(tv, http) {
  const body = document.createElement('div');
  body.innerHTML = `<section data-vset-sec="tv"><div class="vset-body" data-vset-body="tv">${tvMod.tvHtml(tv)}</div></section>`;
  document.body.append(body);
  return { body, bound: tvMod.bindTv({ body, http }) };
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('Video settings › TV: Sign in on TVs with Kiboto', () => {
  it('is an administrator’s switch, off by default, once Kiboto is connected', () => {
    const { body } = mountCard(TV, {});
    const sw = /** @type {HTMLInputElement} */ (body.querySelector('[data-jqc-house]'));
    expect(sw.checked).toBe(false);
    expect(sw.getAttribute('aria-label')).toBe('Sign in on TVs with Kiboto');
    expect(body.textContent).toContain('Turning this off leaves the accounts.');
    expect(quick.quickAdminHtml({ ...TV, admin: false })).toBe('');
    expect(quick.quickAdminHtml({ ...TV, connected: false })).toBe('');
    expect(quick.quickAdminHtml({ ...TV, running: false })).toBe('');
  });

  it('turns it on, and a refusal puts the switch back and says why', async () => {
    const http = {
      put: vi
        .fn()
        .mockResolvedValueOnce({ ...TV, quick: true })
        .mockRejectedValueOnce(new Error('Jellyfin does not answer.')),
    };
    const { body, bound } = mountCard(TV, http);
    let sw = /** @type {HTMLInputElement} */ (body.querySelector('[data-jqc-house]'));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (body.querySelector('[data-jqc-house]')).checked).toBe(true)
    );
    expect(http.put).toHaveBeenCalledWith('/api/videos/tv/quick', { on: true });
    sw = /** @type {HTMLInputElement} */ (body.querySelector('[data-jqc-house]'));
    expect(document.activeElement).toBe(sw);
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(body.querySelector('[data-jtv-said]')?.textContent).toContain('does not answer'));
    expect(sw.checked).toBe(true);
    expect(sw.disabled).toBe(false);
    bound.destroy();
  });

  it('off with accounts left: says so, asks again before removing them', async () => {
    const http = { post: vi.fn(async () => ({ ...TV, quick_left: 0 })) };
    const { body } = mountCard({ ...TV, quick_left: 2 }, http);
    expect(body.textContent).toContain('Jellyfin accounts kept for TV codes: 2.');
    const sure = /** @type {HTMLElement} */ (body.querySelector('[data-jqc-sure]'));
    expect(sure.hidden).toBe(true);
    /** @type {HTMLElement} */ (body.querySelector('[data-jqc="remove"]')).click();
    expect(sure.hidden).toBe(false);
    expect(document.activeElement).toBe(body.querySelector('[data-jqc="remove-yes"]'));
    /** @type {HTMLElement} */ (body.querySelector('[data-jqc="remove-no"]')).click();
    expect(sure.hidden).toBe(true);
    expect(http.post).not.toHaveBeenCalled();
    /** @type {HTMLElement} */ (body.querySelector('[data-jqc="remove"]')).click();
    /** @type {HTMLElement} */ (body.querySelector('[data-jqc="remove-yes"]')).click();
    await vi.waitFor(() => expect(body.querySelector('[data-jqc-sure]')).toBeNull());
    expect(http.post).toHaveBeenCalledWith('/api/videos/tv/quick/remove', {});
    expect(quick.quickAdminHtml({ ...TV, quick: true, quick_left: 3 })).not.toContain('data-jqc-sure');
  });

  it('a refused removal is said and its button works again', async () => {
    const http = {
      post: vi.fn(async () => {
        throw new Error('Turn off Sign in on TVs with Kiboto first.');
      }),
    };
    const { body } = mountCard({ ...TV, quick_left: 1 }, http);
    const yes = /** @type {HTMLElement} */ (body.querySelector('[data-jqc="remove-yes"]'));
    yes.click();
    await vi.waitFor(() => expect(body.querySelector('[data-jtv-said]')?.textContent).toContain('Turn off'));
    expect(yes.hasAttribute('disabled')).toBe(false);
    /** @type {HTMLElement} */ (body.querySelector('.vset-rule'))?.click(); // a click elsewhere does nothing
    expect(http.post).toHaveBeenCalledTimes(1);
  });
});

describe('My account › TV: Sign in on a TV', () => {
  let mount;
  beforeEach(() => {
    mount = document.createElement('div');
    mount.id = 'account-tv-mount';
    document.body.append(mount);
  });

  const ME = {
    installed: true,
    address: 'http://192.0.2.10:8096',
    connected: true,
    on: true,
    linked: true,
    can_turn_on: true,
    kid_waits: false,
    name: 'alex',
    quick: true,
    quick_ready: true,
  };

  it('shows nothing while the household switch is off', () => {
    expect(quick.myQuickHtml({ ...ME, quick: false })).toBe('');
  });

  it('checks the code’s shape first, then signs the TV in', async () => {
    const http = { get: vi.fn(async () => ME), post: vi.fn(async () => ME) };
    await myTv.installMyTv(document, http);
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-jqc-code]'));
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('code'));
    expect(input.getAttribute('inputmode')).toBe('numeric');
    input.value = '12 34';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    expect(mount.querySelector('[data-jtv-said]')?.textContent).toBe('Type the 6 digits the TV shows.');
    expect(http.post).not.toHaveBeenCalled();
    input.value = '123 456';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-said]')?.textContent).toBe('The TV is signed in.'));
    expect(http.post).toHaveBeenCalledWith('/api/videos/tv/me/quick', { code: '123456' });
    const fresh = /** @type {HTMLInputElement} */ (mount.querySelector('[data-jqc-code] input'));
    expect(fresh.value).toBe('');
  });

  it('a refused code is said and the button works again', async () => {
    const http = {
      get: vi.fn(async () => ME),
      post: vi.fn(async () => {
        throw new Error('Too many wrong codes. Try again in 60 seconds.');
      }),
    };
    await myTv.installMyTv(document, http);
    const form = /** @type {HTMLFormElement} */ (mount.querySelector('[data-jqc-code]'));
    /** @type {HTMLInputElement} */ (form.elements.namedItem('code')).value = '654321';
    form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-said]')?.textContent).toContain('Too many'));
    expect(form.querySelector('button')?.hasAttribute('disabled')).toBe(false);
  });

  it('an account from before asks for "Use codes for TVs" first, saying what it changes', async () => {
    const http = {
      get: vi.fn(async () => ({ ...ME, quick_ready: false })),
      post: vi
        .fn()
        .mockRejectedValueOnce(new Error('Jellyfin does not answer.'))
        .mockResolvedValueOnce({ ...ME, quick_ready: true }),
    };
    await myTv.installMyTv(document, http);
    expect(mount.querySelector('[data-jqc-code]')).toBeNull();
    expect(mount.textContent).toContain('sign out');
    const button = /** @type {HTMLElement} */ (mount.querySelector('[data-jqc-codes]'));
    button.click();
    await vi.waitFor(() => expect(mount.querySelector('[data-jtv-said]')?.textContent).toContain('does not answer'));
    expect(button.hasAttribute('disabled')).toBe(false);
    button.click();
    await vi.waitFor(() => expect(mount.querySelector('[data-jqc-code]')).not.toBeNull());
    expect(http.post).toHaveBeenLastCalledWith('/api/videos/tv/me/quick/codes', {});
    expect(document.activeElement).toBe(mount.querySelector('[data-jqc-code] input'));
    expect(mount.querySelector('[data-jtv-said]')?.textContent).toBe('Ready. Type the code your TV shows.');
  });
});

describe('Activity', () => {
  it('names the switch, each code and the removal', () => {
    const say = (kind) => signinSentence({ event_type: kind, actor_username: 'alex' });
    expect(say('videos.tv.quick_on')).toBe('alex turned on signing in on TVs with Kiboto');
    expect(say('videos.tv.quick_off')).toBe('alex turned off signing in on TVs with Kiboto');
    expect(say('videos.tv.quick_code')).toBe('alex signed a TV in with a code');
    expect(say('videos.tv.quick_ready')).toBe('alex let Kiboto keep their Jellyfin password for TV codes');
    expect(say('videos.tv.quick_code_wrong')).toBe('alex typed a TV code that no TV was waiting with');
    expect(say('videos.tv.quick_removed')).toBe('alex removed the Jellyfin accounts kept for TV codes');
  });
});
