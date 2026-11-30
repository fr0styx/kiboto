import { describe, it, expect, beforeEach, vi } from 'vitest';
import { fitList, initEvents, MIN_LIST } from '../components/events.js';
import { KibotoEventBus } from '../event-bus.js';
import { state } from '../state.js';

function rect(top, height = 0) {
  return () => ({ top, bottom: top + height, left: 0, right: 0, width: 0, height, x: 0, y: top });
}

function layout({ boxTop, boxHeight, listTop, scrollTop = 0 }) {
  document.body.innerHTML = `<div id="box" style="overflow-y:auto"><div id="events-list"></div></div>`;
  const box = document.getElementById('box');
  const list = document.getElementById('events-list');
  Object.defineProperty(box, 'clientHeight', { configurable: true, value: boxHeight });
  Object.defineProperty(box, 'scrollTop', { configurable: true, value: scrollTop });
  Object.defineProperty(list, 'offsetParent', { configurable: true, value: box });
  box.getBoundingClientRect = rect(boxTop, boxHeight);
  list.getBoundingClientRect = rect(listTop);
  return list;
}

describe('the history list fills the window', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('reaches down to the bottom of the window it scrolls in', () => {
    const list = layout({ boxTop: 60, boxHeight: 1000, listTop: 300 });
    fitList(list);
    expect(list.style.maxHeight).toBe(`${1000 - 240 - 16}px`);
  });

  it('counts what is scrolled away above it', () => {
    const list = layout({ boxTop: 60, boxHeight: 1000, listTop: 100, scrollTop: 200 });
    fitList(list);
    expect(list.style.maxHeight).toBe(`${1000 - 240 - 16}px`);
  });

  it('keeps a usable height in a short window', () => {
    const list = layout({ boxTop: 0, boxHeight: 300, listTop: 250 });
    fitList(list);
    expect(list.style.maxHeight).toBe(`${MIN_LIST}px`);
  });

  it('leaves a hidden list alone', () => {
    const list = layout({ boxTop: 0, boxHeight: 900, listTop: 100 });
    Object.defineProperty(list, 'offsetParent', { configurable: true, value: null });
    fitList(list);
    expect(list.style.maxHeight).toBe('');
  });
});

describe('the history draws when the Activity section arrives', () => {
  it('shows the entries the page already has, without waiting for the stream', () => {
    vi.stubGlobal('requestAnimationFrame', (fn) => fn());
    state.latestStats = {
      events: [{ id: 1, ts: Date.now() / 1000, title: 'Backup done', message: 'All good', level: 'info' }],
    };
    document.body.innerHTML = '';
    initEvents(); // the section is not there yet
    document.body.innerHTML = '<div id="events-list"></div>';
    KibotoEventBus.emit('dom:management-section-ready', { id: 'mgmt-sec-activity' });
    expect(document.querySelectorAll('#events-list .history-entry').length).toBe(1);
    vi.unstubAllGlobals();
  });
});
