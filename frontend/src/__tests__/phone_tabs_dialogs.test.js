// Phones: a tab tapped over a dialog closes the dialog first (as Back does) and then opens the tab;
// the Hardware panel covers the whole screen, tabs included, and the phone's own Back closes it; the
// installed iPhone app keeps the clock's bar above the page.
import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(async () => ({ ok: true, items: [] })) } }));
vi.mock('../components/hardware-drawer.js', () => ({ closeHardwareDrawer: vi.fn() }));

const { enablePhoneShell, onPhoneBack } = await import('../components/phone-shell.js');
const tick = (ms = 40) => new Promise((r) => setTimeout(r, ms));
const SRC = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');

const cleanups = [];
function onEscape(fn) {
  const h = (e) => {
    if (e.key === 'Escape') fn(e);
  };
  document.addEventListener('keydown', h);
  cleanups.push(() => document.removeEventListener('keydown', h));
}

function openPage() {
  const w = document.createElement('div');
  w.className = 'os-window';
  w.style.zIndex = '1000';
  w.innerHTML = '<button class="close-btn"></button>';
  w.querySelector('.close-btn').onclick = () => {
    w.style.display = 'none';
  };
  document.body.appendChild(w);
  return w;
}

function openDialog(attrs = { role: 'dialog', 'aria-modal': 'true' }, cls = '') {
  const d = document.createElement('div');
  for (const [k, v] of Object.entries(attrs)) d.setAttribute(k, v);
  if (cls) d.className = cls;
  document.body.appendChild(d);
  return d;
}

const view = () => document.getElementById('phone-launcher').dataset.view;
const tap = (id) => document.querySelector(`[data-phone-tab="${id}"]`).click();

describe('phone tabs over a dialog', () => {
  afterEach(() => {
    while (cleanups.length) cleanups.pop()();
    enablePhoneShell(false);
    document.body.className = '';
  });

  it('a tab tapped while a dialog is open closes the dialog and opens the tab', async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const page = openPage();
    const dlg = openDialog();
    onEscape(() => dlg.remove());
    await tick();
    tap('settings');
    await tick(120);
    expect(document.body.contains(dlg)).toBe(false);
    expect(page.style.display).toBe('none'); // the page under it closed too
    expect(view()).toBe('settings');
    expect(document.querySelector('.phone-tab.is-current').dataset.phoneTab).toBe('settings');
  });

  it('a dialog that listens for Escape on itself (Add a person) closes too', async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const form = openDialog();
    form.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') form.remove();
    });
    await tick();
    tap('settings');
    await tick(120);
    expect(document.body.contains(form)).toBe(false);
    expect(view()).toBe('settings');
  });

  it('two dialogs stacked close one after the other before the tab opens', async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const lower = openDialog();
    const upper = openDialog();
    onEscape(() => (document.body.contains(upper) ? upper.remove() : lower.remove()));
    await tick();
    tap('settings');
    await tick(200);
    expect(document.body.contains(upper)).toBe(false);
    expect(document.body.contains(lower)).toBe(false);
    expect(view()).toBe('settings');
  });

  it('a dialog with changes asks first: the tab waits and the dialog stays', async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    // a pop-up that can be minimised (VM Create and Edit): not modal, Escape asks before it throws
    // the changed form away
    const vm = openDialog({ role: 'dialog' }, 'smart-modal-window');
    onEscape(() => {
      if (!document.getElementById('confirm-toast-modal')) openDialog({ id: 'confirm-toast-modal' });
    });
    await tick();
    tap('settings');
    await tick(600);
    expect(document.body.contains(vm)).toBe(true);
    expect(document.getElementById('confirm-toast-modal')).not.toBeNull();
    expect(view()).toBe('home');
  });

  it("the phone's own Back closes such a pop-up before the page under it", async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const page = openPage();
    const vm = openDialog({ role: 'dialog' }, 'smart-modal-window');
    onEscape(() => vm.remove());
    await tick();
    onPhoneBack();
    await tick();
    expect(document.body.contains(vm)).toBe(false);
    expect(page.style.display).not.toBe('none');
  });

  it("a dialog that does not answer Escape closes with its own close button on the phone's Back", async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const page = openPage();
    const dlg = openDialog();
    dlg.innerHTML = '<button class="win-btn close-btn"></button>';
    dlg.querySelector('.close-btn').onclick = () => {
      dlg.style.display = 'none';
    };
    await tick();
    onPhoneBack();
    await tick();
    expect(dlg.style.display).toBe('none');
    expect(page.style.display).not.toBe('none');
  });
});

describe('the Hardware panel on a phone', () => {
  afterEach(() => {
    while (cleanups.length) cleanups.pop()();
    enablePhoneShell(false);
    document.body.className = '';
  });

  it("opened from the launcher, the phone's own Back closes it, not the app", async () => {
    document.body.innerHTML = '';
    enablePhoneShell(true);
    const push = vi.spyOn(history, 'pushState');
    const drawer = openDialog({ id: 'hw-drawer', role: 'dialog', 'aria-modal': 'true' }, 'hwd');
    document.body.classList.add('hwd-is-open');
    onEscape(() => {
      drawer.hidden = true;
      document.body.classList.remove('hwd-is-open');
    });
    await tick();
    expect(push).toHaveBeenCalledTimes(1); // Back has an entry to use while the panel is open
    onPhoneBack();
    await tick();
    expect(drawer.hidden).toBe(true);
    push.mockRestore();
  });

  it('covers the whole screen and the tabs, and its end clears the home indicator', () => {
    const css = read('styles/hardware-drawer.css');
    const phone = (sel) => {
      const m = css.match(new RegExp(`:root body\\.phone-shell ${sel.replace('.', '\\.')} \\{([^}]*)\\}`));
      return m ? m[1] : '';
    };
    const tabsZ = Number(read('styles/56-phone.css').match(/\.phone-tabs \{[^}]*z-index: (\d+)/)[1]);
    const backZ = Number(read('styles/56-phone.css').match(/\.phone-back \{[^}]*z-index: (\d+)/)[1]);
    const panel = phone('.hwd');
    expect(panel).toMatch(/inset: 0/);
    expect(panel).toMatch(/width: 100%/);
    expect(Number(panel.match(/z-index: (\d+)/)[1])).toBeGreaterThan(Math.max(tabsZ, backZ));
    // messages and questions still come in front of it
    expect(Number(panel.match(/z-index: (\d+)/)[1])).toBeLessThan(10070);
    expect(phone('.hwd-body')).toMatch(/padding-bottom: calc\(28px \+ env\(safe-area-inset-bottom, 0px\)\)/);
    // the phone sheet no longer leaves room for tabs the panel now covers
    expect(read('styles/56-phone.css')).not.toMatch(/\.hwd-body/);
  });
});

describe('the installed iPhone app', () => {
  it("keeps the clock's bar above the page instead of drawing under it", () => {
    const html = fs.readFileSync(path.resolve(SRC, '..', 'index.html'), 'utf8');
    expect(html).toMatch(/<meta name="apple-mobile-web-app-status-bar-style" content="default">/);
    expect(html).not.toMatch(/black-translucent/);
  });
});
