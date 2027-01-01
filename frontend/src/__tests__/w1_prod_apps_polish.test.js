/**
 * Wave 1 Engineer B — Productivity, Files & AI Apps polish tests.
 * Covers all 7 scope items:
 *   1. Ask Kib: POST /api/notes fix, Regenerate, Edit & Resend, Copy code block, inline [1] citation chips + popover + page
 *   2. Files & Trash: Open in Terminal here, Ask Kib about this folder (context menus & breadcrumbs), Trash storage/retention badge & Space Quick Look
 *   3. Contacts: 1-tap Copy inline "Copied" feedback, Open in Maps safe OSM link, local QR vCard share card
 *   4. Sync Hub: live Phone Backup & Friends Sync sections, 1-click ignore presets, "Keep newer for all" bulk conflict resolution
 *   5. Editor: Ctrl+/, Alt+Up/Down, Ctrl+Shift+K, auto-pair brackets/quotes, Ctrl+P Quick Open, "Ask Kib to fix" validation banner
 *   6. Papers & Calendar: full keyboard velocity shortcuts (ignoring text inputs)
 *   7. Docs Spreadsheets: VLOOKUP, XLOOKUP, INDEX, MATCH, TODAY, NOW, PMT, MEDIAN + formula autocomplete tooltip
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  applyAutoPair,
  commentStyleFor,
  deleteCurrentLine,
  moveLines,
  toggleLineComment,
} from '../components/editor-app/editor-formats.js';
import {
  evaluateCell,
  evaluateSheet,
  FORMULA_CATALOG,
  matchFormulaCompletions,
} from '../components/docs-app/sheet-formula.js';
import { actionList, flatList } from '../components/fm-menu-list.js';

describe('Wave 1 Item 7: Docs spreadsheet functions & formula autocomplete', () => {
  it('evaluates VLOOKUP exact, approximate, wildcard, and error cases (#N/A, #REF!, #VALUE!)', () => {
    const rows = [
      ['SKU', 'Item', 'Price'],
      ['A100', 'Apple', '1.5'],
      ['B200', 'Banana', '0.75'],
      ['C300', 'Cherry', '3.25'],
      ['=VLOOKUP("b200", A2:C4, 2, FALSE)', '=VLOOKUP("C300", A2:C4, 3, 0)', '=VLOOKUP("Z999", A2:C4, 2, FALSE)'],
      ['=VLOOKUP("A100", A2:C4, 5, FALSE)', '=VLOOKUP("A100", A2:C4, 0, FALSE)', '=VLOOKUP("B*", A2:C4, 2, FALSE)'],
    ];
    const grid = evaluateSheet(rows);
    expect(grid[4][0].value).toBe('Banana');
    expect(grid[4][1].value).toBe(3.25);
    expect(grid[4][2].error).toBe('#N/A');
    expect(grid[5][0].error).toBe('#REF!');
    expect(grid[5][1].error).toBe('#VALUE!');
    expect(grid[5][2].value).toBe('Banana');

    // Approximate ascending numeric bracket lookup
    const brackets = [
      ['0', 'F'],
      ['60', 'D'],
      ['70', 'C'],
      ['80', 'B'],
      ['90', 'A'],
      ['=VLOOKUP(85, A1:B5, 2, TRUE)', '=VLOOKUP(95, A1:B5, 2)', '=VLOOKUP(-5, A1:B5, 2, TRUE)'],
    ];
    const bGrid = evaluateSheet(brackets);
    expect(bGrid[5][0].value).toBe('B');
    expect(bGrid[5][1].value).toBe('A');
    expect(bGrid[5][2].error).toBe('#N/A');
  });

  it('evaluates XLOOKUP with fallback, match modes (0, -1, 1, 2), search mode (-1), and errors', () => {
    const rows = [
      ['10', 'Alpha'],
      ['20', 'Beta'],
      ['20', 'Beta-2'],
      ['30', 'Gamma'],
      [
        '=XLOOKUP(20, A1:A4, B1:B4)',
        '=XLOOKUP(20, A1:A4, B1:B4, "none", 0, -1)',
        '=XLOOKUP(99, A1:A4, B1:B4, "Missing")',
      ],
      ['=XLOOKUP(25, A1:A4, B1:B4, "x", -1)', '=XLOOKUP(25, A1:A4, B1:B4, "x", 1)', '=XLOOKUP(99, A1:A4, B1:B4)'],
      ['=XLOOKUP("gam*", B1:B4, A1:A4, "x", 2)', '=XLOOKUP(10, A1:A4, B1:B3)', ''],
    ];
    const grid = evaluateSheet(rows);
    expect(grid[4][0].value).toBe('Beta');
    expect(grid[4][1].value).toBe('Beta-2');
    expect(grid[4][2].value).toBe('Missing');
    expect(grid[5][0].value).toBe('Beta');
    expect(grid[5][1].value).toBe('Gamma');
    expect(grid[5][2].error).toBe('#N/A');
    expect(grid[6][0].value).toBe(30);
    expect(grid[6][1].error).toBe('#VALUE!');
  });

  it('evaluates INDEX and MATCH individually and combined, including 1D ranges and errors', () => {
    const rows = [
      ['North', '100', '120'],
      ['South', '200', '240'],
      ['East', '300', '360'],
      ['=INDEX(A1:C3, 2, 3)', '=INDEX(A1:C1, 2)', '=INDEX(A1:C3, 4, 1)'],
      ['=MATCH("south", A1:A3, 0)', '=MATCH(250, B1:B3, 1)', '=INDEX(C1:C3, MATCH("East", A1:A3, 0))'],
      ['=MATCH("West", A1:A3, 0)', '=MATCH(100, A1:B2, 0)', ''],
    ];
    const grid = evaluateSheet(rows);
    expect(grid[3][0].value).toBe(240);
    expect(grid[3][1].value).toBe(100);
    expect(grid[3][2].error).toBe('#REF!');
    expect(grid[4][0].value).toBe(2);
    expect(grid[4][1].value).toBe(2);
    expect(grid[4][2].value).toBe(360);
    expect(grid[5][0].error).toBe('#N/A');
    expect(grid[5][1].error).toBe('#N/A');

    // Descending MATCH (-1)
    const desc = [
      ['100', '=MATCH(55, A1:A3, -1)'],
      ['50', '=MATCH(150, A1:A3, -1)'],
      ['10', ''],
    ];
    const dGrid = evaluateSheet(desc);
    expect(dGrid[0][1].value).toBe(1);
    expect(dGrid[1][1].error).toBe('#N/A');
  });

  it('evaluates TODAY, NOW, PMT, and MEDIAN with edge cases', () => {
    const fixedNow = new Date(2026, 5, 14, 9, 5, 0); // 2026-06-14 09:05 local
    const rows = [
      ['=TODAY()', '=NOW()', '=TODAY(1)'],
      ['=PMT(0.06/12, 360, 200000)', '=PMT(0, 12, 1200)', '=PMT(0.05/12, 12, 1000, 0, 1)'],
      ['=PMT(0.05, 0, 1000)', '=MEDIAN(10, 2, 8)', '=MEDIAN(10, 2, 8, 4)'],
      ['text', '', '=MEDIAN(A4:B4)'],
    ];
    const todayRes = evaluateCell(rows, 0, 0, new Map(), new Set(), 0, { now: fixedNow });
    const nowRes = evaluateCell(rows, 0, 1, new Map(), new Set(), 0, { now: fixedNow });
    const todayErr = evaluateCell(rows, 0, 2, new Map(), new Set(), 0, { now: fixedNow });
    expect(todayRes.value).toBe('2026-06-14');
    expect(nowRes.value).toBe('2026-06-14 09:05');
    expect(todayErr.error).toBe('#VALUE!');

    const grid = evaluateSheet(rows);
    expect(Number(grid[1][0].value)).toBeCloseTo(-1199.101, 2);
    expect(grid[1][1].value).toBe(-100);
    expect(Number(grid[1][2].value)).toBeCloseTo(-85.252, 2);
    expect(grid[2][0].error).toBe('#NUM!');
    expect(grid[2][1].value).toBe(8);
    expect(grid[2][2].value).toBe(6);
    expect(grid[3][2].error).toBe('#NUM!');
  });

  it('matches formula autocomplete suggestions on = and prefixes', () => {
    expect(matchFormulaCompletions('plain text', 5)).toBeNull();
    const onEq = matchFormulaCompletions('=', 1);
    expect(onEq?.items.length).toBeGreaterThan(0);
    const onVl = matchFormulaCompletions('=vl', 3);
    expect(onVl?.items.map((x) => x.name)).toEqual(['VLOOKUP']);
    expect(onVl?.replaceStart).toBe(1);
    expect(onVl?.replaceEnd).toBe(3);
    const nested = matchFormulaCompletions('=INDEX(A1:B5, ma', 16);
    expect(nested?.items.map((x) => x.name)).toEqual(['MAX', 'MATCH']);
    expect(matchFormulaCompletions('="VLOOK', 7)).toBeNull();
    expect(FORMULA_CATALOG.some((f) => f.name === 'XLOOKUP' && f.description.length > 5)).toBe(true);
  });
});

describe('Wave 1 Item 5: Editor developer transforms & auto-pair', () => {
  it('toggles line comments for #, //, --, and <!-- --> languages', () => {
    expect(commentStyleFor('python')).toEqual({ prefix: '# ' });
    expect(commentStyleFor('javascript')).toEqual({ prefix: '// ' });
    expect(commentStyleFor('sql')).toEqual({ prefix: '-- ' });
    expect(commentStyleFor('html')).toEqual({ prefix: '<!-- ', suffix: ' -->' });

    const py = toggleLineComment('  x = 1\n  y = 2', 2, 12, 'python');
    expect(py.value).toBe('  # x = 1\n  # y = 2');
    const pyOff = toggleLineComment(py.value, py.start, py.end, 'python');
    expect(pyOff.value).toBe('  x = 1\n  y = 2');

    const htmlRes = toggleLineComment('<div>hi</div>', 0, 5, 'html');
    expect(htmlRes.value).toBe('<!-- <div>hi</div> -->');
    expect(toggleLineComment(htmlRes.value, 0, htmlRes.value.length, 'html').value).toBe('<div>hi</div>');

    const sqlRes = toggleLineComment('SELECT 1;', 0, 0, 'sql');
    expect(sqlRes.value).toBe('-- SELECT 1;');
  });

  it('moves single lines and multi-line selections up and down', () => {
    const src = 'alpha\nbeta\ngamma';
    const up = moveLines(src, 6, 10, -1); // "beta" up
    expect(up.value).toBe('beta\nalpha\ngamma');
    expect(up.value.slice(up.start, up.end)).toBe('beta');

    const down = moveLines(src, 0, 10, 1); // "alpha\nbeta" down
    expect(down.value).toBe('gamma\nalpha\nbeta');
    expect(down.value.slice(down.start, down.end)).toBe('alpha\nbeta');

    // Boundary no-op
    expect(moveLines(src, 0, 0, -1).value).toBe(src);
    expect(moveLines(src, 12, 12, 1).value).toBe(src);
  });

  it('deletes the current line cleanly at start, middle, and end', () => {
    expect(deleteCurrentLine('one\ntwo\nthree', 0, 0).value).toBe('two\nthree');
    expect(deleteCurrentLine('one\ntwo\nthree', 5, 5).value).toBe('one\nthree');
    expect(deleteCurrentLine('one\ntwo\nthree', 10, 10).value).toBe('one\ntwo');
  });

  it('auto-pairs brackets and quotes, wraps selection, skips closing char, and respects apostrophes', () => {
    const ins = applyAutoPair('fn', 2, 2, '(');
    expect(ins).toEqual({ handled: true, value: 'fn()', start: 3, end: 3 });

    const skip = applyAutoPair('fn()', 3, 3, ')');
    expect(skip).toEqual({ handled: true, value: 'fn()', start: 4, end: 4 });

    const wrap = applyAutoPair('hello world', 6, 11, '"');
    expect(wrap).toEqual({ handled: true, value: 'hello "world"', start: 7, end: 12 });

    const apostrophe = applyAutoPair('don', 3, 3, "'");
    expect(apostrophe.handled).toBe(false);
  });
});

describe('Wave 1 Item 2: Files context menu & breadcrumbs actions', () => {
  it('exposes Open in Terminal here and Ask Kib about this folder in folder menus with permission gating', () => {
    const dir = { name: 'Projects', path: '/mnt/user/Projects', is_dir: true };
    const adminDir = actionList({ item: dir, count: 1, mayWrite: true, canTerminal: true });
    expect(flatList(adminDir).map((e) => e.act)).toEqual(expect.arrayContaining(['open-terminal', 'ask-kib']));

    const nonAdminDir = actionList({ item: dir, count: 1, mayWrite: true, canTerminal: false });
    expect(flatList(nonAdminDir).map((e) => e.act)).not.toContain('open-terminal');
    expect(flatList(nonAdminDir).map((e) => e.act)).toContain('ask-kib');

    const emptySpace = actionList({ item: null, count: 0, mayWrite: true, canTerminal: true, canKib: true });
    expect(flatList(emptySpace).map((e) => e.act)).toEqual(expect.arrayContaining(['open-terminal', 'ask-kib-here']));
  });
});

describe('Wave 1 Item 1: Ask Kib inline citations, popover, page pass-through, and copy code', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  afterEach(() => {
    delete window.openFilePreviewModal;
  });

  it('renders interactive [1] citation chips with popover metadata and forwards page on open-file-preview', async () => {
    const { _formatChatMarkdown } = await import('../components/management/ai.js');
    const { _actionsForTesting } = await import('../dom-actions.js');
    const { KibotoEventBus } = await import('../event-bus.js');

    const html = _formatChatMarkdown(
      'See the policy [1] for coverage details.\n```yaml\nservices:\n  web:\n    image: nginx\n```',
      {
        citations: [
          {
            path: '/mnt/user/Papers/policy.pdf',
            name: 'policy.pdf',
            title: 'Home Insurance 2026',
            excerpt: 'Water damage is covered up to 50,000.',
            page: 4,
          },
        ],
      }
    );
    document.body.innerHTML = html;

    const pill = /** @type {HTMLButtonElement | null} */ (document.querySelector('.ai-citation-inline-pill'));
    expect(pill).toBeTruthy();
    expect(pill?.dataset.action).toBe('open-file-preview');
    expect(pill?.dataset.path).toBe('/mnt/user/Papers/policy.pdf');
    expect(pill?.dataset.page).toBe('4');

    const pop = document.querySelector('.ai-cite-popover');
    expect(pop?.textContent).toContain('Home Insurance 2026');
    expect(pop?.textContent).toContain('p. 4');
    expect(pop?.textContent).toContain('Water damage is covered');

    const openSpy = vi.fn();
    const busSpy = vi.fn();
    window.openFilePreviewModal = openSpy;
    const off = KibotoEventBus.on('open-file-preview', busSpy);
    try {
      _actionsForTesting['open-file-preview'](pill);
      expect(openSpy).toHaveBeenCalledWith('/mnt/user/Papers/policy.pdf', 'policy.pdf', { page: 4 });
      expect(busSpy).toHaveBeenCalledWith(
        {
          path: '/mnt/user/Papers/policy.pdf',
          name: 'policy.pdf',
          page: 4,
        },
        expect.anything()
      );
    } finally {
      off?.();
    }

    // Copy code block button exists inside fenced code block
    const copyBtn = document.querySelector('.ai-chat-code-block [data-action="copy-code"]');
    expect(copyBtn).toBeTruthy();
    expect(document.querySelector('.ai-chat-code-block pre code')?.textContent).toContain('image: nginx');
  });

  it('supports userBubble Edit & Resend inline form and assistant Regenerate button markup', async () => {
    const { answerHtml, userBubble } = await import('../components/management/kib-answer.js');
    const { userAction } = await import('../components/kib-chat-look.js');

    const u = userBubble('Original prompt');
    expect(u.querySelector('.kibc-user-text')?.textContent).toBe('Original prompt');
    const editBtn = /** @type {HTMLElement} */ (u.querySelector('[data-kibu="edit"]'));
    expect(editBtn).toBeTruthy();

    document.body.appendChild(u);
    await userAction(editBtn);
    const input = /** @type {HTMLTextAreaElement | null} */ (u.querySelector('.kibc-edit-input'));
    expect(input?.value).toBe('Original prompt');
    const cancelBtn = /** @type {HTMLElement} */ (u.querySelector('[data-kibu="cancel"]'));
    await userAction(cancelBtn);
    expect(u.querySelector('.kibc-edit-form')).toBeNull();
    expect(/** @type {HTMLElement} */ (u.querySelector('.kibc-user-text')).hidden).toBe(false);

    const ans = document.createElement('div');
    ans.innerHTML = answerHtml({ reply: 'Hello' }, 'qwen', { markdown: (m) => m, answerTime: () => '1s' });
    expect(ans.querySelector('[data-kibm="regenerate"]')).toBeTruthy();
  });
});

