// System › Start from before an update: the copies and what one brings back are on the page itself, not in
// a dialog behind its only button.
import { beforeEach, describe, expect, it, vi } from 'vitest';

const get = vi.hoisted(() => vi.fn());
vi.mock('../api.js', () => ({ api: { get, post: vi.fn(), delete: vi.fn() } }));
const { renderBootCopies } = await import('../components/management/boot-copies.js');

const $ = (id) => /** @type {HTMLElement} */ (document.getElementById(id));

describe('Start from before an update, on its page', () => {
  const env = { root_fs: 'btrfs', supports_boot_envs: true, menu_entries: true, snapshots: [] };
  beforeEach(() => {
    get.mockReset();
    document.body.innerHTML = '<div id="machine-boot-mount" hidden></div>';
  });

  it('shows the copies and what a copy brings back, with no button before them', async () => {
    get.mockResolvedValue({ ...env, snapshots: [{ name: 'c', kind: 'kiboto', before: '2.1.6', made_at: 1 }] });
    await renderBootCopies();
    const page = $('machine-boot-mount');
    expect(page.hidden).toBe(false);
    expect(document.querySelector('dialog')).toBeNull();
    expect(page.textContent).toContain('Before Kiboto 2.1.6');
    expect(page.textContent).toContain('What changes, what stays');
    expect($('hbe-nostart').textContent).toContain('before the last update” in the boot menu');
    // the two promises of the design that are not built
    expect(page.textContent).not.toMatch(/by itself|Save one now/i);
  });

  it('names the boot menu only where it lists the copies, and says a failure in words', async () => {
    get.mockResolvedValue({ ...env, menu_entries: false });
    await renderBootCopies();
    expect($('hbe-nostart')).toBeNull();
    get.mockResolvedValue({ root_fs: 'ext4', supports_boot_envs: false });
    await renderBootCopies();
    expect($('machine-boot-mount').textContent).not.toContain('What changes');
    get.mockRejectedValue(new Error('no answer'));
    await renderBootCopies();
    expect($('machine-boot-mount').querySelector('[role="alert"]')?.textContent).toContain('no answer');
  });

  it('is read again after a failure and on Refresh, with the focus kept', async () => {
    const copy = (n) => ({ name: `c${n}`, kind: 'apt', made_at: n });
    get.mockRejectedValueOnce(new Error('no answer'));
    await renderBootCopies();
    const again = /** @type {HTMLElement} */ ($('machine-boot-mount').querySelector('[data-try-again]'));
    expect(again?.textContent).toBe('Try again');
    get.mockResolvedValueOnce({ ...env, snapshots: [copy(1)] });
    again.click();
    await vi.waitFor(() => expect(document.querySelectorAll('.hbe-copy')).toHaveLength(1));
    expect(document.querySelector('[role="alert"]')).toBeNull();
    expect(document.activeElement).toBe($('hbe-refresh'));
    get.mockResolvedValueOnce({ ...env, snapshots: [copy(2), copy(1)] });
    $('hbe-refresh').click();
    await vi.waitFor(() => expect(document.querySelectorAll('.hbe-copy')).toHaveLength(2));
    expect(document.activeElement).toBe($('hbe-refresh'));
  });

  it('is one card with a line between two copies, each date under its name', async () => {
    get.mockResolvedValue({
      ...env,
      snapshots: [
        { name: 'a', kind: 'kiboto', before: '2.1.6', made_at: 2 },
        { name: 'b', kind: 'apt', made_at: 1 },
      ],
    });
    await renderBootCopies();
    const lists = document.querySelectorAll('ul.sth-box.sth-pools');
    expect(lists).toHaveLength(1);
    expect([...lists[0].children].map((c) => c.className)).toEqual(['hbe-copy', 'hbe-copy']);
    expect(document.querySelector('.hbe-copy-name > strong')?.textContent).toBe('Before Kiboto 2.1.6');
    expect(document.querySelector('.hbe-copy-name > strong + span')?.textContent).toMatch(/1970/);
  });
});
