import { collections, collectionPicture } from './look-collections.js';

/**
 * Built-in default wallpapers bundled as photographs and vector artwork in /wallpapers/.
 * Kept out of the JS bundle as static files (0 B added to first-load budget) and categorised
 * to match the Look gallery filter pills (gradient, scenic, cyber, oled, live).
 */

/**
 * @typedef {{ id: string, category: 'gradient' | 'scenic' | 'cyber' | 'oled' | 'live', file: string, nameKey: string, fallbackName: string, animated?: boolean, engine?: 'css' | 'canvas' }} BuiltinWallpaper
 */

/** @type {readonly BuiltinWallpaper[]} */
export const BUILTIN_WALLPAPERS = Object.freeze([
  // Live animated scenes (4K photo at rest, lazy GPU/Canvas2D engine when active)
  {
    id: 'live-nordic-aurora',
    category: 'live',
    animated: true,
    engine: 'css',
    file: 'live-nordic-aurora.webp',
    nameKey: 'wp.preset_live_nordic_aurora',
    fallbackName: 'Nordic aurora',
  },
  {
    id: 'live-tahoe-silk',
    category: 'live',
    animated: true,
    engine: 'css',
    file: 'live-tahoe-silk.webp',
    nameKey: 'wp.preset_live_tahoe_silk',
    fallbackName: 'Tahoe liquid silk',
  },
  {
    id: 'live-bio-tide',
    category: 'live',
    animated: true,
    engine: 'canvas',
    file: 'live-bio-tide.webp',
    nameKey: 'wp.preset_live_bio_tide',
    fallbackName: 'Bioluminescent tide',
  },
  {
    id: 'live-carina-drift',
    category: 'live',
    animated: true,
    engine: 'canvas',
    file: 'live-carina-drift.webp',
    nameKey: 'wp.preset_live_carina_drift',
    fallbackName: 'Carina drift',
  },
  {
    id: 'live-prism-refraction',
    category: 'live',
    animated: true,
    engine: 'css',
    file: 'live-prism-refraction.webp',
    nameKey: 'wp.preset_live_prism_refraction',
    fallbackName: 'Prism refraction',
  },
  {
    id: 'live-ember-horizon',
    category: 'live',
    animated: true,
    engine: 'css',
    file: 'live-ember-horizon.webp',
    nameKey: 'wp.preset_live_ember_horizon',
    fallbackName: 'Ember horizon',
  },
  {
    id: 'live-alabaster-mist',
    category: 'live',
    animated: true,
    engine: 'css',
    file: 'live-alabaster-mist.webp',
    nameKey: 'wp.preset_live_alabaster_mist',
    fallbackName: 'Alabaster morning mist',
  },
  {
    id: 'live-midnight-rain',
    category: 'live',
    animated: true,
    engine: 'canvas',
    file: 'live-midnight-rain.webp',
    nameKey: 'wp.preset_live_midnight_rain',
    fallbackName: 'Midnight rain',
  },
  // Gradients
  {
    id: 'gradient-lagoon-silk',
    category: 'gradient',
    file: 'gradient-lagoon-silk.svg',
    nameKey: 'wp.preset_gradient_lagoon_silk',
    fallbackName: 'Lagoon silk',
  },
  {
    id: 'gradient-nordic-mist',
    category: 'gradient',
    file: 'gradient-nordic-mist.svg',
    nameKey: 'wp.preset_gradient_nordic_mist',
    fallbackName: 'Nordic mist',
  },
  {
    id: 'gradient-sunset-amber',
    category: 'gradient',
    file: 'gradient-sunset-amber.svg',
    nameKey: 'wp.preset_gradient_sunset_amber',
    fallbackName: 'Sunset amber',
  },
  {
    id: 'gradient-aurora-bloom',
    category: 'gradient',
    file: 'gradient-aurora-bloom.svg',
    nameKey: 'wp.preset_gradient_aurora_bloom',
    fallbackName: 'Aurora bloom',
  },
  // Scenic
  {
    id: 'scenic-alpine-lake',
    category: 'scenic',
    file: 'scenic-alpine-lake.webp',
    nameKey: 'wp.preset_scenic_alpine_lake',
    fallbackName: 'Alpine lake',
  },
  {
    id: 'scenic-northern-aurora',
    category: 'scenic',
    file: 'scenic-northern-aurora.webp',
    nameKey: 'wp.preset_scenic_northern_aurora',
    fallbackName: 'Northern aurora',
  },
  {
    id: 'scenic-desert-dunes',
    category: 'scenic',
    file: 'scenic-desert-dunes.webp',
    nameKey: 'wp.preset_scenic_desert_dunes',
    fallbackName: 'Desert dunes',
  },
  {
    id: 'scenic-pine-fjord',
    category: 'scenic',
    file: 'scenic-pine-fjord.webp',
    nameKey: 'wp.preset_scenic_pine_fjord',
    fallbackName: 'Pine fjord',
  },
  // Neon
  {
    id: 'neon-cyber-grid',
    category: 'cyber',
    file: 'neon-cyber-grid.svg',
    nameKey: 'wp.preset_neon_cyber_grid',
    fallbackName: 'Cyber grid',
  },
  {
    id: 'neon-prism-wave',
    category: 'cyber',
    file: 'neon-prism-wave.svg',
    nameKey: 'wp.preset_neon_prism_wave',
    fallbackName: 'Prism wave',
  },
  {
    id: 'neon-tokyo-dusk',
    category: 'cyber',
    file: 'neon-tokyo-dusk.webp',
    nameKey: 'wp.preset_neon_tokyo_dusk',
    fallbackName: 'Tokyo dusk',
  },
  {
    id: 'neon-synth-rings',
    category: 'cyber',
    file: 'neon-synth-rings.svg',
    nameKey: 'wp.preset_neon_synth_rings',
    fallbackName: 'Synth rings',
  },
  // Black / OLED
  {
    id: 'black-starfield',
    category: 'oled',
    file: 'black-starfield.webp',
    nameKey: 'wp.preset_black_starfield',
    fallbackName: 'Starfield',
  },
  {
    id: 'black-obsidian-wave',
    category: 'oled',
    file: 'black-obsidian-wave.svg',
    nameKey: 'wp.preset_black_obsidian_wave',
    fallbackName: 'Obsidian wave',
  },
  {
    id: 'black-eclipse',
    category: 'oled',
    file: 'black-eclipse.webp',
    nameKey: 'wp.preset_black_eclipse',
    fallbackName: 'Eclipse',
  },
  {
    id: 'black-pure-oled',
    category: 'oled',
    file: 'black-pure-oled.svg',
    nameKey: 'wp.preset_black_pure_oled',
    fallbackName: 'Pure OLED',
  },
  ...collections.map(({ id, name }) => ({
    id: collectionPicture(id),
    category: /** @type {const} */ ('scenic'),
    file: collectionPicture(id) + '.webp',
    nameKey: 'look.theme_' + id,
    fallbackName: name,
  })),
]);

const BY_ID = new Map(BUILTIN_WALLPAPERS.map((wp) => [wp.id, wp]));

/**
 * Look up a built-in wallpaper descriptor by its id.
 * @param {string} id
 * @returns {BuiltinWallpaper | null}
 */
export function presetWallpaperById(id) {
  return BY_ID.get(String(id || '')) || null;
}

/**
 * Static URL for a built-in wallpaper id, or empty string if unknown.
 * @param {string} id
 * @returns {string}
 */
export function presetWallpaperUrl(id) {
  const wp = presetWallpaperById(id);
  return wp ? `/wallpapers/${wp.file}` : '';
}
