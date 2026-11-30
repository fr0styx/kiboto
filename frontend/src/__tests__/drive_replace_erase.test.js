import { describe, it, expect, vi, beforeEach } from 'vitest';

const api = { get: vi.fn(), post: vi.fn() };
vi.mock('../api.js', () => ({ api }));

const USED = [
  {
    dev: 'sdb',
    path: '/dev/sdb',
    size_bytes: 4e12,
    serial: 'OLDNAS',
    model: 'WD Red',
    holds: ['ext4'],
    confirm: 'OLDNAS',
  },
];

describe('Replace a drive: erasing a used drive first', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    api.post.mockReset();
  });

  it('lists the used drives with what they hold, and nothing when there are none', async () => {
    const { usedHtml } = await import('../components/drive-replace.js');
    expect(String(usedHtml([]))).toBe('');
    const out = String(usedHtml(USED));
    expect(out).toContain('WD Red OLDNAS');
    expect(out).toContain('holds ext4');
    expect(out).toContain('Type OLDNAS to erase this drive');
  });

  it('erases only after the exact serial is typed, then reads the plan again', async () => {
    const { usedHtml, wireErase } = await import('../components/drive-replace.js');
    const dlg = document.createElement('div');
    dlg.innerHTML = `${usedHtml(USED)}<p id="dr-error" hidden></p>`;
    document.body.append(dlg);
    const again = vi.fn();
    wireErase(dlg, again);
    const box = /** @type {HTMLElement} */ (dlg.querySelector('[data-dr-erase-box]'));
    expect(box.hidden).toBe(true);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-dr-erase-open]')).click();
    expect(box.hidden).toBe(false);
    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-dr-erase-input]'));
    const go = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-dr-erase-go]'));
    input.value = 'oldnas';
    input.dispatchEvent(new Event('input'));
    expect(go.disabled).toBe(true);
    input.value = 'OLDNAS';
    input.dispatchEvent(new Event('input'));
    expect(go.disabled).toBe(false);
    api.post.mockResolvedValueOnce({ erased: true });
    go.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.post).toHaveBeenCalledWith('/api/storage/drives/erase', { path: '/dev/sdb', confirm: 'OLDNAS' });
    expect(again).toHaveBeenCalled();
  });

  it('says why when the erase is refused, and lets the person try again', async () => {
    const { usedHtml, wireErase } = await import('../components/drive-replace.js');
    const dlg = document.createElement('div');
    dlg.innerHTML = `${usedHtml(USED)}<p id="dr-error" hidden></p>`;
    wireErase(dlg, vi.fn());
    const input = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-dr-erase-input]'));
    input.value = 'OLDNAS';
    input.dispatchEvent(new Event('input'));
    api.post.mockRejectedValueOnce(new Error('That drive is in use'));
    const go = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-dr-erase-go]'));
    go.click();
    await new Promise((r) => setTimeout(r, 0));
    const err = /** @type {HTMLElement} */ (dlg.querySelector('#dr-error'));
    expect(err.hidden).toBe(false);
    expect(err.textContent).toContain('in use');
    expect(go.disabled).toBe(false);
    api.post.mockRejectedValueOnce({ error: 'cancelled' });
    go.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(go.disabled).toBe(false);
  });
});
