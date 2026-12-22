// lookfix-8: Away from home's compact rows (a status line with a dot, one control, the rest behind a
// button), switches that go back when a change fails, the own server's setup window (one primary
// button, the phone test's colour, the join step's warning) and people's devices as rows.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getPageKey: () => 'pk-1' },
  PAGE_KEY_HEADER: 'X-Kiboto-Page',
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn() }));
vi.mock('qrcode', () => ({ default: { toString: vi.fn(async () => '<svg data-qr="1"></svg>') } }));

import { api } from '../api.js';
import { showConfirmToast } from '../toast.js';
import { bindMore, isMoreOpen, moreButton, morePart } from '../components/management/away-row.js';
import { renderTlsCard, tlsTone } from '../components/tls-card.js';
import { httpsTone, renderHttpsCard } from '../components/https-card.js';
import * as fa from '../components/management/family-access.js';
import * as fp from '../components/management/family-portal.js';
import * as pa from '../components/management/public-apps.js';
import { publicLinksTone } from '../components/management/public-links.js';
import * as hs from '../components/headscale-setup.js';
import { joinHtml } from '../components/headscale-join.js';
import * as hd from '../components/headscale-devices.js';

const flush = () => new Promise((r) => setTimeout(r, 10));
const box = (markup) => {
  const d = document.createElement('div');
  d.innerHTML = String(markup);
  return d;
};

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('a row and what waits behind its button', () => {
  it('opens and closes the part, and keeps it open when the card is drawn again', () => {
    document.body.innerHTML = `<div id="card">${moreButton('x-more', 'Change…')}${morePart('x-more')}<p>in</p></div></div>`;
    const card = /** @type {HTMLElement} */ (document.getElementById('card'));
    bindMore(card);
    bindMore(card); // once only
    const btn = /** @type {HTMLButtonElement} */ (card.querySelector('[data-away-more]'));
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(/** @type {HTMLElement} */ (document.getElementById('x-more')).hidden).toBe(true);
    btn.click();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(/** @type {HTMLElement} */ (document.getElementById('x-more')).hidden).toBe(false);
    expect(isMoreOpen('x-more')).toBe(true);
    expect(moreButton('x-more', 'Change…')).toContain('aria-expanded="true"');
    expect(morePart('x-more')).not.toContain('hidden');
    btn.click();
    expect(isMoreOpen('x-more')).toBe(false);
    card.dispatchEvent(new MouseEvent('click', { bubbles: true })); // a click elsewhere does nothing
    expect(isMoreOpen('x-more')).toBe(false);
  });

  it('gives each status line its dot: on, off or something to look at', () => {
    expect(publicLinksTone({ enabled: true, live: true })).toBe('on');
    expect(publicLinksTone({ enabled: true, live: false })).toBe('off');
    expect(publicLinksTone({ enabled: false, approval_url: 'https://x' })).toBe('warn');
    expect(tlsTone(null)).toBe('off');
    expect(tlsTone({ enabled: true, ready: true, serving: true })).toBe('on');
    expect(tlsTone({ enabled: true, ready: false })).toBe('warn');
    expect(httpsTone(null)).toBe('off');
    expect(httpsTone({ enabled: true, has_cert: true })).toBe('on');
    expect(httpsTone({ enabled: true, has_cert: false })).toBe('warn');
    expect(httpsTone({ enabled: true, has_cert: true, last_error: 'x' })).toBe('warn');
    expect(hs.cardTone(null)).toBe('off');
    expect(hs.cardTone({ state: 'running' })).toBe('on');
    expect(hs.cardTone({ state: 'stopped' })).toBe('warn');
  });
});

