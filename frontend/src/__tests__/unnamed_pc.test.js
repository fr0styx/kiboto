// A PC without a known model: its name in the reader's language, a picture with its number of bays
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { state } from '../state.js';
import { setLanguage } from '../i18n.js';
import { applyStats, updateChassisImageForTheme } from '../components/dashboard.js';
import { fetchAndRenderSystemAbout } from '../components/management.js';
import { renderChassisTwin } from '../components/chassis-visualizer.js';
import { openSetupWizard } from '../components/setup-wizard.js';

const ENGLISH = 'Standard / DIY Enclosure'; // what the server sends in every language
const NAMES = {
  en: 'Your own PC (no known model)',
  de: 'Eigener PC (kein bekanntes Modell)',
  fr: 'Votre propre PC (modèle non reconnu)',
  es: 'Tu propio PC (modelo no reconocido)',
  zh: '自备电脑（型号未识别）',
};
const stats = (chassis, bays, label = ENGLISH) => ({
  chassis,
  chassis_label: label,
  chassis_known: label !== ENGLISH,
  drive_bays: bays && { bays: Array(bays).fill(null), m2: [] },
});

it('the first numbers choose the picture, with every window closed, and it is kept for the next refresh', () => {
  const kept = vi.fn();
  const off = KibotoEventBus.on('boot:case', kept);
  const before = state.latestStats;
  state.latestStats = null;
  document.body.innerHTML = '<img id="chassis-hero-img" src="img/chassis-d6u.webp">';
  applyStats(stats('generic', 8));
  expect(document.getElementById('chassis-hero-img').getAttribute('src')).toBe('img/chassis-d8u.webp');
  expect(kept.mock.calls[0][0]).toBe('d8u');
  state.latestStats = before;
  off();
});

describe('a PC without a known model', () => {
  let img;
  const before = state.latestStats;
  beforeEach(() => {
    document.body.innerHTML = '<img id="chassis-hero-img" src="img/chassis-d6u.webp" alt="Settings">';
    img = document.getElementById('chassis-hero-img');
    vi.spyOn(api, 'get').mockResolvedValue(null);
  });
  afterEach(async () => {
    state.latestStats = before;
    vi.restoreAllMocks();
    await setLanguage('en');
  });

  it.each([
    [2, 'd4'],
    [4, 'd4'],
    [5, 'd6u'],
    [6, 'd6u'],
    [8, 'd8u'],
    [24, 'd8u'],
    [0, 'd6u'],
  ])('with %i bays gets the picture %s', (bays, picture) => {
    state.latestStats = stats('generic', bays);
    updateChassisImageForTheme();
    expect(img.getAttribute('src')).toBe(`img/chassis-${picture}.webp`);
    expect(img.title).toBe(NAMES.en);
  });

  it.each([
    ['d4', 'Zettlab D4 (4-Bay)'],
    ['d6u', 'Zettlab D6 Ultra (6-Bay)'],
    ['d8u', 'Zettlab D8 Ultra (8-Bay)'],
  ])('a real %s keeps its own picture and name, whatever bays someone set', (slug, label) => {
    state.latestStats = stats(slug, 12, label);
    updateChassisImageForTheme();
    expect(img.getAttribute('src')).toBe(`img/chassis-${slug}.webp`);
    expect([img.alt, img.title]).toEqual([label, label]);
  });

  it('keeps the picture it has while its bays are not known yet', () => {
    img.src = 'img/chassis-d4.webp';
    state.latestStats = stats('generic', 0);
    updateChassisImageForTheme();
    expect(img.getAttribute('src')).toBe('img/chassis-d4.webp');
  });

  it('claims no model before the first numbers are here', () => {
    state.latestStats = null;
    updateChassisImageForTheme();
    expect([img.alt, img.title]).toEqual(['Settings', '']);
  });

  it.each(Object.entries(NAMES))('is named in the language %s everywhere', async (lang, name) => {
    await setLanguage(lang);
    state.latestStats = stats('generic', 4);
    updateChassisImageForTheme();
    expect([img.alt, img.title]).toEqual([name, name]);

    document.body.innerHTML =
      '<span id="about-chassis-model"></span><span id="setup-hw-chassis"></span><div id="setup-wizard-modal"></div><div id="twin"></div>';
    const about = { chassis_model: ENGLISH, chassis_slug: 'generic', chassis_known: false };
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/system/about') ? { version: '1.0', ...about } : null
    );
    await fetchAndRenderSystemAbout();
    expect(document.getElementById('about-chassis-model').textContent).toBe(name);

    openSetupWizard(state.latestStats, true);
    expect(document.getElementById('setup-hw-chassis').textContent).toBe(name);

    const twin = document.getElementById('twin');
    const mark = (cfg) => {
      renderChassisTwin(twin, [], { chassisConfig: { total_bays: 4, bays: [], nvme_slots: [], ...cfg } });
      return twin.querySelector('.chassis-brand-mark').textContent;
    };
    const words = 'DESKTOP TOWER (4-BAY)';
    expect(mark({ chassis_model: words, chassis_label: words, chassis_known: false })).toBe(name);
    expect(mark({ chassis_model: 'ZETTLAB D4', chassis_label: 'Zettlab D4 (4-Bay)', chassis_known: true })).toBe(
      'ZETTLAB D4'
    );
  });
});

describe("another maker's known machine", () => {
  const before = state.latestStats;
  afterEach(() => {
    state.latestStats = before;
    vi.restoreAllMocks();
  });

  // the server sends the same text in both names for these, and has no slug for two of them
  it.each([
    ['AOOSTAR WTR (WTR PRO)', 'd4', 4, 'd4'],
    ['UGREEN DXP (DXP6800 PRO)', 'generic', 6, 'd6u'],
    ['MINISFORUM (MS-01)', 'generic', 4, 'd4'],
  ])('%s keeps its name everywhere', async (label, slug, bays, picture) => {
    document.body.innerHTML =
      '<img id="chassis-hero-img" src="img/chassis-d6u.webp"><span id="about-chassis-model"></span>' +
      '<span id="setup-hw-chassis"></span><div id="setup-wizard-modal"></div><div id="twin"></div>';
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      url.startsWith('/api/system/about')
        ? { version: '1.0', chassis_model: label, chassis_slug: slug, chassis_known: true }
        : null
    );
    const text = (id) => document.getElementById(id).textContent;

    const cfg = { total_bays: bays, bays: [], nvme_slots: [], chassis_model: label, chassis_label: label };
    renderChassisTwin(document.getElementById('twin'), [], { chassisConfig: { ...cfg, chassis_known: true } });
    expect(document.querySelector('#twin .chassis-brand-mark').textContent).toBe(label);

    state.latestStats = stats(slug, bays, label);
    updateChassisImageForTheme();
    const img = document.getElementById('chassis-hero-img');
    expect([img.alt, img.title, img.getAttribute('src')]).toEqual([label, label, `img/chassis-${picture}.webp`]);

    await fetchAndRenderSystemAbout();
    expect(text('about-chassis-model')).toBe(label);
    openSetupWizard(state.latestStats, true);
    expect(text('setup-hw-chassis')).toBe(label);
  });
});
