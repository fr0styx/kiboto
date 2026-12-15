/** Photo settings is a solid page inside the Photos window: under the title bar (its buttons stay in
 *  reach), the whole app area (the boards PhotosSettings and PhotosSettingsPhone). Solid, because a blur
 *  inside the see-through window shows the photos through its text. Narrow, it is the phone's page. */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const css = fs.readFileSync(path.resolve(__dirname, '..', 'styles', 'photos-app-lazy.css'), 'utf8');
const js = fs.readFileSync(path.resolve(__dirname, '..', 'components', 'photos-app', 'settings.js'), 'utf8');
const rule = (css.match(/\.pa-settings \{[^}]*\}/) || [''])[0];

describe('Photo settings panel', () => {
  it('has a solid background, not the see-through surface alone', () => {
    expect(rule).toMatch(/background: linear-gradient\(var\(--kb-surface\), var\(--kb-surface\)\), var\(--card\);/);
    expect(rule).not.toMatch(/background: var\(--kb-surface\);/);
    expect(rule).not.toContain('backdrop-filter');
    expect(rule).not.toContain('!important');
  });

  it('fills the app area and sits inside it, under the title bar', () => {
    expect(rule).toMatch(/inset: 0/);
    expect(rule).toMatch(/container-type: inline-size/);
    expect(css).toMatch(/\.pa-layout \{ position: relative;/);
    expect(js).toContain("win.querySelector('.pa-layout') || win");
  });

  it('is the phone page when narrow: one part at a time, 44 px switch, 52 px rows', () => {
    const phone = css.split('@container (max-width: 560px)').slice(1).join('');
    expect(phone).toMatch(/\.pa-set-part:not\(\.is-on\) \{ display: none; \}/);
    expect(phone).toMatch(/\.pa-set-switch \.pa-seg-btn \{[^}]*min-height: 44px/);
    expect(phone).toMatch(/\.pa-set-row \{ min-height: 52px;/);
  });
});
