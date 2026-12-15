// Helper accounts in People (mkt-g): "Add a helper" beside "Add a person", and More time / End now
// on a helper's row. A helper is a sign-in for a trusted person for a limited time (1 hour to 7
// days): they look at status and logs, change settings and restart apps, and never see anyone's
// files or change people, passwords or sign-in rules. The server keeps those limits on every
// request; this page only asks for them.
import { ApiError, api } from '../api.js';
import { escapeHtml, trapFocus, copyText } from '../utils.js';
import { t } from '../i18n.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { formatDateTime } from '../format.js';
import { DEFAULT_LENGTH, LENGTHS, lengthName } from './helper-time.js';

const h = (key, en, params) => escapeHtml(t(key, en, params));

/** The choice of how long, 24 hours chosen unless said otherwise. */
export function lengthsHtml(chosen = DEFAULT_LENGTH) {
  return LENGTHS.map(
    (id) => `<option value="${id}"${id === chosen ? ' selected' : ''}>${escapeHtml(lengthName(id))}</option>`
  ).join('');
}

/** What a helper may and may not do, in two lines. */
export function limitsHtml() {
  return `<p class="ap-line">${h('hlp.may', 'A helper can look at status and logs, change settings and restart apps, until the time you choose.')}</p>
    <p class="ap-line">${h('hlp.may_not', "They can't open anyone's files or photos, change people, passwords or sign-in, or delete anything.")}</p>`;
}

/** The dialog's inside: the form, or the sign-in made, with its password shown this once. */
export function addHelperHtml(done = null) {
  const head = `<h2 class="account-h" id="hlp-title">${h('hlp.title', 'Add a helper')}</h2>`;
  if (done) {
    const ends = formatDateTime(Number(done.helper.ends_at) * 1000);
    return `${head}
      <p class="ap-line">${h('hlp.made', '{name} can sign in until {date}.', { name: done.helper.display_name, date: ends })}</p>
      <dl class="hlp-signin">
        <dt>${h('hlp.username', 'Sign-in name')}</dt><dd><code>${escapeHtml(done.helper.username)}</code></dd>
        <dt>${h('hlp.password', 'Password')}</dt><dd><code data-hlp-password>${escapeHtml(done.password)}</code></dd>
      </dl>
      <p class="ap-line">${h('hlp.once', 'The password is shown only now. Give it to the helper in person or by a message only they read.')}</p>
      <div class="ap-actions"><button type="button" class="btn-pill-toggle" data-hlp-copy>${h('hlp.copy', 'Copy sign-in name and password')}</button><button type="button" class="btn-pill-toggle is-primary" data-hlp-close>${h('ap.close', 'Done')}</button></div>`;
  }
  return `${head}${limitsHtml()}
    <div class="ap-body">
      <label class="ap-field">${h('hlp.name', 'Name')}<input type="text" class="tz-text-input" data-hlp-name maxlength="60" autocomplete="off" required></label>
      <label class="ap-field">${h('hlp.length', 'How long')}<select class="tz-text-input" data-hlp-length>${lengthsHtml()}</select></label>
      <label class="ap-field">${h('hlp.note', 'Note (only administrators see it)')}<input type="text" class="tz-text-input" data-hlp-note maxlength="200" autocomplete="off"></label>
    </div>
    <div class="ap-actions"><button type="button" class="btn-pill-toggle" data-hlp-close>${h('ap.cancel', 'Cancel')}</button><button type="submit" class="btn-pill-toggle is-primary">${h('hlp.add', 'Add helper')}</button></div>`;
}

/** The More time dialog's inside. */
export function moreTimeHtml(name) {
  return `<h2 class="account-h" id="hlp-title">${h('hlp.more_title', 'More time for {name}', { name })}</h2>
    <p class="ap-line">${h('hlp.more_line', 'Their sign-in then works for this long from now.')}</p>
    <div class="ap-body"><label class="ap-field">${h('hlp.length', 'How long')}<select class="tz-text-input" data-hlp-length>${lengthsHtml()}</select></label></div>
    <div class="ap-actions"><button type="button" class="btn-pill-toggle" data-hlp-close>${h('ap.cancel', 'Cancel')}</button><button type="submit" class="btn-pill-toggle is-primary">${h('hlp.more_time', 'More time')}</button></div>`;
}

/**
 * A small dialog in the People dialogs' style; draw(form) fills it, submit(form) runs on submit
 * and returns whether to close.
 */
