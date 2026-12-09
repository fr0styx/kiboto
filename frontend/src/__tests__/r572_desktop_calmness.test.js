// The desktop's technical icons and top-bar readings (r572) were hidden behind "Show advanced tools".
// The switch is gone (setui-a): each now follows the person's rights, as the route it opens checks.
import fs from 'node:fs';
import { describe, it, expect } from 'vitest';
import { hideUnusable } from '../route-access.js';

const html = fs.readFileSync('frontend/index.html', 'utf8');
const tag = (id) => html.match(new RegExp(`<[^>]*id="${id}"[^>]*>`))?.[0] || '';

describe('the desktop with no Advanced switch (setui-a)', () => {
  it('no icon or pill carries the old Advanced marks', () => {
    expect(html).not.toContain('data-advanced-only');
    expect(html).not.toContain('data-advanced-section');
  });

  it('App Center, Drive health, VMs and the AI pill follow the rights of their place', () => {
    const want = {
      'containers-desktop-icon': 'apps',
      'dh-desktop-icon': 'drives',
      'topbar-ai-accel-pill': 'ai',
      'vm-desktop-icon': 'vms',
    };
    for (const [id, route] of Object.entries(want)) expect(tag(id), id).toContain(`data-route="${route}"`);
    expect(tag('hw-drawer-btn')).not.toContain('data-advanced-only');
  });

  it('a kid sees none of them; the owner sees all', () => {
    document.body.innerHTML = `<div id="containers-desktop-icon" data-route="apps"></div>
      <div id="dh-desktop-icon" data-route="drives"></div>
      <div id="topbar-ai-accel-pill" data-route="ai"></div><div id="fm-desktop-icon"></div>`;
    hideUnusable(document, { username: 'den', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] });
    const shown = () => [...document.querySelectorAll('div')].filter((d) => !d.hidden).map((d) => d.id);
    expect(shown()).toEqual(['fm-desktop-icon']);
    hideUnusable(document, { username: 'sam', role_id: 'superadmin', scopes: ['*'] });
    expect(shown().length).toBe(4);
  });
});
