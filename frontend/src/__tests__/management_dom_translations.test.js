import { describe, it, expect, vi } from 'vitest';

const translated = [];
vi.mock('../i18n.js', async (orig) => ({
  ...(await orig()),
  applyTranslations: (root) => translated.push(root),
}));

describe('Mission Control shell translations', () => {
  it('translates every dialog the shell brings, not only the window', async () => {
    document.body.innerHTML = '<div id="management-window-slot"></div><div id="drawer-slot"></div>';
    const { ensureManagementDom } = await import('../management-dom.js');
    await ensureManagementDom();
    const covered = (id) => {
      const el = document.getElementById(id);
      return !!el && translated.some((root) => root && root !== document && root.contains && root.contains(el));
    };
    for (const id of [
      'management-modal-overlay',
      'modal-https-guide-overlay',
      'modal-create-storage-pool',
      'modal-wg-qr',
    ])
      expect(covered(id), id).toBe(true);
    expect(document.getElementById('management-window-slot')).toBeNull();
  });
});
