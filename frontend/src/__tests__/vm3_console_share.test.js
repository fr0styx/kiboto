/** Console share links (ADR 0016) and the desktop app (ADR 0017) in the browser. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { takeToken, refusalWords } from '../console-share-page.js';
import { lengthWords, linkRow, openShareDialog, LENGTHS } from '../components/vm/console-share-dialog.js';
import { spiceState } from '../components/vm/desktop-app.js';

describe('the page a link opens', () => {
  it('takes the token from the fragment and clears it from the address at once', () => {
    const replaced = [];
    const hist = { replaceState: (_s, _t, url) => replaced.push(url) };
    const token = `zcs_${'a'.repeat(43)}`;
    expect(takeToken({ hash: `#${token}`, pathname: '/console-share/', search: '' }, hist)).toBe(token);
    expect(replaced).toEqual(['/console-share/']);
    expect(takeToken({ hash: '#<script>', pathname: '/console-share/', search: '' }, hist)).toBe('');
    expect(takeToken({ hash: '', pathname: '/console-share/', search: '' }, hist)).toBe('');
  });

  it('says why a link does not open', () => {
    expect(refusalWords('other_device')).toBe('This link is already open in another browser.');
    expect(refusalWords('revoked')).toBe('Sharing was stopped.');
    expect(refusalWords('something else')).toBe("The screen couldn't be opened.");
  });
});

describe('the Share screen dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.mocked(api.get).mockReset();
    vi.mocked(api.post).mockReset();
  });

  it('offers 15 minutes to 24 hours and writes each in words', () => {
    expect(LENGTHS).toEqual([15, 60, 240, 1440]);
    expect(lengthWords(15)).toBe('15 minutes');
    expect(lengthWords(60)).toBe('1 hour');
    expect(lengthWords(1440)).toBe('24 hours');
  });

  it('lists a live link with who made it and a Stop sharing button, escaping what it shows', () => {
    const row = String(
      linkRow({ id: 'abcd', mode: 'view', created_by_name: '<b>x</b>', expires_at: 1, opened_at: null })
    );
    expect(row).toContain('Watch only');
    expect(row).toContain('Not opened yet');
    expect(row).toContain('data-stop="abcd"');
    expect(row).not.toContain('<b>x</b>');
  });

  it('says links are off and offers to allow them when an admin has not', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['system:config'] };
    vi.mocked(api.get).mockResolvedValue({ allowed: false, links: [] });
    const modal = await openShareDialog({ id: 'vm1', name: 'Box' });
    expect(modal.textContent).toContain('Console share links are off.');
    expect(modal.querySelector('[data-x="go"]').textContent).toContain('Allow console share links');
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('tells someone who may not allow them to ask an admin, with no button that would be refused (UI-19)', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    vi.mocked(api.get).mockResolvedValue({ allowed: false, links: [] });
    const modal = await openShareDialog({ id: 'vm1', name: 'Box' });
    expect(modal.textContent).toContain('Ask an admin to allow them.');
    expect(modal.textContent).not.toContain('An admin can allow them.');
    expect(modal.querySelector('[data-x="go"]')).toBeNull();
    vi.mocked(api.get).mockResolvedValue({ allowed: true, links: [] });
    const on = await openShareDialog({ id: 'vm1', name: 'Box' });
    expect(on.querySelector('[data-x="go"]').textContent).toContain('Make the link');
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });

  it('keeps a link that is shown only once on a click beside the dialog or Escape (UI-21)', async () => {
    vi.mocked(api.get).mockResolvedValue({ allowed: true, links: [] });
    vi.mocked(api.post).mockResolvedValue({ path: '/console-share/#zcs_x', share: {} });
    const modal = await openShareDialog({ id: 'vm1', name: 'Box' });
    modal.click(); // before a link exists, a click beside it closes it as before
    expect(document.getElementById('modal-vm-share')).toBeNull();
    const again = await openShareDialog({ id: 'vm1', name: 'Box' });
    again.querySelector('[data-x="go"]').click();
    await vi.waitFor(() => expect(again.querySelector('#vmshare-made').hidden).toBe(false));
    again.click();
    again.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(document.getElementById('modal-vm-share')).toBe(again);
    again.querySelector('[data-x="cancel"]').click();
    expect(document.getElementById('modal-vm-share')).toBeNull();
  });

  it('asks for the password only for a control link and shows the link once made', async () => {
    vi.mocked(api.get).mockResolvedValue({ allowed: true, links: [] });
    vi.mocked(api.post).mockResolvedValue({ path: '/console-share/#zcs_x', share: {} });
    const modal = await openShareDialog({ id: 'vm1', name: 'Box' });
    const pw = modal.querySelector('#vmshare-pw-wrap');
    expect(pw.hidden).toBe(true);
    const control = modal.querySelector('input[value="control"]');
    control.checked = true;
    control.dispatchEvent(new Event('change'));
    expect(pw.hidden).toBe(false);
    modal.querySelector('#vmshare-pw').value = 'Dummy-Other-77';
    modal.querySelector('[data-x="go"]').click();
    await vi.waitFor(() => expect(modal.querySelector('#vmshare-made').hidden).toBe(false));
    expect(vi.mocked(api.post).mock.calls[0][1]).toMatchObject({
      mode: 'control',
      minutes: 60,
      current_password: 'Dummy-Other-77',
    });
    expect(modal.querySelector('#vmshare-link').value).toBe(`${window.location.origin}/console-share/#zcs_x`);
    expect(modal.querySelector('#vmshare-pw').value).toBe('');
  });
});

describe('the Desktop app dialog', () => {
  it('says when QEMU has no SPICE part, and when a restart is needed', () => {
    expect(spiceState({ spice_module: false })).toContain("missing QEMU's SPICE part");
    expect(spiceState({ spice_module: true, spice: true })).toContain('needs a restart');
    expect(spiceState({ spice_module: true, spice: false })).toBe('Off for this machine.');
  });
});
