// Updates' card "Restart to finish" and the setting "Restart when an update needs it" (Kiboto OS).
import axe from 'axe-core';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const api = { get: vi.fn(), post: vi.fn(), put: vi.fn() };
vi.mock('../api.js', () => ({ api }));
const askRestart = vi.fn();
let here = { machines: 2 };
vi.mock('../components/management/power-switch.js', () => ({
  askRestart: (...a) => askRestart(...a),
  restartHere: async () => here,
}));

const { cardOf, lastNightText, machinesNote, neverText, renderNightRestart, waitingText } =
  await import('../components/night-restart.js');

const OFFER = {
  needed: true,
  what: ['linux-image-6.12.73-amd64'],
  auto: false,
  auto_never: false,
  phase: 'offer',
  night: '2026-12-29',
  tonight: true,
  machines: 2,
  saved: false,
};
const card = () => /** @type {HTMLElement} */ (document.getElementById('c'));
const row = () => /** @type {HTMLElement} */ (document.getElementById('r'));
const sw = () => /** @type {HTMLInputElement} */ (row().querySelector('#nrs-auto'));
const labels = () => [...card().querySelectorAll('button')].map((b) => b.textContent.trim());
const press = (act) => /** @type {HTMLButtonElement} */ (card().querySelector(`[data-nrs="${act}"]`)).click();
const words = () => card().textContent.replace(/\s+/g, ' ');
const draw = (st = { restart_needed: true }) => renderNightRestart({ card: card(), row: row() }, st);

beforeEach(() => {
  here = { machines: 2 };
  for (const f of [api.get, api.post, api.put, askRestart]) f.mockReset();
  document.body.innerHTML = '<section id="c" aria-labelledby="nrs-title" hidden></section><div id="r" hidden></div>';
});

describe('Restart to finish', () => {
  it('offers the night first, then now', async () => {
    api.get.mockResolvedValue(OFFER);
    await draw();
    expect(card().hidden).toBe(false);
    expect(words()).toContain('A new Linux kernel is waiting');
    expect(words()).toContain('2 machines shut down first');
    expect(labels()).toEqual(['Tonight at 03:00', 'Restart now']);
    expect(card().querySelector('.is-primary').textContent).toContain('Tonight');
    expect((await axe.run(document.body)).violations.map((x) => x.id)).not.toContain('button-name');
    press('now');
    expect(askRestart).toHaveBeenCalledWith(2);
    expect(api.post).not.toHaveBeenCalled();
  });

  it('plans it, says which day and lets it be called off', async () => {
    api.get.mockResolvedValue(OFFER);
    api.post.mockResolvedValueOnce({ ...OFFER, phase: 'planned', by: 'person' }).mockResolvedValueOnce(OFFER);
    await draw();
    press('tonight');
    await vi.waitFor(() => expect(words()).toContain('Restarts tonight at 03:00'));
    expect(api.post).toHaveBeenLastCalledWith('/api/system/night-restart', { tonight: true });
    expect(words()).toMatch(/Tuesday/);
    expect(words()).toMatch(/29/);
    expect(words()).toContain('waits for it until 05:00');
    expect(card().classList.contains('is-planned')).toBe(true);
    expect(document.activeElement.id).toBe('nrs-title'); // the pressed button is gone
    press('off');
    await vi.waitFor(() => expect(labels()).toContain('Tonight at 03:00'));
    expect(api.post).toHaveBeenLastCalledWith('/api/system/night-restart', { tonight: false });
    expect(card().classList.contains('is-planned')).toBe(false);
  });

  it('says why it could not be planned, and lets it be tried again', async () => {
    api.get.mockResolvedValue(OFFER);
    api.post.mockRejectedValue(new Error('This machine can’t restart by itself that night.'));
    await draw();
    press('tonight');
    await vi.waitFor(() => expect(card().querySelector('[role="alert"]').hidden).toBe(false));
    expect(card().querySelector('[role="alert"]').textContent).toContain('that night');
    expect(card().querySelector('[data-nrs="tonight"]').disabled).toBe(false);
  });

  it('is not there when nothing waits or something installs now', async () => {
    api.get.mockResolvedValue({ needed: false, what: [], auto: false, auto_never: false });
    await draw({ restart_needed: false });
    expect(card().hidden && card().innerHTML === '').toBe(true);
    expect(row().hidden).toBe(false); // the setting is there all the same
    api.get.mockResolvedValue(OFFER);
    await draw({ restart_needed: true, busy: true });
    expect(card().hidden).toBe(true);
  });

  it('still offers Restart now where the night cannot be asked about', async () => {
    api.get.mockRejectedValue(new Error('gone'));
    await draw();
    expect(labels()).toEqual(['Restart now']);
    expect(row().hidden).toBe(true);
  });

  it('has no buttons and no setting for who may not restart', async () => {
    here = null;
    api.get.mockResolvedValue(OFFER);
    await draw();
    expect(card().hidden).toBe(false);
    expect(labels()).toEqual([]);
    expect(row().hidden).toBe(true);
  });
});