describe('the cards as rows', () => {
  it('Apps from anywhere: the line names what is out there; the form waits behind Add an app…', () => {
    const st = {
      tailscale: true,
      published: [{ name: 'immich', funnel_port: 8443, url: 'https://a:8443', live: true, sign_in: true }],
      apps: [{ name: 'immich', ports: [2283] }],
      free_ports: [10000],
    };
    expect(pa.publicAppsLine(st)).toBe('immich on port 8443');
    expect(pa.publicAppsTone(st)).toBe('on');
    expect(pa.publicAppsTone({ ...st, published: [{ ...st.published[0], live: false }] })).toBe('warn');
    const body = box(pa.publicAppsHtml(st));
    expect(body.querySelector('.pa-list')).not.toBeNull(); // what is published stays in view
    expect(/** @type {HTMLElement} */ (body.querySelector('#pa-more')).hidden).toBe(true);
    expect(body.querySelector('#pa-more form')).not.toBeNull();
    expect(box(pa.publicAppsHtml({ ...st, published: [] })).querySelector('.pa-list')).toBeNull();
  });

  it('Family from anywhere: who is in on the line, Invite… for the rest, a key running out in view', async () => {
    const users = [{ id: 'u1', username: 'gran', display_name: 'Gran', status: 'active' }];
    const st = {
      tailscale: true,
      has_key: true,
      key_days_left: 60,
      people: [],
      public_page: true,
      keys_page: 'https://k',
    };
    expect(fa.familyAccessLine(st, users)).toBe('No one invited yet');
    expect(fa.familyAccessLine({ ...st, people: [{ user_id: 'u1', state: 'online' }] }, users)).toBe(
      'Gran: Joined · online now'
    );
    expect(fa.familyAccessTone({ ...st, people: [{ user_id: 'u1', state: 'online' }] })).toBe('on');
    expect(fa.familyAccessTone({ ...st, key_expiring: true })).toBe('warn');
    expect(fa.familyAccessLine({ tailscale: false }, users)).toBe('Needs Tailscale.');
    expect(fa.familyAccessLine({ ...st, own_server: true }, users)).toContain('Tailscale service');
    expect(fa.familyAccessTone({ ...st, headscale: true })).toBe('off');
    const soon = box(fa.familyAccessHtml({ ...st, key_expiring: true, key_days_left: 3 }, users));
    expect(soon.firstElementChild?.className).toBe('pa-warn'); // before the hidden part
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    vi.mocked(api.get).mockImplementation(async (url) => (url === '/api/users' ? { users } : st));
    await fa.loadFamilyAccessCard();
    expect(document.getElementById('fa-line')?.textContent).toBe('No one invited yet');
    expect(document.getElementById('fa-line')?.dataset.tone).toBe('off');
    expect(document.querySelector('#fa-act [data-away-more="fa-more"]')?.textContent).toBe('Invite…');
    vi.mocked(api.get).mockRejectedValue(new Error('offline'));
    await fa.loadFamilyAccessCard();
    expect(document.getElementById('fa-body')?.textContent).toBe('offline');
    expect(document.getElementById('fa-line')?.textContent).toBe('');
  });

  it('Family portal: a switch on the row that goes back when turning it on fails', async () => {
    const v = {
      tailscale: true,
      on: false,
      live: false,
      address: '',
      people: [{ id: 'u1', name: 'Gran', allowed: true }],
    };
    document.body.innerHTML = '<div id="away-cards-grid"></div>';
    vi.mocked(api.get).mockResolvedValue(v);
    await fp.loadFamilyPortalCard();
    const sw = () => /** @type {HTMLInputElement} */ (document.querySelector('#fp-act [data-fp="toggle"]'));
    expect(sw().getAttribute('role')).toBe('switch');
    expect(sw().checked).toBe(false);
    expect(document.querySelector('#fp-act [data-away-more="fp-more"]')?.textContent).toBe('People…');
    expect(document.getElementById('fp-line')?.dataset.tone).toBe('off');
    vi.mocked(api.put).mockRejectedValueOnce(new Error('no'));
    sw().checked = true;
    await fp.onPortalClick({ target: sw() });
    expect(api.put).toHaveBeenCalledWith('/api/network/family-portal', { on: true });
    expect(sw().checked).toBe(false);
    vi.mocked(api.put).mockResolvedValueOnce({ ...v, on: true, live: true, address: 'https://p' });
    await fp.onPortalClick({ target: sw() });
    expect(sw().checked).toBe(true);
    expect(document.getElementById('fp-line')?.dataset.tone).toBe('on');
    expect(fp.familyPortalHtml({ tailscale: false })).toContain('Connect Tailscale first');
  });

  it('HTTPS on this NAS: Change… opens the redirect switch, which goes back when saving fails', async () => {
    document.body.innerHTML = '<div id="tls-card" hidden></div>';
    const builtin = { enabled: true, ready: true, serving: true, redirect: true, port: 8082, names: ['kiboto.local'] };
    vi.mocked(api.get).mockResolvedValue({ builtin });
    await renderTlsCard();
    const card = /** @type {HTMLElement} */ (document.getElementById('tls-card'));
    expect(card.querySelector('#tls-status')?.getAttribute('data-tone')).toBe('on');
    expect(/** @type {HTMLElement} */ (card.querySelector('#tls-more')).hidden).toBe(true);
    /** @type {HTMLButtonElement} */ (card.querySelector('[data-away-more="tls-more"]')).click();
    expect(/** @type {HTMLElement} */ (card.querySelector('#tls-more')).hidden).toBe(false);
    const sw = /** @type {HTMLInputElement} */ (card.querySelector('#tls-redirect'));
    expect(sw.checked).toBe(true);
    vi.mocked(api.put).mockRejectedValueOnce(new Error('refused'));
    sw.click();
    await flush();
    expect(api.put).toHaveBeenCalledWith('/api/network/https/builtin', { redirect: false });
    expect(sw.checked).toBe(true);
    expect(card.querySelector('#tls-error')?.textContent).toBe('refused');
  });

  it('HTTPS at home: the switch waits for the agreement before it moves', async () => {
    document.body.innerHTML = '<div id="https-card" hidden></div>';
    vi.mocked(api.get).mockResolvedValue({
      enabled: false,
      ddns_ready: true,
      ddns_hostname: 'h',
      port: 8443,
      terms: 'https://t',
    });
    await renderHttpsCard();
    const sw = /** @type {HTMLInputElement} */ (document.getElementById('https-toggle'));
    expect(sw.getAttribute('role')).toBe('switch');
    sw.click();
    expect(sw.checked).toBe(false);
    expect(showConfirmToast).toHaveBeenCalled();
    expect(api.put).not.toHaveBeenCalled();
  });
});

