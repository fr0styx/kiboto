// oslogs-1: Settings › System › Services and logs: what the page says about a service, what it asks before
// a restart, and how the log is folded, searched, paged, followed and saved.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = { get: vi.fn(), post: vi.fn(), downloadBlob: vi.fn() };
const asked = [];
const showToast = vi.fn();
const askPower = vi.fn();
const copyText = vi.fn();
vi.mock('../api.js', () => ({ api }));
vi.mock('../components/restart-page.js', () => ({ askPower }));
vi.mock('../utils.js', async (real) => ({ ...(await real()), copyText }));
vi.mock('../toast.js', async (real) => ({
  ...(await real()),
  showToast,
  showConfirmToast: (title, msg, ok, _no, options) => {
    asked.push({ title, msg, ok, options });
    document.body.insertAdjacentHTML('beforeend', '<div id="confirm-toast-msg"></div>');
  },
}));

const { failedHtml, renderServicesPage, servicesHtml } = await import('../components/management/services-page.js');
const log = await import('../components/management/services-log.js');
const { midnight } = await import('../components/management/services-words.js');
const { setClockPrefs } = await import('../format.js');

const M = 1e6;
const NOW = new Date(2026, 5, 15, 16, 20).getTime();
const at = (h, m = 0, s = 0) => new Date(2026, 5, 15, h, m, s).getTime() * 1000;
const service = (id, over = {}) => ({
  id,
  unit: `${id}.service`,
  label: id,
  category: 'core',
  state: 'running',
  since: at(9) / M,
  changed: at(9) / M,
  restarts: 0,
  restartable: true,
  ...over,
});
const seen = (services, over = {}) => ({ managed: true, services, others: [], others_running: 48, ...over });
const line = (text, over = {}) => ({ at: at(14, 14, 6), part: 'docker', who: 'dockerd', level: 4, text, ...over });
const said = (rows, over = {}) => ({ rows, ended: true, before: 0, skip: 0, looked: rows.length, slots: [], ...over });
const words = (markup) => {
  const el = document.createElement('div');
  el.innerHTML = String(markup).replaceAll('><', '> <');
  return el.textContent.replace(/\s+/g, ' ').trim();
};
const $ = (sel) => /** @type {any} */ (document.querySelector(sel));
const body = () => words($('#svl-body').innerHTML);

/** The server: the services, and one answer after another for the log. */
let answers = [];
let questions = [];
const serve = (data) =>
  api.get.mockImplementation(async (url) => {
    if (url.startsWith('/api/system/machine/log?')) {
      questions.push(Object.fromEntries(new URLSearchParams(url.split('?')[1])));
      const next = answers.length > 1 ? answers.shift() : answers[0];
      if (next instanceof Error) throw next;
      return next;
    }
    if (url === '/api/system/machine/services') return data;
    if (url === '/api/samba/sessions') return { available: true, session_count: 3 };
    if (url === '/api/docker/summary') return { available: true, running: 14 };
    return { managed: true, network_name: 'nas.local' };
  });
const openLogs = async (opts = {}) => {
  serve(seen([]));
  const host = $('#svl-body');
  host.dataset.view = 'logs';
  await log.renderLog(host, opts);
  return host;
};
const refusal = (error) => Object.assign(new Error('no'), { error });

beforeEach(() => {
  vi.useFakeTimers({ now: NOW, shouldAdvanceTime: true });
  asked.length = 0;
  answers = [said([])];
  questions = [];
  for (const f of [...Object.values(api), showToast, askPower, copyText]) f.mockReset();
  api.post.mockResolvedValue({});
  document.body.innerHTML =
    '<div class="management-window-body"><div id="services-logs-mount"><div id="svl-body"></div></div></div>';
});
afterEach(() => {
  log.stopLive();
  log.closeLine();
  vi.useRealTimers();
});

