/**
 * lxcsec-2: Add a desktop, Remove the desktop and Screen ask the light terminal's password (a permit for each,
 * asked unless it is remembered here or the asking is off), the reworded switch, the process limit under Size and
 * the line about who owns what root makes in a shared folder.
 */
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import { lightPermit, openAddDesktop, openScreen, removeDesktop } from '../components/vm/lxc-desktop.js';
import { withAsk } from '../components/vm/lxc-term-setting.js';
import { changesOf, sectionHtml, settingsProblem, settingsState, takeField } from '../components/vm/lxc-edit-parts.js';
import { askElevationPassword } from '../components/elevation-password.js';
import { openVmConsole } from '../components/vm/console.js';
import { showConfirmToast, showToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn() },
}));
vi.mock('../components/elevation-password.js', () => ({
  askElevationPassword: vi.fn(),
  needsPassword: (err) => err?.error === 'elevation_needs_password',
}));
vi.mock('../components/vm/console.js', async (actual) => ({ ...(await actual()), openVmConsole: vi.fn() }));
vi.mock('../toast.js', async (actual) => ({ ...(await actual()), showToast: vi.fn(), showConfirmToast: vi.fn() }));

const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const PERMIT = '/api/terminal/light/lab/permit';
const ASK = { error: 'elevation_needs_password', body: { app: 'lab', reasons: [] } };
const lab = { name: 'lab', distro: 'debian', release: '13', state: 'running', terminal: true };
const desk = { ...lab, desktop: { state: 'on', user: 'sam' } };
const asked = () => /** @type {any} */ (askElevationPassword).mock.calls.at(-1)?.[2];

beforeEach(() => {
  vi.resetAllMocks();
  document.body.innerHTML = '';
});

it('gives a permit without a word when the server needs no password, and says nothing was given on cancel', async () => {
  api.post.mockResolvedValueOnce({ permit: 'p1', asked: false });
  expect(await lightPermit('lab', 'screen')).toBe('p1');
  expect(api.post).toHaveBeenCalledWith(PERMIT, { purpose: 'screen' });
  expect(askElevationPassword).not.toHaveBeenCalled();

  api.post.mockRejectedValueOnce(ASK);
  askElevationPassword.mockResolvedValueOnce(null);
  expect(await lightPermit('lab', 'desktop')).toBeNull();
  expect(asked().title).toBe('Install a desktop in lab?');
  expect(asked().allow).toBe('Add the desktop');
  expect(asked().remember.value).toBe(900);
  expect(asked().remember.choices.map((c) => c.value)).toEqual([900, 3600, 0]);

  api.post.mockRejectedValueOnce(new Error('down'));
  await expect(lightPermit('lab', 'desktop')).rejects.toThrow('down');
});

it('asks the password when Add the desktop is pressed and sends the permit with the user', async () => {
  const done = vi.fn();
  openAddDesktop(lab, done);
  $('#vmlxd-add [name="user"]').value = 'sam';
  const add = /** @type {HTMLButtonElement} */ ($('#vmlxd-add [data-act="add"]'));

  api.post.mockRejectedValueOnce(ASK);
  askElevationPassword.mockResolvedValueOnce(null); // not given: the dialog stays, nothing is added
  add.click();
  await vi.waitFor(() => expect(askElevationPassword).toHaveBeenCalledTimes(1));
  await vi.waitFor(() => expect(add.disabled).toBe(false));
  expect(api.post).toHaveBeenCalledTimes(1);
  expect($('#vmlxd-add')).not.toBeNull();

  api.post.mockImplementation((url, body) =>
    Promise.resolve(url === PERMIT ? (body.current_password ? { permit: 'p2' } : Promise.reject(ASK)) : { job_id: 'j' })
  );
  askElevationPassword.mockImplementationOnce((info, send) =>
    send({ current_password: 'example', mfa_code: '', remember_seconds: 900 })
  );
  add.click();
  await vi.waitFor(() => expect(done).toHaveBeenCalled());
  expect(api.post).toHaveBeenCalledWith(PERMIT, {
    purpose: 'desktop',
    current_password: 'example',
    mfa_code: '',
    remember_seconds: 900,
  });
  expect(api.post).toHaveBeenLastCalledWith('/api/containers/lab/desktop', { user: 'sam', password: '', permit: 'p2' });
  expect($('#vmlxd-add')).toBeNull();
});

