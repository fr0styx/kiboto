// The Settings sweep of 18 Nov: the Appearance slider scales, the desktop preview label, the UPS state
// and the "in use" badges were English in every language.
import { describe, it, expect, afterEach } from 'vitest';
import fs from 'fs';
import path from 'path';
import { upsStateWord } from '../components/management/ups.js';
import { loadTexts, setLanguage } from '../i18n.js';
await loadTexts('settings'); // the window's words, as its first module loads them (langsplit-a)

const MW = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');

describe('Settings sweep words (18 Nov)', () => {
  afterEach(async () => {
    await setLanguage('en');
  });

  it('the preview label and the UPS policy carry their keys', () => {
    // the slider scales went with the Look board (setcv-c): each slider says its own value
    for (const k of ['mgmt.preview_title', 'upx.policy_on']) {
      expect(MW).toContain(`data-i18n="${k}"`);
    }
    expect(MW).not.toMatch(/High Sheer|Ultra-Deep|16:9 PREVIEW|>ACTIVE<|>ONLINE</);
  });

  it('the UPS state in words, in the reader\x27s language', async () => {
    expect(upsStateWord({ available: true, on_battery: false, status: 'ONLINE' })).toBe('On mains power');
    expect(upsStateWord({ available: true, on_battery: true })).toBe('On battery');
    expect(upsStateWord({ available: false })).toBe('Offline');
    expect(upsStateWord(null)).toBe('Offline');
    expect(upsStateWord({ available: true }, true)).toBe('Permission required');
    await setLanguage('de');
    expect(upsStateWord({ available: true, on_battery: true })).toBe('Im Akkubetrieb');
  });
});