describe('the services', () => {
  it('says that all is well, and what each part is for', async () => {
    serve(
      seen([
        service('kiboto'),
        service('smbd', { category: 'shares' }),
        service('docker', { category: 'apps' }),
        service('kiboto-name', { category: 'network' }),
        service('ssh', { category: 'network', state: 'off', restartable: false }),
      ])
    );
    await renderServicesPage($('#services-logs-mount'));
    const text = body();
    for (const part of ['Everything is running.', '48 other parts', '3 devices connected', '14 apps run', 'nas.local'])
      expect(text).toContain(part);
    expect($('[data-svl-row="ssh"]').textContent).toContain('Off');
    expect($('[data-svl-restart="ssh"]')).toBeNull();
    expect($('[data-svl-restart="docker"]').getAttribute('aria-label')).toBe('Restart: Docker');
  });

  it('says which part does not run, not that all is well', () => {
    const off = (id) => service(id, { state: 'stopped' });
    const one = servicesHtml(seen([service('kiboto'), off('docker')]));
    expect(words(one)).toContain('Docker is not running. Kiboto can’t start, stop or show apps');
    expect(words(one)).toContain('48 other parts');
    expect(String(one)).toContain('data-tone="warn"');
    const two = servicesHtml(seen([off('nfs-server'), off('docker')]));
    expect(words(two)).toContain('2 parts are not running.');
    for (const page of [one, two]) {
      expect(words(page)).not.toContain('Everything is running');
      expect(String(page)).not.toContain('M5 12.5l4.5 4.5L19 7.5'); // no tick
    }
  });

  it('claims nothing while a part is starting', () => {
    const soon = (id) => service(id, { state: 'starting' });
    const one = words(servicesHtml(seen([service('kiboto'), soon('docker')])));
    expect(one).toContain('Docker is starting.');
    expect(one).not.toContain('Everything is running');
    expect(words(servicesHtml(seen([soon('docker'), soon('nmbd')])))).toContain('2 parts are starting.');
    const both = words(servicesHtml(seen([soon('docker'), service('zfs-zed', { state: 'stopped' })])));
    expect(both).toContain('ZFS watcher is not running. Docker is starting.');
  });

  it('names a part that does not run beside one that failed', () => {
    const text = words(
      servicesHtml(seen([service('smbd', { state: 'failed' }), service('docker', { state: 'stopped' })]))
    );
    expect(text.indexOf('Windows and Mac has stopped')).toBe(0);
    expect(text).toContain('Docker is not running.');
    expect(text.split('48 other parts').length).toBe(2);
  });

  it('says that the firewall and the security fixes are off, though systemd shows both as running', () => {
    const parts = (on) =>
      servicesHtml(
        seen([
          service('kiboto-firewall', { category: 'network', restartable: false, on }),
          service('unattended-upgrades', { category: 'system', restartable: false, on }),
        ])
      );
    const off = words(parts(false));
    expect(off).toContain('Firewall Turned off under Security Off');
    expect(off).toContain('Security fixes Turned off under Updates Off');
    expect(String(parts(false)).match(/data-tone="off"/g)).toHaveLength(2);
    expect(words(parts(true))).toContain('On since the start');
    expect(words(parts(true))).not.toContain('Turned off');
  });

  it('shows the services while Docker does not answer, and puts its number in without drawing anew', async () => {
    serve(seen([service('docker', { category: 'apps' }), service('smbd', { category: 'shares' })]));
    const known = api.get.getMockImplementation();
    let late;
    api.get.mockImplementation((url) =>
      url === '/api/docker/summary' ? new Promise((resolve) => (late = resolve)) : known(url)
    );
    await renderServicesPage($('#services-logs-mount'));
    await vi.waitFor(() => expect(body()).toContain('3 devices connected'));
    const button = $('[data-svl-restart="docker"]');
    button.focus();
    late({ available: true, running: 9 });
    await vi.waitFor(() => expect(body()).toContain('9 apps run'));
    expect(document.activeElement).toBe(button);
    expect($('[data-svl-restart="docker"]')).toBe(button);
  });

  it('starts what stands still without a question, and says "started"', async () => {
    serve(seen([service('docker', { category: 'apps', state: 'stopped' })]));
    await renderServicesPage($('#services-logs-mount'));
    expect($('[data-svl-restart="docker"]').textContent).toBe('Start');
    $('[data-svl-restart="docker"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Docker was started.', 'success'));
    expect(asked).toHaveLength(0);
  });

  it('keeps the keyboard on the button through a restart and the look a moment later', async () => {
    serve(seen([service('chrony'), service('zfs-zed', { category: 'storage' })]));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="zfs-zed"]').focus();
    $('[data-svl-restart="zfs-zed"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    const drawn = () => document.activeElement?.getAttribute('data-svl-restart');
    await vi.waitFor(() => expect(drawn()).toBe('zfs-zed'));
    const first = document.activeElement;
    $('[data-svl-view="services"]').checkVisibility = () => true;
    await vi.advanceTimersByTimeAsync(4100);
    await vi.waitFor(() => expect(first.isConnected).toBe(false));
    expect(drawn()).toBe('zfs-zed');
  });

  it('puts one that keeps stopping first, with why, what is missing and what helps', () => {
    const bad = service('kiboto-name', {
      state: 'stopping',
      restarts: 24,
      why: { since: at(14, 12) / M, help: 'port', lines: [{ at: at(14, 14, 6), text: 'Address already in use' }] },
    });
    const text = words(servicesHtml(seen([bad, service('kiboto')])));
    expect(text.indexOf('Name on the network keeps stopping')).toBe(0);
    expect(text).toMatch(/started again 24 times/);
    expect(text).toContain('Address already in use');
    expect(text).toContain('Stop that app, then restart this');
    expect(text).not.toContain('Everything is running');
  });

  it('shows a failed part of Debian by its own name, without a button that would be refused', () => {
    const other = {
      id: 'x',
      unit: 'x.service',
      description: 'Rotate <log> files',
      state: 'failed',
      changed: at(3) / M,
    };
    const markup = String(failedHtml(other));
    expect(markup).toContain('Rotate &lt;log&gt; files has stopped');
    expect(markup).not.toContain('data-svl-restart');
    expect(markup).toContain('data-svl-log="x"');
  });

  it('says of a unit that runs what people typed only that it failed', async () => {
    const typed = {
      id: 'run-p1-i2.service',
      unit: 'run-p1-i2.service',
      description: '',
      state: 'failed',
      closed: true,
    };
    const markup = String(failedHtml(typed));
    expect(words(markup)).toContain('A command or sign-in has failed');
    expect(words(markup)).toMatch(/Kiboto does not show its log.*\(run-p1-i2\)$/);
    expect(markup).not.toMatch(/data-svl-log|svl-fail-acts/); // no empty box where the buttons would be
    const open = { id: 'x.service', unit: 'x.service', description: 'Rotate', state: 'failed' };
    await openLogs({ services: seen([service('docker')], { others: [typed, open] }) });
    expect($('option[value="x.service"]').textContent).toContain('Rotate');
    expect($('option[value="run-p1-i2.service"]')).toBeNull();
  });

  it('names a virtual machine that crashed, its helper, and what runs scheduled commands', () => {
    const said = (id, more = {}) =>
      words(failedHtml({ id, unit: id, description: '', state: 'failed', closed: true, ...more }));
    const homelab = { machine: 'Homelab <1>' };
    expect(said('kiboto-vm-ab12.service', homelab)).toBe(
      'Virtual machine Homelab <1> has stopped Start it again in the Machines app.'
    );
    for (const helper of ['tpm', 'fs0'])
      expect(said(`kiboto-vm-ab12-${helper}.service`, homelab)).toMatch(
        /^A helper of the virtual machine Homelab <1> has/
      );
    expect(said('kiboto-vm-ab12.service')).toContain('Virtual machine ab12 has stopped');
    expect(said('cron.service')).toMatch(/^The scheduler for commands has stopped .*usually helps.*\(cron\)$/);
    for (const other of ['user@1000.service', 'session-3.scope', 'backup.service'])
      expect(said(other)).toMatch(/^A command or sign-in has failed Kiboto itself does not need it\./);
  });

  it('gives no advice it is not sure of', () => {
    const text = words(failedHtml(service('smbd', { state: 'failed', why: { help: '', lines: [], since: 0 } })));
    expect(text).not.toMatch(/Another program|disk is full|drives are connected/);
  });

  it('sends a pool that did not open to a restart of Kiboto', () => {
    const markup = String(failedHtml(service('kiboto-pools', { state: 'failed', restartable: false })));
    expect(markup).toContain('data-svl-restart="kiboto"');
  });

  it('asks before shared folders close, with how many devices are connected', async () => {
    serve(seen([service('smbd', { category: 'shares' })]));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="smbd"]').click();
    await vi.waitFor(() => expect(asked).toHaveLength(1));
    expect(words(asked[0].msg)).toContain('3 devices are connected now');
    expect(api.post).not.toHaveBeenCalled();
    await asked[0].ok();
    expect(api.post).toHaveBeenCalledWith('/api/system/machine/services/smbd/restart');
    expect(showToast).toHaveBeenCalledWith('Windows and Mac was started again.', 'success');
  });

  it('restarts at once what nobody notices, and says when it did not start', async () => {
    serve(seen([service('chrony')]));
    api.post.mockRejectedValue(refusal('service_not_restarted'));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="chrony"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalled());
    expect(asked).toHaveLength(0);
    expect(showToast.mock.calls[0]).toEqual([expect.stringContaining('Its log says why.'), 'error']);
  });

  it('leaves Kiboto’s own restart to its waiting page', async () => {
    serve(seen([service('kiboto', { restartable: false })]));
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-restart="kiboto"]').click();
    await vi.waitFor(() => expect(askPower).toHaveBeenCalledWith('kiboto'));
    expect(api.post).not.toHaveBeenCalled();
  });

  it('says so when the services could not be read, and asks again', async () => {
    api.get.mockRejectedValue(new Error('gone'));
    await renderServicesPage($('#services-logs-mount'));
    expect(body()).toContain('Couldn’t look at the services');
    serve(seen([service('kiboto')]));
    $('#svl-body button').click();
    await vi.waitFor(() => expect(body()).toContain('Everything is running.'));
  });

  it('opens one service’s log and comes back to it from a line', async () => {
    serve(seen([service('docker', { category: 'apps' })]));
    answers = [said([line('container will not be restarted')])];
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-log="docker"]').click();
    await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
    expect(questions[0].service).toBe('docker');
    $('.svl-line').click();
    $('[data-line="service"]').click();
    await vi.waitFor(() => expect($('[data-svl-row="docker"]')?.classList.contains('is-here')).toBe(true));
  });
});

