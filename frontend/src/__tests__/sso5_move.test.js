// Moving an app from Pocket ID to Kiboto's own sign-in (sso-5): the card's buttons, the look at what
// changes, the move (by hand: the secret once; or Kiboto sets the app up) and the way back.
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showDangerConfirm: vi.fn((title, msg, ok) => ok()),
}));

import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { backHtml, fillMoves, lookHtml, moveButtonHtml, movedHtml } from '../components/sso-move.js';

const flush = () => new Promise((r) => setTimeout(r, 0));
const PLAN = {
  app: 'immich',
  name: 'Immich',
  container: 'immich',
  way: 'steps',
  issuer: 'https://nas.local:8082/sso',
  redirect_uris: ['https://attic.ts.net:12283/auth/login', 'app.immich:///oauth-callback'],
  lets_in_before: 'family',
  seen: 'abc123',
  people: [
    { id: '1', name: 'Sam', may_open: true, email_told: true },
    { id: '2', name: '<b>Den</b>', may_open: false, email_told: false },
  ],
};

function card() {
  document.body.innerHTML = `<div id="c"><ul><li>Immich <span data-fs-move="immich"></span></li>
    <li>Jellyfin <span data-fs-move="jellyfin"></span></li></ul><div data-fs-result></div></div>`;
  return /** @type {HTMLElement} */ (document.getElementById('c'));
}

const el = (markup) => {
  const d = document.createElement('div');
  d.innerHTML = String(markup);
  return d;
};

describe('the parts', () => {
  it('draws the buttons, the look, the moved app and the way back', () => {
    expect(el(moveButtonHtml('immich', false)).querySelector('[data-ssomv-look="immich"]')).not.toBeNull();
    expect(el(moveButtonHtml('immich', true)).querySelector('[data-ssomv-back="immich"]')).not.toBeNull();
    const look = el(lookHtml(PLAN));
    expect(look.querySelector('[data-ssomv-go="immich"]')?.getAttribute('data-seen')).toBe('abc123');
    expect(look.textContent).toContain('app.immich:///oauth-callback');
    expect(look.textContent).toContain('whole family');
    expect(look.textContent).toContain('no confirmed e-mail');
    const warned = look.querySelectorAll('[data-ssomv-mail-none]');
    expect(warned).toHaveLength(1); // Den only: Sam's e-mail is confirmed
    expect(warned[0].classList.contains('pa-warn')).toBe(true);
    expect(look.innerHTML).not.toContain('<b>Den</b>');
    expect(el(lookHtml({ ...PLAN, way: 'app', lets_in_before: 'shared' })).textContent).toContain('restarts');
    const byHand = el(
      movedHtml({ way: 'steps', name: 'Immich', issuer: 'i', client_id: 'c', client_secret: 's', where: 'W' })
    );
    expect(byHand.querySelector('[data-fs-copy="s"]')).not.toBeNull();
    expect(byHand.textContent).toContain('shown only now');
    expect(el(movedHtml({ way: 'app', name: 'Paperless-ngx', unfinished: ['Waiting'] })).textContent).toContain(
      'Waiting'
    );
    expect(el(movedHtml({ way: 'app', name: 'Paperless-ngx' })).querySelector('.pa-warn')).toBeNull();
    expect(el(backHtml({ way: 'steps', name: 'Immich', issuer: 'p', client_id: 'pid' })).textContent).toContain(
      'New secret'
    );
    expect(el(backHtml({ way: 'app', name: 'Paperless-ngx' })).textContent).toContain('Pocket ID again');
  });
});

describe('on the card', () => {
  beforeEach(() => vi.clearAllMocks());

  it('looks, moves as it was shown and shows the secret once', async () => {
    const mount = card();
    const redraw = vi.fn(async () => {});
    fillMoves(mount, { moved: {} }, redraw);
    fillMoves(mount, { moved: {} }, redraw); // wired once
    api.get.mockResolvedValue(PLAN);
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-look="immich"]')).click();
    await flush();
    expect(api.get).toHaveBeenCalledWith(
      `/api/family-signin/apps/immich/move?host=${encodeURIComponent(window.location.hostname)}`
    );
    expect(mount.querySelector('[data-ssomv-plan="immich"]')).not.toBeNull();
    api.post.mockResolvedValue({ way: 'steps', name: 'Immich', issuer: 'i', client_id: 'c', client_secret: 'sec' });
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-go="immich"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledTimes(1);
    expect(api.post).toHaveBeenCalledWith('/api/family-signin/apps/immich/move', {
      host: window.location.hostname,
      seen: 'abc123',
    });
    expect(redraw).toHaveBeenCalled();
    expect(mount.querySelector('[data-fs-result]')?.textContent).toContain('sec');
  });

  it('cancels the look, and says why a look or a move did not work', async () => {
    const mount = card();
    const redraw = vi.fn(async () => {});
    fillMoves(mount, { moved: {} }, redraw);
    api.get.mockResolvedValue(PLAN);
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-look="immich"]')).click();
    await flush();
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-cancel]')).click();
    expect(mount.querySelector('[data-fs-result]')?.innerHTML).toBe('');
    api.get.mockRejectedValue(Object.assign(new Error('x'), { body: { detail: 'not connected' } }));
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-look="jellyfin"]')).click();
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('not connected'), 'error');
    const box = /** @type {HTMLElement} */ (mount.querySelector('[data-fs-result]'));
    box.innerHTML = String(lookHtml(PLAN));
    api.post.mockRejectedValue(new Error('changed'));
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-go="immich"]')).click();
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('changed'), 'error');
  });

  it('moves back after a warning', async () => {
    const mount = card();
    const redraw = vi.fn(async () => {});
    fillMoves(mount, { moved: { immich: { way: 'steps' } } }, redraw);
    expect(mount.querySelector('[data-ssomv-look="jellyfin"]')).not.toBeNull();
    api.post.mockResolvedValue({ way: 'steps', name: 'Immich', issuer: 'https://p', client_id: 'pid' });
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-back="immich"]')).click();
    await flush();
    expect(showDangerConfirm).toHaveBeenCalled();
    expect(api.post).toHaveBeenCalledWith('/api/family-signin/apps/immich/move-back', {});
    expect(mount.querySelector('[data-fs-result]')?.textContent).toContain('pid');
    api.post.mockRejectedValue(new Error('pocket gone'));
    /** @type {HTMLElement} */ (mount.querySelector('[data-ssomv-back="immich"]')).click();
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('pocket gone'), 'error');
  });
});
