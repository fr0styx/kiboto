import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { loadTexts, setLanguage } from '../i18n.js';
import { renderVerdict } from '../components/backup-verdict.js';
import { renderProtectionJobs } from '../components/management/protection.js';

afterEach(async () => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  await setLanguage('en', { remember: false });
});

it('shows a replication-only setup, including a localized failure and the prior copy time', async () => {
  await loadTexts('settings');
  await setLanguage('de', { remember: false });
  const job = {
    kind: 'replication',
    name: 'Fotos',
    status: 'failed',
    why: 'its last run failed',
    last_ok: Date.now() / 1000 - 3600,
  };
  vi.spyOn(api, 'get').mockResolvedValue({ jobs: [job] });
  const card = document.createElement('section');
  await renderProtectionJobs(card);
  expect(card.querySelector('.prot-empty-card')).toBeNull();
  expect(card.querySelector('.prot-kind')?.textContent).toBe('Replikation');
  expect(card.querySelector('.prot-status')?.textContent).toBe('Fehlgeschlagen');
  expect(card.querySelector('.prot-why')?.textContent).toContain('letzte Sicherung ist fehlgeschlagen');
  expect(card.querySelector('.prot-when')?.textContent).not.toBe('—');
  expect(card.textContent).not.toContain(job.why);
  job.status = 'ok';
  job.why = '';
  await renderProtectionJobs(card);
  expect(card.querySelector('.prot-state')?.getAttribute('data-tone')).toBe('ok');
  expect(card.querySelector('.prot-why')).toBeNull();
});

it.each(['failed', 'late'])('opens the replication card for a %s replica', async (kind) => {
  const open = vi.fn();
  vi.stubGlobal('openManagementSection', open);
  vi.spyOn(api, 'get').mockResolvedValue({
    level: kind === 'failed' ? 'failed' : 'look',
    issues: [{ engine: 'replication', kind, name: 'Photos', id: 'r1' }],
  });
  const mount = document.createElement('section');
  await renderVerdict(mount);
  mount.querySelector('button').click();
  expect(open).toHaveBeenCalledWith('mgmt-sec-system-group', 'bk-replication');
});
