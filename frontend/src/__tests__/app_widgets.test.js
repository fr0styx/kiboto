// Desktop widgets that apps offer (mkt-o): sandboxed frames, kept in their place across a refresh.
// The card drawn before the first paint (boot-hints.js) is the card the module fills: same markup,
// same height, and only the frame (a number area) changes when the app's page comes in.
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { drawKept, readHints } from '../boot-hints.js';

const answers = vi.hoisted(() => ({ get: [], put: [] }));
vi.mock('../api.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    api: {
      ...real.api,
      get: vi.fn(async (url) => {
        answers.get.push(url);
        const next = answers.next;
        if (next instanceof Error) throw next;
        return next;
      }),
      put: vi.fn(async (url, body) => {
        answers.put.push([url, body]);
        if (answers.refuse) throw new Error('No');
        return {};
      }),
    },
  };
});

const { appBox, drawAppWidgets, renderAppWidgetPicker, widgetKey, SIZES } =
  await import('../components/app-widgets.js');

const OWNER = 'u-mkto';
const URL = '/api/app-widgets/f/tok.mac/index.html';
const QUEUE = { app: 'queue', id: 'status', title: 'Queue', sizes: ['medium', 'small'], url: URL };
const K = widgetKey('queue', 'status');

beforeEach(() => {
  localStorage.clear();
  document.head.innerHTML = '';
  document.body.className = '';
  document.documentElement.className = 'has-auth-session';
  document.body.innerHTML =
    '<div id="desktop-widgets-container"><div class="desktop-widget" id="widget-clock"></div></div>';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  answers.get = [];
  answers.put = [];
  answers.next = { widgets: [QUEUE], offered: [] };
  answers.refuse = false;
});

const cards = () => [...document.querySelectorAll('.app-widget')];

describe('the cards of app widgets', () => {
  it('are drawn before the first paint as the module draws them, with their room', () => {
    localStorage.setItem(
      'kiboto_boot_hints',
      JSON.stringify({
        u: OWNER,
        apps: [
          { k: K, t: 'Queue', h: 176 },
          { k: 'x"><b>', t: 'Bad', h: 96 },
        ],
      })
    );
    drawKept();
    const [card, ...more] = cards();
    expect(more).toEqual([]); // a key it can't trust is left out
    expect(card.outerHTML).toBe(appBox(document, { k: K, t: 'Queue', h: 176 }).outerHTML);
    const frame = /** @type {HTMLElement} */ (card.querySelector('.aw-frame'));
    expect(frame.style.height).toBe('176px');
    expect(frame.hasAttribute('data-live')).toBe(true); // the only part a refresh may change
    expect(card.parentElement.lastElementChild).toBe(card); // after the built-in widgets
  });

  it('draw nothing kept for someone else', () => {
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-other', apps: [{ k: K, t: 'Queue', h: 96 }] }));
    drawKept();
    expect(cards()).toEqual([]);
  });

  it('take a sane height only, and the title as text', () => {
    const box = appBox(document, { k: 'a', t: '<img src=x>', h: 9999 });
    expect(/** @type {HTMLElement} */ (box.querySelector('.aw-frame')).style.height).toBe(`${SIZES.small}px`);
    expect(box.querySelector('img')).toBeNull();
    expect(box.querySelector('.widget-title').textContent).toBe('<img src=x>');
  });
});

describe('drawing the widgets picked', () => {
  it('fills the card kept from the refresh with a sandboxed frame and keeps it for the next one', async () => {
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: OWNER, apps: [{ k: K, t: 'Queue', h: 176 }] }));
    drawKept();
    const kept = cards()[0];
    document.body.classList.add('theme-light');
    await drawAppWidgets({ apps: [{ k: K, app: 'queue', id: 'status', s: 'medium' }] });
    expect(cards()).toEqual([kept]); // the same card: nothing moves
    const f = /** @type {HTMLIFrameElement} */ (kept.querySelector('.aw-frame iframe'));
    expect(f.getAttribute('sandbox')).toBe('allow-scripts');
    expect(f.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(f.getAttribute('allow')).toBeNull();
    expect(f.src).toContain(`${URL}?kb_theme=light&kb_lang=`);
    expect(f.title).toBe('Queue from queue');
    expect(/** @type {HTMLElement} */ (kept.querySelector('.aw-frame')).style.height).toBe('176px');
    expect(readHints().apps).toEqual([{ k: K, t: 'Queue', h: 176 }]);
    const src = f.src;
    await drawAppWidgets({ apps: [{ k: K, app: 'queue', id: 'status', s: 'medium' }] });
    expect(/** @type {HTMLIFrameElement} */ (kept.querySelector('iframe')).src).toBe(src); // not loaded again
  });

  it('adds a new card last, in its first size when the size picked is not offered', async () => {
    await drawAppWidgets({
      apps: [
        { k: K, s: 'huge' },
        { k: K, s: 'small' },
      ],
    });
    const [card] = cards();
    expect(cards()).toHaveLength(1);
    expect(document.getElementById('desktop-widgets-container').lastElementChild).toBe(card);
    expect(/** @type {HTMLElement} */ (card.querySelector('.aw-frame')).style.height).toBe(`${SIZES.medium}px`);
  });

  it('takes away the cards of widgets no longer offered, and forgets them for the refresh', async () => {
    await drawAppWidgets({ apps: [{ k: K }] });
    answers.next = { widgets: [], offered: [] };
    await drawAppWidgets({ apps: [{ k: K }] });
    expect(cards()).toEqual([]);
    expect(readHints().apps).toBeUndefined();
  });

  it('leaves the cards as they are when the server does not answer', async () => {
    await drawAppWidgets({ apps: [{ k: K }] });
    answers.next = new Error('offline');
    await drawAppWidgets({ apps: [{ k: K }] });
    expect(cards()).toHaveLength(1);
  });

  it('lets only the newest drawing apply its answer', async () => {
    const first = drawAppWidgets({ apps: [{ k: K }] });
    const second = drawAppWidgets({ apps: [] });
    await Promise.all([first, second]);
    expect(cards()).toEqual([]);
  });
});

