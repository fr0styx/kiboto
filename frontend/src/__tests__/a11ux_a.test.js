// @vitest-environment jsdom
// a11ux-a: the accessibility and wording fixes of the UX audit (A11-UX-3 … 24), one block per finding.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ bin: { keep_days: 7 } })), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: {},
  pageHeaders: () => ({}),
}));

import { api } from '../api.js';
import { pageBackByButton } from '../components/page-back.js';
import { writeAddress } from '../components/management/settings-nav.js';
import { drawPart, sayEnded, _resetJobsAppForTesting } from '../components/jobs-app.js';
import { detailValues } from '../components/jobs-centre.js';
import { binDays } from '../components/dup-sets.js';
import { andList, weekdayNarrow } from '../components/calendar-app/cal-model.js';
import { clockTime, hourLabel, setClockPrefs } from '../format.js';
import { overHttps, phones, phonesCard } from '../components/calendar-app/cal-phones.js';
import { spokenAnswer } from '../components/management/ai.js';
import { wireTablist } from '../components/tab-a11y.js';
import { accentContrast } from '../components/settings.js';
import { findSetting as findVideoSetting } from '../components/videos/videos-settings.js';
import { homeHtml } from '../components/fm-home.js';
import { setLanguage } from '../i18n.js';

const SRC = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');

afterEach(() => {
  document.body.innerHTML = '';
  vi.useRealTimers();
});

describe('A11-UX-6: the phone Back steps back inside an app', () => {
  it('presses the shown on-screen Back, and says when there is none', () => {
    document.body.innerHTML = `<div id="w">
      <div hidden><button data-x-back id="a">Back</button></div>
      <button data-x-back id="b">Back</button></div>`;
    const win = /** @type {any} */ (document.getElementById('w'));
    pageBackByButton(win, '[data-x-back]');
    const pressed = vi.fn();
    document.getElementById('b')?.addEventListener('click', pressed);
    expect(win.pageBack()).toBe(true);
    expect(pressed).toHaveBeenCalledTimes(1);
    /** @type {HTMLButtonElement} */ (document.getElementById('b')).disabled = true;
    expect(win.pageBack()).toBe(false); // the page itself closes then, as before
  });

  it('every app with an inner page sets pageBack, and the phone Diagnostics sheet is modal', () => {
    expect(read('components/photos-app/photos-app.js')).toContain('pageBackByButton(w,');
    expect(read('components/videos/videos-app.js')).toContain('pageBackByButton(win,');
    expect(read('components/vm-manager.js')).toContain('pageBackByButton(vmState.window,');
    expect(read('components/kib-window.js')).toMatch(/\.pageBack = \(\) =>/);
    expect(read('components/management/diag-tools.js')).toContain("el.setAttribute('aria-modal', 'true')");
  });
});

describe('A11-UX-22: Settings at 601–768 px replaces the address on the phone Back entry', () => {
  const fakeWin = (state) => {
    const calls = [];
    return {
      calls,
      document: { body: document.createElement('body') },
      location: { hash: '#/settings/overview' },
      history: {
        state,
        pushState: (...a) => calls.push(['push', ...a]),
        replaceState: (...a) => calls.push(['replace', ...a]),
      },
    };
  };
  it('replaces on desktop without zombie Back entries and keeps the phone Back entry on top', () => {
    const desk = fakeWin(null);
    writeAddress('storage', /** @type {any} */ (desk));
    expect(desk.calls[0][0]).toBe('replace');
    expect(desk.calls[0][1]).toEqual({ kbWinId: 'management', kbHash: '#/settings/storage' });
    const compact = fakeWin({ zettPhonePage: true });
    writeAddress('storage', /** @type {any} */ (compact));
    expect(compact.calls[0][0]).toBe('replace');
    expect(compact.calls[0][1]).toMatchObject({
      zettPhonePage: true,
      kbWinId: 'management',
      kbHash: '#/settings/storage',
    });
  });
});

