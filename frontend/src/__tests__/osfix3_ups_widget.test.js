// The desktop's UPS widget and the other places that read the same reading: with no UPS nothing says
// "online" and no battery is made up; a UPS that cannot be read is neither missing nor well.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { drawUpsWidget } from '../components/ups-widget.js';
import { upsOnBattery, upsReading } from '../ups-reading.js';
import { applyTranslations } from '../i18n.js';
import * as i18n from '../i18n.js';
import { initWidgets } from '../components/widgets.js';
import { KibotoEventBus } from '../event-bus.js';
import { updateHardwareTelemetry } from '../components/dashboard.js';
import { renderCoolingHardwareCard } from '../components/monitor-app/monitor-app.js';
import { drawKept, readHints } from '../boot-hints.js';
import { renderUpsTelemetry, upsSentence, upsState } from '../components/management/ups.js';
import { renderPowerTop, stateFromReading } from '../components/management/power-top.js';

const WIZARD = readFileSync(resolve(__dirname, '../windows/setup-wizard.html'), 'utf8');

const user = vi.hoisted(() => ({ now: { role_id: 'admin', scopes: ['*'] }, may: true }));
vi.mock('../route-access.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  currentUser: () => user.now,
  canOpen: () => user.may,
}));

// what backend/hardware/ups.py sends for each case
const NONE = {
  available: false,
  status: 'Not Configured / Offline',
  battery_charge_pct: null,
  load_pct: null,
  time_left_min: null,
  protocol: 'offline',
  on_battery: false,
};
// one is set up, and its cable is out or its server is down
const GONE = { ...NONE, unreachable: true };
const LOST = { available: true, status: 'COMMLOST', power_state: 'unknown', on_battery: false, battery_charge_pct: 95 };
const OFF = { ...NONE, status: 'Disabled', protocol: 'disabled' };
const PERM = { available: true, status: 'Permission Required', permission_error: true, on_battery: false };
const MAINS = {
  available: true,
  status: 'ONLINE',
  power_state: 'online',
  on_battery: false,
  battery_charge_pct: 100,
  load_pct: 12,
  power_watts: 64,
  time_left_min: 41.6,
};
const CUT = { ...MAINS, status: 'OB DISCHRG', power_state: 'on_battery', on_battery: true, battery_charge_pct: 44 };

const CARD = `<div class="desktop-widget" id="widget-ups-gauge">
  <span id="w-ups-badge">—</span>
  <div class="dsk-col-4"><span id="w-ups-battery">—</span><div id="w-ups-bar"></div>
    <strong id="w-ups-load">—</strong><strong id="w-ups-runtime">—</strong></div></div>`;
/** The live readings as the desktop gets them. */
async function reading(ups) {
  KibotoEventBus.emit('stats:updated', { ups });
  await new Promise((done) => requestAnimationFrame(done));
}
const text = (id) => document.getElementById(id)?.textContent;
const card = () => /** @type {HTMLElement} */ (document.getElementById('widget-ups-gauge'));

beforeEach(() => {
  user.now = { role_id: 'admin', scopes: ['*'] };
  user.may = true;
  document.body.innerHTML = CARD;
  /** @type {any} */ (window).openManagementWindow = vi.fn();
});
afterEach(() => {
  delete (/** @type {any} */ (window).openManagementWindow);
  document.body.innerHTML = '';
});

