// OS9-UI-18 and -23: small words and controls from the interface review.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { ApiError } from '../api.js';
import { busyList } from '../components/management/system.js';
import { clampWindowsIntoView } from '../components/dock/window-state.js';
import { actionLabel } from '../components/file-activity.js';
import { buildShareAccessHtml } from '../components/share-access.js';
import { withElevationPassword } from '../components/elevation-password.js';

const tick = () => new Promise((r) => setTimeout(r, 0));

describe('an update that would cut work off says what, in words (OS9-UI-18)', () => {
  it('lists the items, translating the ones the server said how to', () => {
    const body = {
      detail: 'A backup to Offsite box is running.',
      busy: [
        { name: 'A backup to Offsite box is running.' },
        {
          name: 'the encrypted folder Taxes (it will be locked)',
          text: { msg_key: 'srv.busy_encrypted', params: { name: 'Taxes' } },
        },
      ],
    };
    expect(busyList(body)).toBe(
      'Still running: A backup to Offsite box is running.; the encrypted folder Taxes (it will be locked).'
    );
  });

  it("keeps an older server's sentence when it sent no items", () => {
    expect(busyList({ detail: 'A restore is running.' })).toBe('A restore is running.');
    expect(busyList(undefined)).toBe('');
  });
});

describe('windows left past the edge come back within reach (OS9-UI-23j)', () => {
  afterEach(() => document.querySelectorAll('.os-window').forEach((w) => w.remove()));

  const place = (rect, extra = {}) => {
    const win = document.createElement('div');
    win.className = 'os-window';
    Object.assign(win.dataset, extra);
    win.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ ...rect, right: rect.left + rect.width, bottom: rect.top + rect.height });
    document.body.appendChild(win);
    return win;
  };

  it('moves a window whose title bar is out of reach, and leaves the rest alone', () => {
    const w = window.innerWidth;
    const h = window.innerHeight;
    const lost = place({ left: w + 50, top: h + 10, width: 300, height: 200 });
    const fine = place({ left: 20, top: 40, width: 300, height: 200 });
    const snapped = place({ left: w + 50, top: 0, width: 300, height: 200 }, { snapped: 'left' });
    clampWindowsIntoView();
    expect(lost.style.left).toBe(`${Math.max(0, w - 300)}px`);
    expect(lost.style.top).toBe(`${Math.max(0, h - 80)}px`);
    expect(fine.style.left).toBe('');
    expect(fine.style.top).toBe('');
    expect(snapped.style.left).toBe('');
  });
});

describe('file-sharing activity reads as words (OS9-UI-23f)', () => {
  it('names the protocol actions', () => {
    expect(actionLabel('create')).toBe('Created');
    expect(actionLabel('write')).toBe('Saved');
    expect(actionLabel('permissions')).toBe('Changed who can open it');
    expect(actionLabel('read')).toBe('Opened');
    expect(actionLabel('new_file')).toBe('New file');
  });
});

describe('share access levels are words, not stored values (OS9-UI-23l)', () => {
  it('labels each option and keeps the value', () => {
    const root = document.createElement('div');
    root.innerHTML = buildShareAccessHtml(
      { default_level: 'none', shares: [{ name: 'media', path: '/mnt/user/media', users: { alice: 'write' } }] },
      [{ username: 'alice' }]
    );
    const sel = /** @type {HTMLSelectElement} */ (root.querySelector('select[data-share="media"][data-user="alice"]'));
    const texts = [...sel.options].map((o) => [o.value, o.textContent]);
    expect(texts).toEqual([
      ['inherit', 'Not set (the folder decides)'],
      ['none', 'No access'],
      ['read', 'Can view'],
      ['write', 'Can view and change'],
    ]);
    expect(sel.value).toBe('write');
  });
});

describe('Enter allows in the admin password dialog (OS9-UI-23k)', () => {
  afterEach(() => document.getElementById('elevation-password-overlay')?.remove());

  it('sends the password on Enter, as the button does', async () => {
    const asks = new ApiError('needs', {
      status: 409,
      error: 'elevation_needs_password',
      body: { app: 'portainer', reasons: [], code_needed: false },
    });
    const send = vi.fn().mockRejectedValueOnce(asks).mockResolvedValueOnce({ ok: true });
    const done = withElevationPassword(send);
    await tick();
    const pw = /** @type {HTMLInputElement} */ (document.getElementById('elevation-password'));
    pw.value = 'right';
    const enter = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
    pw.dispatchEvent(enter);
    expect(enter.defaultPrevented).toBe(true);
    await expect(done).resolves.toEqual({ ok: true });
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ current_password: 'right' }));
  });
});

describe('the pool form has no compression choice it never sent (OS9-UI-23c)', () => {
  it('is gone from the management window', () => {
    const html = readFileSync(join(process.cwd(), 'frontend/src/windows/management-window.html'), 'utf8');
    expect(html).not.toContain('create-pool-compression');
  });
});