function dialog(fill, submit, doc = document) {
  const back = /** @type {HTMLElement | null} */ (doc.activeElement);
  const wrap = Object.assign(doc.createElement('div'), { className: 'ap-backdrop' });
  wrap.innerHTML =
    '<form class="ap-dialog hlp-dialog" role="dialog" aria-modal="true" aria-labelledby="hlp-title" novalidate></form>';
  doc.body.append(wrap);
  const form = /** @type {HTMLFormElement} */ (wrap.firstElementChild);
  let release = () => {};
  const close = () => {
    release();
    wrap.remove();
    back?.focus?.();
  };
  const draw = (inside) => {
    form.innerHTML = inside;
    release();
    release = trapFocus(form, close);
    /** @type {HTMLElement | null} */ (form.querySelector('input, select, [data-hlp-close]'))?.focus();
  };
  form.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest('button');
    if (el?.hasAttribute('data-hlp-close')) close();
  });
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      if (await submit(form, draw)) close();
    } catch (err) {
      showToast(/** @type {Error} */ (err).message, 'error');
    }
  });
  draw(fill);
  return { wrap, form, close };
}

/** Add a helper: name, how long, a note; then the sign-in name and password, shown once. */
export function openAddHelper(onDone, doc = document) {
  return dialog(
    addHelperHtml(),
    async (form, draw) => {
      const q = (sel) => /** @type {HTMLInputElement} */ (form.querySelector(sel));
      const name = q('[data-hlp-name]').value.trim();
      if (!name) {
        showToast(t('hlp.need_name', 'Write the helper’s name first.'), 'error');
        return false;
      }
      const done = await api.post('/api/helpers', {
        name,
        length: q('[data-hlp-length]').value,
        note: q('[data-hlp-note]').value.trim(),
      });
      draw(addHelperHtml(done));
      form
        .querySelector('[data-hlp-copy]')
        ?.addEventListener('click', () =>
          copyText(`${done.helper.username}\n${done.password}`).then(() => showToast(t('ap.copied', 'Copied.'), 'info'))
        );
      onDone?.();
      return false;
    },
    doc
  );
}

/** More time for one helper. */
export function openMoreTime(user, onDone, doc = document) {
  return dialog(
    moreTimeHtml(user.display_name || user.username),
    async (form) => {
      const length = /** @type {HTMLSelectElement} */ (form.querySelector('[data-hlp-length]')).value;
      const row = await api.post(`/api/helpers/${encodeURIComponent(user.id)}/more-time`, { length });
      showToast(
        t('hlp.more_done', '{name} can sign in until {date}.', {
          name: row.display_name,
          date: formatDateTime(Number(row.ends_at) * 1000),
        }),
        'success'
      );
      onDone?.();
      return true;
    },
    doc
  );
}

/** Ends one helper's sign-in now, after asking. */
export function askEndHelper(user, onDone) {
  const name = user.display_name || user.username;
  showDangerConfirm(
    t('hlp.end_title', 'End {name}’s access now?', { name }),
    t('hlp.end_msg', 'They are signed out everywhere at once. You can give them more time later.'),
    async () => {
      try {
        await api.post(`/api/helpers/${encodeURIComponent(user.id)}/end`, {});
        showToast(t('hlp.ended', '{name} can no longer sign in.', { name }), 'success');
        onDone?.();
      } catch (err) {
        showToast(err instanceof ApiError ? err.message : String(err), 'error');
      }
    },
    null,
    { okText: t('hlp.end_now', 'End now') }
  );
}

/**
 * Puts "Add a helper" beside "Add a person" (once) and wires each helper row's buttons.
 * @param {HTMLElement} rows the People list
 * @param {Record<string, any>} people the people by id
 * @param {() => void} reload
 */
export function wireHelpers(rows, people, reload, doc = document) {
  const add = doc.getElementById('btn-add-user');
  if (add && !doc.getElementById('btn-add-helper')) {
    const btn = Object.assign(doc.createElement('button'), {
      type: 'button',
      id: 'btn-add-helper',
      className: 'btn-pill-toggle users-bar-btn',
      textContent: t('hlp.add_button', 'Add a helper'),
      title: t('hlp.add_hint', 'A sign-in for someone helping you, for a limited time'),
    });
    add.before(btn);
  }
  const btn = doc.getElementById('btn-add-helper');
  if (btn) btn.onclick = () => openAddHelper(reload, doc);
  rows.querySelectorAll('[data-helper-more]').forEach((el) => {
    const b = /** @type {HTMLElement} */ (el);
    b.onclick = () =>
      people[b.dataset.helperMore || ''] && openMoreTime(people[b.dataset.helperMore || ''], reload, doc);
  });
  rows.querySelectorAll('[data-helper-end]').forEach((el) => {
    const b = /** @type {HTMLElement} */ (el);
    b.onclick = () => people[b.dataset.helperEnd || ''] && askEndHelper(people[b.dataset.helperEnd || ''], reload);
  });
}
