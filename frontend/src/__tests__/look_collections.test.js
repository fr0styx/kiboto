import { it, expect, vi, beforeEach, afterEach } from 'vitest';
import { state } from '../state.js';
import { loadLook, DEFAULT_LOOK, storeLook, THEMES, _resetForTests } from '../look.js';
import { KibotoEventBus } from '../event-bus.js';
import { showActionToast } from '../toast.js';
import { collections, collectionPicture } from '../components/look-collections.js';
import { initDesktopThemeControls, chooseTheme, updateLook } from '../components/settings.js';
import { chooseWallpaper } from '../components/wallpaper-pane.js';
import { followWallpaper } from '../components/wallpaper-accent.js';
import { readChoice, storeChoice, applyWallpaperReadability } from '../components/wallpapers.js';
import { presetWallpaperUrl } from '../components/wallpaper-presets.js';
import { initKibBuddy } from '../components/kib-buddy.js';
import { currentKibLookPrefs } from '../components/kib-look-card.js';
import { KIB_STYLES } from '../components/kib-buddy-skins.js';

vi.mock('../api.js', () => ({ api: { put: vi.fn(async () => ({})), get: vi.fn(async () => ({})) } }));
vi.mock('../toast.js', async (original) => ({ ...(await original()), showActionToast: vi.fn(), showToast: vi.fn() }));

const byId = (id) => document.getElementById(id);
const radio = (id) => document.querySelector('[data-theme-id="' + id + '"]');
const undo = () => showActionToast.mock.calls.at(-1)[2]();
beforeEach(() => {
  localStorage.clear();
  state.isLcdDirect = false;
  state.desktopTheme = 'lagoon';
  document.body.className = '';
  document.body.innerHTML = `
    <div id="desktop-wallpaper"></div>
    <div id="mgmt-pane-theme">
      <input type="checkbox" id="look-keep-picture">
      <button id="look-picture-only"></button>
      <div id="look-collections"></div>
      <button class="desktop-theme-preset" data-theme-id="lagoon"></button>
    </div>
    <div id="mgmt-pane-wallpaper"><button class="wallpaper-cat-pill active"></button></div>`;
  storeLook(DEFAULT_LOOK);
  initDesktopThemeControls();
});
afterEach(() => {
  _resetForTests();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
  localStorage.clear();
  document.body.innerHTML = '';
});
it('every complete look has one available radio, full wallpaper and Kib finish', () => {
  initDesktopThemeControls();
  expect(THEMES).toHaveLength(22);
  expect(byId('look-collections').childElementCount).toBe(13);
  for (const { id, skin, mode } of collections) {
    expect(KIB_STYLES.some((item) => item.id === skin)).toBe(true);
    radio(id).click();
    expect(loadLook()).toMatchObject({ theme: id, mode });
    expect(document.body.classList.contains('kb-collection')).toBe(true);
    expect(document.querySelectorAll('.desktop-theme-preset[aria-checked=true]')).toHaveLength(1);
    expect(radio(id).tabIndex).toBe(0);
    expect(readChoice()).toBe('preset:' + collectionPicture(id));
    expect(presetWallpaperUrl(collectionPicture(id))).toBe('/wallpapers/scenic-collection-' + id + '.webp');
  }
  radio('lagoon').click();
  expect(document.body.classList.contains('kb-collection')).toBe(false);
  expect(readChoice()).toBe('preset:scenic-collection-flax');
});
it('the picture-only shortcut and picker preserve all custom colours, dimming, blur and the chosen shell', () => {
  chooseTheme('fern');
  const saved = updateLook({ mode: 'dark', trueBlack: true, tint: 0.75, accent: '#ffee88' });
  applyWallpaperReadability(21, 3, true);
  byId('look-picture-only').click();
  expect(document.activeElement).toBe(document.querySelector('.wallpaper-cat-pill'));
  chooseWallpaper('preset:scenic-collection-paper');
  radio('fern').click();
  expect(readChoice()).toBe('preset:scenic-collection-paper');
  expect(localStorage.getItem('kiboto_wallpaper_dim')).toBe('21');
  expect(localStorage.getItem('kiboto_wallpaper_blur')).toBe('3');
  expect(loadLook()).toEqual(saved);
  expect(document.body.classList.contains('kb-collection')).toBe(true);
});
it('changing only the theme by keyboard keeps a private picture and automatic mode, and Undo restores the accent', () => {
  storeChoice('mine:pet.jpg');
  const before = updateLook({ mode: 'auto', accent: '#2288ee', tint: 0.7 });
  byId('look-keep-picture').checked = true;
  radio('lagoon').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
  expect(document.activeElement).toBe(radio('classic'));
  expect(loadLook()).toMatchObject({ mode: 'auto', theme: 'classic', accent: '' });
  expect(readChoice()).toBe('mine:pet.jpg');
  undo();
  expect(loadLook()).toEqual(before);
  expect(readChoice()).toBe('mine:pet.jpg');
});
it('Undo restores the previous personal wallpaper without overwriting more recent edits', () => {
  storeChoice('none');
  chooseTheme('tide');
  undo();
  expect(readChoice()).toBe('none');
  chooseTheme('terracotta');
  updateLook({ tint: 0.9 });
  chooseWallpaper('preset:scenic-collection-flax');
  undo();
  expect(loadLook()).toMatchObject({ theme: 'lagoon', tint: 0.9 });
  expect(readChoice()).toBe('preset:scenic-collection-flax');
});
it('a slow wallpaper sample cannot repaint a later theme', async () => {
  updateLook({ wallpaperAccent: true });
  const sampling = followWallpaper('/wallpapers/old.webp', async () => ['#bada55']);
  chooseTheme('paper');
  expect(await sampling).toBe('');
  expect(loadLook()).toMatchObject({ theme: 'paper', accent: '', wallpaperAccent: false });
});
it('only the latest wallpaper can change a matching accent and concurrent edits survive', async () => {
  updateLook({ wallpaperAccent: true });
  const first = followWallpaper('/old.webp', async () => ['#bcabef']);
  const last = followWallpaper('/new.webp', async () => ['#bada55']);
  updateLook({ tint: 0.6 });
  expect(await first).toBe('');
  expect(await last).toBe('#bada55');
  expect(loadLook()).toMatchObject({ tint: 0.6, accent: '#bada55' });
});
it('Kib follows a collection until a specific skin is selected, including Neo-Flat', () => {
  vi.stubGlobal('kibotoUser', { id: 'sample', preferences: { kib: { season: 'off' } } });
  const btn = document.createElement('button');
  btn.id = 'kib-buddy';
  document.body.append(btn);
  initKibBuddy();
  chooseTheme('alloy');
  expect(currentKibLookPrefs().style).toBe('obsidian-carbon');
  expect(btn.dataset.kibStyle).toBe('obsidian-carbon');
  expect(globalThis.kibotoUser.preferences.kib.style).toBeUndefined();
  KibotoEventBus.emit('kib:look-changed', { style: 'neo-flat' });
  chooseTheme('fern');
  expect(btn.dataset.kibStyle).toBe('neo-flat');
});
