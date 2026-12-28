// A PC without a known model: its name in the reader's language, a picture with its number of bays
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { api } from '../api.js';
import { state } from '../state.js';
import { setLanguage } from '../i18n.js';
import { updateChassisImageForTheme } from '../components/dashboard.js';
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
  drive_bays: bays && { bays: Array(bays).fill(null), m2: [] },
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
    api.get.mockImplementation(async (url) =>
      url.startsWith('/api/system/about') ? { version: '1.0', chassis_model: ENGLISH, chassis_slug: 'generic' } : null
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
    expect(mark({ chassis_model: 'DESKTOP TOWER (4-BAY)', chassis_label: 'DESKTOP TOWER (4-BAY)' })).toBe(name);
    expect(mark({ chassis_model: 'ZETTLAB D4', chassis_label: 'Zettlab D4 (4-Bay)' })).toBe('ZETTLAB D4');
  });
});
