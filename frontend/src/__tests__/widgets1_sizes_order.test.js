// widgets-1: each widget's own size, app widgets among the built-in ones, and titles in the
// person's language. Medium and the order kept before are what everyone has until they pick.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { drawKept } from '../boot-hints.js';

const answers = vi.hoisted(() => ({ next: null, get: [] }));
vi.mock('../api.js', async (importOriginal) => {
  const real = /** @type {any} */ (await importOriginal());
  return {
    ...real,
    api: {
      ...real.api,
      get: vi.fn(async (url) => {
        answers.get.push(url);
        return answers.next;
      }),
      put: vi.fn(async () => ({})),
    },
  };
});

const { setLanguage } = await import('../i18n.js');
const W = await import('../components/widgets.js');
const N = await import('../components/widget-names.js');
const A = await import('../components/app-widgets.js');

const OWNER = 'u-widgets1';
const URL = '/api/app-widgets/f/tok.mac/index.html';
const QUEUE = {
  app: 'queue',
  id: 'status',
  title: 'Queue',
  titles: { de: 'Warteschlange' },
  sizes: ['small', 'medium'],
  url: URL,
};
const K = A.widgetKey('queue', 'status');
// in the page's own order, which is the default order
const CARDS = ['clock', 'ai-accelerator', 'weather', 'calendar', 'system', 'network', 'net-dial', 'ups-gauge'];

function desktop() {
  document.body.innerHTML = `<div id="desktop-widgets-container">${CARDS.map(
    (id) => `<div class="desktop-widget" id="widget-${id}"><div class="widget-header"></div></div>`
  ).join('')}</div>`;
  return /** @type {HTMLElement} */ (document.getElementById('desktop-widgets-container'));
}
const ids = (box) => [...box.children].map((el) => el.id.replace('widget-', ''));

function settingsList(rows = ['clock', 'network', 'weather']) {
  document.body.insertAdjacentHTML(
    'beforeend',
    `<div id="mgmt-pane-widgets"><div class="drawer-card"><div id="widget-sortable-list">${rows
      .map(
        (id) =>
          `<div class="widget-sortable-item" data-widget-id="${id}" draggable="true"><div class="widget-sortable-left"><div class="wdg-xs-bold-strong">${id} widget</div></div><input type="checkbox" id="w-cfg-${id}"></div>`
      )
      .join('')}</div></div></div>`
  );
  return /** @type {HTMLElement} */ (document.getElementById('widget-sortable-list'));
}
const rowIds = (list) => W.widgetOrder(list);
const saved = () => JSON.parse(localStorage.getItem('kiboto_widgets_config') || '{}');

beforeEach(() => {
  localStorage.clear();
  document.head.innerHTML = '';
  document.documentElement.className = 'has-auth-session';
  document.body.className = '';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  answers.next = { widgets: [QUEUE], offered: [] };
  answers.get = [];
});

afterEach(async () => {
  await setLanguage('en');
});

