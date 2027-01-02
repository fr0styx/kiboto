// SET-31, Power stage 3: the first screen of Power from one answer (GET /api/power).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import {
  livePowerSummary,
  powerWord,
  powerSentence,
  powerNumbers,
  whenPowerGoes,
  comesBack,
  stateFromReading,
  renderPowerTop,
} from '../components/management/power-top.js';
import { fetchAndRenderUpsTelemetry, renderUpsTelemetry, needsPowerRefresh } from '../components/management/ups.js';

afterEach(() => vi.restoreAllMocks());

const RULE = { minutes: 5, battery_pct: 20, timer_sec: 600 };
const KIBOTO = { by: 'kiboto', ok: true };

describe('the status line', () => {
  it('says each state in a word and a sentence', () => {
    expect(powerWord({ state: 'none' })).toBe('No battery backup');
    expect(powerSentence({ state: 'none', switch_off: { by: 'unraid' } })).toBe(
      'Kiboto has not found a UPS (a battery backup). If Unraid watches a UPS itself, Unraid shuts this Kiboto down.'
    );
    expect(powerSentence({ state: 'none' })).toMatch(/switches off at once/);
    expect(powerWord({ state: 'protected' })).toBe('Protected');
    expect(powerSentence({ state: 'protected', numbers: { battery_pct: 99.6, minutes: 31.2 } })).toBe(
      'On mains power. The UPS battery is 100 % full; the UPS estimates about 31 minutes.'
    );
    expect(powerSentence({ state: 'protected', numbers: {} })).toBe('On mains power, and the UPS is ready.');
    expect(powerWord({ state: 'look' })).toBe('Needs a look');
    expect(powerSentence({ state: 'look', reason: 'switch_off', switch_off: { by: 'kiboto', ok: false } })).toBe(
      'Nothing can switch this Kiboto off in a power cut.'
    );
    expect(
      powerSentence({ state: 'look', reason: 'battery', checks: [{ id: 'battery', ok: false, replace: true }] })
    ).toBe('The UPS says its battery needs replacing.');
    expect(powerSentence({ state: 'look', reason: 'battery', checks: [] })).toBe('The UPS battery is low.');
    expect(powerSentence({ state: 'look', reason: 'readable' })).toBe('A UPS was found, but Kiboto cannot read it.');
    expect(powerSentence({ state: 'unreadable', reason: 'permission' })).toMatch(/USB/);
    expect(powerSentence({ state: 'unreadable' })).toBe('A UPS was found, but Kiboto cannot read it.');
    expect(powerWord({ state: 'cut' })).toBe('The power is out');
    expect(powerSentence({ state: 'cut', numbers: { minutes: 26 }, rule: RULE, switch_off: KIBOTO })).toBe(
      'Your Kiboto is running on the UPS battery. The UPS estimates about 26 more minutes. Kiboto starts shutdown when the first configured limit is reached.'
    );
    expect(
      powerSentence({
        state: 'cut',
        since: 1762900000,
        numbers: {},
        rule: RULE,
        switch_off: { by: 'unraid', ok: true },
      })
    ).toMatch(
      /^Your Kiboto has been running on the UPS battery since .+ Unraid shuts this Kiboto down by its own UPS settings/
    );
    expect(powerSentence({ state: 'cut', drill: true, numbers: {}, rule: RULE, switch_off: KIBOTO })).toMatch(
      /^Practice run/
    );
    expect(powerWord({ state: 'shutting' })).toBe('Shutting down');
    expect(powerSentence({ state: 'shutting' })).toMatch(/closing your apps and shutting down now/);
    expect(powerWord({ state: 'by_hand' })).toBe('Shut this Kiboto down by hand');
    expect(powerSentence({ state: 'by_hand' })).toMatch(/cannot switch itself off here/);
    expect(powerWord({ state: 'silent' })).toBe('UPS not answering');
    expect(powerSentence({ state: 'silent' })).toBe('Kiboto cannot reach your UPS any more. Check its cable.');
  });

  it('shows up to three numbers, watts only when known', () => {
    expect(powerNumbers({ state: 'protected', numbers: { battery_pct: 87, minutes: 31, watts: 64.4 } })).toEqual([
      'Battery 87 %',
      'About 31 min',
      '64 W in use',
    ]);
    expect(powerNumbers({ state: 'protected', numbers: { battery_pct: 87, minutes: null, watts: null } })).toEqual([
      'Battery 87 %',
    ]);
    expect(powerNumbers({ state: 'none', numbers: { battery_pct: 87 } })).toEqual([]);
    expect(powerNumbers(null)).toEqual([]);
  });
});

