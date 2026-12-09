// SET-14: the alert settings save themselves when a field changes.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/my-alerts.js', () => ({ renderMyAlerts: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const n = await import('../components/management/notifications.js');
const { readIndexHtml } = await import('./helpers/read-index-html.js');

describe('alert settings are saved at once', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    document.body.innerHTML = `
      <input type="checkbox" id="notif-master-enabled">
      <input type="checkbox" id="notif-toggle-ups" checked>
      <input type="number" id="notif-input-cooldown" value="30">`;
    api.post.mockImplementation((_url, cfg) => Promise.resolve({ config: cfg }));
  });
  afterEach(() => vi.useRealTimers());

  it('a changed switch is saved without "Save Settings", once typing has paused', async () => {
    n.installSaveAtOnce(document, 300);
    n.installSaveAtOnce(document, 300); // twice wires each field once
    const master = document.getElementById('notif-master-enabled');
    master.checked = true;
    master.dispatchEvent(new Event('change'));
    const cooldown = document.getElementById('notif-input-cooldown');
    cooldown.value = '45';
    cooldown.dispatchEvent(new Event('change'));
    expect(api.post).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(350);
    expect(api.post).toHaveBeenCalledTimes(1);
    const [, cfg] = api.post.mock.calls[0];
    expect(cfg).toMatchObject({ enabled: true, notify_on_ups: true, cooldown_seconds: 2700 });
    expect(typeof cfg.notify_on_container).toBe('boolean'); // the Apps switch, saved with the rest
    expect(showToast).toHaveBeenCalledWith('Saved.', 'success');
  });

  it('a save that fails is said', async () => {
    api.post.mockRejectedValueOnce(new Error('offline'));
    await n.saveNotificationsConfig({ quiet: true });
    expect(showToast).toHaveBeenCalledWith('offline', 'error');
    expect(n.SAVED_AT_ONCE).toContain('notif-master-enabled');
  });

  it('a refused save puts the switch back and the next save does not send it (OS10-UI-11)', async () => {
    await n.saveNotificationsConfig({ quiet: true }); // saved: master off, UPS on
    const master = document.getElementById('notif-master-enabled');
    master.checked = true;
    api.post.mockRejectedValueOnce(new Error('webhook address refused'));
    await n.saveNotificationsConfig({ quiet: true });
    expect(showToast).toHaveBeenLastCalledWith('webhook address refused', 'error');
    expect(master.checked).toBe(false); // shows what is saved
    const ups = document.getElementById('notif-toggle-ups');
    ups.checked = false;
    await n.saveNotificationsConfig({ quiet: true });
    expect(api.post.mock.calls.at(-1)[1]).toMatchObject({ enabled: false, notify_on_ups: false });
  });

  it('every field on the Notifications page saves itself (OS9-UI-3)', () => {
    const html = readIndexHtml();
    const start = html.indexOf('id="mgmt-pane-notifications"');
    const rest = html.slice(start + 10);
    const end = rest.search(/id="mgmt-pane-/);
    const pane = end > 0 ? rest.slice(0, end) : rest;
    const ids = [...pane.matchAll(/<(?:input|select|textarea)\b[^>]*\bid="([^"]+)"/g)].map((m) => m[1]);
    expect(ids).toContain('notif-toggle-container');
    // the drive parts moved to Drive Health's own Settings; a button leads there
    for (const gone of ['notif-toggle-smart', 'notif-drive-digest', 'notif-input-hdd-temp'])
      expect(ids).not.toContain(gone);
    expect(pane).toContain('data-action="open-drive-health-settings"');
    for (const id of ids) expect(n.SAVED_AT_ONCE, id).toContain(id);
  });
});
