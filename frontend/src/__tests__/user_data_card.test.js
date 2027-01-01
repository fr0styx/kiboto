import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { installMyData, installUserDataFor, userDataHtml } = await import('../components/management/user-data.js');

const flush = () => new Promise((r) => setTimeout(r, 0));
const LEA = { id: 'u-lea', username: 'lea', display_name: 'Lea' };

describe('Your data', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div id="sec-ldap-card"></div><div id="modal-edit-user"><form></form></div>';
    vi.clearAllMocks();
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:x');
    globalThis.URL.revokeObjectURL = vi.fn();
  });

  it('uses the existing My data heading without adding a second card', async () => {
    document.body.innerHTML = '<section><h4>My data</h4><div id="account-data-mount"></div></section>';
    api.get.mockResolvedValue(LEA);
    await installMyData(document);
    expect(document.querySelector('#account-data-mount .kb-card')).toBeNull();
    expect(document.querySelectorAll('#account-data-mount [data-udata]')).toHaveLength(2);
  });

  it('shows your own card in Security and downloads your data', async () => {
    api.get.mockImplementation(async (url) =>
      url === '/api/auth/me' ? { id: 'u-me', username: 'me' } : { format: 1 }
    );
    await installMyData(document);
    const card = document.getElementById('user-data-card');
    expect(card.textContent).toContain('Download what Kiboto keeps about you');
    expect(card.querySelector('.kb-title')?.textContent).toContain('Your data');
    card.querySelector('[data-udata="export"]').click();
    await flush();
    expect(api.get).toHaveBeenCalledWith('/api/users/u-me/export');
    expect(URL.createObjectURL).toHaveBeenCalled();
  });

  it("lets an administrator erase a kid's chats, log and search data", async () => {
    api.post.mockResolvedValue({ status: 'ok' });
    installUserDataFor(document.getElementById('modal-edit-user'), LEA);
    const card = document.getElementById('user-data-card-edit');
    expect(card.textContent).toContain('Lea');
    card.querySelector('[data-udata="erase"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/users/u-lea/erase-data', { parts: ['chats', 'ai_log', 'index'] });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('erased'), 'success');
  });

  it("puts someone else's data inside their page's section, under its heading and with no title of its own", () => {
    document.body.innerHTML =
      '<section class="pp-section"><h4 class="pp-h" id="pp-data-h">Their data</h4><div data-pp-data-anchor></div></section>';
    const anchor = document.querySelector('[data-pp-data-anchor]');
    installUserDataFor(anchor, LEA);
    const card = anchor.querySelector('#user-data-card-edit');
    expect(card).toBeTruthy();
    expect(card.parentElement).toBe(anchor);
    expect(card.textContent).not.toContain('Your data');
    expect(card.querySelector('.kb-card')).toBeNull();
    expect(card.querySelector('p.pp-line').textContent).toContain('Lea');
    expect(card.querySelectorAll('.pp-actions [data-udata]')).toHaveLength(2);
    installUserDataFor(anchor, LEA); // drawn again in place, never twice
    expect(document.querySelectorAll('#user-data-card-edit')).toHaveLength(1);
  });

  it('says nothing when the confirmation was cancelled', async () => {
    api.post.mockRejectedValue(Object.assign(new Error('Cancelled'), { error: 'cancelled' }));
    installUserDataFor(document.getElementById('modal-edit-user'), LEA);
    document.querySelector('[data-udata="erase"]').click();
    await flush();
    expect(showToast).not.toHaveBeenCalled();
  });

  it('reports a failed download and escapes names', async () => {
    api.get.mockRejectedValue(new Error('offline'));
    installUserDataFor(document.getElementById('modal-edit-user'), LEA);
    document.querySelector('[data-udata="export"]').click();
    await flush();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('offline'), 'error');
    expect(String(userDataHtml({ username: '<i>x</i>' }, false))).not.toContain('<i>x</i>');
  });

  it('stays away when nobody is signed in', async () => {
    api.get.mockRejectedValue(new Error('401'));
    await installMyData(document);
    expect(document.getElementById('user-data-card')).toBeNull();
  });
});
