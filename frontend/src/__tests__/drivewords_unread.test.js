// drivewords-1: one verdict on the drives for every page. On a server whose drives smartctl couldn't
// open, the Overview said "2 drives need a look" and "Drive sda shows early warning signs" while
// Storage said "All drives are fine" and the bays "Healthy". The server now names such a drive
// drive_unreadable, and every page says "couldn't read": never "needs a look", never "fine".
import { describe, it, expect, vi, afterEach } from 'vitest';
import { driveCounts } from '../components/management/status-box.js';
import { itemText } from '../components/management/overview.js';
import { drivesTile } from '../components/management/settings-home.js';
import { storageLine, driveIssues } from '../components/management/overview-tiles.js';
import { storageSentence, renderStorageSummary } from '../components/storage-summary.js';
import { healthWord, renderChassisTwin } from '../components/chassis-visualizer.js';
import { api } from '../api.js';

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const OWNER = { username: 'admin', role_id: 'superadmin', scopes: ['*'] };
const unread = (dev) => ({
  id: `drive:${dev}`,
  level: 'warning',
  kind: 'drive_unreadable',
  subject: dev,
  open: 'drives',
});
const warning = (dev) => ({
  id: `drive:${dev}`,
  level: 'warning',
  kind: 'drive_warning',
  subject: dev,
  open: 'drives',
});
// what the throwaway's stats said for the same two drives: their stored "warn"
const STATS = {
  storage: { used: '117 GB', total: '215 GB' },
  disks: [{ health: 'warn' }, { health: 'warn' }, { health: 'ok' }],
};
const TWO_UNREAD = { ok: false, items: [unread('sda'), unread('sdb')], unchecked: [] };

describe('drives Kiboto could not read (drivewords-1)', () => {
  it('counts the server verdict once: needs a look and could not read apart', () => {
    expect(driveCounts(null)).toBeNull();
    expect(driveCounts({ items: [unread('sda'), warning('sdc'), { kind: 'ups_unreadable' }] })).toEqual({
      look: 1,
      unread: 1,
    });
    expect(driveIssues(TWO_UNREAD)).toEqual({ look: 0, unread: 2 });
  });

  it('every place on the Overview and Storage says "couldn\'t read", none says "needs a look" or "fine"', () => {
    const words = [
      itemText(unread('sda')),
      storageLine(STATS, driveCounts(TWO_UNREAD)),
      drivesTile(TWO_UNREAD, STATS, OWNER).big,
      drivesTile(TWO_UNREAD, STATS, OWNER).note,
      storageSentence(TWO_UNREAD)[0],
    ];
    expect(words).toEqual([
      "Kiboto can't read drive sda, so it can't say how it is. Check its cable and power.",
      "117 GB of 215 GB used · Drives Kiboto couldn't read: 2",
      "Drives Kiboto couldn't read: 2",
      "Kiboto can't say how they are. Check their cables and power.",
      "Drives Kiboto couldn't read: 2. It can't say how they are.",
    ]);
    for (const w of words) expect(w).not.toMatch(/need[s]? a look|fine|healthy|early warning/i);
    expect(drivesTile(TWO_UNREAD, STATS, OWNER).warn).toBe(true);
    expect(storageSentence(TWO_UNREAD)[1]).toBe('warn');
    expect(storageSentence({ items: [unread('sda')] })[0]).toBe(
      "Drives Kiboto couldn't read: 1. It can't say how they are."
    );
  });

  it('a drive that was read and warns still needs a look, beside one that could not be read', () => {
    const both = { items: [warning('sdc'), unread('sda')] };
    expect(storageLine(STATS, driveCounts(both))).toBe(
      "117 GB of 215 GB used · 1 drive needs a look · Drives Kiboto couldn't read: 1"
    );
    expect(drivesTile(both, STATS, OWNER).big).toBe('1 drive needs a look');
    expect(storageSentence(both)).toEqual(['1 thing on your drives needs a look', 'warn']);
  });

  it('Storage lists the unread drive with its own words under the sentence', async () => {
    document.body.innerHTML = '<section id="storage-summary" hidden></section>';
    vi.spyOn(api, 'get').mockImplementation(async (url) => (url === '/api/chassis/config' ? { bays: [] } : TWO_UNREAD));
    await renderStorageSummary();
    const box = /** @type {HTMLElement} */ (document.getElementById('storage-summary'));
    expect(box.querySelector('.storage-sum-line strong')?.textContent).toBe(
      "Drives Kiboto couldn't read: 2. It can't say how they are."
    );
    expect([...box.querySelectorAll('.storage-sum-item span')].map((s) => s.textContent)).toEqual([
      itemText(unread('sda')),
      itemText(unread('sdb')),
    ]);
  });

  it('a bay whose drive could not be read says "Can\'t read", not "Healthy" or "Needs a look"', () => {
    expect(healthWord('warn', false, false)).toBe("Can't read");
    expect(healthWord('warn', true, false)).toBe('Asleep');
    expect(healthWord('warn')).toBe('Needs a look');
    const box = document.createElement('div');
    document.body.append(box);
    const disk = (dev, extra = {}) => ({ dev, model: 'Drive model', health: 'warn', temp: null, ...extra });
    renderChassisTwin(box, [], {
      chassisConfig: {
        profile: 'tower_desktop',
        total_bays: 3,
        bays: [
          { slot_index: 0, is_populated: true, disk: disk('sda', { readable: false }) },
          {
            slot_index: 1,
            is_populated: true,
            disk: disk('sdb', { readable: false, verdict: 'now', verdict_label_key: 'now_replace' }),
          },
          { slot_index: 2, is_populated: true, disk: disk('sdc') },
        ],
        nvme_slots: [],
      },
    });
    const tags = [...box.querySelectorAll('.bay-health-tag')].map((e) => e.textContent);
    expect(tags[0]).toBe("Can't read");
    expect(tags[1]).not.toBe("Can't read"); // a failing verdict from an earlier read still speaks
    expect(tags[2]).toBe('Needs a look');
  });
});