describe('when the power goes out', () => {
  it('names who switches this Kiboto off, in red when nothing can', () => {
    const k = whenPowerGoes({ state: 'protected', switch_off: KIBOTO, rule: RULE, checks: [] });
    expect(k.line).toBe('Kiboto shuts down safely when the battery is nearly empty.');
    expect(k.steps).toHaveLength(4);
    expect(k.steps[1]).toMatch(/about 5 minutes or 20 % left/);
    expect(k.steps[3]).toBe('Last, Kiboto switches itself off.');
    const host = whenPowerGoes({ state: 'protected', switch_off: { by: 'truenas', ok: true }, rule: RULE, checks: [] });
    expect(host.line).toMatch(/^TrueNAS shuts your Kiboto down/);
    expect(host.steps[3]).toBe('Last, TrueNAS switches this Kiboto off, by its own UPS settings.');
    const nobody = whenPowerGoes({
      state: 'look',
      switch_off: { by: 'kiboto', ok: false, detail: 'No host shutdown command is mounted.' },
      rule: RULE,
      checks: [],
    });
    expect(nobody.bad).toBe(true);
    expect(nobody.steps[3]).toBe('Nothing can switch this Kiboto off: No host shutdown command is mounted.');
    const blind = whenPowerGoes({
      state: 'protected',
      switch_off: KIBOTO,
      rule: RULE,
      checks: [{ id: 'rule', ok: true, blind: true }],
    });
    expect(blind.steps[1]).toMatch(/^Kiboto keeps everything running for 10 minutes on battery/);
    const none = whenPowerGoes({ state: 'none' });
    expect(none.line).toBe('Without a battery backup, this Kiboto switches off at once.');
    expect(none.steps).toHaveLength(3);
  });
});

describe('will it start again by itself', () => {
  it('is proven only after a real power cut', () => {
    expect(comesBack({}).line).toBe('Not proven yet.');
    expect(comesBack({ comes_back: { answer: 'host', host: 'Unraid' } }).line).toBe('Unraid decides this.');
    expect(comesBack({ comes_back: { answer: 'proven', at: 1762900000 } }).line).toMatch(/^Yes, proven on /);
    expect(comesBack({ comes_back: { answer: 'no', at: 1762900000 } }).line).toMatch(/^No: after the power cut on /);
    expect(comesBack({}).detail).toMatch(/Restore on AC power loss/);
  });
});

