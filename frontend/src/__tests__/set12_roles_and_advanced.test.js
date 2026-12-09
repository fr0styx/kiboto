// SET-12: the hiding reasons (the person's rights, an empty group) no longer undo each other; the
// Overview's cards follow the rights; a heading with nothing under it goes. The Advanced switch, once
// a reason of its own, is gone (setui-a).
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
const { EMPTY_GROUP, NO_ACCESS, mark, tidyHeadings } = await import('../hide-marks.js');
const { CARD_ROUTES, hideUnusable, routeOf } = await import('../route-access.js');

const PAGE = `
  <nav class="mgmt-sidebar-nav">
    <button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view" id="e-overview"></button>
    <div class="mgmt-sidebar-category" id="cat-apps">Apps & AI</div>
    <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-docker" data-route="apps"></button>
    <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-vms" data-route="vms"></button>
    <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-ai" data-route="ai"></button>
    <div class="mgmt-sidebar-category" id="cat-system">System</div>
    <button class="mgmt-sidebar-item active" data-mgmt-target="mgmt-sec-network" data-route="network"></button>
    <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-wallpaper"></button>
  </nav>
  <div id="management-hub-view">
    <div class="mgmt-app-card" data-mgmt-target="mgmt-sec-storage"></div>
    <div class="mgmt-app-card" data-mgmt-target="mgmt-sec-docker"></div>
    <div class="mgmt-app-card" data-mgmt-target="mgmt-sec-vms"></div>
    <div class="mgmt-app-card" data-mgmt-target="mgmt-sec-wallpaper"></div>
  </div>`;
const family = { scopes: ['files:read'] };
const owner = { scopes: ['*'] };
const item = (target) => document.querySelector(`.mgmt-sidebar-item[data-mgmt-target="${target}"]`);
const card = (target) => document.querySelector(`.mgmt-app-card[data-mgmt-target="${target}"]`);

describe('rights and the other hiding reasons', () => {
  beforeEach(() => {
    document.body.innerHTML = PAGE;
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('another person in the same browser sees what their own rights allow', () => {
    hideUnusable(document, family);
    expect(item('mgmt-sec-vms').hidden).toBe(true);
    expect(item('mgmt-sec-network').hidden).toBe(true);
    expect(card('mgmt-sec-vms').hidden).toBe(true);
    hideUnusable(document, owner); // the same browser, another person
    expect(item('mgmt-sec-vms').hidden).toBe(false);
    expect(card('mgmt-sec-vms').hidden).toBe(false); // no switch hides the Overview's cards any more
    expect(item('mgmt-sec-docker').hidden).toBe(false);
  });

  it('the Overview cards follow the rights, and a heading with nothing under it goes', () => {
    hideUnusable(document, family);
    expect(card('mgmt-sec-storage').hidden).toBe(true); // it led to a page the sidebar hides
    expect(card('mgmt-sec-docker').hidden).toBe(true);
    expect(card('mgmt-sec-wallpaper').hidden).toBe(false);
    expect(document.getElementById('cat-apps').hidden).toBe(true); // "Apps & AI" stood over nothing
    expect(document.getElementById('cat-system').hidden).toBe(false);
    hideUnusable(document, owner);
    expect(document.getElementById('cat-apps').hidden).toBe(false);
    expect(routeOf(card('mgmt-sec-storage'))).toBe('storage');
    expect(routeOf(card('mgmt-sec-wallpaper'))).toBe('');
    expect(Object.keys(CARD_ROUTES)).toHaveLength(8);
  });

  it('what other code hid stays hidden', () => {
    const el = document.createElement('div');
    el.hidden = true;
    mark(el, NO_ACCESS, true);
    expect(el.hasAttribute(NO_ACCESS)).toBe(false);
    mark(el, NO_ACCESS, false);
    expect(el.hidden).toBe(true);
    mark(null, NO_ACCESS, true);
    const two = document.createElement('div');
    mark(two, NO_ACCESS, true);
    mark(two, EMPTY_GROUP, true);
    mark(two, EMPTY_GROUP, false);
    expect(two.hidden).toBe(true);
    mark(two, NO_ACCESS, false);
    expect(two.hidden).toBe(false);
    tidyHeadings(document);
  });
});
