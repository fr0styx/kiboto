/**
 * Phones: a file's or folder's "···" sheet offers Earlier versions as the right-click menu does on a
 * computer. The versions panel and the private folder's own list are sheets from the bottom, as
 * tall as their list up to the top bar; a version's buttons go under its date, tall enough for a
 * finger, and a file's name takes its own line. The phone's Back closes either, as any dialog.
 */
import { describe, it, expect, vi, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const openPreviousVersions = vi.hoisted(() => vi.fn(async () => null));
vi.mock('../components/file-versions.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  openPreviousVersions,
}));
const sheets = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../toast.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  showBottomSheet: vi.fn((opts) => sheets.push(opts)),
}));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(async () => ({ folder: true, versions: [], can_copy: true, can_replace: false })), post: vi.fn() },
  auth: {},
}));

const { FileManagerWindow } = await import('../components/file-manager.js');
const { enablePhoneShell, onPhoneBack } = await import('../components/phone-shell.js');
const snaps = await import('../components/snapshot-browser.js');
const SRC = path.resolve(__dirname, '..');
const css = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

/** The declarations of the first rule whose selector list holds `selector`, or ''. */
function rule(text, selector) {
  for (const m of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const sels = m[1].split(',').map((s) => s.trim().replace(/\s+/g, ' '));
    if (sels.includes(selector)) return m[2];
  }
  return '';
}

describe("the item's ··· sheet", () => {
  afterEach(() => {
    sheets.length = 0;
    openPreviousVersions.mockClear();
  });

  const sheetFor = (item, canWrite = true) => {
    const fm = Object.create(FileManagerWindow.prototype);
    const pane = { selectedPaths: new Set(), resetSelection: () => pane.selectedPaths.clear() };
    Object.assign(fm, { pane, fileList: [item], currentPath: '/mnt/user/Family', canWrite, loadPath: vi.fn() });
    fm.handleAction('more-sheet', item.path, item.name);
    return { fm, items: sheets.at(-1).items };
  };

  for (const item of [
    { name: 'trip', path: '/mnt/user/Family/trip', is_dir: true, size: 0 },
    { name: 'plan.txt', path: '/mnt/user/Family/plan.txt', is_dir: false, size: 9 },
  ]) {
    it(`offers Earlier versions for ${item.is_dir ? 'a folder' : 'a file'}, also where the person only reads`, async () => {
      for (const canWrite of [true, false]) {
        const { fm, items } = sheetFor(item, canWrite);
        const entry = items.find((it) => it.label === 'Earlier versions…');
        expect(entry, String(canWrite)).toBeTruthy();
        entry.onClick();
        await vi.waitFor(() =>
          expect(openPreviousVersions).toHaveBeenCalledWith(item.path, item.name, expect.any(Function))
        );
        openPreviousVersions.mock.calls[0][2]();
        expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user/Family'); // a restore shows in the folder
        openPreviousVersions.mockClear();
      }
    });
  }
});

describe('the sheets', () => {
  // the versions dialog's rules load with Files (filesui-a), not on first paint
  const PHONE = css('styles/25-file-explorer-list.css');

  it('the versions rules are no longer in the first-load phone sheet', () => {
    expect(css('styles/56-phone.css')).not.toMatch(/fm-versions/);
  });
  const SNAPS = css('styles/55-snapshots.css');

  it('the versions panel sits at the bottom, as tall as its list up to the top bar', () => {
    for (const body of ['body.mobile-mode', 'body.phone-shell']) {
      expect(rule(PHONE, `${body} .fm-versions-dialog`), body).toMatch(/align-items:\s*flex-end;\s*padding:\s*0/);
      const card = rule(PHONE, `${body} .fm-versions-card`);
      expect(card, body).toMatch(/width:\s*100%/);
      expect(card, body).toMatch(/max-height:\s*calc\(100dvh - 48px\)/);
      expect(card, body).toMatch(/border-radius:\s*16px 16px 0 0/);
      expect(card, body).toMatch(/safe-area-inset-bottom/);
      expect(card, body).not.toMatch(/!important|background/);
    }
  });

  it("a version's buttons go under its date, 44 px tall, and share the row", () => {
    for (const body of ['body.mobile-mode', 'body.phone-shell']) {
      expect(rule(PHONE, `${body} .fm-versions-row`), body).toMatch(/flex-direction:\s*column/);
      expect(rule(PHONE, `${body} .fm-versions-actions .btn-pill-toggle`), body).toMatch(/min-height:\s*44px/);
    }
  });

  it("the private folder's list is a sheet too, with a file's name on its own line", () => {
    for (const body of ['body.mobile-mode', 'body.phone-shell']) {
      const dlg = rule(SNAPS, `${body} .snapshot-browser`);
      expect(dlg, body).toMatch(/margin:\s*auto 0 0/);
      expect(dlg, body).toMatch(/width:\s*100%;\s*max-width:\s*100%/);
      expect(dlg, body).toMatch(/border-radius:\s*16px 16px 0 0/);
      expect(rule(SNAPS, `${body} .snap-entry`), body).toMatch(/flex:\s*1 1 100%/);
    }
    const touch = SNAPS.match(/@media \(pointer: coarse\)\s*\{([^{}]*\{[^}]*\})\s*\}/)?.[1] || '';
    expect(touch).toMatch(
      /\.snap-entry-row \.btn-pill-toggle, \.snap-own-days \.btn-pill-toggle, .*min-height:\s*40px/
    );
  });
});

describe("the phone's Back", () => {
  afterEach(() => {
    enablePhoneShell(false);
    document.body.className = '';
    document.body.innerHTML = '';
  });

  it("closes the private folder's earlier versions, a dialog to it", async () => {
    HTMLDialogElement.prototype.showModal ||= function () {
      this.setAttribute('open', '');
    };
    enablePhoneShell(true);
    await snaps.openOwnVersions({ folder: 'sam', path: '/mnt/user/homes/sam', snapshots: [] });
    const dlg = /** @type {HTMLElement} */ (document.getElementById('snapshot-browser'));
    expect(dlg.getAttribute('role')).toBe('dialog');
    expect(dlg.getAttribute('aria-modal')).toBe('true');
    expect(dlg.hasAttribute('open')).toBe(true);
    onPhoneBack();
    expect(dlg.hasAttribute('open')).toBe(false);
  });
});
