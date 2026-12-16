import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { state } from '../state.js';
import { exportThemeBundle, importThemeBundle } from '../components/settings.js';
import * as toastModule from '../toast.js';
import { OLD_THEME_FORMAT } from '../legacy-names.js';

const file = (obj) => new Blob([JSON.stringify(obj)], { type: 'application/json' });

describe('Theme files after the Kiboto rebrand', () => {
  beforeEach(() => {
    localStorage.clear();
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:theme');
    globalThis.URL.revokeObjectURL = vi.fn();
  });
  afterEach(() => vi.restoreAllMocks());

  it('exports a .kiboto-theme.json named after the theme (lagoon when none is set)', () => {
    const names = [];
    const real = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation((tag) => {
      const el = real(tag);
      if (tag === 'a') el.click = () => names.push(el.download);
      return el;
    });
    state.desktopTheme = '';
    exportThemeBundle();
    expect(names[0]).toMatch(/^kiboto-theme-lagoon-[0-9a-z]+\.kiboto-theme\.json$/);
  });

  it('imports new and old theme files and refuses anything else', async () => {
    // wait for each file to be read (a toast or the confirm), not for a time: a busy machine reads late
    const toast = vi.spyOn(toastModule, 'showToast').mockImplementation(() => {});
    const confirm = vi.spyOn(toastModule, 'showDangerConfirm').mockImplementation(() => {});
    importThemeBundle(file({ not_a_theme: 1 }));
    importThemeBundle(new Blob(['null'], { type: 'application/json' }));
    await vi.waitFor(() => expect(toast).toHaveBeenCalledTimes(2));
    expect(toast.mock.calls.every(([msg]) => String(msg).includes('.kiboto-theme.json'))).toBe(true);
    expect(confirm).not.toHaveBeenCalled();
    toast.mockClear();
    importThemeBundle(file({ format: 'kiboto-theme', theme: 'emerald' }));
    importThemeBundle(file({ format: OLD_THEME_FORMAT, theme: 'amber' })); // saved before the rebrand
    importThemeBundle(file({ format: 'kiboto-theme' }));
    await vi.waitFor(() => expect(confirm).toHaveBeenCalledTimes(3));
    expect(toast).not.toHaveBeenCalled();
  });
});