describe('the log', () => {
  it('folds the same problem over several looks, at its last time and with its first', () => {
    const one = { ...line('retry 4 of 9'), n: 3, first: at(14, 10) };
    const two = { ...line('retry 1 of 9', { at: at(13), level: 3 }), n: 2, first: at(12) };
    const rows = log.mergeFolded([one], [two, { ...line('other', { at: at(15) }), n: 1, first: at(15) }]);
    expect(rows.map((r) => r.text)).toEqual(['other', 'retry 4 of 9']);
    expect(rows[1]).toMatchObject({ n: 5, first: at(12), at: at(14, 14, 6), level: 3 });
  });

  it('counts problems into bars and names the busiest part', () => {
    const { from, step, values, busiest } = log.barsOf(
      [
        [at(14, 10) / M, 40],
        [at(3) / M, 2],
      ],
      at(0),
      at(16, 20)
    );
    expect(values.reduce((a, b) => a + b)).toBe(42);
    expect(values.length).toBeLessThanOrEqual(43);
    const start = from + busiest * step;
    expect(start <= at(14, 10) / M && at(14, 10) / M < start + step).toBe(true);
  });

  it('folds lines by the same rule as the server', () => {
    const { groups } = JSON.parse(readFileSync(resolve(__dirname, '../../../tests/fixtures/log_fold.json'), 'utf8'));
    const keys = groups.map((g) => new Set(g.map((text) => log.foldKey({ who: 'x', text }))));
    expect(keys.map((k) => k.size)).toEqual(groups.map(() => 1));
    expect(new Set(keys.flatMap((k) => [...k])).size).toBe(groups.length);
  });

  it('knows midnight on the days the clocks change', () => {
    setClockPrefs('Europe/Berlin', '');
    try {
      for (const [now, start] of [
        ['2026-03-29T12:00:00Z', '2026-03-28T23:00:00Z'], // summer time began at 2
        ['2026-10-25T12:00:00Z', '2026-10-24T22:00:00Z'], // and ended at 3
        ['2026-10-26T12:00:00Z', '2026-10-25T23:00:00Z'],
        ['2026-06-15T00:30:00Z', '2026-06-14T22:00:00Z'],
      ])
        expect(new Date(midnight(Date.parse(now) * 1000) / 1000).toISOString()).toBe(start.replace('Z', '.000Z'));
    } finally {
      setClockPrefs('', '');
    }
  });

  it('marks the word as text, whatever it holds', () => {
    const shown = log.marked('a <b> (x) A <B>', '<b>').map(String).join('');
    expect(shown.match(/<mark/g)).toHaveLength(2);
    expect(shown).toContain('&lt;b&gt;');
  });

  it('starts with today’s problems and says when there are none', async () => {
    await openLogs();
    expect(questions[0]).toMatchObject({ level: 'problems', since: String(at(0)) });
    expect(body()).toContain('No problems since midnight');
    $('[data-svl-do="all"]').click();
    await vi.waitFor(() => expect(questions.at(-1).level).toBe('all'));
  });

  it('looks on by itself until something is found, from where the server stopped', async () => {
    const not = (before) => said([], { ended: false, before, skip: 2 });
    answers = [not(900), not(800), not(700), said([{ ...line('found'), n: 1, first: at(14) }])];
    await openLogs();
    expect(body()).toContain('No problems back to');
    $('[data-svl-do="more"]').click();
    await vi.waitFor(() => expect(body()).toContain('found'));
    expect(questions.slice(1).map((q) => [q.before, q.skip])).toEqual([
      ['900', '2'],
      ['800', '2'],
      ['700', '2'],
    ]);
  });

  it('drops the answer to an older question', async () => {
    await openLogs();
    let late;
    api.get.mockImplementationOnce(() => new Promise((resolve) => (late = resolve)));
    $('#svl-find').value = 'one';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    answers = [said([{ ...line('second'), n: 1, first: at(14) }])];
    $('#svl-find').value = 'two';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(body()).toContain('second'));
    late(said([{ ...line('first'), n: 1, first: at(14) }]));
    await vi.advanceTimersByTimeAsync(10);
    expect(body()).not.toContain('first');
  });

  it('waits a moment while the log is being read by others, then says so', async () => {
    answers = [refusal('log_busy'), said([])];
    await openLogs();
    expect(body()).toContain('No problems since midnight');
    answers = [refusal('log_busy')];
    $('[data-svl-do="all"]').click();
    await vi.advanceTimersByTimeAsync(4000);
    await vi.waitFor(() => expect(body()).toContain('is being read already'));
  });

  it('shows one bar’s time and then all of it again', async () => {
    const slots = [[at(14, 10) / M, 40]];
    answers = [said([{ ...line('x'), n: 40, first: at(14, 10) }], { slots })];
    await openLogs();
    $('[data-svl-do="busiest"]').click();
    await vi.waitFor(() => expect($('.svl-only')).not.toBeNull());
    expect(Number(questions[1].since)).toBeGreaterThan(at(13));
    expect(Number(questions[1].before)).toBeLessThan(at(15));
    $('.svl-only').click();
    await vi.waitFor(() => expect(questions[2]?.since).toBe(String(at(0))));
  });

  it('puts each time of the bars under its own bar', async () => {
    answers = [said([line('x', { at: at(12, 30) })], { slots: [[at(12, 30) / M, 3]] })];
    await openLogs();
    const bars = [...document.querySelectorAll('.svl-chart > span')];
    const slot = (at(12, 30) - at(0)) / M / 60 / bars.findIndex((bar) => bar.dataset.n !== '0'); // minutes a bar
    const minutes = (text) => {
      const [, h, m, half] = /(\d+):(\d+)\s*([AP]M)?/.exec(text);
      return (half ? (Number(h) % 12) + (half === 'PM' ? 12 : 0) : Number(h)) * 60 + Number(m);
    };
    const marks = [...document.querySelectorAll('.svl-axis > span')].slice(0, -1);
    expect(marks.length).toBe(3);
    for (const mark of marks) {
      const under = (parseFloat(mark.style.left) / 100) * bars.length * slot;
      expect(Math.abs(under - minutes(mark.textContent))).toBeLessThan(2);
    }
    expect(minutes(marks[2].textContent)).toBeGreaterThan(300);
  });

  it('names a day under the bars once, and the time where the day stays the same', async () => {
    vi.setSystemTime(new Date(2026, 5, 15, 21, 30).getTime());
    answers = [said([line('x')], { slots: [[at(12, 30) / M, 3]] })];
    await openLogs();
    $('#svl-time').value = 'yesterday';
    $('#svl-time').dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(document.querySelector('.svl-axis')?.textContent).toContain('Jun'));
    const marks = [...document.querySelectorAll('.svl-axis > span')].map((mark) => mark.textContent);
    expect(new Set(marks).size).toBe(4);
    expect(marks[0]).toMatch(/Jun 14|14 Jun/);
    expect(marks[1]).toMatch(/^\d+:\d\d/);
    expect(marks[2]).toMatch(/Jun 15|15 Jun/);
  });

  it('reads the bars out and picks one with the keyboard', async () => {
    answers = [said([line('x')], { slots: [[at(14, 10) / M, 40]], ended: false, before: at(10) })];
    await openLogs();
    const chart = () => $('.svl-chart');
    const now = () => document.getElementById(chart().getAttribute('aria-activedescendant'));
    const press = (key) =>
      chart().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
    expect(chart().getAttribute('role')).toBe('listbox');
    expect(now().getAttribute('aria-label')).toMatch(/2:00.* to 0?2:30.*: 40 problems/);
    chart().focus();
    press('ArrowRight');
    expect(now().getAttribute('aria-label')).toMatch(/2:30.* to 0?3:00.*: 0 problems/);
    press('Enter'); // nothing there
    press('Home');
    expect(now().getAttribute('aria-label')).toContain('not looked at yet');
    expect(questions).toHaveLength(1);
    const first = at(14) / M / 1800;
    while (Number(now().dataset.n) === 0) press('ArrowRight');
    press('Enter');
    await vi.waitFor(() => expect($('.svl-only')).not.toBeNull());
    expect(Number(questions[1].since) / M / 1800).toBe(first);
    expect(document.activeElement).toBe(chart());
    expect(now().getAttribute('aria-selected')).toBe('true');
  });

  it('gives the keyboard back after each button that asks anew', async () => {
    const row = (text, over = {}) => ({ ...line(text, over), n: 1, first: at(14) });
    answers = [said([row('x')], { slots: [[at(14, 10) / M, 4]] })];
    await openLogs();
    const press = async (sel) => {
      const n = questions.length;
      $(sel).focus();
      $(sel).click();
      await vi.waitFor(() => expect(questions.length).toBeGreaterThan(n));
      await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
      return document.activeElement;
    };
    expect((await press('[data-svl-do="busiest"]')).dataset.svlDo).toBe('whole');
    expect((await press('[data-svl-do="whole"]')).dataset.svlDo).toBe('busiest');
    expect((await press('[data-svl-do="wider"]')).dataset.svlDo).toBe('wider'); // now the next larger time
    $('.svl-line').focus();
    $('.svl-line').click();
    expect((await press('[data-line="only"]')).textContent).toContain('x');
    expect(questions.some((q) => q.service === 'docker' && q.level === 'problems')).toBe(true);
    answers = [said([row('other', { at: at(9) })])];
    $('.svl-line').click();
    await press('[data-line="only"]');
    await vi.waitFor(() => expect($('.svl-line').textContent).toContain('other'));
    expect(document.activeElement).toBe($('#svl-list')); // the line is gone: the list has it
  });

  it('leaves the keyboard alone where the person went on', async () => {
    await openLogs();
    $('[data-svl-do="wider"]').focus();
    $('[data-svl-do="wider"]').click();
    $('#svl-find').focus();
    await vi.waitFor(() => expect(questions).toHaveLength(2));
    await vi.waitFor(() => expect($('.svl-empty')).not.toBeNull());
    expect(document.activeElement).toBe($('#svl-find'));
  });

  it('says the result once, in an element that stays', async () => {
    await openLogs();
    const voice = $('#svl-said');
    expect(voice.getAttribute('role')).toBe('status');
    expect(voice.textContent).toBe('No problems since midnight');
    answers = [said([line('x')])];
    $('[data-svl-do="wider"]').click();
    await vi.waitFor(() => expect(voice.textContent).toContain('That is everything of this time.'));
    expect($('#svl-said')).toBe(voice);
    $('#svl-live').click();
    await vi.waitFor(() => expect(voice.textContent).toBe(''));
  });

  it('closes the opened line when the services are shown again', async () => {
    serve(seen([service('docker', { category: 'apps' })]));
    answers = [said([line('x')])];
    await renderServicesPage($('#services-logs-mount'));
    $('[data-svl-view="logs"]').click();
    await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
    $('.svl-line').click();
    expect($('.svl-sheet')).not.toBeNull();
    $('[data-svl-view="services"]').focus();
    $('[data-svl-view="services"]').click();
    expect($('.svl-sheet')).toBeNull();
    expect(document.activeElement).toBe($('[data-svl-view="services"]'));
  });

  it('never shows a piece of its own markup as text', async () => {
    const near = [
      line('exit', { at: at(14, 14, 5), n: 3, first: at(14, 12) }),
      line('before it', { level: 6, part: '', who: 'cron' }),
    ];
    answers = [said(near, { slots: [[at(14, 10) / M, 3]] })];
    await openLogs();
    expect($('.svl-line')).not.toBeNull();
    expect($('#services-logs-mount').textContent).not.toMatch(/[<>]/);
    $('[data-svl-do="all"], [data-svl-level="all"]').click();
    await vi.waitFor(() => expect(questions.at(-1).level).toBe('all'));
    await vi.waitFor(() => expect($('.svl-line')).not.toBeNull());
    expect($('#services-logs-mount').textContent).not.toMatch(/[<>]/);
    $('.svl-line').click();
    await vi.waitFor(() => expect($('.svl-near-head')).not.toBeNull());
    expect($('.svl-sheet').textContent).toContain('before it');
    expect($('.svl-sheet').textContent).not.toMatch(/[<>]/);
  });

  it('offers the listed services and the core, and says what the log does not show', async () => {
    await openLogs({ services: seen([service('docker')]) });
    expect($('option[value="docker"]')).not.toBeNull();
    expect($('option[value="kernel"]')).not.toBeNull();
    expect($('.svl-hidden').textContent).toContain('commands typed with sudo');
    expect($('.svl-hidden').textContent).toContain('names that were tried');
  });

  it('writes a line’s time as text, and shows no bars for the first minutes of a day', async () => {
    vi.setSystemTime(new Date(2026, 5, 15, 0, 12).getTime());
    answers = [said([line('early', { at: at(0, 5, 9), n: 3, first: at(0, 2) })], { slots: [[at(0) / M, 3]] })];
    await openLogs();
    expect($('.svl-at').textContent).toMatch(/^\d+:05:09( AM)?$/);
    expect($('.svl-secs').textContent).toBe(':09');
    expect($('#svl-bars').hidden).toBe(true);
  });

  it('opens a line with what happened around it, and gives the keyboard back', async () => {
    answers = [said([{ ...line('exit <1>'), n: 24, first: at(14, 12) }])];
    await openLogs();
    answers = [said([line('exit <1>'), line('before it', { at: at(14, 14, 5), level: 6 })])];
    $('.svl-line').focus();
    $('.svl-line').click();
    await vi.waitFor(() => expect($('.svl-near-first')).not.toBeNull());
    const sheet = $('.svl-sheet');
    expect(sheet.tabIndex).toBe(-1); // a click on its text leaves the keyboard in it
    expect(words(sheet.innerHTML)).toContain('24 times');
    expect(sheet.querySelector('.is-this').textContent).toContain('exit <1>');
    sheet.querySelector('[data-line="copy"]').click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith(expect.stringContaining('exit <1> (24 times)')));
    sheet.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect($('.svl-sheet')).toBeNull();
    expect(document.activeElement).toBe($('.svl-line'));
  });

  it('adds new lines on top while live, and stops when the page is gone', async () => {
    answers = [said([line('old', { level: 6 })])];
    await openLogs();
    $('#svl-live').click();
    await vi.waitFor(() => expect($('#svl-status').hidden).toBe(false));
    answers = [said([line('new', { at: at(16, 21), level: 6 })])];
    await vi.advanceTimersByTimeAsync(5100);
    await vi.waitFor(() => expect($('.svl-line.is-new')?.textContent).toContain('new'));
    expect(questions.at(-1).since).toBe(String(at(14, 14, 6) + 1));
    $('.svl-lines > li:last-child .svl-line').focus();
    answers = [said([line('newer', { at: at(16, 22), level: 6 })])];
    await vi.advanceTimersByTimeAsync(5100);
    await vi.waitFor(() => expect($('.svl-line').textContent).toContain('newer'));
    expect(document.activeElement.textContent).toContain('old');
    const before = questions.length;
    $('#svl-body').remove();
    await vi.advanceTimersByTimeAsync(20000);
    expect(questions).toHaveLength(before);
  });

  it('stops being live by itself after a quarter of an hour', async () => {
    await openLogs();
    $('#svl-live').click();
    await vi.waitFor(() => expect($('#svl-status').hidden).toBe(false));
    await vi.advanceTimersByTimeAsync(15 * 60 * 1000 + 6000);
    expect($('#svl-live').getAttribute('aria-pressed')).toBe('false');
    const before = questions.length;
    await vi.advanceTimersByTimeAsync(20000);
    expect(questions).toHaveLength(before);
  });

  it('saves what is shown, or everything of the time, after saying what is in the file', async () => {
    await openLogs();
    $('#svl-find').value = 'disk';
    $('#svl-find').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await vi.waitFor(() => expect(questions.at(-1).find).toBe('disk'));
    $('#svl-save').click();
    expect(asked).toHaveLength(0);
    expect(document.getElementById('svl-save-dialog')?.classList.contains('kb-dialog')).toBe(true);
    expect($('.svl-careful').textContent).toContain('Read the file before you give it to someone');
    $('#svl-save-confirm').click();
    await vi.waitFor(() => expect(api.downloadBlob).toHaveBeenCalledTimes(1));
    expect(api.downloadBlob.mock.calls[0][0]).toContain('level=problems&find=disk');
    $('#svl-save').click();
    const all = $('input[value="all"]');
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    $('#svl-save-confirm').click();
    await vi.waitFor(() => expect(api.downloadBlob).toHaveBeenCalledTimes(2));
    expect(api.downloadBlob.mock.calls[1][0]).toMatch(/level=all$/);
  });
});