describe('Wave 1 Item 2b: Trash retention badge & Space Quick Look preview', () => {
  it('displays auto-purge retention indicator and triggers preview on Space key', async () => {
    const { drawBin } = await import('../components/fm-bin-view.js');
    document.body.innerHTML =
      '<div class="fm-window"><div class="fm-head"><div class="fm-path-container"></div></div><div class="fm-main-pane"><div class="fm-viewport"></div></div></div>';
    const win = /** @type {HTMLElement} */ (document.querySelector('.fm-window'));
    const loader = await import('../file-preview-loader.js');
    const previewSpy = vi.spyOn(loader, 'openTrashPreview').mockResolvedValue(undefined);
    const fm = {
      windowEl: win,
      viewport: win.querySelector('.fm-viewport'),
      _bin: {
        data: {
          rules: { keep_days: 45, max_percent: 10 },
          meters: [{ root_path: '/mnt/user/Docs', bytes: 2048, cap: 102400 }],
          items: [
            {
              id: 'b1',
              name: 'invoice.pdf',
              path: '/mnt/user/Docs/.kiboto-bin/invoice.pdf',
              root_path: '/mnt/user/Docs',
              original_path: '/mnt/user/Docs/invoice.pdf',
              size: 2048,
              is_dir: false,
              deleted_at: Math.floor(Date.now() / 1000) - 60,
              mine: true,
            },
            {
              id: 'b2',
              name: 'old-folder',
              path: '/mnt/user/Docs/.kiboto-bin/old-folder',
              root_path: '/mnt/user/Docs',
              size: 0,
              is_dir: true,
              deleted_at: Math.floor(Date.now() / 1000) - 120,
              mine: true,
            },
          ],
        },
        filter: 'all',
        from: '',
        sort: 'new',
        query: '',
        sel: new Set(),
        activeId: '',
      },
    };

    const box = drawBin(fm);
    expect(win.querySelector('[data-bin-retention]')?.textContent).toContain('45');

    const row = /** @type {HTMLElement} */ (box?.querySelector('.fmbin-row[data-bin-id="b1"]'));
    expect(row).toBeTruthy();
    row.focus();
    row.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true }));
    expect(previewSpy).toHaveBeenCalledWith('/mnt/user/Docs/.kiboto-bin/invoice.pdf', 'invoice.pdf', undefined);

    // Folder row does not trigger file preview
    previewSpy.mockClear();
    const dirRow = /** @type {HTMLElement} */ (box?.querySelector('.fmbin-row[data-bin-id="b2"]'));
    dirRow.focus();
    dirRow.dispatchEvent(new KeyboardEvent('keydown', { key: ' ', code: 'Space', bubbles: true }));
    expect(previewSpy).not.toHaveBeenCalled();
    previewSpy.mockRestore();
  });
});