describe('the first screen', () => {
  it('works out a state from a bare reading for an older server', () => {
    expect(stateFromReading(null).state).toBe('none');
    expect(stateFromReading({ available: true, permission_error: true }).reason).toBe('permission');
    expect(stateFromReading({ available: false }).state).toBe('none');
    expect(stateFromReading({ available: true, on_battery: true, time_left_min: 12 }).state).toBe('cut');
    expect(stateFromReading({ available: true, status: 'OL RB' }).checks[0].replace).toBe(true);
    expect(stateFromReading({ available: true, status: 'OL', battery_charge_pct: 15 }).state).toBe('look');
    expect(stateFromReading({ available: true, status: 'OL', battery_charge_pct: 90 }).state).toBe('protected');
  });

  it('draws the three answers and keeps an open section open', () => {
    document.body.innerHTML = '<div id="ups-status-line"></div>';
    const box = /** @type {HTMLElement} */ (document.getElementById('ups-status-line'));
    const s = {
      state: 'by_hand',
      numbers: { battery_pct: 4 },
      switch_off: { by: 'kiboto', ok: false, detail: 'none' },
      rule: RULE,
      checks: [],
    };
    renderPowerTop(box, s);
    expect(box.dataset.state).toBe('cut');
    expect(box.dataset.power).toBe('by_hand');
    expect(box.querySelector('#ups-status-word')?.textContent).toBe('Shut this Kiboto down by hand');
    expect(box.querySelectorAll('.pw-number')).toHaveLength(1);
    expect(box.querySelector('.pw-when')?.classList.contains('is-bad')).toBe(true);
    box.querySelector('.pw-when')?.setAttribute('open', '');
    renderPowerTop(box, s);
    expect(box.querySelector('.pw-when')?.hasAttribute('open')).toBe(true);
    expect(box.querySelector('.pw-back')?.hasAttribute('open')).toBe(false);
    renderPowerTop(null, s); // no box: nothing happens
  });

  it('the page asks /api/power and folds the rest away without a UPS', async () => {
    document.body.innerHTML =
      '<div id="mgmt-sec-ups"><div id="ups-status-line"></div><section id="power-check" hidden></section><div id="ups-cockpit-config-section"></div></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/power'
        ? {
            state: 'protected',
            numbers: { battery_pct: 90, minutes: 40 },
            switch_off: KIBOTO,
            rule: RULE,
            checks: [],
            tests: { practice: { at: 1762900000, ok: true, detail: 'Kiboto shuts the server down.' } },
          }
        : url === '/api/ups'
          ? { available: true, status: 'OL', battery_charge_pct: 90 }
          : {}
    );
    await fetchAndRenderUpsTelemetry();
    const pane = /** @type {HTMLElement} */ (document.getElementById('mgmt-sec-ups'));
    expect(pane.dataset.upsState).toBe('mains');
    expect(document.getElementById('ups-status-word')?.textContent).toBe('Protected');
    expect(document.getElementById('ups-practice-line')?.hidden).toBe(false);
    expect(document.getElementById('ups-show-setup')?.hidden).toBe(true);
  });
});

describe('one question after a real power cut', () => {
  it('asks whether this Kiboto switched on by itself and passes the answer on', () => {
    expect(comesBack({ comes_back: { answer: 'ask', at: 1762900000 } }).line).toMatch(
      /^After the power cut on .+: did this Kiboto switch on again by itself\?$/
    );
    document.body.innerHTML = '<div id="b"></div>';
    const box = /** @type {HTMLElement} */ (document.getElementById('b'));
    const answers = [];
    renderPowerTop(
      box,
      {
        state: 'protected',
        numbers: {},
        switch_off: { by: 'kiboto', ok: true },
        rule: RULE,
        checks: [],
        comes_back: { answer: 'ask', at: 1762900000 },
      },
      (yes) => answers.push(yes)
    );
    expect(box.querySelector('.pw-back')?.hasAttribute('open')).toBe(true);
    /** @type {HTMLElement} */ (box.querySelector('[data-back="yes"]')).click();
    /** @type {HTMLElement} */ (box.querySelector('[data-back="no"]')).click();
    expect(answers).toEqual([true, false]);
  });
});

describe('the UPS sockets', () => {
  it('says whether the UPS switches its sockets back on', async () => {
    const { socketsLine } = await import('../components/management/power-top.js');
    expect(socketsLine({})).toBe('');
    expect(socketsLine({ sockets: { ok: true } })).toMatch(/^Your UPS can switch its sockets back on/);
    expect(socketsLine({ sockets: { ok: false, code: 'no_command' } })).toMatch(/^Your UPS has no command/);
    expect(socketsLine({ sockets: { ok: false, code: 'unreachable' } })).toMatch(/^Kiboto could not ask/);
    expect(comesBack({ sockets: { ok: true } }).detail).toContain('Your UPS can switch its sockets back on');
  });
});

