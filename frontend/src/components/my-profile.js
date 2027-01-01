/**
 * My account's profile card and its four groups (the acc-profile-card section and the acc-g-*
 * groups of management-window.html): the person's picture, names, role and since when, with Edit
 * profile and Sign out; the index that stays in view and jumps to a group; the Profile rows; and
 * the password row, whose form opens in place.
 * Adults and kids edit their own profile; a guest account keeps what it was given.
 */
import { getCurrentUser, fetchCurrentProfile, formatRole, paintAvatar } from './session.js';
import { formatDate } from '../format.js';
import { t } from '../i18n.js';
import '../styles/my-account-lazy.css';

/** Roles that change nothing of their own profile (backend/api/my_profile.py NO_CHANGES). */
export const NO_CHANGES = ['guest'];
/** Roles whose own e-mail address is an adult's to change (backend/api/my_profile.py NO_EMAIL). */
const NO_EMAIL = ['kid'];

/** The card's line under the names: "Family member · member since 3 Mar 2026". */
export function metaText(user) {
  const role = formatRole(user?.role_id || user?.role || '', user?.role_name || '');
  const since = Number(user?.created_at) || 0;
  if (!since) return role;
  return `${role} · ${t('myac.member_since', 'member since {date}', { date: formatDate(since) })}`;
}

/** The password row's line: when it was last chosen. */
export function passwordWhen(user) {
  const at = Number(user?.password_changed_at) || 0;
  if (!at) return t('myac.pwd_never', 'Not changed since the account was made');
  return t('myac.pwd_changed', 'Changed {date}', { date: formatDate(at) });
}

const setText = (doc, id, text) => {
  const el = doc.getElementById(id);
  if (el) el.textContent = text;
};

/** The Profile group's Change buttons. */
const editButtons = (doc) => doc.getElementById('acc-g-profile')?.querySelectorAll('[data-acc-edit]') || [];

/** The Profile group's rows; Change only where the person may change it. */
function renderRows(doc, user) {
  const guest = NO_CHANGES.includes(user.role_id);
  setText(doc, 'acc-row-name', user.display_name || user.username || '');
  setText(doc, 'acc-row-email', user.email || t('myac.no_email', 'None'));
  setText(doc, 'acc-row-user', user.username ? `@${user.username}` : '');
  setText(doc, 'acc-pwd-when', passwordWhen(user));
  editButtons(doc).forEach((b) => {
    const emailRow = b.closest('.acc-row')?.id === 'acc-row-email-box';
    /** @type {HTMLElement} */ (b).hidden = guest || (emailRow && NO_EMAIL.includes(user.role_id));
  });
}

/** Opens Edit profile; once something was saved, the page and the top bar follow. */
async function editProfile(doc, back) {
  const { openProfileDialog } = await import('./my-profile-dialog.js');
  const saved = await openProfileDialog(getCurrentUser());
  if (saved) {
    await fetchCurrentProfile(); // the top bar, Start and the lock card follow
    renderProfileCard(doc);
  }
  back?.focus();
}

/**
 * Fills the card and the rows from the signed-in person (as /api/auth/me gave them) and wires the
 * buttons once.
 * @param {Document} [doc]
 */
export function renderProfileCard(doc = document) {
  const card = doc.getElementById('acc-profile-card');
  const user = getCurrentUser();
  if (!card || !user) return;
  paintAvatar(doc.getElementById('acc-card-avatar'), user);
  setText(doc, 'acc-card-name', user.display_name || user.username || '');
  setText(doc, 'acc-card-user', user.username ? `@${user.username}` : '');
  setText(doc, 'acc-card-meta', metaText(user));
  renderRows(doc, user);
  const guest = NO_CHANGES.includes(user.role_id);
  const edit = /** @type {HTMLButtonElement | null} */ (doc.getElementById('acc-edit-profile'));
  const note = doc.getElementById('acc-card-guest');
  if (note) note.hidden = !guest;
  if (edit) edit.hidden = guest;
  if (card.dataset.bound) {
    drawIndex(doc);
    return;
  }
  card.dataset.bound = '1';
  edit?.addEventListener('click', () => editProfile(doc, edit));
  editButtons(doc).forEach((b) => {
    b.addEventListener('click', () => editProfile(doc, /** @type {HTMLElement} */ (b)));
  });
  wirePasswordRow(doc);
  wireIndex(doc);
}

/** Change password opens the form in place; Cancel closes it. Whatever opens it otherwise (a
 *  search result, Activity's "change your password") keeps the button's state true. */