describe('A11-UX-3: Jobs keeps its rows and the focus, and says what ended', () => {
  beforeEach(() => _resetJobsAppForTesting());

  it('patches a part in place, so a focused Cancel stays focused', () => {
    const box = document.createElement('div');
    document.body.append(box);
    const row = (pct) =>
      `<ul><li data-id="j1"><span>${pct}%</span><button type="button" data-act="cancel" data-id="j1">Cancel</button></li></ul>`;
    drawPart(box, row(10));
    const cancel = /** @type {HTMLElement} */ (box.querySelector('[data-act="cancel"]'));
    cancel.focus();
    drawPart(box, row(20));
    expect(box.textContent).toContain('20%');
    expect(box.querySelector('[data-act="cancel"]')).toBe(cancel);
    expect(document.activeElement).toBe(cancel);
    // drawn anew (a row was added before it): the focus finds the same control again
    drawPart(box, `<p>new</p>${row(30)}`);
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.act).toBe('cancel');
  });

  it('says a finished or failed job once, never a cancelled one or the first draw', () => {
    vi.useFakeTimers();
    const run = (id, title) => ({ id, title, status: 'running' });
    const empty = { running: [], waiting: [], needs: [], finished: [] };
    expect(sayEnded({ ...empty, running: [run('a', 'Copy'), run('b', 'Backup'), run('c', 'Scan')] })).toBe('');
    const line = sayEnded({
      ...empty,
      needs: [{ id: 'b', title: 'Backup', status: 'error' }],
      finished: [
        { id: 'a', title: 'Copy', status: 'done' },
        { id: 'c', title: 'Scan', status: 'cancelled' },
        { id: 'old', title: 'Old', status: 'done' },
      ],
    });
    expect(line).toBe('Failed: Backup. Done: Copy');
    vi.advanceTimersByTime(50);
    expect(document.getElementById('a11y-live-announcer')?.textContent).toBe(line);
    expect(sayEnded({ ...empty, finished: [{ id: 'a', title: 'Copy', status: 'done' }] })).toBe('');
  });
});

describe('A11-UX-5: a job line in the reader number format', () => {
  it('formats counts, keeps a plural count raw, turns bytes into sizes', async () => {
    await setLanguage('de', { remember: false });
    const out = detailValues({ done: 12345, n: 3, all_bytes: 2_000_000_000, step: 'pulling' });
    expect(out.done).toBe('12.345');
    expect(out.n).toBe(3);
    expect(out.all).toMatch(/GB/);
    expect(out.step).toBe('pulling');
    await setLanguage('en', { remember: false });
  });
});