describe('UPS widget', () => {
  for (const [name, said] of [
    ['no UPS', NONE],
    ['UPS reading switched off', OFF],
  ])
    it(`${name}: says so, with the way to set one up, and never online or a battery`, async () => {
      initWidgets();
      await reading(said);
      expect(text('w-ups-badge')).toBe('No UPS');
      expect(card().textContent).not.toMatch(/online|%|min/i);
      expect(card().textContent).toContain('No battery backup');
      expect(document.getElementById('w-ups-bar')?.style.width).toBe('0%');
      const btn = /** @type {HTMLButtonElement} */ (card().querySelector('[data-ups-setup]'));
      expect(btn.textContent).toBe('Set up a UPS');
      btn.click();
      expect(/** @type {any} */ (window).openManagementWindow).toHaveBeenCalledTimes(1);
      expect(/** @type {any} */ (window).openManagementWindow).toHaveBeenCalledWith('mgmt-sec-ups');
      // the next reading does not redraw the button under a finger or the focus
      await reading({ ...said });
      expect(card().querySelector('[data-ups-setup]')).toBe(btn);
    });

  it('is a button to Power itself only while it holds no other button', async () => {
    const role = () => [card().getAttribute('role'), card().getAttribute('tabindex')];
    document.body.innerHTML = `<div id="desktop-widgets-container">${CARD}</div>`;
    drawUpsWidget(NONE); // as after a refresh: the button is there before the widgets start
    initWidgets();
    expect(role()).toEqual([null, null]);
    card().click(); // the mouse still opens Power anywhere on it
    expect(/** @type {any} */ (window).openManagementWindow).toHaveBeenCalledTimes(1);
    await reading(MAINS);
    expect(role()).toEqual(['button', '0']);
    await reading(GONE);
    expect(role()).toEqual([null, null]);
    user.may = false;
    await reading(NONE);
    expect(role()).toEqual(['button', '0']);
  });

  it('offers no button to someone who may not open Power', () => {
    user.may = false;
    drawUpsWidget(NONE);
    expect(card().querySelector('button')).toBeNull();
    expect(card().textContent).toContain('No battery backup');
    user.may = true;
    user.now = null; // not known yet
    drawUpsWidget(NONE);
    expect(card().querySelector('button')).toBeNull();
  });

  it('a UPS that is found but cannot be read is neither online nor missing', () => {
    for (const said of [
      PERM,
      { ...NONE, unreadable: true },
      { ...MAINS, status: 'COMMLOST', power_state: 'unknown' },
    ]) {
      drawUpsWidget(said);
      expect(text('w-ups-badge')).toBe('No reading');
      expect(card().textContent).toContain('cannot read it');
      expect(card().textContent).not.toMatch(/online/i);
      expect(text('w-ups-battery')).toBe('—');
    }
  });

  it('a UPS that is set up and does not answer is not "No UPS": it leads to Power, not to setting one up', () => {
    drawUpsWidget(GONE);
    expect(card().dataset.ups).toBe('unreachable');
    expect(text('w-ups-badge')).toBe('No reading');
    expect(card().textContent).toContain('cannot reach your UPS');
    expect(card().querySelector('[data-ups-setup]')?.textContent).toBe('Open Power');
    expect(card().textContent).not.toMatch(/online|%|min\b|Set up/i);
  });

  it('draws a real reading, and takes the empty line away again', () => {
    drawUpsWidget(NONE);
    drawUpsWidget(MAINS);
    expect(card().dataset.ups).toBe('mains');
    expect(card().querySelector('.ups-w-empty')).toBeNull();
    expect(text('w-ups-badge')).toBe('ONLINE');
    expect(text('w-ups-battery')).toBe('100%');
    expect(text('w-ups-load')).toBe('64 W');
    expect(text('w-ups-runtime')).toBe('42 min');
    drawUpsWidget(CUT);
    expect(text('w-ups-badge')).toBe('ON BATT');
    expect(document.getElementById('w-ups-bar')?.style.width).toBe('44%');
    // a UPS that does not say how much is left: no "-- min"
    drawUpsWidget({ ...MAINS, power_watts: null, load_pct: 7, time_left_min: null, battery_charge_pct: null });
    expect(text('w-ups-runtime')).toBe('—');
    expect(text('w-ups-battery')).toBe('—');
    expect(text('w-ups-load')).toBe('7%');
  });

  it('a battery that wants replacing is not a power cut', () => {
    expect(upsOnBattery({ status: 'ONLINE REPLACEBATT' })).toBe(false);
    expect(upsOnBattery({ status: 'ONBATT' })).toBe(true);
    expect(upsOnBattery({ status: 'OB LB' })).toBe(true);
    expect(upsReading({ available: true, status: 'ONLINE REPLACEBATT', on_battery: false })).toBe('mains');
    expect(drawUpsWidget(null)).toBeNull();
  });
});

