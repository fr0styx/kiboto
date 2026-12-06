// An app update's copy says how far it is in bytes, in the reader's number format, and names a
// running parity check after the line (6 Dec).
import { describe, it, expect, afterEach } from 'vitest';
import { jobDetail } from '../components/jobs-centre.js';
import { setLanguage } from '../i18n.js';

const GB = 1024 ** 3;
const copy = (extra = {}) => ({
  detail: 'Keeping a copy of sonarr, dozzle: 1.2 GB of 6.5 GB',
  detail_id: 'jobs.d.app_copy_of',
  detail_params: {
    names: 'sonarr, dozzle',
    done: '1.2 GB',
    done_bytes: 1.2 * GB,
    total: '6.5 GB',
    total_bytes: 6.5 * GB,
    ...extra,
  },
});

describe('the copy before an update', () => {
  afterEach(async () => {
    await setLanguage('en');
  });

  it('says bytes written of the total', () => {
    expect(jobDetail(copy())).toBe('Keeping a copy of sonarr, dozzle: 1.2 GB of 6.5 GB');
  });

  it('formats the bytes in the reader’s language', async () => {
    await setLanguage('de');
    expect(jobDetail(copy())).toBe('Kopie von sonarr, dozzle wird angelegt: 1,2 GB von 6,5 GB');
  });

  it('adds the storage note after the line', async () => {
    const slow = { slow_id: 'jobs.d.slow_parity', slow: 'A parity check is running, so this takes longer.' };
    expect(jobDetail(copy(slow))).toBe(
      'Keeping a copy of sonarr, dozzle: 1.2 GB of 6.5 GB A parity check is running, so this takes longer.'
    );
    await setLanguage('zh');
    expect(
      jobDetail({ detail: 'Updating web', detail_id: 'jobs.d.app_updating', detail_params: { name: 'web', ...slow } })
    ).toBe('正在更新 web 正在进行奇偶校验，所以需要更长时间。');
  });

  it('a newer server’s note falls back to its English', () => {
    const line = jobDetail({
      detail: 'x',
      detail_id: 'jobs.d.app_checking',
      detail_params: { slow_id: 'jobs.d.slow_new', slow: 'Busy.' },
    });
    expect(line).toBe('Checking that it runs Busy.');
  });
});