describe('the own server', () => {
  it('its row: a status line with a dot and Open setup at the right', () => {
    const row = box(hs.cardHtml({ state: 'running', hostname: 'home.example.net' }));
    expect(row.querySelector('[data-tone="on"]')?.textContent?.trim()).toBe('Running at home.example.net');
    expect(row.querySelector('.nsv-row-3 > [data-hs-open]')?.textContent?.trim()).toBe('Open setup');
    expect(box(hs.cardHtml(null)).querySelector('[data-hs-open]')?.textContent?.trim()).toBe('Set up…');
  });

  it('the phone test in its colour, with a mark when something did not answer', () => {
    expect(hs.phoneTone(null)).toBe('plain');
    expect(hs.phoneTone({ https: true, stun: true, at: 1 })).toBe('ok');
    expect(hs.phoneTone({ https: true, stun: false, at: 1 })).toBe('warn');
    expect(hs.phoneTone({ https: false, stun: false, at: 1 })).toBe('crit');
    expect(String(hs.phoneLine({ https: true, stun: false, at: 1 }))).toContain('⚠');
    expect(String(hs.phoneLine({ https: true, stun: true, at: 1 }))).not.toContain('⚠');
    const step = box(hs.routerStep({ outside: true }, null, { result: { https: true, stun: false, at: 1 } }, ''));
    expect(step.querySelector('[data-hs-phone]')?.getAttribute('data-tone')).toBe('warn');
    expect(step.querySelector('.hs-phone .hs-qr')).not.toBeNull();
    expect(step.querySelector('.is-primary')).toBeNull(); // Check and Stop allowing are secondary: Next is the one
  });

  it('a new phone result changes the line and its colour', async () => {
    document.body.innerHTML = '<dialog><p data-hs-phone data-tone="plain"></p></dialog>';
    const dlg = /** @type {HTMLElement} */ (document.querySelector('dialog'));
    vi.mocked(api.get).mockResolvedValue({ result: { https: false, stun: false, at: 1 } });
    await hs.pollPhone({ step: 2, phone: null }, dlg);
    const line = /** @type {HTMLElement} */ (dlg.querySelector('[data-hs-phone]'));
    expect(line.dataset.tone).toBe('crit');
    expect(line.textContent).toContain('didn’t answer');
  });

  it('only one primary button in the window: Next once the step is done', async () => {
    vi.mocked(api.get).mockImplementation(async (url) =>
      url === '/api/network/ddns' ? { token_set: false, hostname: '' } : { state: 'off' }
    );
    const dlg = await hs.openHeadscaleSetup();
    const next = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hs="next"]'));
    expect(next.disabled).toBe(true);
    expect(next.classList.contains('is-primary')).toBe(false);
    expect(dlg.querySelectorAll('.is-primary').length).toBe(0);
    expect(dlg.classList.contains('hs-dialog')).toBe(true);
    dlg.remove();
  });

  it('the join step: what stops without bullets, and the warning in the warning colour', () => {
    const step = box(
      joinHtml({
        server: 'running',
        tailscale: 'container',
        kiboto_made: true,
        stops: [{ id: 'share_links', in_use: true }],
      })
    );
    expect(step.querySelector('.hs-stops [data-hsj-stop="share_links"] .kb-tag--warn')).not.toBeNull();
    expect(step.querySelector('[data-hsj-home].hs-warn-line')?.textContent).toContain('Do this from home');
    expect(step.querySelectorAll('.is-primary').length).toBe(1);
  });
});

