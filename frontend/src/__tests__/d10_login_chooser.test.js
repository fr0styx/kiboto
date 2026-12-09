// Security: the people on the sign-in page (D10), off by default, could only be turned on in a file.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { renderLoginChooser } from '../components/management/login-chooser.js';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn() }));

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('people on the sign-in page', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(showToast).mockClear();
    document.body.innerHTML = '';
  });

  it('sits under the internet checks, off, saying who would see the names', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div><div id="sec-outside-checks"></div><p id="after"></p>';
    vi.spyOn(api, 'get').mockResolvedValue({ on: false });
    expect(await renderLoginChooser()).toBe(true);
    const box = document.getElementById('sec-login-chooser');
    expect(box.previousElementSibling.id).toBe('sec-outside-checks');
    const input = box.querySelector('input[role="switch"]');
    expect(input.checked).toBe(false);
    expect(box.textContent).toContain('Show the people on the sign-in page');
    expect(box.textContent).toContain('Anyone who can open the sign-in page sees every name');
    expect(api.get).toHaveBeenCalledWith('/api/security/login-chooser');
  });

  it('saves a change and says so; a refused change goes back', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div>';
    vi.spyOn(api, 'get').mockResolvedValue({ on: false });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ on: true });
    await renderLoginChooser();
    const input = document.querySelector('#sec-login-chooser input');
    input.checked = true;
    input.dispatchEvent(new Event('change'));
    await flush();
    expect(put).toHaveBeenCalledWith('/api/security/login-chooser', { on: true });
    expect(showToast).toHaveBeenCalledWith('The sign-in page shows the people now.', 'success');
    put.mockRejectedValueOnce(new Error('no'));
    input.checked = false;
    input.dispatchEvent(new Event('change'));
    await flush();
    expect(input.checked).toBe(true);
    expect(vi.mocked(showToast).mock.calls.at(-1)[1]).toBe('error');
  });

  it('says calmly that someone may not see it, instead of hiding (setui-c)', async () => {
    document.body.innerHTML = '<div id="sec-advisor-card"></div>';
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('Forbidden'), { status: 403 }));
    expect(await renderLoginChooser()).toBe(false);
    const box = document.getElementById('sec-login-chooser');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('Only an administrator can see and change this.');
  });
});
