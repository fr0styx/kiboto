// An administrator's password given for someone else's app change reads as a sentence in Activity,
// with the address it came from.
import { describe, it, expect } from 'vitest';
import { entryRow, entrySentence } from '../components/activity-rows.js';

const row = {
  key: 's:9',
  source: 'security',
  kind: 'docker.admin_password_for',
  person: 'sam',
  address: '192.0.2.7',
  category: 'apps',
  result: 'ok',
  details: { admin: 'den' },
  ts: 1764950400,
};

describe('Activity: an administrator password for an app change', () => {
  it('is a sentence, not the event name; an administrator finds the address under Technical details', () => {
    expect(entrySentence(row).text).toBe("sam gave an administrator's password for an app change");
    const li = entryRow(row, { admin: true });
    expect(li.querySelector('.actlog-what')?.textContent).not.toContain('docker.admin_password_for');
    expect(li.querySelector('.actlog-sub')?.textContent).toContain('from outside the home');
    expect(li.querySelector('.actlog-sub')?.textContent).not.toContain('192.0.2.7');
    expect(li.querySelector('.actlog-json')?.textContent).toContain('192.0.2.7');
  });
});