it('asks the password after Remove the desktop is confirmed, and removes nothing without it', async () => {
  const done = vi.fn();
  removeDesktop(desk, done);
  const confirmed = showConfirmToast.mock.calls[0][2];
  api.post.mockRejectedValueOnce(ASK);
  askElevationPassword.mockResolvedValueOnce(null);
  await confirmed();
  expect(asked().title).toBe('Remove the desktop from lab?');
  expect(asked().body).toBe('Enter your password to remove the desktop from lab.');
  expect(api.delete).not.toHaveBeenCalled();
  expect(done).not.toHaveBeenCalled();

  api.post.mockResolvedValueOnce({ permit: 'p3' });
  api.delete.mockResolvedValueOnce({ job_id: 'j' });
  await confirmed();
  expect(api.delete).toHaveBeenCalledWith('/api/containers/lab/desktop', { body: { permit: 'p3' } });
  expect(done).toHaveBeenCalled();

  api.post.mockRejectedValueOnce(new Error('No way'));
  await confirmed();
  expect(showToast).toHaveBeenLastCalledWith('No way', 'error');
});

it('opens Screen only once the password is given, with a fresh permit for each connection after the first', async () => {
  api.post.mockRejectedValueOnce(ASK);
  askElevationPassword.mockResolvedValueOnce(null);
  await openScreen(desk);
  expect(asked().title).toBe('Open the screen of lab?');
  expect(asked().allow).toBe('Open Screen');
  expect(openVmConsole).not.toHaveBeenCalled();

  api.post.mockResolvedValueOnce({ permit: 'first' });
  await openScreen(desk);
  expect(openVmConsole).toHaveBeenCalledWith('lxc-lab', 'lab', 'gui', { light: 'lab', permit: expect.any(Function) });
  const { permit } = openVmConsole.mock.calls[0][3];
  expect(await permit()).toBe('first');
  expect(api.post).toHaveBeenCalledTimes(2);
  api.post.mockResolvedValueOnce({ permit: 'again' });
  expect(await permit()).toBe('again'); // a reconnect: remembered here, so no password
  expect(api.post).toHaveBeenLastCalledWith(PERMIT, { purpose: 'screen' });
  api.post.mockRejectedValueOnce(new Error('gone'));
  expect(await permit()).toBeNull();

  api.post.mockRejectedValueOnce(new Error('Light machines are off.'));
  await openScreen(desk);
  expect(showToast).toHaveBeenLastCalledWith('Light machines are off.', 'error');
});

it('says the switch covers the terminal, the desktop and Screen', () => {
  const card = (id, title, body) => `<section data-card="${id}">${body}</section>`;
  const lightCard = (house, admin, h) => h.card('light', 'Light machines', '<p>switch</p>');
  const house = { containers_here: true, settings: { containers: true } };
  document.body.innerHTML = withAsk(lightCard, true)(house, true, { card });
  expect($('#vmset-light-ask-label').textContent).toBe(
    'Ask my password for a light machine’s terminal, desktop and Screen'
  );
  expect($('.vmx-hint').textContent).toContain('adding or removing its desktop, and its Screen');
});

it('has a process limit under Size, 4096 for a machine that never had one, that applies at its next start', () => {
  const off = { name: 'db', distro: 'debian', release: 'trixie', state: 'stopped', cpus: 2, memory_mb: 1024 };
  const s = settingsState(off);
  expect(s.pids_max).toBe(4096);
  document.body.innerHTML = String(sectionHtml('size', s, off, { host_threads: 4 }));
  const input = /** @type {HTMLInputElement} */ ($('#lxs-pids_max'));
  expect(input.value).toBe('4096');
  expect(input.min).toBe('128');
  expect(input.max).toBe('65536');
  expect($('#lxs-pids_max-h').textContent).toBe('Programs and threads at once, at most. 4096 is the usual.');
  input.value = '2048';
  takeField(s, input);
  expect(changesOf(s, off)).toEqual({ pids_max: 2048 });
  expect(settingsProblem(s)).toBeNull();
  for (const bad of ['100', '70000', '']) {
    input.value = bad;
    takeField(s, input);
    expect(settingsProblem(s)).toEqual({ section: 'size', words: expect.stringMatching(/128 to 65536/) });
  }

  const on = { ...off, state: 'running', pids_max: 1024 };
  document.body.innerHTML = String(sectionHtml('size', settingsState(on), on, { host_threads: 4 }));
  expect($('#lxs-pids_max').value).toBe('1024');
  expect($('#lxs-pids_max-h').textContent).toContain('Applies at its next start.');
});

it('says in Shared folders who owns the files root makes there', () => {
  const ct = { name: 'db', distro: 'debian', state: 'stopped', cpus: 1, memory_mb: 512, shares: [] };
  document.body.innerHTML = String(sectionHtml('shares', settingsState(ct), ct, { shares: [] }));
  expect(document.body.textContent).toContain(
    'Files that root inside the machine makes in a shared folder belong to this Kiboto’s root.'
  );
  expect(document.body.textContent).toContain('Other users inside match people here by their user number.');
});
