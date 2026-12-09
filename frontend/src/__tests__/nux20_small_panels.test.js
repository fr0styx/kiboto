/** NUX-20: desktop shortcut titles, events and listening ports read as translatable words. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { SYSTEM_SHORTCUTS } from '../components/desktop-shortcuts.js';
import { renderEventLog } from '../components/events.js';
import { renderListeningPortsTable, fetchListeningPorts } from '../components/network-manager.js';
import { api } from '../api.js';

const byId = (id) => document.getElementById(id);

describe('small panels (NUX-20)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('titles every system shortcut', () => {
    const titles = SYSTEM_SHORTCUTS.map((s) => s.title);
    for (const w of [
      'App Center',
      'Storage & chassis',
      'Network & virtual switch',
      'Performance',
      'Hardware & acoustic profiles',
      'Power',
      'System & security',
      'Notifications & alerts',
    ]) {
      expect(titles).toContain(w);
    }
  });

  it('labels an event row', () => {
    document.body.innerHTML = '<div id="events-list"></div>';
    renderEventLog([{ ts: 1700000000, level: 'info', title: 'Pool scrub', message: 'Done' }]);
    const text = byId('events-list').textContent;
    expect(text).toContain('Technical details'); // details fold open in place (SET-27)
    expect(text).toContain('Pool scrub');
  });

  it('lists listening ports, or says why there are none', async () => {
    document.body.innerHTML = '<table><tbody id="net-listening-ports-tbody"></tbody></table>';
    renderListeningPortsTable([{ port: 22, proto: 'tcp', bind: '0.0.0.0', process: 'sshd' }]);
    expect(byId('net-listening-ports-tbody').textContent).toContain('This NAS');
    renderListeningPortsTable([{ port: 22, proto: 'tcp', process: 'sshd' }], 'nothing-like-this');
    expect(byId('net-listening-ports-tbody').textContent).toBe('No port matches the filter.');
    vi.spyOn(api, 'get').mockRejectedValue(new Error('no route'));
    await fetchListeningPorts();
    expect(byId('net-listening-ports-tbody').textContent).toBe('Failed to load listening ports: no route');
  });
});
