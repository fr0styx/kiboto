// E7: the sideload path (an app from a link, a store template converted and marked untested) had no
// way in from the page. Since appcv-f "Add your own app" › From a link fetches the link's Compose file
// (a template comes back as one) into the Compose tab for review, then Check / Add and start as for a
// pasted file; nothing joins the catalog. Apps added from a link before can still be removed.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import fs from 'fs';
import path from 'path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
const { api } = await import('../api.js');
const { fetchLink, openAddOwnApp } = await import('../components/add-own-app.js');
const { catalogCardHtml } = await import('../components/catalog-view.js');
const { appPageHtml } = await import('../components/apps-page.js');

const FILE = 'services:\n  web:\n    image: nginx:1.27\n';

describe('an app from a link (E7, appcv-f)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it("fetches the link's Compose file for review; nothing joins the catalog", async () => {
    api.post.mockResolvedValue({ compose: FILE, name: 'web', kind: 'compose', warnings: [] });
    expect(await fetchLink(' https://example.org/compose.yml ')).toEqual({
      compose: FILE,
      name: 'web',
      why: 'Done. Check the Compose file, then add the app.',
    });
    expect(api.post).toHaveBeenCalledWith('/api/docker/convert/link', { url: 'https://example.org/compose.yml' });
    expect(api.post).not.toHaveBeenCalledWith('/api/docker/catalog/sideload', expect.anything());
    api.post.mockResolvedValue({ compose: FILE, name: 'Not A Name!', warnings: ['Runs privileged'] });
    expect(await fetchLink('https://example.org/t.xml')).toEqual({
      compose: FILE,
      name: '',
      why: 'Check these before adding it: Runs privileged',
    });
  });

  it('says why when the link is not one, or the server refuses it', async () => {
    expect((await fetchLink('ftp://x')).why).toBe('Paste an address that starts with https://.');
    expect(api.post).not.toHaveBeenCalled();
    api.post.mockRejectedValue(new Error('Could not download the file (HTTP 404)'));
    expect(await fetchLink('https://example.org/x')).toEqual({
      compose: '',
      name: '',
      why: 'Could not download the file (HTTP 404)',
    });
  });

  it('puts the file in the Compose tab of the sheet, named, to be checked like a pasted one', async () => {
    api.post.mockResolvedValue({ compose: FILE, name: 'web', kind: 'compose', warnings: [] });
    const dlg = openAddOwnApp();
    /** @type {HTMLElement} */ (dlg.querySelector('#oa-way-link')).click();
    expect(/** @type {HTMLElement} */ (dlg.querySelector('#oa-pane-link')).hidden).toBe(false);
    /** @type {HTMLInputElement} */ (dlg.querySelector('#own-app-url')).value = 'https://example.org/compose.yml';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).click();
    await vi.waitFor(() =>
      expect(/** @type {HTMLTextAreaElement} */ (dlg.querySelector('#own-app-compose')).value).toBe(FILE)
    );
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('#own-app-name')).value).toBe('web');
    expect(/** @type {HTMLElement} */ (dlg.querySelector('#oa-pane-compose')).hidden).toBe(false);
    expect(dlg.querySelector('#own-app-go')?.textContent).toBe('Check'); // nothing runs before Check and Add
    expect(document.getElementById('own-app-dialog')).not.toBeNull();
  });

  it('a failed link leaves the dialog open with the reason', async () => {
    api.post.mockRejectedValue(new Error('Not a template Kiboto can turn into an app'));
    const dlg = openAddOwnApp();
    /** @type {HTMLInputElement} */ (dlg.querySelector('#own-app-url')).value = 'https://example.org/x';
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).click();
    await vi.waitFor(() =>
      expect(dlg.querySelector('#own-app-msg')?.textContent).toBe('Not a template Kiboto can turn into an app')
    );
    expect(/** @type {HTMLButtonElement} */ (dlg.querySelector('#own-app-fetch')).disabled).toBe(false);
    expect(/** @type {HTMLTextAreaElement} */ (dlg.querySelector('#own-app-compose')).value).toBe('');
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
