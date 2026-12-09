// E7: the sideload path (an app from a link, a store template converted and marked untested) had no
// way in from the page, and its old dialog was never opened. "Add your own app" now takes a link, the
// app joins the catalog as not reviewed and its install dialog opens; such an app can be removed.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import fs from 'fs';
import path from 'path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
const { api } = await import('../api.js');
const { addFromLink, openAddOwnApp } = await import('../components/add-own-app.js');
const { catalogCardHtml } = await import('../components/catalog-view.js');
const { appPageHtml } = await import('../components/apps-page.js');

describe('an app from a link (E7)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('goes to the catalog and opens its install dialog', async () => {
    api.post.mockResolvedValue({ status: 'ok', app: { id: 'sideload_web_1' } });
    const open = vi.fn();
    expect(await addFromLink(' https://example.org/compose.yml ', open)).toEqual({ id: 'sideload_web_1', why: '' });
    expect(api.post).toHaveBeenCalledWith('/api/docker/catalog/sideload', { url: 'https://example.org/compose.yml' });
    expect(open).toHaveBeenCalledWith('sideload_web_1');
  });

  it('says why when the link is not one, or the server refuses it', async () => {
    expect((await addFromLink('ftp://x')).why).toBe('Paste an address that starts with https://.');
    expect(api.post).not.toHaveBeenCalled();
    api.post.mockRejectedValue(new Error('Could not download the manifest (HTTP 404)'));
    expect(await addFromLink('https://example.org/x')).toEqual({
      id: '',
      why: 'Could not download the manifest (HTTP 404)',
    });
  });

  it('is offered in the Add your own app dialog, and the dialog closes for the install', async () => {
    api.post.mockResolvedValue({ status: 'ok', app: { id: 'community_x' } });
    const openDeploy = vi.fn();
    const dlg = openAddOwnApp({ openDeploy });
    /** @type {HTMLInputElement} */ (dlg.querySelector('#own-app-url')).value = 'https://example.org/umbrel-app';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).click();
    await vi.waitFor(() => expect(openDeploy).toHaveBeenCalledWith('community_x'));
    expect(document.getElementById('own-app-dialog')).toBeNull();
  });

  it('a failed link leaves the dialog open with the reason', async () => {
    api.post.mockRejectedValue(new Error('Not a template Kiboto can turn into an app'));
    const dlg = openAddOwnApp({ openDeploy: vi.fn() });
    /** @type {HTMLInputElement} */ (dlg.querySelector('#own-app-url')).value = 'https://example.org/x';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).click();
    await vi.waitFor(() =>
      expect(dlg.querySelector('#own-app-msg')?.textContent).toBe('Not a template Kiboto can turn into an app')
    );
    expect(/** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).disabled).toBe(false);
  });

  it('only apps added from a link can be removed from the catalog, from their page (appui-a)', () => {
    const box = document.createElement('div');
    const sideloaded = { id: 'sideload_a', name: 'A', source_id: 'sideload', source_name: 'Sideloaded' };
    box.innerHTML = appPageHtml(sideloaded, { canManage: true });
    expect(box.querySelector('.catalog-remove-link')?.textContent).toBe('Take it out of the catalog');
    box.innerHTML = appPageHtml(sideloaded, { canManage: false }); // a read-only account: the server would refuse
    expect(box.querySelector('.catalog-remove-link')).toBeNull();
    box.innerHTML = appPageHtml({ id: 'jellyfin', name: 'Jellyfin', source_id: 'builtin' }, { canManage: true });
    expect(box.querySelector('.catalog-remove-link')).toBeNull();
    box.innerHTML = catalogCardHtml(sideloaded, { action: 'install' });
    expect(box.querySelector('.catalog-remove-link')).toBeNull(); // not on the card any more
  });

  it('the old Sideload dialog nobody could open is gone', () => {
    const index = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
    expect(index).not.toContain('modal-sideload-app');
  });
});
