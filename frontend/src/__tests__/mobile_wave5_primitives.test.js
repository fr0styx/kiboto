import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import fs from 'node:fs';
import {
  attachFilterChipBar,
  attachMasterDetail,
  attachMobileCardTables,
  attachMobileOverflowBar,
  attachTouchScrubRail,
  isPhoneLayout,
} from '../ui/mobile-primitives.js';
import { api } from '../api.js';
let _mockUser = null;
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    currentUser: () => _mockUser,
  };
});

function setPhoneBody(on = true) {
  document.body.classList.toggle('phone-shell', on);
  document.body.classList.remove('mobile-mode');
}

describe('Wave 5 Shared Mobile Primitives', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    delete globalThis.kibotoPhoneShell;
  });

  afterEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    delete globalThis.kibotoPhoneShell;
    vi.restoreAllMocks();
  });

  describe('isPhoneLayout', () => {
    it('detects phone-shell and mobile-mode classes', () => {
      expect(isPhoneLayout()).toBe(false);
      document.body.classList.add('phone-shell');
      expect(isPhoneLayout()).toBe(true);
      document.body.classList.remove('phone-shell');
      document.body.classList.add('mobile-mode');
      expect(isPhoneLayout()).toBe(true);
    });
  });

  describe('attachMobileOverflowBar', () => {
    it('handles null element safely', () => {
      const apiNull = attachMobileOverflowBar(null);
      expect(() => {
        apiNull.sync();
        apiNull.open();
        apiNull.close();
        apiNull.destroy();
      }).not.toThrow();
    });

    it('renders ··· trigger, mirrors disabled/active/destructive/hidden state, delegates clicks & selects, and restores focus', () => {
      setPhoneBody(true);
      const bar = document.createElement('div');
      bar.innerHTML = `
        <button type="button" id="primary-btn">Save</button>
        <button type="button" id="act-pin" data-mobile-overflow="1" aria-pressed="true">Pin</button>
        <button type="button" id="act-export" data-mobile-overflow="1" disabled>Export</button>
        <button type="button" id="act-hidden" data-mobile-overflow="1" hidden>Hidden</button>
        <button type="button" id="act-del" data-mobile-overflow="1" data-mobile-destructive="1">Delete</button>
        <select id="act-sel" data-mobile-overflow="1" aria-label="Format">
          <option value="auto" selected>Auto</option>
          <option value="currency">Currency</option>
          <option value="disabled-opt" disabled>Disabled</option>
        </select>
      `;
      document.body.appendChild(bar);

      const pinSpy = vi.fn();
      const exportSpy = vi.fn();
      const delSpy = vi.fn();
      const selSpy = vi.fn();
      bar.querySelector('#act-pin').addEventListener('click', pinSpy);
      bar.querySelector('#act-export').addEventListener('click', exportSpy);
      bar.querySelector('#act-del').addEventListener('click', delSpy);
      bar.querySelector('#act-sel').addEventListener('change', selSpy);

      const ctrl = attachMobileOverflowBar(bar, { title: 'More actions' });
      // Calling again returns existing idempotent controller
      expect(attachMobileOverflowBar(bar)).toBe(ctrl);
      expect(bar.classList.contains('mobile-app-bar')).toBe(true);

      const trigger = /** @type {HTMLButtonElement} */ (bar.querySelector('.mp-overflow-trigger'));
      expect(trigger).toBeTruthy();
      expect(trigger.hidden).toBe(false);
      expect(trigger.getAttribute('aria-haspopup')).toBe('dialog');

      // Open overflow sheet
      trigger.focus();
      trigger.click();

      const dlg = /** @type {HTMLDialogElement} */ (document.querySelector('.mp-overflow-dialog'));
      expect(dlg).toBeTruthy();
      expect(trigger.getAttribute('aria-expanded')).toBe('true');

      const items = [...dlg.querySelectorAll('.mp-overflow-item')];
      // Pin, Export, Delete + 3 select options = 6 (Hidden is excluded!)
      expect(items.length).toBe(6);
      expect(items[0].textContent).toContain('Pin');
      expect(items[0].classList.contains('is-active')).toBe(true);
      expect(items[1].textContent).toContain('Export');
      expect(/** @type {HTMLButtonElement} */ (items[1]).disabled).toBe(true);
      expect(items[2].textContent).toContain('Delete');
      expect(items[2].classList.contains('is-danger')).toBe(true);
      expect(dlg.querySelector('.mp-overflow-group-label')?.textContent).toBe('Format');

      // Disabled item does not fire underlying click
      /** @type {HTMLButtonElement} */ (items[1]).click();
      expect(exportSpy).not.toHaveBeenCalled();

      // Clicking Pin closes sheet and dispatches real .click() on #act-pin
      /** @type {HTMLButtonElement} */ (items[0]).click();
      expect(pinSpy).toHaveBeenCalledTimes(1);
      expect(document.querySelector('.mp-overflow-dialog')).toBeNull();
      expect(document.activeElement).toBe(trigger);

      // Re-open and choose Currency option in mirrored <select>
      trigger.click();
      const dlg2 = document.querySelector('.mp-overflow-dialog');
      const currencyBtn = [...dlg2.querySelectorAll('.mp-overflow-item')].find((b) =>
        b.textContent.includes('Currency')
      );
      /** @type {HTMLButtonElement} */ (currencyBtn).click();
      expect(/** @type {HTMLSelectElement} */ (bar.querySelector('#act-sel')).value).toBe('currency');
      expect(selSpy).toHaveBeenCalledTimes(1);

      // Re-open and test Tab focus wrap + Escape close
      trigger.click();
      const dlg3 = document.querySelector('.mp-overflow-dialog');
      const cancelBtn = /** @type {HTMLButtonElement} */ (dlg3.querySelector('.mp-overflow-cancel'));
      cancelBtn.focus();
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true }));
      const firstEnabled = /** @type {HTMLButtonElement} */ (dlg3.querySelector('.mp-overflow-item:not([disabled])'));
      expect(document.activeElement).toBe(firstEnabled);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true }));
      expect(document.activeElement).toBe(cancelBtn);
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(document.querySelector('.mp-overflow-dialog')).toBeNull();

      // Re-open and test backdrop click close
      trigger.click();
      const backdrop = document.querySelector('.mp-overflow-backdrop');
      if (backdrop) {
        /** @type {HTMLElement} */ (backdrop).click();
      } else {
        const dlg4 = document.querySelector('.mp-overflow-dialog');
        dlg4.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      }
      expect(document.querySelector('.mp-overflow-dialog')).toBeNull();

      // Re-render toolbar with 0 overflow controls -> trigger hides
      bar.innerHTML = '<button type="button">Only Primary</button>';
      ctrl.sync();
      expect(trigger.hidden).toBe(true);

      ctrl.destroy();
      expect(bar.classList.contains('mobile-app-bar')).toBe(false);
      expect(bar.querySelector('.mp-overflow-trigger')).toBeNull();
    });
  });

  describe('attachMasterDetail', () => {
    it('sets inert on inactive pane on phone, registers phoneShell Back, and clears inert on desktop/destroy', () => {
      const setHeader = vi.fn();
      const clearHeader = vi.fn();
      globalThis.kibotoPhoneShell = { setHeader, clearHeader };

      setPhoneBody(true);
      const root = document.createElement('div');
      root.id = 'demo-md';
      root.innerHTML = `
        <section data-phone-pane="list"><button type="button">Row</button></section>
        <section data-phone-pane="detail"><button type="button">Edit</button></section>
      `;
      document.body.appendChild(root);

      const onBack = vi.fn();
      const md = attachMasterDetail(root, { pageId: 'demo-md', backLabel: 'List', onBack });
      const listPane = root.querySelector('[data-phone-pane="list"]');
      const detailPane = root.querySelector('[data-phone-pane="detail"]');

      expect(md.getPane()).toBe('list');
      expect(root.dataset.phoneActivePane).toBe('list');
      expect(listPane.hasAttribute('inert')).toBe(false);
      expect(detailPane.hasAttribute('inert')).toBe(true);

      md.setPane('detail', { title: 'Alice' });
      expect(md.getPane()).toBe('detail');
      expect(listPane.hasAttribute('inert')).toBe(true);
      expect(detailPane.hasAttribute('inert')).toBe(false);
      expect(setHeader).toHaveBeenCalledTimes(1);
      const headerArg = setHeader.mock.calls[0][0];
      expect(headerArg.title).toBe('Alice');
      expect(headerArg.backLabel).toBe('List');

      // Invoking Top App Bar Back returns to list
      expect(headerArg.onBack()).toBe(true);
      expect(md.getPane()).toBe('list');
      expect(onBack).toHaveBeenCalledTimes(1);
      expect(clearHeader).toHaveBeenCalled();

      // Switching back to desktop clears inert on both panes
      md.setPane('detail', { title: 'Bob' });
      setPhoneBody(false);
      window.dispatchEvent(new Event('resize'));
      expect(listPane.hasAttribute('inert')).toBe(false);
      expect(detailPane.hasAttribute('inert')).toBe(false);

      md.destroy();
      expect(root.classList.contains('mobile-master-detail')).toBe(false);
    });

    it('handles null root safely', () => {
      const md = attachMasterDetail(null);
      expect(md.getPane()).toBe('list');
      expect(() => {
        md.setPane('detail');
        md.sync();
        md.destroy();
      }).not.toThrow();
    });
  });

  describe('attachFilterChipBar', () => {
    it('adds single-row class, side-scroll attr, and auto-scrolls active chip into view', async () => {
      const bar = document.createElement('div');
      bar.innerHTML = `
        <button type="button" id="c1" aria-selected="false">One</button>
        <button type="button" id="c2" aria-selected="true">Two</button>
      `;
      document.body.appendChild(bar);
      // the bar is 200 wide; One sits at 0-100, Two at 300-400
      const box = (left, width) => () => /** @type {any} */ ({ left, width, right: left + width });
      bar.getBoundingClientRect = box(0, 200);
      bar.querySelector('#c1').getBoundingClientRect = box(0, 100);
      bar.querySelector('#c2').getBoundingClientRect = box(300, 100);
      const pageScroll = vi.fn(); // scrollIntoView moves the page as well as the bar
      for (const c of bar.children) c.scrollIntoView = pageScroll;
      const along = vi.fn();
      bar.scrollTo = along;

      const ctrl = attachFilterChipBar(bar);
      expect(bar.classList.contains('mobile-filter-chip-bar')).toBe(true);
      expect(bar.hasAttribute('data-side-scroll')).toBe(true);
      ctrl.scrollActiveIntoView();
      expect(along.mock.lastCall[0].left).toBe(250); // the middle of Two in the middle of the bar

      bar.querySelector('#c1').setAttribute('aria-selected', 'true');
      bar.querySelector('#c2').setAttribute('aria-selected', 'false');
      bar.querySelector('#c1').click();
      await Promise.resolve();
      expect(along.mock.lastCall[0].left).toBe(-50);
      expect(along.mock.lastCall[0]).not.toHaveProperty('top');
      expect(pageScroll).not.toHaveBeenCalled();

      ctrl.destroy();
      expect(bar.classList.contains('mobile-filter-chip-bar')).toBe(false);
    });
  });

  describe('attachMobileCardTables', () => {
    it('adds .kb-datatable--mobile-cards and stamps thead labels onto tbody cells', () => {
      const wrap = document.createElement('div');
      wrap.innerHTML = `
        <table class="kb-datatable">
          <thead><tr><th>Name</th><th>CPU</th></tr></thead>
          <tbody>
            <tr><td>nginx</td><td>12%</td></tr>
            <tr><td colspan="2">Empty</td></tr>
          </tbody>
        </table>
      `;
      document.body.appendChild(wrap);
      const stop = attachMobileCardTables(wrap);
      const table = wrap.querySelector('table');
      expect(table.classList.contains('kb-datatable--mobile-cards')).toBe(true);
      const cells = table.querySelectorAll('tbody tr:first-child td');
      expect(cells[0].getAttribute('data-label')).toBe('Name');
      expect(cells[1].getAttribute('data-label')).toBe('CPU');
      const spanCell = table.querySelector('tbody tr:last-child td');
      expect(spanCell.hasAttribute('data-label')).toBe(false);
      stop();
    });
  });

  describe('attachTouchScrubRail', () => {
    it('scrubs letters on pointerdown/pointermove with floating bubble and cleans up on pointerup', async () => {
      const rail = document.createElement('div');
      rail.innerHTML = `
        <button type="button" class="ct-az-btn" data-ct-az="A">A</button>
        <button type="button" class="ct-az-btn" data-ct-az="B">B</button>
        <button type="button" class="ct-az-btn" data-ct-az="C">C</button>
      `;
      document.body.appendChild(rail);
      const btns = [...rail.querySelectorAll('.ct-az-btn')];
      rail.getBoundingClientRect = () => ({
        top: 0,
        bottom: 90,
        height: 90,
        left: 0,
        right: 36,
        width: 36,
        x: 0,
        y: 0,
        toJSON() {},
      });
      btns.forEach((b, idx) => {
        b.getBoundingClientRect = () => ({
          top: idx * 30,
          bottom: (idx + 1) * 30,
          height: 30,
          left: 0,
          right: 36,
          width: 36,
          x: 0,
          y: idx * 30,
          toJSON() {},
        });
      });

      const captureSpy = vi.fn();
      const releaseSpy = vi.fn();
      rail.setPointerCapture = captureSpy;
      rail.releasePointerCapture = releaseSpy;

      const selected = [];
      const stop = attachTouchScrubRail(rail, {
        itemSelector: '.ct-az-btn:not([disabled])',
        letterAttr: 'data-ct-az',
        onSelect: (letter) => selected.push(letter),
      });

      const mkPtr = (type, clientY) => {
        const ev = new Event(type, { bubbles: true });
        Object.assign(ev, { clientY, button: 0, pointerId: 7 });
        return ev;
      };

      btns[0].dispatchEvent(mkPtr('pointerdown', 10));
      expect(captureSpy).toHaveBeenCalledWith(7);
      expect(selected).toEqual(['A']);
      const bubble = document.querySelector('.mp-az-bubble');
      expect(bubble).toBeTruthy();
      expect(bubble.textContent).toBe('A');
      expect(bubble.classList.contains('is-visible')).toBe(true);

      // Scrub down to C
      rail.dispatchEvent(mkPtr('pointermove', 75));
      await new Promise((r) => requestAnimationFrame(() => r()));
      expect(selected).toEqual(['A', 'C']);
      expect(bubble.textContent).toBe('C');

      // Moving within C does not fire duplicate onSelect
      rail.dispatchEvent(mkPtr('pointermove', 80));
      await new Promise((r) => requestAnimationFrame(() => r()));
      expect(selected).toEqual(['A', 'C']);

      // Release removes bubble
      rail.dispatchEvent(mkPtr('pointerup', 80));
      expect(releaseSpy).toHaveBeenCalledWith(7);
      expect(document.querySelector('.mp-az-bubble')).toBeNull();

      stop();
    });
  });
});

