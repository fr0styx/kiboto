import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api, setPrivateFolderHandler } from '../api.js';
import * as toast from '../toast.js';
import { askPrivateFolderPass, privateFolderWords, sendPrivateFolderPass } from '../components/private-folder-pass.js';

const json = (status, body) => ({
  status,
  ok: status >= 200 && status < 300,
  headers: new Headers(),
  json: async () => body,
  clone() {
    return this;
  },
});

const SHUT = { error: 'private_folder_password', owner: 'sam', path: '/mnt/pool/homes/sam', minutes: 15 };

describe("another person's private folder asks an administrator for their password (FM-25a)", () => {
  let open;
  let calls;
  beforeEach(() => {
    open = false;
    calls = [];
    window.fetch = vi.fn(async (url, opts = {}) => {
      calls.push({ url, opts });
      if (url === '/api/auth/private-folder-pass') {
        const ok = JSON.parse(opts.body).current_password === 'right';
        open = ok;
        return ok ? json(200, { status: 'ok' }) : json(403, { error: 'invalid_credentials', detail: 'Wrong.' });
      }
      return open ? json(200, { dirs: [] }) : json(403, { ...SHUT, detail: "This is sam's private folder." });
    });
  });
  afterEach(() => {
    setPrivateFolderHandler(null);
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  it('asks once, opens the folder and sends the request again', async () => {
    const ask = vi.fn(async (info) => sendPrivateFolderPass(info.path, 'right'));
    setPrivateFolderHandler(ask);
    const res = await api.get('/api/browse?path=/mnt/pool/homes/sam');
    expect(res).toEqual({ dirs: [] });
    expect(ask).toHaveBeenCalledWith(expect.objectContaining({ owner: 'sam', minutes: 15 }));
    expect(JSON.parse(calls[1].opts.body)).toEqual({ path: '/mnt/pool/homes/sam', current_password: 'right' });
    expect(calls).toHaveLength(3);
  });

  it('a wrong password or a cancel leaves it shut, said as the server says it', async () => {
    const shown = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    setPrivateFolderHandler(async (info) => sendPrivateFolderPass(info.path, 'wrong'));
    await expect(api.get('/api/browse?path=/mnt/pool/homes/sam')).rejects.toMatchObject({ status: 403 });
    expect(shown).toHaveBeenCalledWith('Wrong.', 'error');
    setPrivateFolderHandler(null);
    await expect(api.get('/api/browse?path=/mnt/pool/homes/sam&x=1')).rejects.toMatchObject({ status: 403 });
    expect(await sendPrivateFolderPass('/x', '')).toBe(false);
  });

  it('the dialog names the person and how long it stays open', async () => {
    expect(privateFolderWords(SHUT).msg).toContain("This is sam's private folder");
    expect(privateFolderWords(SHUT).msg).toContain('15 minutes');
    expect(privateFolderWords({}).title).toBe("'s private folder");
    const prompt = vi.spyOn(toast, 'showPromptToast').mockImplementation((_t, _m, _d, ok) => ok('right'));
    expect(await askPrivateFolderPass(SHUT)).toBe(true);
    expect(prompt.mock.calls[0][5]).toMatchObject({ inputType: 'password' });
    prompt.mockImplementation((_t, _m, _d, _ok, cancel) => cancel());
    expect(await askPrivateFolderPass(SHUT)).toBe(false);
  });
});