describe('a refresh', () => {
  const root = document.documentElement;
  const look = () => ({
    state: card().dataset.ups,
    badge: text('w-ups-badge'),
    empty: card().querySelector('.ups-w-empty')?.outerHTML,
  });
  const refresh = () => {
    document.body.innerHTML = CARD;
    drawKept();
  };
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
    root.className = 'has-auth-session';
    localStorage.setItem('kiboto_desktop_owner', 'u-sam');
    user.now = /** @type {any} */ ({ id: `u-${Math.random()}`, role_id: 'admin', scopes: ['*'] });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    root.className = '';
    localStorage.clear();
    sessionStorage.clear();
  });
  const fresh = (age = 0) =>
    sessionStorage.setItem('kiboto_last_numbers:u-sam', JSON.stringify({ at: Date.now() - age, s: {} }));

  it.each([
    ['no UPS', NONE],
    ['out of reach', GONE],
    ['unreadable', PERM],
    ['mains', MAINS],
    ['battery', CUT],
  ])('%s: the first frame has the state, the words and the button as last drawn', (_, ups) => {
    drawUpsWidget(ups);
    fresh();
    const was = look();
    refresh();
    expect(look()).toEqual(was);
    // the first reading takes the same parts over: nothing is drawn again, also while the account is not known
    const box = card().querySelector('.ups-w-empty');
    const btn = card().querySelector('button');
    user.now = /** @type {any} */ (null);
    drawUpsWidget(ups);
    expect(look()).toEqual(was);
    expect(card().querySelector('.ups-w-empty')).toBe(box);
    expect(card().querySelector('button')).toBe(btn);
    btn?.click();
    expect(/** @type {any} */ (window).openManagementWindow).toHaveBeenCalledTimes(btn ? 1 : 0);
  });

  it('the top bar says "No reading" from the first frame too', () => {
    drawUpsWidget(LOST);
    document.body.innerHTML = `${CARD}<i id="topbar-ups-dot"></i><b id="topbar-ups-text">—</b>`;
    drawKept();
    expect(text('topbar-ups-text')).toBe('No reading');
    expect(document.getElementById('topbar-ups-dot')?.style.background).toContain('--warn');
  });

  it('"online" is a reading: not from numbers older than 10 minutes, or none in this tab', () => {
    drawUpsWidget(MAINS);
    for (const age of [null, 11 * 60 * 1000]) {
      if (age) fresh(age);
      refresh();
      expect(card().dataset.ups).toBe('mains');
      expect(text('w-ups-badge')).toBe('—');
    }
  });

  it('without a state kept, or with one it does not know, it claims nothing', () => {
    const css = readFileSync(resolve(__dirname, '../styles/65-index-markup.css'), 'utf8');
    expect(css).toMatch(/#w-ups-bar \{[^}]*width: 0%/); // no full green battery either
    for (const ups of [
      undefined,
      'mains',
      { s: 'constructor', b: 'ONLINE', l: 'x', lang: '' },
      { s: 'online"]', b: 'ONLINE', l: 'x', lang: '' },
      { s: 'none', b: 'No UPS', l: { x: 1 }, lang: '' },
      { s: 'none', b: 'Keine USV', l: 'x', lang: 'de' }, // words of another language
    ]) {
      localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-sam', ups }));
      refresh();
      expect(look()).toEqual({ state: undefined, badge: '—', empty: undefined });
    }
    // words are words, never markup
    const l = '<img src=x>';
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-sam', ups: { s: 'none', l, a: l, lang: '' } }));
    refresh();
    expect(card().querySelector('img')).toBeNull();
    expect(card().querySelector('button')?.textContent).toBe(l);
  });

  it('the words kept stay until the language is in full', () => {
    localStorage.setItem('kiboto_language', 'de');
    const kept = { s: 'none', b: 'Keine USV', l: 'Kein Akku', a: 'USV einrichten', lang: 'de' };
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-sam', ups: kept }));
    refresh();
    const was = look();
    expect(was.badge).toBe('Keine USV');
    const partial = vi.spyOn(i18n, 'languagePartial').mockReturnValue(true);
    drawUpsWidget(NONE);
    expect(look()).toEqual(was);
    expect(readHints().ups).toEqual(kept);
    drawUpsWidget(GONE); // another state now: that comes first
    expect(card().dataset.ups).toBe('unreachable');
    partial.mockReturnValue(false);
    drawUpsWidget(NONE);
    expect(readHints().ups.b).toBe('No UPS');
  });
});