describe('live power transitions', () => {
  const mains = { available: true, status: 'OL', model: 'APC', battery_charge_pct: 26, time_left_min: 18 };
  const cut = { ...mains, status: 'OB DISCHRG', battery_charge_pct: 19, time_left_min: 15.8 };
  const recovery = {
    ...mains,
    status: 'OL CHRG',
    battery_charge_pct: 43,
    time_left_min: 25.9,
    load_pct: 2,
    output_volts: 230,
  };
  const policy = {
    state: 'protected',
    switch_off: { by: 'unraid', ok: true },
    numbers: { battery_pct: 26, minutes: 18 },
    rule: RULE,
  };

  it('keeps the gauge, source, runtime and summary together even if policy arrives late', async () => {
    document.body.innerHTML =
      '<section id="mgmt-sec-ups"><div class="pw-live"><div id="ups-status-line"></div><div id="mgmt-ups-charge"></div><div id="ups-battery-state"></div><div id="ups-twin-linev"></div><div id="ups-twin-grid-status"></div><div id="mgmt-ups-runtime"></div><div id="mgmt-ups-load"></div><div id="ups-twin-watts"></div></div></section>';
    const text = (id) => document.getElementById(id)?.textContent;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/ups') return mains;
      if (url === '/api/power') {
        renderUpsTelemetry(cut);
        return policy;
      }
      return {};
    });
    await fetchAndRenderUpsTelemetry();
    expect(text('mgmt-ups-charge')).toBe('19%');
    expect(text('ups-status-word')).toBe('The power is out');
    expect(text('ups-status-sentence')).toContain('16 more minutes');
    expect(text('ups-status-line')).not.toContain('26 %');
    const question = /** @type {HTMLElement} */ (document.querySelector('.pw-when summary'));
    question.click();
    question.focus();
    vi.mocked(api.get).mockResolvedValue(policy);
    renderUpsTelemetry(recovery);
    await vi.waitFor(() => expect(text('ups-status-word')).toBe('Charging'));
    expect(text('ups-battery-state')).toBe('Charging');
    expect(text('ups-twin-linev')).toBe('On mains power');
    expect(text('ups-twin-grid-status')).toBe('');
    expect(text('mgmt-ups-charge')).toBe('43%');
    expect(text('mgmt-ups-runtime')).toBe('About 26 min on battery');
    expect(text('ups-twin-watts')).toBe('2 % load');
    expect(text('mgmt-ups-load')).toBe('');
    expect(document.activeElement).toBe(document.querySelector('.pw-when summary'));
    expect(document.querySelector('.pw-when')?.hasAttribute('open')).toBe(true);
    renderUpsTelemetry({ ...recovery, stale: true });
    expect(text('mgmt-ups-charge')).toBe('—');
    expect(text('mgmt-ups-runtime')).toBe('');
    expect(text('ups-twin-watts')).toBe('—');
    expect(text('ups-status-word')).not.toBe('Charging');
  });

  it('asks the server when a custom cutoff or timer is crossed, without polling at each tick', () => {
    const before = { ...cut, battery_charge_pct: 41 };
    const after = { ...cut, battery_charge_pct: 39 };
    const server = {
      ...policy,
      state: 'cut',
      since: 100,
      rule: { ...RULE, battery_pct: 40, policy: 'timer', timer_sec: 60 },
    };
    expect(needsPowerRefresh(before, after, server, 150000, 151000)).toBe(true);
    expect(needsPowerRefresh(after, after, server, 151000, 159000)).toBe(false);
    expect(needsPowerRefresh(after, after, server, 151000, 160000)).toBe(true);
    expect(needsPowerRefresh(after, after, server, 160000, 161000)).toBe(false);
    const fsd = livePowerSummary({ ...cut, status: 'OB FSD' }, { ...policy, switch_off: { ok: false } });
    expect(powerWord(fsd)).toBe('Shutdown requested');
    expect(powerSentence(fsd)).not.toContain('closing your apps');
  });

  it('keeps an urgent server decision visible even if telemetry is earlier or missing', () => {
    for (const state of ['shutting', 'by_hand']) {
      for (const sample of [mains, { unreachable: true }, { available: false }, { ...cut, stale: true }]) {
        const summary = livePowerSummary(sample, { ...policy, state });
        expect(summary.state).toBe(state);
        expect(powerWord(summary)).toBe(state === 'by_hand' ? 'Shut this Kiboto down by hand' : 'Shutting down');
      }
    }
  });

  it('keeps a manual shutdown warning over a failed refresh until the server clears it', async () => {
    document.body.innerHTML = '<div id="ups-status-line"></div>';
    const urgent = { ...policy, state: 'by_hand', switch_off: { by: 'unraid', ok: false } };
    const answers = [urgent, null, policy];
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/ups') return mains;
      if (url !== '/api/power') return {};
      const answer = answers.shift();
      if (!answer) throw new Error('connection lost');
      return answer;
    });
    for (const expected of ['by_hand', 'by_hand', 'protected']) {
      await fetchAndRenderUpsTelemetry();
      expect(document.getElementById('ups-status-line')?.dataset.power).toBe(expected);
    }
    expect(needsPowerRefresh(mains, mains, urgent, 1000, 2000)).toBe(false);
    expect(needsPowerRefresh(mains, mains, urgent, 1000, 31000)).toBe(true);
  });

  it('refreshes on a hardware warning even when both readings already look low', () => {
    const server = { ...policy, state: 'cut', rule: { ...RULE, battery_pct: 10 } };
    const before = { ...cut, battery_charge_pct: 18 };
    for (const after of [
      { ...before, status: 'OB LB' },
      { ...before, battery_low: true },
    ]) {
      expect(needsPowerRefresh(before, after, server, 1000, 2000)).toBe(true);
      expect(needsPowerRefresh(after, after, server, 2000, 3000)).toBe(false);
      expect(needsPowerRefresh(after, before, server, 3000, 4000)).toBe(true);
    }
  });

  it.each(['initial', 'subsequent'])('refreshes a hardware warning during the %s policy request', async (phase) => {
    document.body.innerHTML = '<div id="ups-status-line"></div>';
    const before = { ...cut, battery_charge_pct: 18 };
    const server = { ...policy, state: 'cut', rule: { ...RULE, battery_pct: 10 } };
    const urgent = { ...server, state: 'by_hand', switch_off: { by: 'unraid', ok: false } };
    const slow = Promise.withResolvers();
    let reads = 0;
    const delayedRead = phase === 'initial' ? 1 : 2;
    // Exercise the real API client: overlapping GETs normally share the first response.
    vi.spyOn(window, 'fetch').mockImplementation(async (url) => {
      if (String(url).endsWith('/api/ups')) return Response.json(before);
      if (!String(url).endsWith('/api/power')) return Response.json({});
      reads++;
      if (reads === delayedRead) return slow.promise;
      return Response.json(reads > delayedRead ? urgent : server);
    });
    if (phase === 'subsequent') await fetchAndRenderUpsTelemetry();
    const pending = fetchAndRenderUpsTelemetry();
    await vi.waitFor(() => expect(reads).toBe(delayedRead));
    const low = { ...before, status: 'OB LB' };
    renderUpsTelemetry(low);
    renderUpsTelemetry({ ...low });
    const word = () => document.getElementById('ups-status-word')?.textContent;
    try {
      await vi.waitFor(() => expect(word()).toBe('Shut this Kiboto down by hand'));
    } finally {
      slow.resolve(Response.json(server));
      await pending;
    }
    expect(word()).toBe('Shut this Kiboto down by hand');
    expect(reads).toBe(delayedRead + 1);
  });

  it('rechecks a cutoff crossed before the first policy revealed the configured limit', async () => {
    document.body.innerHTML = '<div id="ups-status-line"></div>';
    const server = { ...policy, state: 'cut', rule: { ...RULE, battery_pct: 40 } };
    let reads = 0;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (url === '/api/ups') return { ...cut, battery_charge_pct: 41 };
      if (url !== '/api/power') return {};
      if (++reads === 1) {
        renderUpsTelemetry({ ...cut, battery_charge_pct: 39 });
        return server;
      }
      return { ...server, state: 'shutting' };
    });
    await fetchAndRenderUpsTelemetry();
    expect(document.getElementById('ups-status-word')?.textContent).toBe('Shutting down');
    expect(reads).toBe(2);
  });

  it('keeps the fallback timer and only replaces the battery check', () => {
    const checks = [
      { id: 'battery', ok: true },
      { id: 'rule', blind: true },
    ];
    const summary = livePowerSummary({ available: true, status: 'OL RB' }, { ...policy, checks });
    expect(powerSentence(summary)).toContain('replacing');
    expect(whenPowerGoes(summary).steps[1]).toContain('10 minutes on battery');
    expect(summary.checks.filter((c) => c.id === 'battery')).toHaveLength(1);
    expect(checks[0].ok).toBe(true);
  });

  it.each(['unraid', 'truenas'])('never promises host shutdown when %s cannot switch off', async (by) => {
    document.body.innerHTML = '<div id="ups-status-line"></div><p id="ups-host-policy"></p><p id="ups-rule-intro"></p>';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url === '/api/ups' ? mains : { ...policy, switch_off: { by, ok: false } }
    );
    await fetchAndRenderUpsTelemetry();
    expect(document.getElementById('ups-host-policy')?.textContent).toContain('could not be verified');
    const summary = { ...policy, state: 'look', reason: 'switch_off', switch_off: { by, ok: false } };
    const charging = livePowerSummary({ ...mains, status: 'OL CHRG', battery_state: 'charging' }, summary);
    expect(powerWord(charging)).toContain('Charging');
    expect(powerSentence(charging)).toContain('could not be verified');
    expect(whenPowerGoes(charging).bad).toBe(true);
    expect(powerSentence(summary)).toContain('could not be verified');
    expect(powerSentence({ ...summary, state: 'cut' })).toContain('could not be verified');
    expect(whenPowerGoes(summary).line).toContain('could not be verified');
    expect(whenPowerGoes(summary).steps.join(' ')).not.toContain('Nothing can switch');
    expect(document.getElementById('ups-rule-intro')?.hidden).toBe(true);
    expect(document.body.textContent).not.toContain('controls shutdown');
  });

  it('preserves authoritative shutdown and connection warnings without inventing a charging state', () => {
    for (const state of ['shutting', 'by_hand']) expect(livePowerSummary(cut, { ...policy, state }).state).toBe(state);
    expect(livePowerSummary({ available: false }, { state: 'silent' }).state).toBe('silent');
    expect(livePowerSummary(recovery, { state: 'cut', drill: true }).drill).toBe(true);
    expect(livePowerSummary(recovery, { ...policy, switch_off: { ok: false } }).reason).toBe('switch_off');
    expect(powerWord(livePowerSummary(mains, null))).toBe('On mains power');
    expect(powerSentence(livePowerSummary(mains, policy))).toContain('not reporting');
    expect(powerSentence(livePowerSummary(cut, null))).toContain('could not be verified');
    expect(powerSentence(livePowerSummary(cut, { ...policy, switch_off: { ok: false } }))).not.toContain(
      'will shut down'
    );
  });
});