describe('sizes of the built-in widgets', () => {
  it('offer only what each draws well, medium for everyone who picked nothing', () => {
    expect(W.WIDGET_SIZES.clock).toEqual(['small', 'medium', 'large']);
    expect(W.WIDGET_SIZES.network).toBeUndefined(); // one size
    expect(W.widgetSize({}, 'clock')).toBe('medium');
    expect(W.widgetSize({ sizes: { clock: 'large' } }, 'clock')).toBe('large');
    expect(W.widgetSize({ sizes: { weather: 'large' } }, 'weather')).toBe('medium'); // not one of its sizes
    expect(W.widgetSize({ sizes: { network: 'small' } }, 'network')).toBe('medium');
  });

  it('are put on the cards at once, and a widget nobody sized keeps its card as before', () => {
    const box = desktop();
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({ sizes: { clock: 'large', weather: 'small', calendar: 'small', network: 'small' } })
    );
    W.loadWidgetConfig();
    W.applyWidgetConfig();
    expect(document.getElementById('widget-clock').className).toContain('wsz-large');
    expect(document.getElementById('widget-weather').classList.contains('wsz-small')).toBe(true);
    expect(document.getElementById('widget-calendar').className).not.toContain('wsz-'); // no small calendar
    expect(document.getElementById('widget-network').className).not.toContain('wsz-');
    W.saveWidgetConfig({ sizes: { clock: 'medium' } });
    expect(document.getElementById('widget-clock').className).not.toContain('wsz-');
    expect(document.getElementById('widget-weather').className).not.toContain('wsz-');
    expect(box.children).toHaveLength(CARDS.length);
  });

  it('have a look for every size offered, in the sheet the first frame has', () => {
    const css = readFileSync('frontend/src/styles/26-desktop-widgets.css', 'utf8');
    for (const [id, sizes] of Object.entries(W.WIDGET_SIZES)) {
      for (const size of sizes.filter((s) => s !== 'medium')) {
        expect(css, `${id} ${size}`).toContain(`#${N.widgetDomId(id)}.wsz-${size}`);
      }
    }
  });
});

describe('the order of the cards', () => {
  it('puts the named ones first, then the other built-in ones, then app widgets no order names', () => {
    const box = desktop();
    box.append(A.appBox(document, { k: K, t: 'Queue', h: 96 }));
    box.append(A.appBox(document, { k: 'b--x', t: 'Other', h: 96 }));
    expect(N.placeWidgets(box, ['weather', `app-${K}`, 'clock'])).toBe(true);
    expect(ids(box).slice(0, 4)).toEqual(['weather', `app-${K}`, 'clock', 'ai-accelerator']);
    expect(ids(box).at(-1)).toBe('app-b--x');
    expect(N.placeWidgets(box, ['weather', `app-${K}`, 'clock'])).toBe(false); // moves nothing when in place
  });

  it('keeps app widgets last for everyone whose order names none (as before)', () => {
    const box = desktop();
    box.prepend(A.appBox(document, { k: K, t: 'Queue', h: 96 }));
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ order: ['network', 'clock'] }));
    W.loadWidgetConfig();
    W.applyWidgetConfig();
    expect(ids(box).slice(0, 2)).toEqual(['network', 'clock']);
    expect(ids(box).at(-1)).toBe(`app-${K}`);
  });

  it('stands an app widget where the person moved it, from the first frame of a refresh', () => {
    const box = desktop();
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({ order: ['weather', `app-${K}`, 'clock'], sizes: { clock: 'small', ai_accelerator: 'small' } })
    );
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: OWNER, apps: [{ k: K, t: 'Queue', h: 176 }] }));
    drawKept();
    expect(ids(box).slice(0, 4)).toEqual(['weather', `app-${K}`, 'clock', 'ai-accelerator']);
    expect(document.getElementById('widget-clock').classList.contains('wsz-small')).toBe(true);
    expect(document.getElementById('widget-ai-accelerator').classList.contains('wsz-small')).toBe(true);
    // and widgets.js finds them where they stand: nothing moves when it loads
    W.loadWidgetConfig();
    const before = [...box.children];
    W.applyWidgetConfig();
    expect([...box.children]).toEqual(before);
  });

  it('draws the first frame as before for someone who never ordered or sized', () => {
    const box = desktop();
    localStorage.setItem('kiboto_widgets_config', JSON.stringify({ sizes: { 'x"y': 'large', clock: 'huge' } }));
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: OWNER, apps: [{ k: K, t: 'Queue', h: 96 }] }));
    drawKept();
    expect(ids(box)).toEqual([...CARDS, `app-${K}`]);
    expect(box.querySelector('[class*="wsz-"]')).toBeNull();
  });

  it('a new app card lands where the order puts it, not just last', async () => {
    const box = desktop();
    await A.drawAppWidgets({ apps: [{ k: K, app: 'queue', id: 'status' }], order: ['clock', `app-${K}`] });
    expect(ids(box).slice(0, 2)).toEqual(['clock', `app-${K}`]);
  });
});