describe('A11-UX-7: the Bin wording follows the household setting', () => {
  it('reads keep_days, and falls back to 30 when it cannot', async () => {
    expect(await binDays()).toBe(7);
    vi.mocked(api.get).mockRejectedValueOnce(new Error('offline'));
    expect(await binDays()).toBe(30);
    const en = read('locales/en.js');
    expect(en).toMatch(/"fsp\.confirm_msg": ".*\{days\} days, or less if it gets full/);
    expect(en).toMatch(/"protect\.recycle": ".*\{days\} days, or sooner if it gets full/);
  });
});

describe('A11-UX-4: Calendar never offers phone sync over plain HTTP', () => {
  it('on http:// shows the HTTPS note and its link, no address, and no password button', () => {
    phones.protocol = () => 'http:';
    expect(overHttps()).toBe(false);
    phones.data = { on: true, user: 'sam', path: '/dav/', passwords: [] };
    document.body.innerHTML = String(phonesCard());
    expect(document.querySelector('[data-calx-https]')).not.toBeNull();
    expect(document.querySelector('[data-calx="away"]')).not.toBeNull();
    expect(document.querySelector('.calx-addr')).toBeNull();
    expect(document.querySelector('[data-calx-qr]')).toBeNull();
    const make = /** @type {HTMLButtonElement} */ (document.querySelector('[data-calx-phone="add"]'));
    expect(make.disabled).toBe(true);
    expect(make.title).toContain('HTTPS');
    phones.protocol = () => 'https:';
    document.body.innerHTML = String(phonesCard());
    expect(document.querySelector('[data-calx-https]')).toBeNull();
    expect(document.querySelector('.calx-addr')?.textContent).toMatch(/^https:\/\/.*\/dav\/$/);
    expect(/** @type {HTMLButtonElement} */ (document.querySelector('[data-calx-phone="add"]')).disabled).toBe(false);
    phones.data = null;
  });
});

describe('A11-UX-10, 17, 23: Calendar words in the reader language and clock', () => {
  it('heads the little month with the narrow weekday and joins lists the language way', async () => {
    await setLanguage('zh', { remember: false });
    expect(weekdayNarrow('2026-12-07')).toBe('一');
    expect(andList(['周一', '周三', '周五'])).toBe('周一、周三和周五');
    await setLanguage('en', { remember: false });
    expect(andList(['Mon', 'Wed', 'Fri'])).toBe('Mon, Wed, and Fri');
    expect(andList(['Mon'])).toBe('Mon');
  });

  it('follows the 12-hour clock when the person chose it, and leaves 24 hours as it was', () => {
    setClockPrefs('', '24');
    expect(clockTime('14:30')).toBe('14:30');
    expect(hourLabel(8)).toBe('08:00');
    setClockPrefs('', '12');
    expect(clockTime('14:30')).toMatch(/^2:30\sPM$/);
    expect(hourLabel(8)).toMatch(/^8\sAM$/);
    expect(clockTime('')).toBe('');
    setClockPrefs('', '');
  });

  it('uses the app language, not the browser one, in the editor and the lists', () => {
    for (const f of ['cal-editor.js', 'cal-settings.js', 'cal-phones.js', 'calendar-app.js'])
      expect(read(`components/calendar-app/${f}`)).not.toContain('Intl.DateTimeFormat(undefined');
  });
});

describe('A11-UX-12: Kib says its answer once, in plain words', () => {
  it('drops the markdown and the code from what is spoken', () => {
    const said = spokenAnswer('**Yes.** See [the guide](https://example.test).\n```sh\nls\n```\n- one `two`');
    expect(said).toContain('Yes.');
    expect(said).toContain('the guide');
    expect(said).not.toMatch(/[*`#\[\]]|https:|ls\n/);
  });
});

describe('A11-UX-24: tabs keep the focus when a click draws them again', () => {
  it('moves the focus to the redrawn tab of the same key', async () => {
    // jsdom lays nothing out: a tab counts as shown
    const shown = vi.spyOn(HTMLElement.prototype, 'offsetParent', 'get').mockReturnValue(document.body);
    document.body.innerHTML = `<div id="host"><div role="tablist" id="tl">
      <button role="tab" data-t="a" aria-selected="true">A</button><button role="tab" data-t="b" aria-selected="false">B</button></div></div>`;
    const host = /** @type {HTMLElement} */ (document.getElementById('host'));
    const redraw = (on) => {
      host.innerHTML = `<div role="tablist" id="tl"><button role="tab" data-t="a" aria-selected="${on === 'a'}">A</button><button role="tab" data-t="b" aria-selected="${on === 'b'}">B</button></div>`;
      host.querySelectorAll('[role="tab"]').forEach((b) => b.addEventListener('click', () => redraw(b.dataset.t)));
    };
    redraw('a');
    wireTablist(/** @type {HTMLElement} */ (host.querySelector('[role="tablist"]')));
    const first = /** @type {HTMLElement} */ (host.querySelector('[data-t="a"]'));
    first.focus();
    first.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await new Promise((r) => setTimeout(r, 60));
    expect(/** @type {HTMLElement} */ (document.activeElement).dataset.t).toBe('b');
    expect(document.activeElement?.isConnected).toBe(true);
    shown.mockRestore();
  });

  it('wires the tab strips that had no arrow keys, and no smooth scroll ignores reduced motion', () => {
    for (const f of [
      'components/kib-window.js',
      'components/kib-settings.js',
      'components/notif-center/settings.js',
      'components/fm-shared-page.js',
      'components/app-page-compose.js',
      'components/vm/iso-manager.js',
    ])
      expect(read(f)).toMatch(/wireTablists?\(/);
    for (const f of [
      'components/app-page.js',
      'components/apps-settings.js',
      'components/fm-settings.js',
      'components/vm/edit-sections.js',
      'components/image-viewer/filmstrip.js',
    ])
      expect(read(f)).not.toContain("behavior: 'smooth'");
  });
});

describe('A11-UX-1 (the badge only): Easy to read measures the real colours', () => {
  it('calls white text on amber hard to read, and dark text on amber easy', () => {
    document.body.style.setProperty('--accent-contrast-fg', '#ffffff');
    expect(accentContrast('#f59e0b', { mode: 'dark' })).toBeLessThan(4.5);
    document.body.style.setProperty('--accent-contrast-fg', '#0e1c1e');
    document.body.style.setProperty('--card', '#0e1c1e');
    expect(accentContrast('#f59e0b', { mode: 'dark' })).toBeGreaterThan(4.5);
    document.body.removeAttribute('style');
  });
});

describe('A11-UX-8: Windows high contrast keeps switches, tabs and swatches', () => {
  it('names the switches, the chosen states and the swatches', () => {
    const css = read('styles/64-forced-colors.css');
    for (const cls of ['.toggle-slider', '.aps-switch', '.vset-sw', '.calx-switch', '.ncx-sw'])
      expect(css).toContain(cls);
    expect(css).toContain('[role="tab"][aria-selected="true"]');
    expect(css).toContain('.calx-cpick span');
  });
});

describe('A11-UX-19: a settings search leaves non-matches out', () => {
  it('hides what does not match, and shows all when nothing does', () => {
    const body = document.createElement('div');
    body.innerHTML =
      '<section class="vset-card" id="a">Surround sound</section><section class="vset-card" id="b">Subtitles</section>';
    findVideoSetting(body, 'surround');
    expect(body.querySelector('#b')?.classList.contains('is-dim')).toBe(true);
    findVideoSetting(body, 'nothing like it');
    expect(body.querySelectorAll('.is-dim')).toHaveLength(0);
    expect(read('styles/videos-lazy.css')).toContain('.vset-card.is-dim { display: none; }');
  });
});

describe('A11-UX-21: no control inside a control', () => {
  it("a pin's ✕ is its own button beside the tile, even on a folder that is gone", () => {
    const box = document.createElement('div');
    box.innerHTML = String(
      homeHtml({
        places: { shared: [] },
        pinned: [{ path: '/mnt/user/homes/sam/Old', name: 'Old', available: false }],
        recent: [],
      })
    );
    const remove = /** @type {HTMLButtonElement} */ (box.querySelector('[data-pin-remove]'));
    expect(remove.tagName).toBe('BUTTON');
    expect(remove.closest('.fm-pin-tile')).toBeNull();
    expect(remove.disabled).toBe(false);
    const html = read('../index.html');
    expect(html).not.toMatch(/id="login-user-selected-card" role="button"/);
    expect(html).not.toMatch(/id="widget-calendar" role="button"/);
    expect(html).toContain('id="w-cal-open"');
  });
});

describe('A11-UX-14, 16: light mode words and fields', () => {
  it('gives tinted words a text role and fields a 3:1 edge', () => {
    expect(read('styles/jobs-app-lazy.css')).toContain(
      'body.theme-light :is(.jobsapp-run.is-kib, .jobsapp-need.is-warn)'
    );
    expect(read('styles/57-light-surfaces.css')).toContain('body.theme-light { color-scheme: light; }');
    expect(read('styles/calendar-app-lazy.css')).toMatch(/\.calx-in, \.calx-sel \{[^}]*var\(--c-border\)/);
  });
});
