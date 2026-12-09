/** SET-25 Apps 4: the detail dialog shows Overview, Folders and Log to everyone; the rest with Docker details. */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { markDetailTabs, EVERYDAY_TABS } from '../components/container-modal.js';

const TABS = ['overview', 'ports', 'mounts', 'env', 'compose', 'logs', 'terminal', 'edit'];
const strip = () => {
  document.body.innerHTML = `<div class="ci-nav-tabs">${TABS.map((t) => `<button class="ci-tab-btn" data-tab="${t}"></button>`).join('')}</div>`;
  return document.body;
};
const shown = () => [...document.querySelectorAll('.ci-tab-btn')].filter((b) => !b.hidden).map((b) => b.dataset.tab);

describe('detail tabs by Docker details (SET-25)', () => {
  it('the household view has the three everyday tabs', () => {
    markDetailTabs(strip(), false);
    expect(shown()).toEqual(['overview', 'mounts', 'logs']);
    expect(EVERYDAY_TABS).toEqual(['overview', 'mounts', 'logs']);
  });

  it('Docker details shows all eight', () => {
    const root = strip();
    markDetailTabs(root, false);
    markDetailTabs(root, true);
    expect(shown()).toEqual(TABS);
  });

  it('a tab asked for by name stays, so "Change settings" still opens Edit', () => {
    markDetailTabs(strip(), false, 'edit');
    expect(shown()).toEqual(['overview', 'mounts', 'logs', 'edit']);
  });

  it('on a phone Discover is a tab at the top, before any button row (appui-a), and the tab strip wraps on a desktop', () => {
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/containers-lazy.css'), 'utf8');
    expect(css).not.toContain('#btn-cw-catalog'); // the "Get apps" button is gone: Discover is a tab
    const store = fs.readFileSync(path.resolve(__dirname, '../styles/apps-store-lazy.css'), 'utf8');
    expect(store).toMatch(/@media \(max-width: 600px\) \{[^]*\.aps-tab \{ flex: 1 1 0; min-height: 44px;/);
    expect(css).toMatch(/\.ci-nav-tabs \{ flex-wrap: wrap; \}/);
  });

  it('on a phone an app is a card of two lines, in both views', () => {
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/containers-lazy.css'), 'utf8');
    for (const cell of ['docker-name-cell', 'docker-status-cell', 'docker-open-cell']) {
      expect(css).toContain(`#containers-manager-window .docker-table tbody td.${cell} { grid-area:`);
    }
    // the actions cell steps aside: its buttons take their places in the card themselves
    expect(css).toContain('#containers-manager-window .docker-table tbody td.docker-actions-cell,\n');
    expect(css).toContain('.docker-actions-btn-group > .cw-more-btn { grid-area:');
  });
});