describe('what the card says', () => {
  const text = (v) =>
    cardOf({ ...OFFER, ...v })
      .text.filter(Boolean)
      .join(' ');
  const acts = (v) => cardOf({ ...OFFER, ...v }).acts.map((a) => a.label());

  it('for each state', () => {
    expect(cardOf({ ...OFFER, tonight: false }).acts[0].label()).toBe('Tomorrow at 03:00');
    expect(text({ what: ['libc6'] })).toContain('Updates are waiting');
    const itself = { phase: 'planned', by: 'kiboto' };
    expect(text(itself)).toContain('Planned by Kiboto, because an update needs it. 2 machines shut down first');
    const tomorrow = { phase: 'planned', by: 'person', tonight: false };
    expect(cardOf({ ...OFFER, ...tomorrow }).title).toBe('Restarts tomorrow at 03:00');
    expect(acts(tomorrow)).toEqual(['Call it off', 'Restart now']);
    expect(text({ phase: 'called_off' })).toContain('again for tomorrow night');
    expect(acts({ phase: 'called_off' })[0]).toBe('Tonight at 03:00 after all');
    expect(acts({ phase: 'waiting' })).toEqual(['Don’t restart tonight']);
    expect(text({ phase: 'power', power: { off_at: '01:00', wake_at: '07:00' } })).toContain('off at 01:00');
    expect(acts({ phase: 'power' })).toEqual(['Restart now']);
    expect(text({ phase: 'never', why: { code: 'passphrase' } })).toContain('asks for its passphrase');
    expect(acts({ phase: 'never', why: { code: 'passphrase' } })).toEqual(['Restart now']);
    const failed = { last_night: { code: 'machine', name: 'media', minutes: 2 } };
    expect(cardOf({ ...OFFER, ...failed }).title).toBe('Did not restart last night');
    expect(text(failed)).toContain('“media” did not shut down within 2 minutes');
    expect(text({ ...itself, ...failed })).toContain('Did not restart last night: The machine “media”');
  });

  it('for each number of machines', () => {
    expect(machinesNote({ machines: 0 })).toBe('');
    expect(machinesNote({ machines: 1 })).toBe('1 machine shuts down first');
    expect(machinesNote({ machines: 1, saved: true })).toBe('1 machine is saved first');
    expect(machinesNote({ machines: 3, saved: true })).toBe('3 machines are saved first');
    expect(text({ phase: 'planned', machines: 0 })).not.toContain('machine');
    expect(text({ phase: 'planned', machines: 1 })).toContain('1 machine shuts down first and starts');
    expect(text({ phase: 'planned', machines: 1, saved: true })).toContain('1 machine is saved first and goes on');
    expect(text({ phase: 'planned', machines: 3, saved: true })).toContain('3 machines are saved first and go on');
  });

  it('has its own words for every reason the server gives', () => {
    const never = [
      'passphrase',
      'pool',
      'folder',
      'copy_next',
      'copy_now',
      'zfs',
      'secure_boot',
      'no_command',
      'unsure',
    ];
    expect(new Set(never.map((code) => neverText({ code, name: 'x' }))).size).toBe(never.length);
    const wait = ['job', 'drive_check', 'move', 'kiboto', 'debian', 'unread'];
    expect(new Set([undefined, ...wait].map((code) => waitingText({ code, name: 'x' }))).size).toBe(wait.length + 1);
    expect(waitingText({ code: 'job', name: 'Copy', title_id: 'jobs.t.none', title_params: {} })).toContain('“Copy”');
    const last = ['machine', 'refused', 'missed', 'job', 'debian', 'passphrase'];
    expect(new Set(last.map((code) => lastNightText({ code, name: 'x', minutes: 1 }))).size).toBe(last.length);
    expect(lastNightText({ code: 'machine', name: 'x', minutes: 1 })).toContain('within a minute');
    expect(lastNightText({ code: 'job', name: 'Copy', title_id: 'jobs.t.none' })).toContain('“Copy” was still');
  });
});

describe('Restart when an update needs it', () => {
  it('is off, turns on and off, and goes back when that did not work', async () => {
    api.get.mockResolvedValue(OFFER);
    api.put.mockResolvedValueOnce({ ...OFFER, auto: true, phase: 'planned', by: 'kiboto' });
    await draw();
    expect(sw().checked).toBe(false);
    expect(row().textContent).toContain('the bell says so beforehand');
    sw().click();
    await vi.waitFor(() => expect(words()).toContain('Planned by Kiboto'));
    expect(api.put).toHaveBeenLastCalledWith('/api/system/night-restart', { auto: true });
    expect(sw().checked).toBe(true);
    api.put.mockRejectedValueOnce(new Error('No answer'));
    sw().click();
    await vi.waitFor(() => expect(row().querySelector('[role="alert"]').textContent).toBe('No answer'));
    expect(sw().checked && !sw().disabled).toBe(true);
  });

  it('cannot be turned on where the start asks for a passphrase, only off', async () => {
    api.get.mockResolvedValue({ ...OFFER, auto_never: true, phase: 'never', why: { code: 'passphrase' } });
    await draw();
    expect(sw().disabled).toBe(true);
    expect(row().textContent).toContain('Not on this machine');
    api.get.mockResolvedValue({ ...OFFER, auto: true, auto_never: true, phase: 'never', why: { code: 'passphrase' } });
    await draw();
    expect(sw().disabled).toBe(false);
  });
});
