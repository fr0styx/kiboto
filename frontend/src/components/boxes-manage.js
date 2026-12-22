/**
 * Manage several boxes (ADR 0030, batch M1) on Away from home: the household switch, off by default,
 * and the household's other Kiboto boxes with what each may do here: Show its health there (watch),
 * Manage it from there (manage), and Pause. Giving asks a SuperAdmin's own password and a confirmation
 * (the server asks: 409 admin_password_needed, then 428); taking back and Pause work at once.
 *
 * A box paired here as a box of the household (M6) can be unpaired here (boxes-pair.js).
 *
 * Routes: GET /api/boxes/managers, POST /api/boxes/switch, POST /api/boxes/managers/{id}. Its words
 * are a part of their own (locale-parts.mjs "boxes"), so it imports only the shell's modules.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { postWithOwnPassword } from './admin-password.js';
import { dropAccount, managedHtml } from './boxes/boxes-act.js';
import './boxes/boxes-power.js'; // the words of the M5 actions in "Done here from there"
import { unpair, unpairHtml } from './boxes/boxes-pair.js';
import '../styles/boxes-lazy.css';

await loadTexts('boxes');

const ORIGINS = {
  fleet: () => t('boxm.origin_fleet', 'Paired with a pairing code'),
  household: () => t('boxm.origin_household', 'Paired as a box of this household'),
  ha: () => t('boxm.origin_ha', 'The other box of the standby pair'),
};

/** The status line under the title. */
export function boxesStatus(st) {
  if (!st || !st.enabled) return t('boxm.st_off', 'Off: no other box sees or manages this one.');
  return t('boxm.st_on', 'On. This box’s fingerprint: {fingerprint}', { fingerprint: st.fingerprint || '—' });
}

function check(box, kind, label, on, disabled, why) {
  const id = `boxm-${kind}-${box.id}`;
  return html`<label class="boxm-check" for="${id}"${why ? html` title="${why}"` : ''}>
    <input type="checkbox" id="${id}" data-boxm="${kind}" data-box="${box.id}"${on ? html` checked` : ''}${
      disabled ? html` disabled` : ''
    } />
    <span>${label}</span>
  </label>`;
}

function row(box, st) {
  const give = Boolean(st.can_give) && Boolean(st.enabled);
  const why = st.enabled
    ? t('boxm.only_super', 'Only a SuperAdmin of this box can allow this. Any administrator can take it back.')
    : t('boxm.turn_on_first', 'Turn on Manage several boxes first.');
  // a right already given can always be taken back; giving needs a SuperAdmin with the switch on
  const watch = check(
    box,
    'watch',
    t('boxm.watch', 'Show its health there'),
    box.watch,
    !box.watch && !give,
    give ? '' : why
  );
  const manage = check(
    box,
    'manage',
    t('boxm.manage', 'Manage it from there'),
    box.manage,
    !box.manage && !give,
    give ? '' : why
  );
  const pause = box.manage
    ? check(
        box,
        'paused',
        t('boxm.pause', 'Pause managing'),
        box.paused,
        box.paused && !give,
        box.paused && !give ? why : ''
      )
    : '';
  const origin = (ORIGINS[box.origin] || (() => ''))();
  return html`<li class="boxm-box" data-box-row="${box.id}">
    <div class="boxm-name">${box.name || box.id}</div>
    <div class="nsv-xs-muted">${origin}${box.fingerprint ? html` · <span class="boxm-fp">${box.fingerprint}</span>` : ''}</div>
    <div class="boxm-checks">${watch}${manage}${pause}</div>
    ${box.paused ? html`<div class="nsv-xs-muted-2">${t('boxm.paused', 'Paused: managing from there is refused; it still sees the health.')}</div>` : ''}
    ${managedHtml(box)}
    ${unpairHtml(box)}
  </li>`;
}

