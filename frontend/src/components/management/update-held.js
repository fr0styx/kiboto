/**
 * An update held back by running light machines (Kiboto Companion; backend/services/update_held.py).
 * Settings › Updates shows, in place of the install bar, which machines hold it and "Stop them and
 * update" (administrators only, as the whole Updates card). They shut down the way Stop in Machines
 * does; those set to start with Kiboto start again with the new version.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('updheld');

/**
 * The light machines that hold the offered update ([] when none, or when no update is offered).
 * @param {any} data the answer of GET /api/system/updates
 * @returns {string[]}
 */
export function heldBy(data) {
  if (!data?.update_available || !Array.isArray(data.held_by)) return [];
  return data.held_by.map((n) => String(n || '')).filter(Boolean);
}

/** What "Stop them and update" asks before it starts. */
export function stopQuestion(names) {
  return t(
    'updheld.confirm',
    'These light machines shut down now, as Stop in Machines does: {names}. Then Kiboto updates and restarts. Those set to start with Kiboto start again with the new version.',
    { names: names.join(', ') }
  );
}

function heldHtml(names) {
  return html`<span class="upd-held-text">
      <span class="upd-held-title"
        >${t(
          'updheld.title',
          '{count, plural, one {This update waits because # light machine is running} other {This update waits because # light machines are running}}',
          { count: names.length }
        )}</span
      >
      <span class="upd-held-desc"
        >${t(
          'updheld.desc',
          'Running now: {names}. Kiboto is not replaced while a light machine runs. They shut down first, as Stop in Machines does; those set to start with Kiboto start again with the new version.',
          { names: names.join(', ') }
        )}</span
      >
    </span>
    <button type="button" class="btn-pill-toggle is-primary upd-held-go" data-held-go>
      ${t('updheld.go', 'Stop them and update')}
    </button>`;
}

/**
 * Shows the held row (or hides it, and shows the install bar again, when nothing holds the update).
 * @param {any} data the answer of GET /api/system/updates
 * @param {(names: string[]) => unknown} install starts the update with the machines stopped first
 * @returns {string[]} the names that hold it
 */
export function renderUpdateHeld(data, install, doc = document) {
  const names = heldBy(data);
  const bar = doc.getElementById('update-apply-bar');
  if (bar) {
    bar.style.display = names.length ? 'none' : 'flex'; // the bar's own inline flex, back when nothing holds it
    bar.dataset.held = names.length ? '1' : '';
  }
  const box = doc.getElementById('update-held');
  if (!box) return names;
  box.hidden = !names.length;
  if (!names.length) {
    box.replaceChildren();
    return names;
  }
  box.innerHTML = String(heldHtml(names));
  const go = /** @type {HTMLButtonElement | null} */ (box.querySelector('[data-held-go]'));
  go?.addEventListener('click', () => install(names));
  return names;
}
