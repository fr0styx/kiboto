// The Copy button tab in the house style (frontcv-c): a card for the card slot with Scan / Copy now /
// Eject, a card for how copies are made, and Recent copies as a list that fits a window or a phone.
// The same controls (ids) as before: only the layout and the words changed.
import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'fs';
import path from 'path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));
const { api } = await import('../api.js');
const { copyRunRow, fetchAndRenderCopyHistory } = await import('../components/management/network.js');
const { setLanguage } = await import('../i18n.js');

const DRAWER = fs.readFileSync(path.resolve(__dirname, '../windows/drawer.html'), 'utf8');
const MW = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
const tab = () => {
  const box = document.createElement('div');
  box.innerHTML = DRAWER.slice(DRAWER.indexOf('<div id="tab-buttons"'));
  return /** @type {HTMLElement} */ (box.querySelector('#tab-buttons'));
};
const RUN = {
  ts: 1767225600,
  source: 'sd',
  dest: '/mnt/user/photos/Ingesting',
  files_count: 39,
  total_bytes: 240.5 * 1024 * 1024,
  duration_sec: 3.6,
  status: 'success',
  checksum_verified: true,
};

afterEach(async () => {
  vi.clearAllMocks();
  await setLanguage('en');
});

describe('the Copy button tab', () => {
  it('has a card for the slot and one for the settings, with every control it had', () => {
    const t = tab();
    const cards = [...t.querySelectorAll('.cpb-card')];
    expect(cards.map((c) => c.querySelector('.cpb-title')?.textContent)).toEqual(['Copy button', 'Settings']);
    const [slot, set] = cards;
    for (const id of [
      'btn-copy-toggle',
      'btn-copy-src',
      'media-slot-info-badge',
      'btn-media-rescan',
      'btn-media-copy-now',
      'btn-media-eject',
    ])
      expect(slot.querySelector(`#${id}`), id).not.toBeNull();
    for (const id of [
      'btn-copy-dst',
      'btn-browse-dst',
      'btn-copy-exif',
      'btn-copy-auto-ingest',
      'btn-copy-require-confirm',
      'btn-copy-collision',
      'btn-copy-overwrite-warn',
    ])
      expect(set.querySelector(`#${id}`), id).not.toBeNull();
    // the switch sits on the right of its title, outside what rests while copying is off
    expect(slot.querySelector('.cpb-head #btn-copy-toggle')).not.toBeNull();
    expect(slot.querySelector('[data-copy-options] #btn-media-copy-now')).not.toBeNull();
    expect(set.querySelector('#btn-copy-options[data-copy-options] #btn-copy-exif')).not.toBeNull();
    // label + short hint, switch on the right
    for (const row of set.querySelectorAll('.cpb-tr')) {
      expect(row.lastElementChild?.classList.contains('switch')).toBe(true);
      expect(row.querySelector('.cpb-label')?.textContent).toBeTruthy();
      expect(row.querySelector('.cpb-hint')?.textContent).toBeTruthy();
    }
    // no card-order lock, drag handles or fold buttons, and plain words
    expect(t.querySelector('#btn-cards-lock-btn, .drag-handle, .btn-minimize')).toBeNull();
    expect(t.textContent).not.toMatch(/Chassis hardware bindings|YYYY|COPY button/);
  });

  it('lists Recent copies instead of a table', () => {
    const pane = document.createElement('div');
    pane.innerHTML = MW.slice(MW.indexOf('<div id="mgmt-pane-copy"'));
    expect(pane.querySelector('#mgmt-pane-copy table')).toBeNull();
    expect(pane.querySelector('#mgmt-pane-copy #copy-history-list')).not.toBeNull();
    expect(pane.querySelector('#mgmt-pane-copy #btn-refresh-copy-history')).not.toBeNull();
    expect(pane.querySelector('#copy-history-title')?.textContent).toBe('Recent copies');
  });
});

describe('Recent copies', () => {
  it('says when, how much, where to and how it ended, with the checksum note', () => {
    const li = document.createElement('ul');
    li.innerHTML = String(copyRunRow(RUN));
    const text = li.textContent?.replace(/\s+/g, ' ') || '';
    expect(text).toContain('39 files · 240.5 MB · 3.6 s · SD → Ingesting');
    expect(li.querySelector('.cpb-run-state')?.textContent).toBe('Done');
    expect(li.querySelector('.cpb-run-state')?.getAttribute('data-tone')).toBe('ok');
    expect(li.querySelector('.cpb-run-check')?.textContent).toBe('✓ Checked (SHA-256)');
    expect(li.querySelector('[title]')?.getAttribute('title')).toBe('/mnt/user/photos/Ingesting');
  });

  it('a copy not checked, a cancelled and a failed one', () => {
    const row = (/** @type {any} */ over) => {
      const ul = document.createElement('ul');
      ul.innerHTML = String(copyRunRow({ ...RUN, ...over }));
      return ul;
    };
    expect(row({ checksum_verified: false }).querySelector('.cpb-run-check')?.textContent).toBe('Not checked');
    const stopped = row({ status: 'aborted', checksum_verified: false, duration_sec: 0, dest: '' });
    expect(stopped.querySelector('.cpb-run-state')?.textContent).toBe('Cancelled');
    expect(stopped.querySelector('.cpb-run-check')).toBeNull();
    expect(stopped.textContent).toContain('-- · SD → /');
    const failed = row({ status: 'error', checksum_verified: false, files_count: 1, source: undefined });
    expect(failed.querySelector('.cpb-run-state')?.getAttribute('data-tone')).toBe('crit');
    expect(failed.textContent).toContain('1 file ·');
  });

  it('fills the list, newest first as the server sends them, and escapes what it shows', async () => {
    document.body.innerHTML = '<ul id="copy-history-list"></ul>';
    api.get.mockResolvedValue([RUN, { ...RUN, dest: '/mnt/user/<b>x', status: 'error' }]);
    await fetchAndRenderCopyHistory();
    const items = document.querySelectorAll('#copy-history-list .cpb-run');
    expect(items).toHaveLength(2);
    expect(document.querySelector('#copy-history-list b')).toBeNull();
    expect(items[1].textContent).toContain('→ <b>x');
    await setLanguage('de');
    api.get.mockResolvedValue([]);
    await fetchAndRenderCopyHistory();
    expect(document.getElementById('copy-history-list')?.textContent).toBe('Noch keine Kartenkopien.');
    document.body.innerHTML = '';
    await fetchAndRenderCopyHistory(); // nothing to fill: nothing asked
  });
});
