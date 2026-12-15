import { describe, it, expect } from 'vitest';
import { jobRowHtml, jobDetail } from '../components/jobs-centre.js';
import { ALL_TRANSLATIONS as all } from '../locales/all.js';

// D3: the duplicate search File Explorer's Free up space starts is a job with a name and a detail line
describe('the duplicate search in Jobs', () => {
  const job = {
    id: 'job:d1',
    kind: 'dup_files',
    status: 'running',
    percent: 40,
    title: 'x',
    title_id: 'jobs.dup_files',
    detail_id: 'jobs.dup_files_detail',
    detail_params: { files: 1200, read_bytes: 3 * 1024 * 1024 },
    can_cancel: true,
  };

  it('names its kind and says how far it is', () => {
    const html = jobRowHtml(job, true);
    expect(html).toContain('Duplicate files');
    expect(html).not.toContain('>dup_files<');
    expect(html).toContain('Looking for duplicate files');
    expect(jobDetail(job)).toMatch(/^1,200 files, 3(\.0)? MB read$/); // the reader's number format (A11-UX-5)
  });

  it('has its words in all five languages', () => {
    for (const [lang, strings] of Object.entries(all)) {
      for (const k of ['jobs.kind_dup_files', 'jobs.dup_files', 'jobs.dup_files_detail'])
        expect(strings[k], `${lang} ${k}`).toBeTruthy();
    }
  });
});
