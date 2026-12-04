import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), delete: vi.fn() }, auth: {} }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showDangerConfirm: vi.fn() }));
const { appsStepHtml } = await import('../components/restore-box-apps.js');
const { skippedSaid } = await import('../components/app-backup-said.js');

const LISTING = { found: true, apps: [{ name: 'wiki', in_version: true, here: true }] };
const text = (markup) => {
  const div = document.createElement('div');
  div.innerHTML = String(markup);
  return div.textContent;
};

describe('rv4: apps', () => {
  it('a restore that Kiboto restarted in the middle of says so, and offers to start the apps again', () => {
    const cut = text(appsStepHtml(LISTING, { state: 'apps_pending', interrupted_at: 1700000000 }));
    expect(cut).toContain('Kiboto restarted while the apps were starting');
    expect(text(appsStepHtml(LISTING, { state: 'apps_pending' }))).not.toContain('Kiboto restarted');
  });

  it('a shared folder the guard leaves as it is is named with its reason', () => {
    const said = skippedSaid({ skipped: [{ source: '/mnt/pool/media', reason: 'kept_as_is' }] });
    expect(said).toContain('/mnt/pool/media (a shared folder, left as it is)');
  });
});
