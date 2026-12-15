// Household rules on People (SET-19 stage 4d): what the household's rules are and where each is set.
// setui-b: each setting lives in one place, so the two-step rule is set in Security › Sign-in rules and
// what kids and guests may do with Kib in Kib's settings; this says the state with a button to each.
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

/** Everyone but kids and guests. */
export const ADULT_ROLES = ['superadmin', 'storage_admin', 'app_operator', 'backup_operator', 'auditor', 'share_user'];

/** 'off', 'adults', or 'some' (a list made under Security that is neither). */
export function twoStepMode(required) {
  const set = new Set(required || []);
  if (!set.size) return 'off';
  const adults = ADULT_ROLES.every((r) => set.has(r)) && [...set].every((r) => ADULT_ROLES.includes(r));
  return adults ? 'adults' : 'some';
}

/** How many adults have not set two-step sign-in up yet. */
export function adultsWithout(view) {
  const missing = view?.without_two_step || {};
  return ADULT_ROLES.reduce((n, r) => n + (missing[r] || 0), 0);
}

export function householdHtml(view, access) {
  const parts = [];
  if (view) {
    const mode = twoStepMode(view.required_roles);
    const state =
      mode === 'off'
        ? t('hh.off', 'Off')
        : mode === 'adults'
          ? t('hh.adults', 'On, for everyone but kids and guests')
          : t('setb.hh_some', 'On, for some roles');
    const n = adultsWithout(view);
    parts.push(`<div class="hh-row"><span class="hh-label">${escapeHtml(t('hh.two_step', 'Adults must use two-step sign-in'))}</span>
      <strong data-hh-state>${escapeHtml(state)}</strong>
      <button type="button" class="btn-pill-toggle is-small" data-hh-open="security">${escapeHtml(t('setb.hh_change_security', 'Change in Security'))}</button></div>
      ${n && mode !== 'off' ? `<p class="hh-note">${escapeHtml(t('hh.without', '{n, plural, one {# adult has not set it up yet.} other {# adults have not set it up yet.}}', { n }))}</p>` : ''}`);
  }
  if (access)
    parts.push(`<div class="hh-row"><span class="hh-label">${escapeHtml(t('kids.ai', 'Kib, the AI helper'))}</span>
      <span>${escapeHtml(t('setb.hh_kib', 'Whether kids and guests may ask Kib and use AI search is set in Kib’s settings.'))}</span>
      <button type="button" class="btn-pill-toggle is-small" data-hh-open="kib">${escapeHtml(t('setb.kib_settings', 'Kib settings'))}</button></div>`);
  return parts.join('');
}

/** Where each button leads. */
export function openRulePlace(place, w = /** @type {any} */ (window)) {
  if (place === 'security' && typeof w.openManagementSection === 'function') {
    w.openManagementSection('settings/security/signin'); // the two-step rule's one place (setcv-e)
    return true;
  }
  if (place === 'kib' && typeof w.openKibWindow === 'function') {
    w.openKibWindow('settings');
    return true;
  }
  return false;
}

/** Fills the mount; hidden for someone who can see neither rule. */
export async function renderHousehold(mount) {
  if (!mount) return;
  const [view, access] = await Promise.all([
    Promise.resolve()
      .then(() => api.get('/api/security/mfa-policy'))
      .catch(() => null),
    Promise.resolve()
      .then(() => api.get('/api/ai/access'))
      .catch(() => null),
  ]);
  const html = householdHtml(view, access);
  const section = /** @type {HTMLElement | null} */ (mount.closest('section'));
  if (section) section.hidden = !html;
  mount.innerHTML = html;
  mount.querySelectorAll('[data-hh-open]').forEach((b) => {
    /** @type {HTMLElement} */ (b).onclick = () => openRulePlace(/** @type {HTMLElement} */ (b).dataset.hhOpen || '');
  });
}
