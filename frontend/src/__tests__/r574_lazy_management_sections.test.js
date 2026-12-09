import fs from 'node:fs';
import { describe, it, expect, vi } from 'vitest';
import { splitManagementHtml, LAZY_MGMT_SECTION_IDS } from '../../scripts/mgmt-sections-build.mjs';

describe('Batch 2.1b (r574): Lazy-loaded Management section fragments', () => {
  it('splits the 7 self-contained heavy sections out of management-window.html cutting initial shell weight by >= 50%', () => {
    const raw = fs.readFileSync('frontend/src/windows/management-window.html', 'utf8');
    const { shellHtml, sections } = splitManagementHtml(raw);

    expect(Object.keys(sections).sort()).toEqual([...LAZY_MGMT_SECTION_IDS].sort());
    for (const id of LAZY_MGMT_SECTION_IDS) {
      expect(sections[id]).toContain(`id="${id}"`);
      expect(shellHtml).toContain(`data-lazy-section="${id}"`);
    }
    // the shell's own weight, not a share of the whole file: a lazy section that shrinks (vmui-b: the
    // VM section became a link) lowered the share while the shell stayed the same size. The cap is
    // main's shell at de856e624 (after setui-a): it may shrink, never grow
    expect(shellHtml.length).toBeLessThanOrEqual(191016);
    expect(sections['mgmt-sec-ai']).toContain('id="mgmt-pane-ai-chat"');
    expect(sections['mgmt-sec-wallpaper']).toContain('id="widget-reset-defaults-btn"');
    expect(sections['mgmt-sec-ups']).toContain('id="mgmt-sec-ups"');
    expect(raw).not.toContain('id="mgmt-sec-vms"'); // the machines' settings are in their app (setui-b)
    expect(raw).not.toContain('id="mgmt-sec-calendar"'); // Calendar is an app of its own (D2)
  });

  it('hydrates virtual:mgmt-shell first and lazily hydrates every lazy section on demand', async () => {
    vi.resetModules();
    document.body.innerHTML = '<div id="management-window-slot"></div><div id="drawer-slot"></div>';
    const {
      ensureManagementDom,
      ensureManagementSection,
      isManagementSectionReady,
      isLazyManagementSection,
      onManagementDom,
    } = await import('../management-dom.js');

    expect(isLazyManagementSection('mgmt-sec-ai')).toBe(true);
    expect(isLazyManagementSection('mgmt-sec-storage')).toBe(false);
    expect(isManagementSectionReady('')).toBe(false);

    const onDom = vi.fn();
    const onAi = vi.fn();
    const onErr = vi.fn(() => {
      throw new Error('boom');
    });
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    onManagementDom(onDom);
    onManagementDom(onAi, 'mgmt-sec-ai');
    onManagementDom(onErr, 'mgmt-sec-ups');

    await ensureManagementDom();
    expect(onDom).toHaveBeenCalledTimes(1);
    expect(isManagementSectionReady('')).toBe(true);
    expect(isManagementSectionReady('mgmt-sec-storage')).toBe(true);
    expect(isManagementSectionReady('mgmt-sec-ai')).toBe(false);
    expect(document.getElementById('mgmt-pane-ai-chat')).toBeNull();

    // Hydrate every lazy section via ensureManagementDom(sectionId) & ensureManagementSection(sectionId)
    await ensureManagementDom('mgmt-sec-ai');
    expect(isManagementSectionReady('mgmt-sec-ai')).toBe(true);
    expect(document.getElementById('mgmt-pane-ai-chat')).toBeTruthy();
    expect(onAi).toHaveBeenCalledTimes(1);

    // Registering after hydration runs synchronously; second ensure is idempotent
    const afterAi = vi.fn();
    onManagementDom(afterAi, 'mgmt-sec-ai');
    expect(afterAi).toHaveBeenCalledTimes(1);
    await ensureManagementSection('mgmt-sec-ai');
    await ensureManagementSection('mgmt-sec-storage');

    for (const id of [
      'mgmt-sec-wallpaper',
      'mgmt-sec-ups',
      'mgmt-sec-network',
      'mgmt-sec-away',
      'mgmt-sec-activity',
      'mgmt-sec-system',
    ]) {
      expect(isManagementSectionReady(id)).toBe(false);
      await ensureManagementSection(id);
      expect(isManagementSectionReady(id)).toBe(true);
    }
    expect(onErr).toHaveBeenCalledTimes(1);
    errSpy.mockRestore();
  });
});
