/**
 * Kiboto - the one search's start-up: Ctrl/Cmd+K opens the Start menu with its search focused, and
 * Spotlight's index (Settings pages, actions, typed commands) is what Start's search finds beyond apps.
 */

export * from './spotlight.js';
export { initSpotlight as initCommandPalette } from './spotlight.js';
export { openSpotlight as openCommandPalette } from './spotlight.js';