describe('titles in the language shown', () => {
  it('names each built-in widget from the locale files, the host card included', async () => {
    expect(N.getWidgetDisplayName('uptime')).toBe('Host info');
    await setLanguage('de');
    expect(N.getWidgetDisplayName('uptime')).toBe('Host-Info');
    expect(N.getWidgetDisplayName('clock')).toBe('Uhr');
    expect(N.getWidgetDisplayName('nothing')).toBe('Widget');
  });

  it('names an app widget as its card says, and reads the key of any card', () => {
    desktop().append(A.appBox(document, { k: K, t: 'Queue', h: 96 }));
    const card = document.getElementById(`widget-app-${K}`);
    expect(N.getWidgetKeyFromElement(card.querySelector('.widget-title'))).toBe(`app-${K}`);
    expect(N.getWidgetDisplayName(`app-${K}`)).toBe('Queue');
    expect(N.getWidgetKeyFromElement(document.getElementById('widget-ai-accelerator'))).toBe('ai_accelerator');
    expect(N.getWidgetKeyFromElement(document.getElementById('widget-net-dial'))).toBe('net_dial');
    expect(N.getWidgetKeyFromElement(null)).toBeNull();
  });

  it("takes an app widget's title from the catalog entry's words for the language, else its own", async () => {
    expect(A.titleOf(QUEUE, 'de')).toBe('Warteschlange');
    expect(A.titleOf(QUEUE, 'fr')).toBe('Queue');
    expect(A.titleOf({ title: 'Plain' }, 'de')).toBe('Plain');
    expect(A.titleOf({ title: 'Plain', titles: { de: '  ' } }, 'de')).toBe('Plain');
    const box = desktop();
    await setLanguage('de');
    await A.drawAppWidgets({ apps: [{ k: K }] });
    const card = box.querySelector('.app-widget');
    expect(card.querySelector('.widget-title').textContent).toBe('Warteschlange');
    expect(card.querySelector('iframe').title).toContain('Warteschlange');
    await setLanguage('en'); // tells the page, which draws the cards again in English
    await vi.waitFor(() => expect(card.querySelector('.widget-title').textContent).toBe('Queue'));
  });

  it('loads the page again in the look the desktop turns to, so it never stands as the other mode', async () => {
    const box = desktop();
    await A.drawAppWidgets({ apps: [{ k: K }] });
    const frame = /** @type {HTMLIFrameElement} */ (box.querySelector('iframe'));
    expect(frame.src).toContain('kb_theme=dark');
    document.body.classList.add('theme-light');
    await vi.waitFor(() => expect(frame.src).toContain('kb_theme=light'));
    document.body.classList.add('something-else'); // another class: nothing asked again
    const asked = answers.get.length;
    await new Promise((r) => setTimeout(r, 20));
    expect(answers.get.length).toBe(asked);
    document.body.classList.remove('theme-light', 'something-else');
    await vi.waitFor(() => expect(frame.src).toContain('kb_theme=dark'));
  });

  it("lets the page inside follow the desktop: the frame has the desktop's colour scheme", () => {
    const css = readFileSync('frontend/src/styles/app-widgets-lazy.css', 'utf8');
    expect(css).toMatch(/\.aw-frame iframe \{[^}]*color-scheme: dark;/);
    expect(css).toMatch(/body\.theme-light \.app-widget \.aw-frame iframe \{\s*color-scheme: light;/);
  });

  it("sizes an app widget's card from Settings' picker, within the sizes its app offers", async () => {
    const box = desktop();
    await A.drawAppWidgets({ apps: [{ k: K, s: 'small' }], sizes: { [`app-${K}`]: 'medium' } });
    const frame = /** @type {HTMLElement} */ (box.querySelector('.aw-frame'));
    expect(frame.style.height).toBe(`${A.SIZES.medium}px`);
    await A.drawAppWidgets({ apps: [{ k: K, s: 'small' }], sizes: { [`app-${K}`]: 'large' } });
    expect(frame.style.height).toBe(`${A.SIZES.small}px`); // not offered: the size kept when it was added
  });
});

describe('Settings › Desktop and Start › Widgets', () => {
  it('gives a size picker only to widgets with more than one size, saved at once', () => {
    desktop();
    const list = settingsList();
    W.loadWidgetConfig();
    W.addWidgetMoveButtons(list, () => {});
    const clock = /** @type {HTMLSelectElement} */ (list.querySelector('[data-widget-id="clock"] .widget-size-select'));
    expect([...clock.options].map((o) => o.value)).toEqual(['small', 'medium', 'large']);
    expect(clock.value).toBe('medium');
    expect(clock.getAttribute('aria-label')).toBe('Size of clock widget');
    expect(list.querySelector('[data-widget-id="network"] .widget-size-select')).toBeNull();
    const ctrls = list.querySelector('[data-widget-id="clock"] .widget-ctrls');
    expect([...ctrls.children].map((el) => el.className)).toEqual([
      'tz-select-input widget-size-select',
      'widget-move',
      'widget-show',
    ]);
    clock.value = 'large';
    clock.dispatchEvent(new Event('change'));
    expect(saved().sizes).toEqual({ clock: 'large' });
    expect(document.getElementById('widget-clock').classList.contains('wsz-large')).toBe(true);
  });

  it('names the picker and its sizes in the language chosen', async () => {
    const list = settingsList();
    W.loadWidgetConfig();
    W.addWidgetMoveButtons(list, () => {});
    await setLanguage('de'); // the page names the pickers again in the new words
    const clock = list.querySelector('[data-widget-id="clock"] .widget-size-select');
    await vi.waitFor(() => expect(clock.getAttribute('aria-label')).toBe('Größe von clock widget'));
    expect(clock.querySelector('option[value="large"]').getAttribute('data-i18n')).toBe('mgmt.dock_size_large');
  });

  it('puts the rows in the order of the cards and shows the sizes picked', async () => {
    desktop();
    const list = settingsList();
    localStorage.setItem(
      'kiboto_widgets_config',
      JSON.stringify({ order: ['weather', 'clock', 'network'], sizes: { weather: 'small' } })
    );
    W.loadWidgetConfig();
    W.addWidgetMoveButtons(list, () => {});
    W.syncWidgetSettingsUI();
    expect(rowIds(list)).toEqual(['weather', 'clock', 'network']);
    const weather = /** @type {HTMLSelectElement} */ (list.querySelector('[data-size-for="weather"]'));
    expect(weather.value).toBe('small');
    // the app widgets offered come in as rows of the same list, in their place
    await vi.waitFor(() => expect(list.querySelector('.aw-item')).not.toBeNull());
    expect(rowIds(list)).toEqual(['weather', 'clock', 'network', `app-${K}`]);
  });

  it('lets an app widget be moved among the built-in ones, by its arrows and by dragging', async () => {
    desktop();
    const list = settingsList();
    W.loadWidgetConfig();
    W.setupWidgetSettingsEvents();
    const config = W.loadWidgetConfig();
    await A.renderAppWidgetPicker(document, config, W.saveWidgetConfig, (l) =>
      W.addWidgetMoveButtons(l, (order) => W.saveWidgetConfig({ order }))
    );
    const row = list.querySelector(`[data-widget-id="app-${K}"]`);
    expect(row.querySelector('.aw-from').textContent).toBe('From queue');
    await setLanguage('de'); // its title and its words in the language chosen
    await vi.waitFor(() => expect(row.querySelector('.wdg-xs-bold-strong').textContent).toBe('Warteschlange'));
    expect(row.querySelector('.aw-from').textContent).toBe('Von queue');
    await vi.waitFor(() =>
      expect(row.querySelector('.widget-size-select').getAttribute('aria-label')).toBe('Größe von Warteschlange')
    );
    await setLanguage('en');
    /** @type {HTMLButtonElement} */ (row.querySelector('.widget-move-btn[data-move="up"]')).click();
    // the rows stood in the default order (clock, weather, network), the app's last
    expect(saved().order.slice(0, 4)).toEqual(['clock', 'weather', `app-${K}`, 'network']);
    expect(document.activeElement).toBe(row.querySelector('.widget-move-btn[data-move="up"]'));
    // drag it above the clock
    const clock = /** @type {HTMLElement} */ (list.querySelector('[data-widget-id="clock"]'));
    clock.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ top: 0, bottom: 40, left: 0, right: 300, height: 40 });
    const drag = (el, type, y = 5) => {
      const e = new Event(type, { bubbles: true, cancelable: true });
      Object.assign(e, {
        clientX: 10,
        clientY: y,
        dataTransfer: { setData: () => {}, effectAllowed: '', dropEffect: '' },
      });
      el.dispatchEvent(e);
    };
    drag(row.querySelector('.wdg-xs-bold-strong'), 'dragstart');
    expect(row.classList.contains('dragging')).toBe(true);
    drag(clock, 'dragover', 5);
    expect(clock.classList.contains('drag-over-top')).toBe(true);
    drag(clock, 'drop', 5);
    drag(row, 'dragend');
    expect(saved().order.slice(0, 2)).toEqual([`app-${K}`, 'clock']);
    expect(row.classList.contains('dragging')).toBe(false);
    expect(list.querySelector('.drag-over-top')).toBeNull();
  });

  it('adds the app widget from its row and keeps the row (and the focus) when the list is drawn again', async () => {
    desktop();
    const list = settingsList();
    const save = vi.fn();
    const addControls = vi.fn((l) => W.addWidgetMoveButtons(l, () => {}));
    await A.renderAppWidgetPicker(document, { apps: [] }, save, addControls);
    const row = list.querySelector('.aw-item');
    expect(addControls).toHaveBeenCalledWith(list);
    expect(row.querySelector('.widget-size-select')).not.toBeNull(); // the app offers two sizes
    const pick = /** @type {HTMLInputElement} */ (row.querySelector(`[data-aw-pick="${K}"]`));
    pick.focus();
    pick.checked = true;
    pick.dispatchEvent(new Event('change'));
    expect(save).toHaveBeenLastCalledWith({ apps: [{ k: K, app: 'queue', id: 'status', s: 'small' }] });
    await A.renderAppWidgetPicker(document, { apps: [{ k: K }] }, save, addControls);
    expect(list.querySelector('.aw-item')).toBe(row);
    expect(document.activeElement).toBe(pick);
    expect(pick.checked).toBe(true);
    expect(document.getElementById('aw-card').textContent).toContain("with the app's name under each");
    answers.next = { widgets: [], offered: [] }; // no longer offered: its row goes
    await A.renderAppWidgetPicker(document, { apps: [] }, save, addControls);
    expect(list.querySelector('.aw-item')).toBeNull();
    expect(document.getElementById('aw-card').textContent).toContain('No app offers you a widget yet.');
  });

  it('lays a row out for a finger on a phone: the controls under the words, 44 px each', () => {
    const css = readFileSync('frontend/src/styles/management-lazy.css', 'utf8');
    const phone = css.slice(css.indexOf('/* widgets-1'));
    expect(phone).toMatch(/\.widget-show \{\s*width: 44px;\s*height: 44px;/);
    expect(phone).toMatch(/\.widget-size-select \{[^}]*height: 44px;/);
    expect(phone).toMatch(/\.widget-ctrls \{\s*flex: 1 1 100%;/);
  });
});