function markup(st) {
  const list = Array.isArray(st.boxes) ? st.boxes : [];
  return html`
    <div class="nsv-row-3">
      <div class="nsv-row-4">
        <span class="boxm-tile" aria-hidden="true"><svg class="zi boxm-icon" aria-hidden="true" focusable="false"><use href="/zi-sprite.svg#zi-server"></use></svg></span>
        <div>
          <div class="nsv-fs13-bold-strong" id="boxm-title">${t('boxm.title', 'Manage several boxes')}</div>
          <div class="nsv-xs-muted" id="boxm-status" aria-live="polite">${boxesStatus(st)}</div>
        </div>
      </div>
      <label class="boxm-sw"><input type="checkbox" role="switch" class="sth-switch" id="boxm-toggle" aria-labelledby="boxm-title" aria-describedby="boxm-status"${
        st.enabled ? html` checked` : ''
      } /></label>
    </div>
    <div class="nsv-xs-muted-2">${t(
      'boxm.help',
      'Lets the household’s other Kiboto boxes show this box’s health and look after it, each only as far as you allow below. A friend’s box can never be allowed.'
    )}</div>
    <h4 class="boxm-h" id="boxm-list-title">${t('boxm.list_title', 'Boxes that may manage this one')}</h4>
    ${
      list.length
        ? html`<ul class="boxm-list" aria-labelledby="boxm-list-title">${list.map((b) => row(b, st))}</ul>`
        : html`<div class="nsv-xs-muted-2" id="boxm-none">${t(
            'boxm.none',
            'No other box of this household is linked yet. Boxes paired with a pairing code appear here once both have this switch on.'
          )}</div>`
    }
    <details class="boxm-more">
      <summary>${t('boxm.what_title', 'What each choice allows')}</summary>
      <p class="nsv-xs-muted-2">${t(
        'boxm.watch_help',
        'Show its health there: that box sees this box’s drives, storage, apps, machines, updates and alerts. It never sees passwords, people or files.'
      )}</p>
      <p class="nsv-xs-muted-2">${t(
        'boxm.manage_help',
        'Manage it from there: people linked from that box can start and stop apps and machines and update this box, each with their own account here. Passwords, people, encryption keys and anything that erases storage are only ever done on this box itself.'
      )}</p>
    </details>
    <div class="ddns-error" id="boxm-error" role="alert" hidden></div>`;
}

/** What a box would be given after ticking or unticking one choice. */
export function nextGrants(box, kind, on) {
  const next = { watch: Boolean(box.watch), manage: Boolean(box.manage), paused: Boolean(box.paused) };
  next[kind] = on;
  if (!next.manage) next.paused = false;
  return next;
}

export async function renderBoxesManageCard(mount = document.getElementById('boxes-manage-card')) {
  if (!mount) return null;
  let st;
  try {
    st = await api.get('/api/boxes/managers');
  } catch {
    mount.hidden = true; // not an administrator, or an older server
    return null;
  }
  mount.innerHTML = markup(st);
  mount.hidden = false;
  const again = () => renderBoxesManageCard(mount);
  const fail = (e) => {
    if (/** @type {any} */ (e)?.error === 'cancelled') return; // the confirmation was cancelled
    const err = /** @type {HTMLElement | null} */ (mount.querySelector('#boxm-error'));
    if (!err) return;
    err.textContent = e instanceof Error ? e.message : String(e);
    err.hidden = false;
  };
  const toggle = /** @type {HTMLInputElement | null} */ (mount.querySelector('#boxm-toggle'));
  toggle?.addEventListener('change', async () => {
    try {
      if (st.enabled) await api.post('/api/boxes/switch', { enabled: false });
      else await postWithOwnPassword('/api/boxes/switch', { enabled: true });
      await again();
    } catch (e) {
      toggle.checked = Boolean(st.enabled); // cancelled or refused: the switch shows what holds
      fail(e);
    }
  });
  mount.querySelectorAll('button[data-bxa-drop]').forEach((button) => {
    button.addEventListener('click', async () => {
      const d = /** @type {HTMLElement} */ (button).dataset;
      try {
        await dropAccount(d.box || '', d.bxaDrop || '');
        await again();
      } catch (e) {
        fail(e);
      }
    });
  });
  mount.querySelectorAll('button[data-bxq-unpair]').forEach((button) => {
    button.addEventListener('click', async () => {
      const box = (st.boxes || []).find((b) => b.id === /** @type {HTMLElement} */ (button).dataset.bxqUnpair);
      try {
        if (box && (await unpair(box))) await again();
      } catch (e) {
        fail(e);
      }
    });
  });
  mount.querySelectorAll('input[data-boxm]').forEach((input) => {
    input.addEventListener('change', async () => {
      const box = (st.boxes || []).find((b) => b.id === input.dataset.box);
      if (!box) return;
      const body = nextGrants(box, input.dataset.boxm, /** @type {HTMLInputElement} */ (input).checked);
      try {
        await postWithOwnPassword(`/api/boxes/managers/${encodeURIComponent(box.id)}`, body);
        await again();
      } catch (e) {
        await again();
        fail(e);
      }
    });
  });
  return st;
}
