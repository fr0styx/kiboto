import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { APPS, APP_VIEWS } from '../app-registry.js';

const read = (name) => readFileSync(path.resolve(__dirname, '..', name), 'utf8');
const css = read('styles/clear-icons-lazy.css');
function strip(name, size) {
  const source = read('icons/clear-' + name + '.svg');
  const doc = new DOMParser().parseFromString(source, 'image/svg+xml');
  expect(doc.querySelector('parsererror')).toBeNull();
  const rows = [...doc.documentElement.children];
  expect(doc.documentElement.getAttribute('viewBox')).toBe('0 0 ' + size + ' ' + size * rows.length);
  const ids = [...doc.querySelectorAll('[id]')].map((node) => node.id);
  expect(new Set(ids).size).toBe(ids.length);
  for (const [, id] of source.matchAll(/url\(#([^)]+)\)/g)) expect(ids).toContain(id);
  expect(doc.querySelector('image, script, foreignObject, [href]')).toBeNull();
  return rows.map((row, index) => {
    expect(row.getAttribute('transform')).toBe('translate(0 ' + index * size + ')');
    expect(row.children.length).toBeGreaterThan(0);
    return row.id;
  });
}

describe('Clear launcher icons', () => {
  it('keeps the small monochrome marks and large tiles aligned, including their local cutouts', () => {
    const ids = strip('tiles', 48);
    expect(strip('marks', 32)).toEqual(ids);
    expect(css).toContain('100% ' + ids.length * 100 + '%');
    expect(css).toContain('/ ' + (ids.length - 1) + ')');
  });

  it('selects the correct row in every launcher and leaves custom shortcuts and hardware alone', () => {
    const ids = strip('tiles', 48);
    const style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);
    try {
      const media = style.sheet.cssRules[0];
      expect(media.conditionText).toContain('forced-colors: none');
      const rules = [...media.cssRules].filter((rule) => rule.style?.getPropertyValue('--clear-row'));
      const row = (el) =>
        rules
          .filter((r) => el.matches(r.selectorText))
          .map((r) => ids[Number(r.style.getPropertyValue('--clear-row'))]);
      const body = document.createElement('body');
      const el = document.createElement('button');
      body.appendChild(el);
      body.className = 'kb-collection';
      for (const app of APPS) {
        el.className = 'phone-pin-tile';
        el.dataset.appId = app.id;
        expect(row(el)).toEqual([app.id]);
        if (app.windowId) {
          el.className = 'dock-item';
          el.dataset.windowId = app.windowId;
          expect(row(el)).toEqual([app.id]);
        }
        el.className = 'chassis-hero-box';
        el.id = 'start-' + app.id + '-desktop-icon';
        expect(row(el)).toEqual([app.id]);
        if (app.desktopIconId) {
          el.id = app.desktopIconId;
          expect(row(el)).toEqual(app.id === 'management' ? [] : [app.id]);
        }
        el.removeAttribute('id');
      }
      for (const className of ['kb-start-tile', 'phone-all-open']) {
        el.className = className;
        for (const { id } of [...APPS, ...APP_VIEWS]) {
          el.dataset.key = id;
          expect(row(el)).toEqual([{ bin: 'recycle', links: 'home' }[id] || id]);
        }
        for (const key of ['docker:photos', 'vm:fm', 'lxc:vm', 'sp:storage']) {
          el.dataset.key = key;
          expect(row(el)).toEqual([]);
        }
      }
      el.className = 'phone-tab';
      for (const [tab, id] of Object.entries({
        home: 'home',
        files: 'fm',
        all: 'containers',
        kib: 'kib',
        settings: 'management',
      })) {
        el.dataset.phoneTab = tab;
        expect(row(el)).toEqual([id]);
      }
      el.className = 'dock-item-start';
      expect(row(el)).toEqual(['start']);
      el.className = 'dock-notif-btn';
      expect(row(el)).toEqual(['notif']);
      el.className = 'chassis-hero-box';
      el.id = 'settings-desktop-icon';
      expect(row(el)).toEqual(['security-hub']);
      el.id = 'hardware-desktop-icon';
      expect(row(el)).toEqual([]);
      el.className = 'kb-start-tile';
      el.dataset.key = 'fm';
      for (const state of ['', 'kb-collection lcd-direct']) {
        body.className = state;
        expect(row(el)).toEqual([]);
      }
    } finally {
      style.remove();
    }
  });
});
