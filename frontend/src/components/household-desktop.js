/**
 * People › Everyone's desktop (setui-b): the household's part of the desktop, for administrators. The
 * wallpaper everyone sees until they pick their own, and Start's pins for each role. Both sat in
 * Appearance, among each person's own choices (audit: "Appearance mixes your look with the
 * household's Start pins"); Appearance now holds only the person's own look.
 *
 * GET /api/wallpapers and POST /api/wallpapers/select (system:config) for the wallpaper; the pins
 * editor is start-defaults.js, asked for with 'settings:household-start'.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { BUILTIN_WALLPAPERS } from './wallpaper-presets.js';

const SECTION_ID = 'hhd-section';

/** The section, made after Household rules the first time (the page shell stays light). */
export function householdDesktopMount(doc = document) {
  const there = doc.getElementById(SECTION_ID);
  if (there) return there;
  const after = doc.getElementById('household-mount')?.closest('section');
  if (!after) return null;
  const section = doc.createElement('section');
  section.id = SECTION_ID;
  section.className = 'invite-card';
  section.hidden = true;
  section.setAttribute('aria-labelledby', 'hhd-title');
  section.innerHTML =
    String(html`<h4 id="hhd-title" class="invite-title">${t('setb.hhd_title', 'Everyone’s desktop')}</h4>
    <p class="invite-meta">${t('setb.hhd_desc', 'What each person starts with until they choose their own in Appearance.')}</p>
    <div id="hhd-wallpaper"></div>
    <div id="hhd-start"></div>`);
  after.after(section);
  return section;
}

/** The household wallpaper: one list of everyone's pictures, the theme gradient first. */
export function wallpaperHtml(view) {
  const current = view.household !== undefined ? view.household : view.active;
  const files = view.files || [];
  return html`<label class="kb-field" for="hhd-wallpaper-select">
    <span class="kb-title">${t('wpown.household', 'Household default')}</span>
    <span class="kb-muted">${t('wpown.household_hint', 'Everyone who has not picked their own picture sees the household default.')}</span>
    <select id="hhd-wallpaper-select" class="tz-select-input">
      <option value="" ${current ? '' : 'selected'}>${t('wp.theme_gradient', 'Theme gradient')}</option>
      ${BUILTIN_WALLPAPERS.map((wp) => {
        const val = `preset:${wp.id}`;
        return html`<option value="${val}" ${val === current ? 'selected' : ''}>${t(wp.nameKey, wp.fallbackName)}</option>`;
      })}
      ${files.map((f) => html`<option value="${f}" ${f === current ? 'selected' : ''}>${f}</option>`)}
    </select>
  </label>`;
}

/** Draws the section for administrators; false for everyone else or with no place for it. */
export async function renderHouseholdDesktop(user, doc = document) {
  const scopes = user?.scopes || [];
  if (!scopes.includes('*') && !scopes.includes('system:config')) return false;
  const section = householdDesktopMount(doc);
  if (!section) return false;
  section.hidden = false;
  const box = /** @type {HTMLElement} */ (section.querySelector('#hhd-wallpaper'));
  const view = await api.get('/api/wallpapers').catch(() => null);
  box.hidden = !view?.can_manage;
  if (view?.can_manage) {
    box.innerHTML = String(wallpaperHtml(view));
    box.querySelector('select')?.addEventListener('change', (e) => {
      const name = /** @type {HTMLSelectElement} */ (e.target).value || null;
      import('./wallpaper-pane.js').then((m) => m.setHouseholdDefault(name)).catch(() => {});
    });
  }
  KibotoEventBus.emit('settings:household-start', section.querySelector('#hhd-start'));
  return true;
}
