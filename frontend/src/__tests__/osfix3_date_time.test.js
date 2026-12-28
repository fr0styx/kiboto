// System › Date and time: the machine's own clock in its zone, how it stands with the internet's time, and
// the rows that set it. Only what the machine reported is shown.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** @type {Record<string, any>} */ let answers = {};
const NTP_URL = '/api/system/machine/ntp';
const asks = [];
/** @type {number | null} how far the machine's clock is from this device's; null: an answer without a time */
let ahead = 0;
const puts = [];
let refuse = null;
vi.mock('../api.js', () => ({
  api: {
    get: async (url) => {
      asks.push(url);
      if (answers[url] === undefined) throw new Error('404');
      return url === NTP_URL && ahead !== null ? { ...answers[url], now_ms: Date.now() + ahead } : answers[url];
    },
    put: async (url, body) => {
      puts.push([url, body]);
      if (refuse) throw refuse;
      if ('clock_automatic' in body) {
        const ntp = answers['/api/system/machine/ntp'];
        answers['/api/system/machine/ntp'] = { ...ntp, automatic: body.clock_automatic, in_step: false };
      }
      return {};
    },
  },
}));
vi.mock('../components/mini-preview.js', () => ({ applyDashboardLayout: vi.fn(), persistDashboardLayout: vi.fn() }));
const ntpDialog = vi.hoisted(() => vi.fn());
vi.mock('../components/management/ntp-dialog.js', () => ({ openNtpDialog: ntpDialog }));

const dt = await import('../components/management/date-time.js');
const { setClockPrefs } = await import('../format.js');

const NTP = {
  managed: true,
  can: true,
  automatic: true,
  in_step: true,
  servers: [],
  server: 'time.example.org',
  offset: '+4.123ms',
};
const $ = (id) => /** @type {any} */ (document.getElementById(id));
const page = () => {
  document.body.innerHTML = `<section id="dt-clock" hidden></section><div id="server-zone-mount" hidden></div>
    <div id="machine-clock-mount" hidden></div><button id="dt-open-you"></button>`;
};
const MIN = 60000;
const clockNow = () => $('dt-clock').querySelector('.dt-now')?.textContent;
const asked = () => asks.filter((u) => u === NTP_URL).length;
/** Lets `ms` pass, with the answers that come in it. */
const pass = (ms) => vi.advanceTimersByTimeAsync(ms);

beforeEach(() => {
  puts.length = asks.length = 0;
  refuse = null;
  answers = { '/api/system/identity': { timezone: 'Asia/Tokyo' }, '/api/system/machine/ntp': NTP };
  setClockPrefs('Europe/Berlin', '24');
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'], now: Date.UTC(2026, 11, 27, 12, 0, 0) });
  ahead = (3 * 60 + 24) * MIN + 10000; // the machine is not at this device's time: 15:24:10 there
  // a proxy in front of Kiboto answers with a clock of its own: it is not the machine's
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ headers: new Headers({ Date: 'Sun, 27 Dec 2026 09:00:00 GMT' }) }))
  );
  page();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  setClockPrefs('', '');
});