describe('Power, for a UPS out of reach or with an unclear status', () => {
  it('Advanced says "No reading" in the warning colour, never mains power', () => {
    document.body.innerHTML = '<b id="mgmt-ups-status"></b>';
    const el = /** @type {HTMLElement} */ (document.getElementById('mgmt-ups-status'));
    for (const [ups, word, color] of [
      [LOST, 'No reading', '--warn'],
      [GONE, 'No reading', '--warn'],
      [NONE, 'Offline', '--muted'],
      [MAINS, 'On mains power', '--ok2'],
      [CUT, 'On battery', '--warn'],
    ]) {
      renderUpsTelemetry(ups);
      expect(el.textContent).toBe(word);
      expect(el.style.color).toContain(color);
    }
  });
  it('"Look again" is there with no UPS, a silent one and one out of reach', () => {
    const css = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');
    const rule = css.split('\n').find((l) => l.includes('#btn-refresh-ups { display: none')) || '';
    for (const s of ['none', 'silent', 'unreadable']) expect(rule).toContain(`:not([data-power="${s}"])`);
  });
});

describe('with nothing to read', () => {
  it('the widget shows its line alone: no empty charge, load and runtime above it', () => {
    const css = readFileSync(resolve(__dirname, '../styles/26-desktop-widgets.css'), 'utf8');
    const rule =
      css.split('\n').find((l) => l.startsWith('#widget-ups-gauge:is(') && l.includes('display: none')) || '';
    for (const ups of [NONE, PERM, LOST, GONE]) expect(rule).toContain(`[data-ups="${upsReading(ups)}"]`);
    for (const ups of [MAINS, CUT]) expect(rule).not.toContain(`"${upsReading(ups)}"`);
  });
});

describe('the top bar reads the same UPS', () => {
  const pill = () => /** @type {HTMLElement} */ (document.getElementById('topbar-ups-pill'));
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="topbar-ups-pill" class="hidden" data-i18n-title="ui.click_to_open_power_battery"><i id="topbar-ups-dot"></i><b id="topbar-ups-text"></b></div>';
  });
  it('is not there without a UPS, and does not say mains power for one it cannot read', () => {
    updateHardwareTelemetry({ ups: NONE });
    expect(pill().classList.contains('hidden')).toBe(true);
    updateHardwareTelemetry({ ups: PERM });
    expect(pill().title).toContain('cannot read it');
    updateHardwareTelemetry({ ups: { ...MAINS, status: 'ONLINE REPLACEBATT' } });
    expect(pill().title).toContain('On mains power');
  });
  it('is there, in the warning colour, for a UPS that cannot be read or reached', () => {
    for (const [said, words] of [
      [{ ...NONE, unreadable: true }, 'cannot read it'],
      [GONE, 'cannot reach your UPS'],
      [LOST, 'cannot read it'],
    ]) {
      updateHardwareTelemetry({ ups: NONE });
      updateHardwareTelemetry({ ups: said });
      expect(pill().classList.contains('hidden')).toBe(false);
      expect(pill().title).toContain(words);
      // one or the other: no charge beside "cannot read it"
      expect(pill().title + text('topbar-ups-text')).not.toMatch(/%/);
      expect(text('topbar-ups-text')).toBe('No reading'); // not "UPS: UPS"
      expect(document.getElementById('topbar-ups-dot')?.style.background).toContain('--warn');
      applyTranslations(); // the rest of the language comes after the first reading
      expect(pill().title).toContain(words);
    }
    updateHardwareTelemetry({ ups: { ...CUT, battery_charge_pct: null } });
    expect(text('topbar-ups-text')).toBe('ON BATT');
    updateHardwareTelemetry({ ups: CUT });
    expect(pill().title).toBe('Power cut: this Kiboto runs on its battery. (44%)');
    expect(text('topbar-ups-text')).toBe('⚡ 44%');
  });
});

