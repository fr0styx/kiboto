/**
 * Sign in on a TV with Kiboto (mkt-u): Jellyfin's own Quick Connect, approved from Kiboto.
 * Video settings › TV (administrators): the household switch "Sign in on TVs with Kiboto" (off by
 * default; off leaves the accounts, which an administrator may then remove). My account › TV (every
 * person who uses Jellyfin on the TV, phones too): "Use codes for TVs" once for an account that was
 * there before, then a box for the 6 digits the TV shows. PUT /api/videos/tv/quick,
 * POST /api/videos/tv/quick/remove, POST /api/videos/tv/me/quick and /me/quick/codes
 * (backend/api/jellyfin_tv.py, backend/services/jellyfin_quick.py).
 */
import { html } from '../html.js';
import { t } from '../i18n.js';

const SHAPE = /^[0-9]{6}$/;

/** Video settings › TV, for an administrator once Kiboto is connected: the switch, and what stays. */
export function quickAdminHtml(tv) {
  if (!tv.admin || !tv.connected || !tv.running) return '';
  const left =
    !tv.quick && tv.quick_left
      ? html`<p class="vset-n">${t('jqc.left', 'Jellyfin accounts kept for TV codes: {count}. They stay until you remove them.', { count: tv.quick_left })}</p>
        <div class="vset-acts"><button type="button" class="vset-btn" data-jqc="remove">${t('jqc.remove', 'Remove these accounts')}</button></div>
        <div class="vset-more" data-jqc-sure hidden><p class="vset-n">${t('jqc.remove_sure', 'They are deleted in Jellyfin, with what they watched there. Accounts that were there before stay.')}</p>
          <div class="vset-acts"><button type="button" class="vset-btn" data-jqc="remove-yes">${t('jqc.remove_yes', 'Delete accounts')}</button>
          <button type="button" class="vset-btn" data-jqc="remove-no">${t('common.cancel', 'Cancel')}</button></div></div>`
      : '';
  return html`<div class="vset-rule"></div>
    <label class="vset-line"><span class="vset-l"><b>${t('jqc.house', 'Sign in on TVs with Kiboto')}</b><small>${t('jqc.house_note', 'Every adult gets a Jellyfin account Kiboto keeps; kids once an adult turns them on. On the TV, choose Quick Connect; each person types its code in My account. Turning this off leaves the accounts.')}</small></span>
      <input type="checkbox" role="switch" class="vset-sw" data-jqc-house aria-label="${t('jqc.house', 'Sign in on TVs with Kiboto')}" data-i18n-aria-label="jqc.house" ${tv.quick ? 'checked' : ''}></label>
    ${left}`;
}

/**
 * The switch and the removal inside Video settings › TV. ctx: {http, redraw(call, focus)} from
 * videos-tv.js. Returns {destroy()}.
 * @param {HTMLElement} body
 */
export function bindQuickAdmin(body, ctx) {
  function onChange(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (!el.matches?.('[data-jqc-house]')) return;
    el.disabled = true;
    ctx
      .redraw(() => ctx.http.put('/api/videos/tv/quick', { on: el.checked }), '[data-jqc-house]')
      .then((tv) => {
        if (tv) return;
        el.checked = !el.checked;
        el.disabled = false;
      });
  }
  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-jqc]');
    if (!el || !body.contains(el)) return;
    const sure = /** @type {HTMLElement | null} */ (body.querySelector('[data-jqc-sure]'));
    const what = el.dataset.jqc;
    if (what === 'remove' && sure) {
      sure.hidden = false;
      /** @type {HTMLElement | null} */ (sure.querySelector('[data-jqc="remove-yes"]'))?.focus();
    } else if (what === 'remove-no' && sure) {
      sure.hidden = true;
    } else if (what === 'remove-yes') {
      el.setAttribute('disabled', '');
      ctx
        .redraw(() => ctx.http.post('/api/videos/tv/quick/remove', {}), '[data-jqc-house]')
        .then((tv) => {
          if (!tv) el.removeAttribute('disabled');
        });
    }
  }
  body.addEventListener('change', onChange);
  body.addEventListener('click', onClick);
  return {
    destroy() {
      body.removeEventListener('change', onChange);
      body.removeEventListener('click', onClick);
    },
  };
}

/** My account › TV: the code box, or the one step before it. me = GET /api/videos/tv/me. */
export function myQuickHtml(me) {
  if (!me.quick) return '';
  if (!me.quick_ready)
    return html`<div class="jtv-form">
      <p class="kb-sub">${t('jqc.codes_note', 'To sign a TV in with a code, Kiboto keeps a password for your Jellyfin account that only it knows. TVs signed in with your current Jellyfin password sign out.')}</p>
      <div class="jtv-acts"><button type="button" class="btn-pill-toggle" data-jqc-codes>${t('jqc.codes', 'Use codes for TVs')}</button></div>
    </div>`;
  return html`<form class="jtv-form" data-jqc-code novalidate>
      <label class="jtv-field"><span>${t('jqc.code', 'Code on the TV')}</span>
        <input type="text" class="tz-select-input" name="code" inputmode="numeric" autocomplete="one-time-code" spellcheck="false" maxlength="9" required></label>
      <p class="kb-sub">${t('jqc.code_note', 'In Jellyfin on the TV, choose Quick Connect and type the 6 digits it shows here. The TV signs in as you.')}</p>
      <div class="jtv-acts"><button type="submit" class="btn-pill-toggle">${t('jqc.sign_in', 'Sign in on a TV')}</button></div>
    </form>`;
}

/**
 * The code box's behaviour in My account › TV. ctx: {http, draw(me), say(text), failed(err)} from my-tv.js.
 * @param {HTMLElement} mount
 */
export function bindMyQuick(mount, ctx) {
  mount.addEventListener('submit', async (e) => {
    const form = /** @type {HTMLFormElement} */ (e.target);
    if (!form.matches?.('[data-jqc-code]')) return;
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (form.elements.namedItem('code'));
    const code = input.value.replace(/[\s-]/g, '');
    if (!SHAPE.test(code)) {
      ctx.say(t('jqc.shape', 'Type the 6 digits the TV shows.'));
      input.focus();
      return;
    }
    const button = form.querySelector('button[type="submit"]');
    button?.setAttribute('disabled', '');
    try {
      ctx.draw(await ctx.http.post('/api/videos/tv/me/quick', { code }));
      ctx.say(t('jqc.done', 'The TV is signed in.'));
    } catch (err) {
      button?.removeAttribute('disabled');
      ctx.failed(err);
    }
  });
  mount.addEventListener('click', async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest?.('[data-jqc-codes]');
    if (!el) return;
    el.setAttribute('disabled', '');
    try {
      ctx.draw(await ctx.http.post('/api/videos/tv/me/quick/codes', {}));
      /** @type {HTMLElement | null} */ (mount.querySelector('[data-jqc-code] input'))?.focus();
      ctx.say(t('jqc.ready', 'Ready. Type the code your TV shows.'));
    } catch (err) {
      el.removeAttribute('disabled');
      ctx.failed(err);
    }
  });
}
