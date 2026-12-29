// Updates' card "Restart to finish" and the setting "Restart when an update needs it" (Kiboto OS).
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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
const { setLanguage } = await import('../i18n.js');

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
    expect(words()).toContain('2 virtual machines shut down first');
    expect(words()).toContain('During the restart, files and apps are away for a few minutes.');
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
    expect(words()).toContain('During the restart, files and apps are away for a few minutes.');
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
    expect(document.activeElement.dataset.nrs).toBe('tonight');
  });

  it('shows the state as it is after a refusal', async () => {
    api.get.mockResolvedValueOnce(OFFER);
    api.get.mockResolvedValue({ ...OFFER, phase: 'never', why: { code: 'pool', name: 'tank' } });
    api.post.mockRejectedValue(new Error('This machine can’t restart by itself that night.'));
    await draw();
    press('tonight');
    await vi.waitFor(() => expect(words()).toContain('The pool “tank” would stay locked'));
    expect(card().querySelector('[role="alert"]').textContent).toContain('that night');
    expect(labels()).toEqual(['Restart now']);
    expect(document.activeElement.id).toBe('nrs-title'); // that button is gone
  });

  it('keeps the card and the button where the state cannot be asked for either', async () => {
    api.get.mockResolvedValueOnce(OFFER).mockRejectedValue(new Error('gone'));
    api.post.mockRejectedValue(new Error('No answer'));
    await draw();
    press('tonight');
    await vi.waitFor(() => expect(card().querySelector('[role="alert"]').textContent).toBe('No answer'));
    expect(labels()).toEqual(['Tonight at 03:00', 'Restart now']);
    expect(document.activeElement.dataset.nrs).toBe('tonight');
  });

  it('can be called off while something installs, and offers no restart now', async () => {
    for (const phase of ['planned', 'waiting']) {
      api.get.mockResolvedValue({ ...OFFER, phase, by: 'person', why: { code: 'debian' } });
      await draw({ restart_needed: true, busy: true });
      expect(card().hidden).toBe(false);
      expect(labels()).toEqual(['Don’t restart tonight']);
    }
  });

  it('draws itself again when the night was changed in the bell', async () => {
    api.get.mockResolvedValue({ ...OFFER, phase: 'planned', by: 'person' });
    await draw();
    api.get.mockResolvedValue(OFFER);
    document.dispatchEvent(new CustomEvent('kiboto:night-restart'));
    await vi.waitFor(() => expect(labels()).toContain('Tonight at 03:00'));
    const asked = api.get.mock.calls.length;
    card().remove(); // Updates is not open any more
    document.dispatchEvent(new CustomEvent('kiboto:night-restart'));
    await new Promise((r) => setTimeout(r));
    expect(api.get.mock.calls.length).toBe(asked);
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

describe('beside it', () => {
  it('Security hears of a choice made here, and this page is not drawn a second time', async () => {
    const heard = vi.fn();
    document.addEventListener('kiboto:night-restart', heard);
    api.get.mockResolvedValue(OFFER);
    api.post.mockResolvedValue({ ...OFFER, phase: 'planned', by: 'person' });
    await draw();
    const asked = api.get.mock.calls.length;
    press('tonight');
    await vi.waitFor(() => expect(heard).toHaveBeenCalledTimes(1));
    expect(document.activeElement.id).toBe('nrs-title');
    api.post.mockRejectedValue(new Error('No answer'));
    api.get.mockResolvedValue({ ...OFFER, phase: 'planned', by: 'person' });
    press('off');
    await vi.waitFor(() => expect(card().querySelector('[role="alert"]').textContent).toBe('No answer'));
    expect(heard).toHaveBeenCalledTimes(1); // nothing changed
    expect(api.get.mock.calls.length).toBe(asked + 1); // only the look after the refusal
    document.removeEventListener('kiboto:night-restart', heard);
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
    expect(text(itself)).toContain('Planned by Kiboto, because an update needs it. 2 virtual machines shut');
    const tomorrow = { phase: 'planned', by: 'person', tonight: false };
    expect(cardOf({ ...OFFER, ...tomorrow }).title).toBe('Restarts tomorrow at 03:00');
    expect(acts(tomorrow)).toEqual(['Call it off', 'Restart now']);
    expect(text({ phase: 'called_off' })).toContain('It was called off. Kiboto plans it again for tomorrow night');
    expect(acts({ phase: 'called_off' })[0]).toBe('Tonight at 03:00 after all');
    expect(acts({ phase: 'waiting' })).toEqual(['Don’t restart tonight']);
    expect(text({ phase: 'power', power: { off_at: '01:00', wake_at: '07:00' } })).toContain('off at 01:00');
    expect(acts({ phase: 'power' })).toEqual(['Restart now']);
    expect(text({ phase: 'never', why: { code: 'passphrase' } })).toContain('asks for its passphrase');
    expect(acts({ phase: 'never', why: { code: 'passphrase' } })).toEqual(['Restart now']);
    const failed = { last_night: { code: 'machine', name: 'media', minutes: 2 } };
    expect(cardOf({ ...OFFER, ...failed }).title).toBe('Did not restart last night');
    expect(text(failed)).toContain('“media” did not shut down within 2 minutes');
    expect(text({ ...itself, ...failed })).toContain('Did not restart last night: The virtual machine “media”');
    expect(text(failed)).not.toContain('for a week');
    expect(text(failed)).not.toContain('is waiting'); // “Restart needed” stands beside it
    expect(text(failed)).toContain('During the restart, files and apps are away');
    expect(text({ ...failed, held_off: true })).toContain('does not try again by itself for a week');
    expect(text({ unseen: true, phase: 'planned' })).toContain('over NFS, SFTP or iSCSI');
  });

  it('for each number of machines', () => {
    expect(machinesNote({ machines: 0 })).toBe('');
    expect(machinesNote({ machines: 1 })).toBe('1 virtual machine shuts down first');
    expect(machinesNote({ machines: 1, saved: true })).toBe('1 virtual machine is saved first');
    expect(machinesNote({ machines: 3, light: 0, saved: true })).toBe('3 virtual machines are saved first');
    expect(machinesNote({ machines: 1, light: 1 })).toBe('1 light machine shuts down first');
    expect(machinesNote({ machines: 2, light: 2 })).toBe('2 light machines shut down first');
    expect(machinesNote({ machines: 3, light: 1 })).toBe('3 virtual and light machines shut down first');
    expect(text({ phase: 'planned', machines: 0 })).not.toContain('machine');
    const light = { code: 'machine', name: 'print', minutes: 1, light: true };
    expect(lastNightText(light)).toContain('The light machine “print” did not');
    expect(text({ phase: 'planned', machines: 1 })).toContain('1 virtual machine shuts down first and starts');
    expect(text({ phase: 'planned', machines: 1, saved: true })).toContain(
      '1 virtual machine is saved first and goes on'
    );
    expect(text({ phase: 'planned', machines: 3, saved: true })).toContain(
      '3 virtual machines are saved first and go on'
    );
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
    // not one of them speaks of a night as a sentence without a verb
    expect(waitingText({ code: 'job', name: 'x' })).toContain('it does not restart tonight.');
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
    api.get.mockResolvedValue({ ...OFFER, auto: true, phase: 'planned', by: 'kiboto' });
    api.put.mockRejectedValueOnce(new Error('No answer'));
    sw().click();
    await vi.waitFor(() => expect(row().querySelector('[role="alert"]').textContent).toBe('No answer'));
    expect(sw().checked && !sw().disabled).toBe(true);
    expect(document.activeElement.id).toBe('nrs-auto');
  });

  it('cannot be turned on where the start asks for a passphrase, only off', async () => {
    api.get.mockResolvedValue({ ...OFFER, auto_never: true, phase: 'never', why: { code: 'passphrase' } });
    await draw();
    expect(sw().disabled).toBe(true);
    expect(row().textContent).toContain('Not on this machine');
    api.get.mockResolvedValue({ ...OFFER, auto: true, auto_never: true, phase: 'never', why: { code: 'passphrase' } });
    await draw();
    expect(sw().disabled).toBe(false);
    expect(row().textContent).toContain('Not on this machine'); // on or off, the note says what holds here
  });

  it('switched off there, the focus goes to the heading: the switch takes none any more', async () => {
    document.body.insertAdjacentHTML('beforeend', '<h3 id="hset-title" tabindex="-1">Kernel, ZFS and Docker</h3>');
    const never = { ...OFFER, auto_never: true, phase: 'never', why: { code: 'passphrase', tpm: true }, tpm: true };
    api.get.mockResolvedValue({ ...never, auto: true });
    api.put.mockResolvedValue({ ...never, auto: false });
    await draw();
    sw().click();
    await vi.waitFor(() => expect(document.activeElement.id).toBe('hset-title'));
    expect(sw().disabled).toBe(true);
    expect(row().textContent).toContain('it may ask for a passphrase'); // the TPM opens that disk
    expect(words()).toContain('This machine may ask for a passphrase');
  });

  it('says once what it cannot see: on the planned card, else beside the setting', async () => {
    const times = () => document.body.textContent.split('over NFS, SFTP or iSCSI').length - 1;
    api.get.mockResolvedValue({ ...OFFER, unseen: true });
    await draw();
    expect(row().textContent).toContain('over NFS');
    expect(times()).toBe(1);
    api.get.mockResolvedValue({ ...OFFER, unseen: true, phase: 'planned', by: 'kiboto' });
    await draw();
    expect(card().textContent).toContain('over NFS');
    expect(times()).toBe(1);
  });
});

describe('in other languages', () => {
  afterEach(() => setLanguage('en', { remember: false }));
  const planned = { ...OFFER, phase: 'planned', by: 'kiboto', last_night: { code: 'missed' } };

  it.each([
    ['fr', 'Mardi 29 décembre. '],
    ['es', 'Martes, 29 de diciembre. '],
    ['de', 'Dienstag, 29. Dezember. '],
    ['zh', '12月29日星期二。昨晚没有重启：03:00'],
  ])('%s begins with a capital and ends its sentences its own way', async (lang, begins) => {
    await setLanguage(lang, { remember: false });
    api.get.mockResolvedValue(planned);
    await draw();
    const text = card().querySelector('.nrs-text').textContent;
    expect(text.startsWith(begins), text).toBe(true);
    if (lang === 'zh') expect(text).not.toMatch(/。 /);
    if (lang === 'fr') expect(text).toContain('la nuit dernière\u00a0: ');
  });
});