describe('devices away from home as rows', () => {
  it('an icon for a phone or a computer, the address and Online now in their own spans', () => {
    expect(hd.deviceIcon({ name: 'alex-phone', hostname: '' })).toBe('📱');
    expect(hd.deviceIcon({ name: 'den', hostname: 'iPad' })).toBe('📱');
    expect(hd.deviceIcon({ name: 'alex-laptop', hostname: 'alex-laptop' })).toBe('💻');
    const row = box(hd.deviceHtml({ id: '1', name: 'alex-phone', hostname: 'pixel', ip: '100.64.0.5', online: true }));
    expect(row.querySelector('.hsd-name code')?.textContent).toBe('alex-phone');
    expect(row.querySelector('.hsd-sub code')?.textContent).toBe('100.64.0.5');
    expect(row.querySelector('.hsd-online')?.textContent).toBe('Online now');
    expect(row.querySelector('.hsd-sub')?.textContent).toBe('pixel · 100.64.0.5 · Online now');
    const list = box(hd.devicesHtml({ on: true, running: true, group: true, can_add: true, devices: [] }));
    expect(list.querySelector('.hsd-acts [data-hsd-add].is-primary')).not.toBeNull();
    expect(list.querySelector('.hsd-hint')).not.toBeNull();
  });

  it('Add a device: a label over the picker, the key beside its copy button, the link beside Add', () => {
    const body = box(
      hd.addHtml({ os: 'android', url: 'https://h', key: 'k-1', until: 1, own: false, qrUrl: '', qrKey: '' })
    );
    expect(body.querySelector('label.hsd-field > select[data-hsd-os]')).not.toBeNull();
    expect(body.querySelector('.hsd-key > code[data-hsd-key]')?.textContent).toBe('k-1');
    expect(body.querySelector('.hsd-key > [data-hsd-copy="key"]')).not.toBeNull();
    expect(body.querySelector('form .hsd-key > input#hsd-code')).not.toBeNull();
    expect(body.querySelector('label[for="hsd-code"]')).not.toBeNull();
  });
});
