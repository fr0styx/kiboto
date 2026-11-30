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

  it('on a phone, measures against the content pane, not the section that is as tall as its content', () => {
    document.body.innerHTML = `<div class="mgmt-content-pane" id="pane" style="overflow-y:auto">
      <div id="sec" style="overflow-y:auto"><div id="events-list"></div></div></div>
      <nav id="phone-tabs"></nav>`;
    const pane = document.getElementById('pane');
    const sec = document.getElementById('sec');
    const list = document.getElementById('events-list');
    const tabs = document.getElementById('phone-tabs');
    Object.defineProperty(pane, 'clientHeight', { configurable: true, value: 767 });
    Object.defineProperty(pane, 'scrollTop', { configurable: true, value: 0 });
    Object.defineProperty(sec, 'clientHeight', { configurable: true, value: 515 });
    Object.defineProperty(list, 'offsetParent', { configurable: true, value: sec });
    Object.defineProperty(tabs, 'offsetParent', { configurable: true, value: document.body });
    pane.getBoundingClientRect = rect(91, 767);
    sec.getBoundingClientRect = rect(91, 515);
    list.getBoundingClientRect = rect(366);
    tabs.getBoundingClientRect = rect(854, 61);
    fitList(list);
    // to the pane's foot (858), less the 4px under the tabs and the gap: 767 - 275 - 16 - 4
    expect(list.style.maxHeight).toBe(`${767 - (366 - 91) - 16 - 4}px`);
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