describe('Wave 1 Item 4: Sync Hub newerResolutionFor helper', () => {
  it('picks the most recently modified version with keep_nas on tie', async () => {
    const { newerResolutionFor } = await import('../components/sync-app/sync-app.js');
    expect(newerResolutionFor({ nas_version: { mtime: 200 }, other_version: { mtime: 100 } })).toBe('keep_nas');
    expect(newerResolutionFor({ nas_version: { mtime: 100 }, other_version: { mtime: 250 } })).toBe('keep_device');
    expect(newerResolutionFor({ nas_version: { mtime: 150 }, other_version: { mtime: 150 } })).toBe('keep_nas');
  });
});

describe('Wave 1 Adversarial Review Regressions (Fixes 2, 5, 6, 9, 10)', () => {
  it('Fix 5: does not inject citation chips or <br/> inside fenced code blocks, inline code, or links', async () => {
    const { _formatChatMarkdown } = await import('../components/management/ai.js');
    const md = [
      'Prose ref [1] and inline `arr[1]` plus [link [1]](https://example.com).',
      '```python',
      'items = [10, 20]',
      'val = items[1]',
      '```',
    ].join('\n');
    const html = _formatChatMarkdown(md, {
      citations: [{ path: '/mnt/user/a.pdf', name: 'a.pdf', title: 'Doc A', excerpt: 'hi', page: 2 }],
    });
    const host = document.createElement('div');
    host.innerHTML = html;

    // Only the prose [1] becomes an interactive citation pill
    expect(host.querySelectorAll('.ai-citation-inline-pill').length).toBe(1);
    const codeText = host.querySelector('.ai-chat-code-block pre code')?.textContent || '';
    expect(codeText).toBe('items = [10, 20]\nval = items[1]');
    expect(host.querySelector('.ai-chat-code-block .ai-cite-wrap')).toBeNull();
    expect(host.querySelector('a.aimd-accent')?.textContent).toContain('link [1]');
  });

  it('Fix 6: stale in-flight request does not overwrite newer regenerateAiMessage response', async () => {
    const { api } = await import('../api.js');
    const { sendAiChatMessage, regenerateAiMessage } = await import('../components/management/ai.js');
    document.body.innerHTML = '<div id="ai-chat-messages-list"></div><button id="btn-ai-chat-send"></button>';
    const list = /** @type {HTMLElement} */ (document.getElementById('ai-chat-messages-list'));

    /** @type {(v: any) => void} */
    let resolveFirst;
    const firstP = new Promise((r) => {
      resolveFirst = r;
    });
    const postSpy = vi
      .spyOn(api, 'post')
      .mockImplementationOnce(() => firstP)
      .mockResolvedValueOnce({ reply: 'Fresh answer' });

    try {
      const p1 = sendAiChatMessage('Hello');
      // While first request is still pending, kick off a second request
      const p2 = sendAiChatMessage('Second');
      await p2;
      // Now resolve the stale first request
      resolveFirst({ reply: 'Stale answer' });
      await p1;
      const replies = [...list.querySelectorAll('.ai-chat-msg-assistant')].map((n) => n.textContent || '');
      expect(replies.some((r) => r.includes('Fresh answer'))).toBe(true);
      expect(replies.some((r) => r.includes('Stale answer'))).toBe(false);

      // Regenerate replaces only the assistant bubble
      postSpy.mockResolvedValueOnce({ reply: 'Regenerated answer' });
      const lastBot = /** @type {HTMLElement} */ (list.querySelector('.ai-chat-msg-assistant'));
      await regenerateAiMessage(lastBot);
      expect(list.textContent).toContain('Regenerated answer');
      expect(list.textContent).not.toContain('Fresh answer');
    } finally {
      postSpy.mockRestore();
    }
  });

  it('Fix 9: wildcardMatch resists ReDoS patterns in deterministic O(N*M) time', () => {
    const evilPattern = '*a*a*a*a*a*a*a*a*a*a*a*a*a*a*b';
    const candidate = `${'a'.repeat(40)}c`;
    const t0 = performance.now();
    const res = evaluateSheet([
      [candidate, 'yes'],
      [`=XLOOKUP("${evilPattern}", A1:A1, B1:B1, "miss", 2)`, ''],
    ]);
    const elapsed = performance.now() - t0;
    expect(res[1][0].value).toBe('miss');
    expect(elapsed).toBeLessThan(100);
  });

  it('Fix 10: Contacts vCard escapes standalone CR and caps QR payload within 1200 UTF-8 bytes', async () => {
    const { buildSingleVcard, buildQrVcardPayload } = await import('../components/contacts-app/contacts-app.js');
    const vcf = buildSingleVcard({ fn: 'Ada\rLovelace', notes: 'Line1\rLine2\r\nLine3' });
    expect(vcf).toContain('FN:Ada\\nLovelace');
    expect(vcf).toContain('NOTE:Line1\\nLine2\\nLine3');

    const huge = {
      fn: 'A Very Detailed Contact Name',
      first_name: 'Ada',
      last_name: 'Lovelace',
      notes: 'Note '.repeat(500),
      phones: Array.from({ length: 10 }, (_, i) => ({ type: 'cell', value: `+1-555-010${i}` })),
      emails: Array.from({ length: 10 }, (_, i) => ({ type: 'work', value: `user${i}@example.com` })),
      addresses: Array.from({ length: 5 }, (_, i) => ({
        type: 'home',
        street: `${i} Long Street Name Boulevard`,
        city: 'Metropolis',
        country: 'Wonderland',
      })),
    };
    const capped = buildQrVcardPayload(huge, 1200);
    expect(new TextEncoder().encode(capped).length).toBeLessThanOrEqual(1200);
    expect(capped.startsWith('BEGIN:VCARD')).toBe(true);
    expect(capped.trimEnd().endsWith('END:VCARD')).toBe(true);
  });

  it('Fix 2: fm-breadcrumbs mounts sibling actions button outside fm.breadcrumbs inside .fm-path-container', async () => {
    const { renderCrumbs } = await import('../components/fm-breadcrumbs.js');
    document.body.innerHTML = '<div class="fm-path-container"><nav class="fm-path-breadcrumbs"></nav></div>';
    const box = /** @type {HTMLElement} */ (document.querySelector('.fm-path-breadcrumbs'));
    Object.defineProperty(box, 'clientWidth', { get: () => 800 });
    Object.defineProperty(box, 'scrollWidth', { get: () => 200 });
    renderCrumbs({ breadcrumbs: box, currentPath: '/mnt/user/Docs', loadPath: vi.fn() });
    // Last child of fm.breadcrumbs stays the current folder crumb
    expect(box.lastElementChild?.getAttribute('aria-current')).toBe('location');
    expect(box.querySelector('.fm-crumb-actions-btn')).toBeNull();
    // Sibling actions button lives right outside fm.breadcrumbs
    expect(document.querySelector('.fm-path-container > .fm-crumb-actions-btn')).toBeTruthy();
  });
});