describe('Settings › Widgets: widgets from apps', () => {
  const pane = () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div class="drawer-card"><div id="widget-sortable-list"></div></div><div id="after"></div>'
    );
  };

  it('lists the widgets offered and adds or takes one away', async () => {
    pane();
    const save = vi.fn();
    await renderAppWidgetPicker(document, { apps: [] }, save);
    const card = document.getElementById('aw-card');
    expect(card.previousElementSibling.querySelector('#widget-sortable-list')).not.toBeNull();
    // widgets-1: a row of the widget list itself, not of the card under it
    const pick = /** @type {HTMLInputElement} */ (
      document.querySelector(`#widget-sortable-list [data-aw-pick="${K}"]`)
    );
    expect(card.querySelector('[data-aw-pick]')).toBeNull();
    expect(pick.checked).toBe(false);
    expect(card.querySelector('[data-aw-allow]')).toBeNull(); // not an administrator
    pick.checked = true;
    pick.dispatchEvent(new Event('change'));
    expect(save).toHaveBeenLastCalledWith({ apps: [{ k: K, app: 'queue', id: 'status', s: 'medium' }] });
    await renderAppWidgetPicker(document, { apps: [{ k: K }] }, save);
    const again = /** @type {HTMLInputElement} */ (document.querySelector(`[data-aw-pick="${K}"]`));
    expect(again.checked).toBe(true);
    again.checked = false;
    again.dispatchEvent(new Event('change'));
    expect(save).toHaveBeenLastCalledWith({ apps: [] });
    expect(document.querySelectorAll('#aw-card')).toHaveLength(1);
  });

  it('says so when no app offers one, and lets an administrator allow an app', async () => {
    pane();
    answers.next = { widgets: [], offered: [{ app: 'queue', widgets: ['Queue'], allowed: false }] };
    await renderAppWidgetPicker(document, { apps: [] }, vi.fn());
    expect(document.querySelector('.aw-list').textContent).toContain('No app offers you a widget yet.');
    const allow = /** @type {HTMLInputElement} */ (document.querySelector('[data-aw-allow="queue"]'));
    allow.checked = true;
    allow.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(answers.put).toEqual([['/api/app-widgets/allowed/queue', { allowed: true }]]));
  });

  it('puts the switch back when allowing fails', async () => {
    pane();
    answers.next = { widgets: [], offered: [{ app: 'queue', widgets: ['Queue'], allowed: false }] };
    answers.refuse = true;
    await renderAppWidgetPicker(document, { apps: [] }, vi.fn());
    const allow = /** @type {HTMLInputElement} */ (document.querySelector('[data-aw-allow="queue"]'));
    allow.checked = true;
    allow.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(allow.checked).toBe(false));
  });

  it('needs the widget list to sit under', async () => {
    await renderAppWidgetPicker(document, { apps: [] }, vi.fn());
    expect(document.getElementById('aw-card')).toBeNull();
  });
});

describe("the lazy style sheet keeps the card's size", () => {
  it('sets no size or spacing on the card or its frame (those are drawn before it loads)', () => {
    const css = readFileSync('frontend/src/styles/app-widgets-lazy.css', 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    for (const [, sel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (/\.app-widget(\s|$)|\.aw-frame\s*$/.test(sel.trim()) && !/iframe/.test(sel)) {
        expect(body, sel).not.toMatch(/(^|;|\s)(height|min-height|max-height|padding|margin|border-width|width)\s*:/);
      }
    }
  });
});

describe('the widgets module with app widgets', () => {
  it('keeps the app cards last when it puts the widgets in order, and takes one away by its key', async () => {
    const w = await import('../components/widgets.js');
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ apps: [{ k: K, app: 'queue', id: 'status' }] }));
    document.body.innerHTML = '<div id="desktop-widgets-container"></div>';
    const box = document.getElementById('desktop-widgets-container');
    box.append(appBox(document, { k: K, t: 'Queue', h: 96 }));
    box.insertAdjacentHTML('beforeend', '<div class="desktop-widget" id="widget-clock"></div>');
    w.loadWidgetConfig();
    w.applyWidgetConfig();
    expect(box.lastElementChild.id).toBe(`widget-app-${K}`);
    await vi.waitFor(() => expect(box.querySelector('.app-widget iframe')).not.toBeNull());
    w.removeWidget(`app-${K}`);
    expect(JSON.parse(localStorage.getItem('kiboto_widgets_config')).apps).toEqual([]);
    await vi.waitFor(() => expect(cards()).toEqual([]));
  });
});