describe('Wave 5 App Rollout & Existing Built-in Apps Audit', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = 'phone-shell';
    _mockUser = { user_id: 'u-admin', username: 'admin', role_id: 'admin', is_admin: true, scopes: ['*'] };
  });

  afterEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    _mockUser = null;
    vi.restoreAllMocks();
  });

  it('Notes opens a note to read (Preview, not split) on phone, wires overflow bar & master-detail', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/notes/overview')) {
        return {
          me: { can_edit_household: true },
          notebooks: [{ id: 'nb1', name: 'Personal', scope: 'personal', can_edit: true, note_count: 1 }],
          notes: [{ id: 'n1', notebook_id: 'nb1', title: 'Groceries', excerpt: 'Milk', updated_at: Date.now() }],
          tags: [],
          counts: { all: 1, pinned: 0, deleted: 0 },
        };
      }
      if (String(url).includes('/api/notes/n1')) {
        return {
          id: 'n1',
          notebook_id: 'nb1',
          title: 'Groceries',
          body: '- [ ] Milk',
          can_edit: true,
          tags: [],
          updated_at: Date.now(),
        };
      }
      return { outgoing: [], backlinks: [] };
    });

    const notes = await import('../components/notes-app/notes-app.js');
    await notes.openNotesApp();
    const shell = document.getElementById('nt-shell');
    expect(shell.classList.contains('mobile-master-detail')).toBe(true);
    expect(document.getElementById('nt-list-pane')?.getAttribute('data-phone-pane')).toBe('list');
    expect(document.getElementById('nt-detail-pane')?.getAttribute('data-phone-pane')).toBe('detail');

    const editBtn = document.querySelector('[data-nt-view="edit"]');
    const previewBtn = document.querySelector('[data-nt-view="preview"]');
    const splitBtn = document.querySelector('[data-nt-view="split"]');
    if (editBtn) {
      expect(previewBtn?.getAttribute('aria-pressed')).toBe('true');
      expect(editBtn.getAttribute('aria-pressed')).toBe('false');
      expect(splitBtn?.getAttribute('aria-pressed')).toBe('false');
      expect(splitBtn?.hasAttribute('data-mobile-overflow')).toBe(true);
      expect(document.querySelector('.nt-toolbar-right.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();
    }
    notes.closeNotesApp();
  });

  it('Docs defaults to edit mode (not split) on phone and exposes compact live slide preview CSS', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/docs/home')) {
        return { recent: [], templates: [], folders: [], engine: { installed: false } };
      }
      if (String(url).includes('/api/docs/open')) {
        return {
          path: '/docs/plan.kdoc.md',
          name: 'plan.kdoc.md',
          kind: 'doc',
          content: '# Hello',
          writable: true,
          versions_count: 1,
          mtime: Date.now() / 1000,
        };
      }
      return { installed: false };
    });

    const docs = await import('../components/docs-app/docs-app.js');
    await docs.openDocsApp({ path: '/docs/plan.kdoc.md' });
    const editBtn = document.querySelector('[data-docapp-docmode="edit"]');
    const splitBtn = document.querySelector('[data-docapp-docmode="split"]');
    expect(editBtn?.getAttribute('aria-pressed')).toBe('true');
    expect(splitBtn?.getAttribute('aria-pressed')).toBe('false');
    expect(document.querySelector('.docapp-studio-actions.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();
    expect(document.querySelector('.docapp-seg.mobile-filter-chip-bar')).toBeTruthy();
    docs.closeDocsApp(true);

    const docsCss = fs.readFileSync('frontend/src/styles/docs-lazy.css', 'utf8');
    expect(docsCss).toContain('.docapp-slide-stage-wrap .docapp-slide-canvas');
    expect(docsCss).not.toMatch(/\.docapp-slide-stage-wrap\s*\{\s*display:\s*none;/);
  });

  it('Monitor applies mobile card tables, overflow bar, filter chip bar, and pauses process polling when hidden', async () => {
    vi.useFakeTimers();
    const procSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/monitor/summary')) {
        return {
          capabilities: { can_view_processes: true, can_view_connections: true, processes: true, connections: true },
          stats: { cpu: 12, ram: 40, net_rx_bps: 0, net_tx_bps: 0 },
          host: { hostname: 'nas', uptime_s: 3600 },
        };
      }
      if (String(url).includes('/api/system/machine/processes')) {
        return {
          processes: [{ pid: 101, name: 'python', cpu_pct: 2.1, mem_bytes: 1024, user: 'root', cmd: 'python app.py' }],
          containers: [],
        };
      }
      return {};
    });

    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp();
    expect(document.querySelector('#mon-tabs-bar.mobile-filter-chip-bar')).toBeTruthy();
    expect(document.querySelector('#mon-top-actions.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();

    // Switch to Processes tab
    /** @type {HTMLButtonElement} */ (document.querySelector('#mon-tab-processes')).click();
    await vi.advanceTimersByTimeAsync(10);
    expect(document.querySelector('#mon-panel-root table.kb-datatable--mobile-cards')).toBeTruthy();

    const callsBeforeHidden = procSpy.mock.calls.filter(([u]) =>
      String(u).includes('/api/system/machine/processes')
    ).length;
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(16000);
    const callsWhileHidden = procSpy.mock.calls.filter(([u]) =>
      String(u).includes('/api/system/machine/processes')
    ).length;
    expect(callsWhileHidden).toBe(callsBeforeHidden);

    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(10);
    const callsAfterVisible = procSpy.mock.calls.filter(([u]) =>
      String(u).includes('/api/system/machine/processes')
    ).length;
    expect(callsAfterVisible).toBeGreaterThan(callsWhileHidden);

    mon.closeMonitorApp();
    vi.useRealTimers();
  });

  it('Security, Papers, Sync, Editor, Terminal, and VM detail wire Wave 5 primitives cleanly', async () => {
    const secCss = fs.readFileSync('frontend/src/styles/security-lazy.css', 'utf8');
    const termCss = fs.readFileSync('frontend/src/styles/terminal-lazy.css', 'utf8');
    const ctCss = fs.readFileSync('frontend/src/styles/contacts-lazy.css', 'utf8');
    const syncCss = fs.readFileSync('frontend/src/styles/sync-lazy.css', 'utf8');
    const playerCss = fs.readFileSync('frontend/src/styles/76-player.css', 'utf8');
    const calCss = fs.readFileSync('frontend/src/styles/calendar-app-lazy.css', 'utf8');
    const dhCss = fs.readFileSync('frontend/src/styles/drive-health-lazy.css', 'utf8');
    const fmFolderCss = fs.readFileSync('frontend/src/styles/26-file-explorer-folder.css', 'utf8');
    const fmBoardCss = fs.readFileSync('frontend/src/styles/27-file-explorer-board.css', 'utf8');
    const fmLayoutCss = fs.readFileSync('frontend/src/styles/49-file-explorer-layout.css', 'utf8');
    const photosCss = fs.readFileSync('frontend/src/styles/photos-app-lazy.css', 'utf8');
    const apsCss = fs.readFileSync('frontend/src/styles/apps-store-lazy.css', 'utf8');
    const jobsCss = fs.readFileSync('frontend/src/styles/jobs-app-lazy.css', 'utf8');
    const actCss = fs.readFileSync('frontend/src/styles/activity-lazy.css', 'utf8');
    const vmCss = fs.readFileSync('frontend/src/styles/90-vm-rebuild.css', 'utf8');
    const fsCss = fs.readFileSync('frontend/src/styles/front-screen-lazy.css', 'utf8');
    const mgmtCss = fs.readFileSync('frontend/src/styles/management-lazy.css', 'utf8');

    // Contacts: no double Back on phone-shell + >=36px touch-scrub rail
    expect(ctCss).toContain('body.phone-shell .ct-detail-back { display: none; }');
    expect(ctCss).toContain('.ct-az-rail { min-width: 36px;');
    // Terminal: 44px tab close hit-slop
    expect(termCss).toContain('.tm-tab-close { width: 44px; height: 44px;');
    // Sync: collapsible phone WebDAV card
    expect(syncCss).toContain('.sy-phone-webdav');
    // Security: concise mobile rules
    expect(secCss).toContain('.sechub-top-tools');
    // Videos: compact <=88px landscape player HUD
    expect(playerCss).toContain('@media (max-height: 500px) and (orientation: landscape)');
    expect(playerCss).toContain('max-height: 88px;');
    // Calendar: 44px weekday targets & dynamic .calx-fab clearance
    expect(calCss).toContain('.calx-app.is-phone .calx-wd { width: 44px; height: 44px;');
    expect(calCss).toContain('body.phone-shell .calx-fab');
    // Drive Health: flow-laid 44px range chips
    expect(dhCss).toContain(':is(body.phone-shell, body.mobile-mode) #dh-history .dh-range');
    expect(dhCss).toContain('position: static;');
    // Files: reachable Details bottom sheet instead of display:none
    expect(fmFolderCss).not.toContain('body.phone-shell .fm-details-pane { display: none; }');
    expect(fmFolderCss).toContain('.fm-details-pane:not([hidden])');
    expect(fmBoardCss).toContain('body.phone-shell .fm-head .fm-details-btn');
    expect(fmLayoutCss).not.toMatch(/\.fm-new-win-btn[^}]*\.fm-details-btn\s*\{\s*display:\s*none;/);
    // Existing built-in apps audit fixes:
    expect(photosCss).toContain('.pa-crumb { min-height: 44px;');
    expect(photosCss).toContain('.pa-scrub-host { width: 36px; right: 6px; }');
    expect(apsCss).toContain(':is(body.phone-shell, body.mobile-mode) .aps-chips');
    expect(jobsCss).toContain('.jobsapp-tab { flex: 1 0 auto; min-height: 44px;');
    expect(actCss).toContain('.actlog-fx { width: 44px; height: 44px;');
    expect(vmCss).toContain('.vmov-range-btn, .vmcr-chip, .vmset-select');
    expect(fmBoardCss).toContain('body.phone-shell .fmbin-body');
    expect(fsCss).toContain(':is(body.phone-shell, body.mobile-mode) .fsapp-tabs');
    expect(mgmtCss).toContain('.look-mode-btn');
  });

  it('VM detail folds Shut down & Restart into the single vmpg-more menu on phone (no duplicate ···) and cueTabs wires filter chip bar', async () => {
    const { cueTabs, pageHeadHtml } = await import('../components/vm/page.js');
    const vm = { id: 'vm-1', name: 'Debian', state: 'running', os_type: 'linux', viewers: [] };

    // On phone-shell: single ··· menu includes stop & restart; no standalone stop/restart buttons or duplicate overflow trigger
    document.body.className = 'phone-shell';
    const root = document.createElement('div');
    root.innerHTML = `${String(pageHeadHtml(vm, true))}
      <div class="vmpg-tabs" role="tablist">
        <button type="button" role="tab" aria-selected="true">Overview</button>
        <button type="button" role="tab" aria-selected="false">Snapshots</button>
      </div>`;
    document.body.appendChild(root);
    await cueTabs(root);

    expect(root.querySelector('.vmpg-tabs.mobile-filter-chip-bar')).toBeTruthy();
    expect(root.querySelector('.vmpg-acts > button[data-act="stop"]')).toBeNull();
    expect(root.querySelector('.vmpg-acts > button[data-act="restart"]')).toBeNull();
    expect(root.querySelectorAll('.vmpg-acts .vmx-menu-wrap').length).toBe(1);
    expect(root.querySelectorAll('.vmpg-acts .mp-overflow-trigger').length).toBe(0);
    expect(root.querySelector('.vmpg-acts [data-cmd="stop"]')).toBeTruthy();
    expect(root.querySelector('.vmpg-acts [data-cmd="restart"]')).toBeTruthy();

    // On desktop: standalone Shut down & Restart buttons remain visible and filtered out of ··· menu
    document.body.className = '';
    const desk = document.createElement('div');
    desk.innerHTML = String(pageHeadHtml(vm, true));
    expect(desk.querySelector('.vmpg-acts > button[data-act="stop"]')).toBeTruthy();
    expect(desk.querySelector('.vmpg-acts > button[data-act="restart"]')).toBeTruthy();
    expect(desk.querySelector('.vmpg-acts [data-cmd="stop"]')).toBeNull();
    expect(desk.querySelector('.vmpg-acts [data-cmd="restart"]')).toBeNull();
  });

  it('Terminal hides orphaned .tm-font-group pill on phone while overflow sheet still collects A-/A+ buttons', async () => {
    vi.spyOn(api, 'get').mockImplementation(async () => ({ host_allowed: false, containers: [], snippets: [] }));
    const termCss = fs.readFileSync('frontend/src/styles/terminal-lazy.css', 'utf8');
    expect(termCss).toContain(
      ':is(body.mobile-mode, body.phone-shell) .terminal-window .tm-font-group { display: none; }'
    );

    const tmApp = await import('../components/terminal-app/terminal-app.js');
    await tmApp.openTerminalApp();
    const trigger = /** @type {HTMLButtonElement | null} */ (
      document.querySelector('#tm-toolbar .mp-overflow-trigger')
    );
    expect(trigger).toBeTruthy();
    trigger.click();
    const labels = [...document.querySelectorAll('.mp-overflow-dialog .mp-overflow-item')].map((el) =>
      el.textContent?.trim()
    );
    expect(labels.some((l) => l && l.includes('A-'))).toBe(true);
    expect(labels.some((l) => l && l.includes('A+'))).toBe(true);
    tmApp.closeTerminalApp();
  });

  it('Monitor pauses process polling when inert or display:none and resumes reliably on Dock restore after tab switch', async () => {
    vi.useFakeTimers();
    const procSpy = vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/monitor/summary')) {
        return {
          capabilities: { can_view_processes: true, can_view_connections: true, processes: true, connections: true },
          stats: { cpu: 15, ram: 42, net_rx_bps: 0, net_tx_bps: 0 },
          host: { hostname: 'nas', uptime_s: 3600 },
        };
      }
      if (String(url).includes('/api/system/machine/processes')) {
        return {
          processes: [{ pid: 101, name: 'python', cpu_pct: 2.1, mem_bytes: 1024, user: 'root', cmd: 'python app.py' }],
          containers: [],
        };
      }
      return {};
    });

    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp();
    /** @type {HTMLButtonElement} */ (document.querySelector('#mon-tab-processes')).click();
    await vi.advanceTimersByTimeAsync(10);

    const win = /** @type {HTMLElement} */ (document.getElementById(mon.WIN_ID));
    // Inert pauses polling
    win.setAttribute('inert', '');
    await Promise.resolve();
    const afterInert = procSpy.mock.calls.filter(([u]) => String(u).includes('/api/system/machine/processes')).length;
    await vi.advanceTimersByTimeAsync(16000);
    expect(procSpy.mock.calls.filter(([u]) => String(u).includes('/api/system/machine/processes')).length).toBe(
      afterInert
    );
    win.removeAttribute('inert');
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(10);
    const afterUninert = procSpy.mock.calls.filter(([u]) => String(u).includes('/api/system/machine/processes')).length;
    expect(afterUninert).toBeGreaterThan(afterInert);

    // Minimize + browser tab switch + restore from Dock resumes polling
    win.classList.add('window-minimized');
    win.style.display = 'none';
    await Promise.resolve();
    Object.defineProperty(document, 'hidden', { configurable: true, value: true });
    document.dispatchEvent(new Event('visibilitychange'));
    Object.defineProperty(document, 'hidden', { configurable: true, value: false });
    document.dispatchEvent(new Event('visibilitychange'));
    const whileMinimized = procSpy.mock.calls.filter(([u]) =>
      String(u).includes('/api/system/machine/processes')
    ).length;
    await vi.advanceTimersByTimeAsync(16000);
    expect(procSpy.mock.calls.filter(([u]) => String(u).includes('/api/system/machine/processes')).length).toBe(
      whileMinimized
    );

    // Dock restore removes window-minimized & display:none -> polling resumes immediately and ticks on interval
    win.classList.remove('window-minimized');
    win.style.display = '';
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(6000);
    const afterRestore = procSpy.mock.calls.filter(([u]) => String(u).includes('/api/system/machine/processes')).length;
    expect(afterRestore).toBeGreaterThan(whileMinimized);

    mon.closeMonitorApp();
    vi.useRealTimers();
  });

  it('Sync renders collapsible WebDAV quick-copy card and attaches filter chip bar', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/sync/overview')) {
        return {
          capabilities: { can_manage_cloud: true, webdav_url: '/webdav/' },
          devices: { syncthing: { computers: [] }, webdav: { running: true, enabled: true } },
          pairs: [],
          conflicts: [],
          configured_remotes: [],
        };
      }
      return { runs: [] };
    });
    const syncApp = await import('../components/sync-app/sync-app.js');
    await syncApp.openSyncApp();
    expect(document.querySelector('#sy-tablist.mobile-filter-chip-bar')).toBeTruthy();
    expect(document.querySelector('.sy-phone-webdav [data-sy-copy]')).toBeTruthy();
    syncApp.closeSyncApp();
  });

  it('Security attaches filter chip bar and overflow bar while keeping primary Run check visible', async () => {
    vi.spyOn(api, 'get').mockImplementation(async () => ({
      posture: { score: 92, checks: [] },
      ransomguard: { status: 'active' },
      malware: { status: 'clean' },
      network: { listening: [], blocked: [], allowlist: [] },
      hardware: {},
    }));
    const secApp = await import('../components/security-app/security-app.js');
    await secApp.openSecurityApp();
    expect(document.querySelector('#sechub-tablist.mobile-filter-chip-bar')).toBeTruthy();
    expect(document.querySelector('.sechub-top-tools.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();
    const runBtn = document.querySelector('[data-sh-act="run-scan"]');
    expect(runBtn?.hasAttribute('data-mobile-overflow')).toBe(false);
    expect(document.querySelector('[data-sh-act="export-json"]')?.hasAttribute('data-mobile-overflow')).toBe(true);
    secApp.closeSecurityApp();
  });

  it('Papers attaches filter chip bar and overflow bar on header tools', async () => {
    vi.spyOn(api, 'get').mockImplementation(async () => ({
      papers: [],
      total: 0,
      counts: { inbox: 0, all: 0, recent: 0, trash: 0 },
      categories: [],
      tags: [],
      senders: [],
      years: [],
      views: [],
    }));
    const papersApp = await import('../components/papers-app/papers-app.js');
    await papersApp.openPapersApp();
    expect(document.querySelector('#ppr-chips-row.mobile-filter-chip-bar')).toBeTruthy();
    expect(document.querySelector('.ppr-head-tools.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();
    expect(document.getElementById('ppr-export-csv')?.hasAttribute('data-mobile-overflow')).toBe(true);
    papersApp.closePapersApp();
  });

  it('Editor and Terminal attach mobile overflow bar on header actions and toolbar', async () => {
    vi.spyOn(api, 'get').mockImplementation(async () => ({
      host_allowed: false,
      containers: [],
      snippets: [],
    }));
    const edApp = await import('../components/editor-app/editor-app.js');
    await edApp.openEditorApp();
    expect(document.querySelector('#ed-header-actions.mobile-app-bar')).toBeTruthy();
    edApp.closeEditorApp(true);

    const tmApp = await import('../components/terminal-app/terminal-app.js');
    await tmApp.openTerminalApp();
    expect(document.querySelector('#tm-toolbar.mobile-app-bar .mp-overflow-trigger')).toBeTruthy();
    tmApp.closeTerminalApp();
  });

  it('Contacts wires master-detail and touch-scrubbable A-Z rail on phone', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      if (String(url).includes('/api/contacts/overview')) {
        return {
          me: { can_edit_household: true },
          books: [{ id: 'personal', name: 'My Contacts', scope: 'personal', can_edit: true, count: 2 }],
          contacts: [
            { book: 'personal', name: 'a.vcf', fn: 'Alice', emails: [{ value: 'a@example.com' }], phones: [] },
            { book: 'personal', name: 'z.vcf', fn: 'Zoe', emails: [{ value: 'z@example.com' }], phones: [] },
          ],
          groups: [],
          counts: { total: 2, favorites: 0, deleted: 0 },
        };
      }
      return { groups: [], items: [] };
    });
    const ct = await import('../components/contacts-app/contacts-app.js');
    await ct.openContactsApp();
    const shell = document.getElementById('ct-shell');
    expect(shell?.classList.contains('mobile-master-detail')).toBe(true);
    expect(document.querySelector('[data-phone-pane="list"]')).toBeTruthy();
    expect(document.querySelector('[data-phone-pane="detail"]')).toBeTruthy();

    // Scrub A-Z rail
    const rail = document.getElementById('ct-az-rail');
    const aBtn = rail?.querySelector('[data-ct-az="A"]');
    if (aBtn) {
      const ev = new Event('pointerdown', { bubbles: true });
      Object.assign(ev, { clientY: 10, button: 0, pointerId: 3 });
      aBtn.dispatchEvent(ev);
      expect(document.querySelector('.mp-az-bubble')?.textContent).toBe('A');
      const up = new Event('pointerup', { bubbles: true });
      Object.assign(up, { clientY: 10, button: 0, pointerId: 3 });
      rail.dispatchEvent(up);
      expect(document.querySelector('.mp-az-bubble')).toBeNull();
    }
    ct.closeContactsApp();
  });
});