describe('the first setup says what the UPS says', () => {
  const said = async (ups) => {
    const { openSetupWizard } = await import('../components/setup-wizard.js');
    openSetupWizard({ ups }, true);
    const el = /** @type {HTMLElement} */ (document.getElementById('setup-ups-text'));
    return [el.textContent || '', el.style.color, document.getElementById('setup-ups-badge')?.style.background || ''];
  };
  beforeEach(() => {
    document.body.innerHTML = new DOMParser().parseFromString(WIZARD, 'text/html').body.innerHTML;
  });
  it('green and "online" only on mains power', async () => {
    const [words, color] = await said({ ...MAINS, model: 'Back-UPS 700' });
    expect(words).toBe('UPS online & monitored (Back-UPS 700) - 100%');
    expect(color).toContain('--ok2');
  });
  it.each([
    ['on battery', CUT, 'Power cut: this Kiboto runs on its battery.'],
    ['no right to open it', PERM, 'cannot read it'],
    ['an answer without a status', { ...NONE, unreadable: true }, 'cannot read it'],
    ['a status that names neither mains nor battery', LOST, 'cannot read it'],
    ['set up, not answering', GONE, 'cannot reach your UPS'],
  ])('%s: in the warning colour, never online or "No UPS"', async (_, ups, words) => {
    const [text, color, dot] = await said(ups);
    expect(text).toContain(words);
    expect(text).not.toMatch(/online|No UPS/);
    applyTranslations(); // a language that finishes loading writes every marked text again
    expect(document.getElementById('setup-ups-text')?.textContent).toBe(text);
    expect(color).toContain('--warn');
    expect(dot).toContain('--warn');
  });
  it('without one it says so, quietly', async () => {
    const [words, color] = await said(NONE);
    expect(words).toContain('No UPS detected');
    expect(color).toContain('--muted');
  });
});

describe('Performance says what the UPS says', () => {
  const card = (ups) => String(renderCoolingHardwareCard({ fans: [900], ups }));
  it('on mains, on battery, or no reading; and no line for one it cannot open', () => {
    expect(card(MAINS)).toContain('Online');
    expect(card(CUT)).toContain('On battery');
    expect(card(LOST)).toContain('No reading');
    expect(card(LOST)).not.toContain('Online');
    for (const none of [PERM, NONE, GONE, { ...MAINS, unreadable: true }]) {
      expect(card(none)).not.toMatch(/Online|On battery|No reading/);
    }
  });
});

describe('Power agrees with the desktop', () => {
  it('says out of reach, and never "protected" for a status that names neither mains nor battery', () => {
    expect(upsState(GONE)).toBe('unreadable');
    expect(upsSentence(GONE)).toContain('cannot reach your UPS');
    expect(upsState(LOST)).toBe('unreadable');
    expect(upsSentence(LOST)).toContain('cannot read it');
    expect(stateFromReading(GONE)).toEqual({ state: 'unreadable', reason: 'unreachable' });
    expect(stateFromReading(LOST).state).toBe('unreadable');
    expect(upsState(CUT)).toBe('cut');
    const box = document.createElement('div');
    renderPowerTop(box, { state: 'unreadable', reason: 'unreachable' });
    expect(box.textContent).toContain('cannot reach your UPS');
  });
});