function wirePasswordRow(doc) {
  const form = doc.getElementById('acc-pwd-form');
  const button = doc.getElementById('acc-pwd-change');
  if (!form || !button) return;
  const follow = () => button.setAttribute('aria-expanded', String(!form.hidden));
  button.addEventListener('click', () => {
    form.hidden = !form.hidden;
    if (!form.hidden) doc.getElementById('sec-cur-pwd')?.focus();
  });
  doc.getElementById('acc-pwd-cancel')?.addEventListener('click', () => {
    form.querySelectorAll('input').forEach((i) => {
      i.value = '';
    });
    form.hidden = true;
    button.focus();
  });
  if (typeof MutationObserver === 'function') {
    new MutationObserver(follow).observe(form, { attributes: true, attributeFilter: ['hidden'] });
  }
  follow();
}

/** The index's links, one per group, named by the group's heading (drawn again on each visit, so
 *  they follow the language). */
function drawIndex(doc) {
  const nav = doc.getElementById('acc-index');
  if (!nav) return [];
  const groups = [...doc.querySelectorAll('.acc-group')];
  // it stays in view under Settings' own tab strip, which stays in view too
  const strip = /** @type {HTMLElement | null} */ (
    nav.closest('.mgmt-detail-card')?.querySelector('.mgmt-sticky-subnav')
  );
  nav.style.setProperty('--acc-index-top', `${strip?.offsetHeight || 0}px`);
  const current = nav.querySelector('[aria-current]')?.getAttribute('data-acc-go') || groups[0]?.id;
  nav.replaceChildren(
    ...groups.map((g) => {
      const b = doc.createElement('button');
      b.type = 'button';
      b.className = 'acc-index-link';
      b.dataset.accGo = g.id;
      b.textContent = g.querySelector('.acc-group-h')?.textContent || '';
      if (g.id === current) b.setAttribute('aria-current', 'true');
      return b;
    })
  );
  placeIndex(nav, strip);
  return groups;
}

/** Where the index stays and where a group jumped to starts: below Settings' tab strip (when there is
 *  one) and the index, measured as they are drawn now (the index wraps to two rows on a phone). With no
 *  strip the index also covers the pane's top padding, so no text shows above it (ui-account-sticky-pills-cover). */
function placeIndex(nav, strip = null) {
  const pane = /** @type {HTMLElement | null} */ (nav.closest('.mgmt-content-pane, #mgmt-content-pane'));
  const pad = pane && !strip?.offsetHeight ? parseFloat(getComputedStyle(pane).paddingTop) || 0 : 0;
  nav.style.setProperty('--acc-index-cover', `${pad}px`);
  // Keep the same inset as management.stripPadding when the index mounts late.
  // Adding a second scroll margin to each group would count the index twice.
  if (pane && nav.offsetHeight) pane.style.scrollPaddingTop = `${(strip?.offsetHeight || 0) + nav.offsetHeight + 8}px`;
}

/** The index: each link scrolls its group into view; the group in view is marked. */
function wireIndex(doc) {
  const nav = doc.getElementById('acc-index');
  const groups = drawIndex(doc);
  if (!nav) return;
  const mark = (id) => {
    nav.querySelectorAll('[data-acc-go]').forEach((l) => {
      if (/** @type {HTMLElement} */ (l).dataset.accGo === id) l.setAttribute('aria-current', 'true');
      else l.removeAttribute('aria-current');
    });
  };
  nav.addEventListener('click', (e) => {
    const link = /** @type {HTMLElement | null} */ (/** @type {Element} */ (e.target).closest('[data-acc-go]'));
    if (!link) return;
    const group = doc.getElementById(link.dataset.accGo || '');
    placeIndex(nav, nav.closest('.mgmt-detail-card')?.querySelector('.mgmt-sticky-subnav'));
    group?.scrollIntoView?.({ block: 'start' });
    /** @type {HTMLElement | null} */ (group?.querySelector('.acc-group-h'))?.focus({ preventScroll: true });
    mark(link.dataset.accGo);
  });
  if (typeof IntersectionObserver !== 'function') return;
  const seen = new IntersectionObserver(
    (entries) => {
      const top = entries
        .filter((e) => e.isIntersecting)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (top) mark(top.target.id);
    },
    { root: nav.closest('.mgmt-content-pane'), rootMargin: '-20% 0px -60% 0px' }
  );
  groups.forEach((g) => seen.observe(g));
}

/** After the person chose a new password: the form closes and the row says so. */
export async function passwordChanged(doc = document) {
  const form = doc.getElementById('acc-pwd-form');
  if (form) form.hidden = true;
  await fetchCurrentProfile();
  renderProfileCard(doc);
}
