// A drive alert that asks for a new drive opens Drive Health on that drive with its replacement
// guide; the guide's last step watches for the new drive and shows its identity and health, read
// once and never from a sleeping drive.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { eventPlace } from '../event-view.js';
import { arrivalSaid, bodyHtml, openReplaceGuide } from '../components/drive-replace-guide.js';

const GUIDE = {
  dev: 'sda',
  serial: 'OLD1',
  model: 'Tired 8T',
  size_bytes: 8e9,
  verdict: 'now',
  bay: { kind: 'bay', slot: 3, label: '', mapped: true },
  pool: { id: 'tank', name: 'tank' },
  replaceable: true,
  managed: true,
  redundancy: { key: 'one_left', can_lose: 1 },
  spares: [],
  used_drives: 0,
  progress: { running: false, percent: null },
  checked_at: 1796256000.5,
};
const NEW = { dev: 'sdf', serial: 'NEW9', model: 'Fresh 8T', size_bytes: 8e9 };

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  document.body.innerHTML = '';
  delete window.openDriveReplace;
});

describe('the alert opens the replacement guide', () => {
  it('an entry for a drive to replace opens Drive Health on it with the guide over it', () => {
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    window.openDriveReplace = vi.fn();
    const place = eventPlace({ link: 'drives', details: { guide: 'sdb', params: { dev: 'sdb' } } });
    expect(place.label).toBe('Open the replacement guide');
    expect(place.name).toBe('Drive Health');
    place.open();
    expect(emit).toHaveBeenCalledWith('modal:smart:open', 'sdb');
    expect(window.openDriveReplace).toHaveBeenCalledWith('sdb');
  });

  it('other drive entries still open Drive Health itself', () => {
    expect(eventPlace({ link: 'drives', details: { params: { dev: 'sdb' } } }).label).toBe('Open Drive Health');
    expect(eventPlace({ link: 'drives', details: '{"guide": "sdb"}' }).label).toBe('Open Drive Health');
  });
});

describe('the last step checks the new drive by itself', () => {
  it('says what it found, or why a drive was not read', () => {
    expect(arrivalSaid({ ...NEW, health: { label_key: 'ok', score: 98.2 } })).toBe(
      'New drive found: Fresh 8T · NEW9, 8 GB. Drive Health: Healthy (98/100).'
    );
    expect(arrivalSaid({ ...NEW, health: { label_key: 'watch', score: null } })).toBe(
      'New drive found: Fresh 8T · NEW9, 8 GB. Drive Health: Keep an eye on it.'
    );
    expect(arrivalSaid({ ...NEW, asleep: true, health: null })).toContain('It is asleep, so it was not read');
    expect(arrivalSaid({ dev: 'sdf', size_bytes: 8e9, health: null })).toBe(
      'New drive found: sdf, 8 GB. Its health could not be read yet.'
    );
    const waiting = String(bodyHtml(GUIDE));
    expect(waiting).toContain('Waiting for the new drive');
    expect(waiting).not.toContain('Run a short self-test');
    expect(String(bodyHtml(GUIDE, [{ ...NEW, health: { label_key: 'ok', score: 99 } }]))).toContain('rg-arrived');
  });

  it('watches for the new drive, also after the old one is taken out, until it is read', async () => {
    vi.useFakeTimers();
    let gone = false;
    let arrived = [];
    const get = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url.includes('/replace-guide')) {
        if (gone) throw Object.assign(new Error('That drive is not there.'), { status: 404 });
        return GUIDE;
      }
      if (url.startsWith('/api/drives/arrivals')) return { drives: arrived };
      throw new Error(url);
    });
    const dlg = await openReplaceGuide('sda');
    expect(dlg.textContent).toContain('Waiting for the new drive');
    gone = true;
    await vi.advanceTimersByTimeAsync(15000);
    expect(get).toHaveBeenCalledWith('/api/drives/arrivals?since=1796256000.5');
    arrived = [{ ...NEW, asleep: true, health: null }];
    await vi.advanceTimersByTimeAsync(15000);
    expect(dlg.textContent).toContain('It is asleep');
    arrived = [{ ...NEW, asleep: false, health: { label_key: 'ok', score: 97 } }];
    await vi.advanceTimersByTimeAsync(15000);
    expect(dlg.textContent).toContain('Drive Health: Healthy (97/100)');
    const calls = get.mock.calls.filter((c) => String(c[0]).startsWith('/api/drives/arrivals')).length;
    await vi.advanceTimersByTimeAsync(60000);
    expect(get.mock.calls.filter((c) => String(c[0]).startsWith('/api/drives/arrivals')).length).toBe(calls);
    expect(dlg.querySelector('#rg-error').hidden).toBe(true);
  });
});