describe('Date and time', () => {
  it("shows the machine's time in its own zone, not this device's, and keeps it", async () => {
    await dt.renderDateTime();
    expect($('dt-clock').hidden).toBe(false);
    expect($('dt-clock').querySelector('.dt-now').textContent).toBe('00:24'); // Tokyo, the next day
    expect($('dt-clock').querySelector('.dt-day').textContent).toContain('Monday');
    expect($('dt-step').textContent).toBe('In step with the internet, 4 ms apart');
    expect($('dt-step').dataset.tone).toBe('ok');
    await pass(MIN);
    expect(clockNow()).toBe('00:25');
    expect(fetch).not.toHaveBeenCalled();
  });

  it('without the time of the machine there is no clock, only how it stands', async () => {
    ahead = null;
    await dt.renderDateTime();
    expect($('dt-clock').querySelector('.dt-now')).toBeNull();
    expect($('dt-step').textContent).toContain('In step');
    answers['/api/system/machine/ntp'] = undefined;
    page();
    await dt.renderDateTime();
    expect($('dt-clock').hidden).toBe(true);
  });

  it('asks again every minute, and sooner while the time service waits for its first answer', async () => {
    answers[NTP_URL] = { ...NTP, automatic: false };
    ahead = -60 * MIN; // an hour slow: 11:00 where it is 12:00, 20:00 in Tokyo
    await dt.renderDateTime();
    expect(clockNow()).toBe('20:00');
    const sw = $('machine-clock-toggle');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    await pass(1);
    expect($('dt-step').textContent).toContain('Waiting for first response');
    const before = asked();
    await pass(5000);
    expect(asked()).toBe(before + 1);
    // the time service answers: the clock jumps to the right time and the line says so, on the open page
    answers[NTP_URL] = NTP;
    ahead = 0;
    await pass(5000);
    expect(clockNow()).toBe('21:00');
    expect($('dt-step').textContent).toBe('In step with the internet, 4 ms apart');
    expect($('dt-servers').textContent).toContain('time.example.org answers');
    // in step: once a minute from here
    const steady = asked();
    await pass(MIN);
    expect(asked()).toBe(steady + 1);
    expect(clockNow()).toBe('21:01');
    // something else turned it off: the switch follows, unless the person is on it
    document.activeElement?.blur?.();
    answers[NTP_URL] = { ...NTP, automatic: false };
    await pass(MIN);
    expect($('machine-clock-toggle').checked).toBe(false);
  });

  it('with no internet it is asked fast for two minutes, then once a minute', async () => {
    answers[NTP_URL] = { ...NTP, in_step: false };
    await dt.renderDateTime();
    await pass(4 * MIN);
    expect(asked()).toBeGreaterThan(20);
    const before = asked();
    await pass(5 * MIN);
    expect(asked()).toBe(before + 5);
  });

  it('a page that is not shown asks nothing, and goes on when it is back', async () => {
    await dt.renderDateTime();
    document.body.hidden = true;
    await pass(MIN); // the look that finds it hidden
    const before = asked();
    await pass(10 * MIN);
    expect(asked()).toBe(before);
    document.body.hidden = false;
    document.dispatchEvent(new Event('visibilitychange'));
    await pass(1);
    expect(asked()).toBe(before + 1);
    expect(clockNow()).toBe('00:35');
    // opened again: one clock runs, not two
    await dt.renderDateTime();
    const again = asked();
    await pass(MIN);
    expect(asked()).toBe(again + 1);
    page(); // Settings was drawn again: the old page's clock ends
    await pass(5 * MIN);
    expect(asked()).toBe(again + 1);
  });

  it('a reading that fails leaves what is shown, and an answer from before a change is not drawn', async () => {
    await dt.renderDateTime();
    answers[NTP_URL] = undefined;
    await pass(MIN);
    expect(clockNow()).toBe('00:25');
    expect($('dt-step').textContent).toContain('In step');
    expect($('machine-clock-mount').hidden).toBe(false);
    answers[NTP_URL] = NTP;
    await pass(MIN);
    expect(clockNow()).toBe('00:26');
  });

  it.each(['CET-1CEST', ':/etc/localtime'])(
    'a zone this browser does not know (%s) shows no clock, and the list still sets one',
    async (zone) => {
      answers['/api/system/identity'] = { timezone: zone };
      await dt.renderDateTime();
      expect(clockNow()).toBeUndefined();
      expect($('dt-step').textContent).toContain('In step');
      expect($('server-zone-select').selectedOptions[0].textContent).toBe(zone);
      $('server-zone-select').value = 'Asia/Tokyo';
      $('server-zone-select').dispatchEvent(new Event('change'));
      await vi.waitFor(() => expect(clockNow()).toBe('00:24'));
      expect(puts).toEqual([['/api/system/identity', { timezone: 'Asia/Tokyo' }]]);
    }
  );

  it.each(['Etc/UTC', 'UTC', 'Etc/Universal', 'Zulu'])('UTC under any of its names (%s) is one entry', async (zone) => {
    answers['/api/system/identity'] = { timezone: zone };
    await dt.renderDateTime();
    const utc = [...$('server-zone-select').options].filter((o) => /UTC/.test(o.textContent));
    expect(utc).toHaveLength(1);
    expect($('server-zone-select').value).toBe('UTC');
    expect(clockNow()).toBe('15:24');
  });

  it('says a distance only when one is known', () => {
    expect(dt.gapWords('+4.123ms')).toBe('4 ms');
    expect(dt.gapWords('-812us')).toBe('less than 1 ms');
    expect(dt.gapWords('+1.204s')).toBe('1.2 s');
    for (const none of ['', null, undefined, 'n/a', '+1min 2s']) expect(dt.gapWords(none)).toBe('');
    expect(dt.stepLine({ ...NTP, offset: '' }).text).toBe('In step with the internet');
    expect(dt.stepLine({ ...NTP, in_step: false })).toMatchObject({ tone: '' });
    expect(dt.stepLine({ ...NTP, automatic: false })).toEqual({
      text: 'Off: the clock is not checked and can drift.',
      tone: 'warn',
    });
    expect(dt.stepLine({ ...NTP, can: false }).text).toBe('This machine has nothing that sets its clock.');
    expect(dt.stepLine(null).text).toBe('');
  });

  it('names whose time servers are asked, and the one that answers', () => {
    expect(dt.serverWords(NTP)).toBe('The system’s own. time.example.org answers.');
    expect(dt.serverWords({ ...NTP, server: '' })).toBe('The system’s own.');
    expect(dt.serverWords({ ...NTP, servers: ['a.example', 'b.example'], server: 'a.example' })).toBe(
      'a.example, b.example'
    );
    expect(dt.serverWords({ ...NTP, automatic: false })).toBe('The system’s own.');
  });

  it('turns the internet’s time off and says so; a refusal puts the switch back', async () => {
    await dt.renderDateTime();
    const flip = () => {
      const sw = $('machine-clock-toggle');
      sw.checked = !sw.checked;
      sw.dispatchEvent(new Event('change'));
    };
    expect($('machine-clock-toggle').checked).toBe(true);
    flip();
    await vi.waitFor(() => expect($('dt-step').dataset.tone).toBe('warn'));
    expect(puts).toEqual([['/api/system/machine', { clock_automatic: false }]]);
    expect($('machine-clock-toggle').checked).toBe(false);
    refuse = new Error('The machine said no.');
    flip();
    const err = $('machine-clock-mount').querySelector('[data-machine-error]');
    await vi.waitFor(() => expect(err.hidden).toBe(false));
    expect(err.textContent).toBe('The machine said no.');
    expect($('machine-clock-toggle').checked).toBe(false);
    expect($('machine-clock-toggle').disabled).toBe(false);
  });

  it('opens the time servers and the person’s own clock', async () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    await dt.renderDateTime();
    $('machine-ntp-btn').click();
    await vi.waitFor(() => expect(ntpDialog).toHaveBeenCalled());
    $('dt-open-you').click();
    expect(open).toHaveBeenCalledWith('settings/you/language');
    delete (/** @type {any} */ (window).openManagementSection);
  });

  it('in a container the machine keeps the clock: its zone can be set, nothing else is offered', async () => {
    answers['/api/system/machine/ntp'] = { managed: false };
    await dt.renderDateTime();
    expect($('dt-step').textContent).toBe('The machine Kiboto runs on keeps this clock.');
    expect($('machine-clock-mount').hidden).toBe(true);
    expect($('server-zone-select').value).toBe('Asia/Tokyo');
    expect($('server-zone-select').selectedOptions[0].textContent).toMatch(/^Tokyo, /);
  });

  it('a machine whose time service cannot be read still says what This machine knows', async () => {
    answers['/api/system/machine/ntp'] = undefined;
    answers['/api/system/machine'] = { managed: true, clock: { can: false, automatic: false, in_step: false } };
    await dt.renderDateTime();
    expect($('machine-clock-toggle').disabled).toBe(true);
    expect($('machine-ntp-btn')).toBeNull();
  });
});
