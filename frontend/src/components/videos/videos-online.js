/**
 * Videos → Library → Online details (Videos P2), for administrators:
 *
 * - Film and show details: the household's TMDb key (sent once, never shown again: the page only
 *   learns that one is set, with a Remove button), "fetch in the background" (on once a key is set),
 *   episode names from TVmaze (off), whose age ratings the cards show, and how fetching goes.
 * - Subtitles online: the household's OpenSubtitles account. People who set their own in My account
 *   keep using theirs.
 * - Age limits: each person's highest rating, on top of folder permissions; nobody has one until an
 *   administrator sets it. Videos without a known rating are hidden from a person with a limit unless
 *   "allow videos without a rating" is ticked.
 *
 * GET/PUT /api/videos/online (system:config) and GET /api/videos/ratings, PUT /api/videos/ratings/{name}
 * (users:write). Loaded only when the view opens.
 */
import { api } from '../../api.js';
import { formatBytes } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showDangerConfirm, showToast } from '../../toast.js';
import { ago } from './videos-library.js';

const COUNTRY_NAMES = () => ({
  US: t('vonl.c_us', 'United States'),
  GB: t('vonl.c_gb', 'United Kingdom'),
  DE: t('vonl.c_de', 'Germany'),
  FR: t('vonl.c_fr', 'France'),
  ES: t('vonl.c_es', 'Spain'),
});

/** Both parts the person may see; a part they may not set is null. */
export async function loadOnline(get, caps) {
  const ask = (url) =>
    Promise.resolve()
      .then(() => get(url))
      .catch(() => null);
  const [online, ratings] = await Promise.all([
    caps.online ? ask('/api/videos/online') : null,
    caps.limits ? ask('/api/videos/ratings') : null,
  ]);
  return { online, ratings };
}

/** How fetching goes, in words. */
export function statusText(st) {
  if (!st) return '';
  const errors = {
    key_refused: t('vonl.err_refused', 'TMDb refused the key. Check it and save it again.'),
    rate_limited: t('vonl.err_wait', 'TMDb asked Kiboto to slow down. Fetching goes on by itself later.'),
    unreachable: t('vonl.err_net', 'TMDb could not be reached. Kiboto tries again later.'),
    failed: t('vonl.err_failed', 'Fetching stopped with an error. Kiboto tries again later.'),
  };
  const parts = [
    st.running
      ? t('vonl.running', 'Fetching now…')
      : t('vonl.found', 'Films and shows found: {n} of {total}.', { n: st.matched || 0, total: st.titles || 0 }),
  ];
  if (st.waiting) parts.push(t('vonl.waiting', 'Still to fetch: {n}.', { n: st.waiting }));
  if (st.last_run) parts.push(t('vonl.last', 'Last fetched {when}.', { when: ago(st.last_run) }));
  parts.push(
    t('vonl.cache', 'Pictures: {used} of {cap}.', {
      used: formatBytes(st.cache_bytes || 0, { decimals: 0 }),
      cap: formatBytes(st.cache_cap || 0, { decimals: 0 }),
    })
  );
  return [errors[st.error] || '', ...parts].filter(Boolean).join(' ');
}

function secretRow(service, field, label, set, extra = '') {
  return set
    ? html`<div class="vonl-row"><span class="vonl-set">${label}: ${t('vonl.is_set', 'set')}</span>
        <button type="button" class="btn-pill-toggle is-small is-ghost" data-vonl-remove="${service}:${field}">${t('vonl.remove', 'Remove')}</button></div>`
    : html`<label class="vonl-field"><span>${label}</span>
        <input type="password" class="vonl-input" data-vonl="${service}:${field}" autocomplete="off" spellcheck="false" maxlength="1000" ${extra}></label>`;
}

function tmdbHtml(o) {
  const tm = o.tmdb || {};
  const names = COUNTRY_NAMES();
  return html`<section class="vonl-card" aria-labelledby="vonl-tmdb">
    <h4 class="vapp-h" id="vonl-tmdb">${t('vonl.tmdb_title', 'Film and show details')}</h4>
    <p class="vapp-note is-top">${t('vonl.tmdb_desc', 'Posters, plots, genres and age ratings from TMDb for the films and shows in your folders. Kiboto sends only the titles and years it reads from the file names, never a file. Nothing is written into your folders. Get a free key at themoviedb.org.')}</p>
    ${secretRow('tmdb', 'key', t('vonl.tmdb_field', 'TMDb API key'), tm.key_set)}
    ${
      tm.key_set
        ? html`<label class="vonl-check"><input type="checkbox" data-vonl-switch="tmdb:fetch" ${tm.fetch ? 'checked' : ''}> ${t('vonl.fetch', 'Fetch details in the background')}</label>
          <label class="vonl-check"><input type="checkbox" data-vonl-switch="tmdb:tvmaze" ${tm.tvmaze ? 'checked' : ''}> ${t('vonl.tvmaze', 'Episode names from TVmaze (no key needed)')}</label>
          <label class="vonl-field is-inline"><span>${t('vonl.country', 'Age ratings shown from')}</span>
            <select class="vapp-select" data-vonl-country>${(o.countries || Object.keys(names)).map((c) => html`<option value="${c}" ${tm.country === c ? 'selected' : ''}>${names[c] || c}</option>`)}</select></label>
          <p class="vonl-status" role="status" aria-live="polite" data-vonl-status>${statusText(o.status)}</p>
          <div class="vapp-actions"><button type="button" class="btn-pill-toggle is-small" data-vonl-fetch title="${tm.fetch ? '' : t('vonl.fetch_off', 'Turn on “Fetch details in the background” first')}" ${tm.fetch ? '' : 'disabled'}>${t('vonl.fetch_now', 'Fetch now')}</button></div>`
        : html`<div class="vapp-actions"><button type="button" class="btn-pill-toggle is-primary" data-vonl-save="tmdb">${t('vonl.save_it', 'Save key')}</button></div>`
    }
    <p class="vapp-note vapp-credit">${t('vmeta.credit', 'Details and pictures from TMDb. This product uses the TMDB API but is not endorsed or certified by TMDB.')}${tm.tvmaze ? html` ${t('vonl.tvmaze_credit', 'Episode names from TVmaze (CC BY-SA).')}` : ''}</p>
  </section>`;
}

function subsHtml(o) {
  const os = o.opensubtitles || {};
  return html`<section class="vonl-card" aria-labelledby="vonl-subs">
    <h4 class="vapp-h" id="vonl-subs">${t('vonl.subs_title', 'Subtitles online')}</h4>
    <p class="vapp-note is-top">${t('vonl.subs_desc', 'One OpenSubtitles account for the household, so everyone can find subtitles from a film’s page or the player. People who set their own account in My account keep using it. Found subtitles are kept on the NAS, never in your video folders.')}</p>
    ${secretRow('opensubtitles', 'key', t('vonl.subs_field', 'OpenSubtitles API key'), os.key_set)}
    ${
      os.key_set
        ? html`${os.username ? html`<div class="vonl-row"><span class="vonl-set">${t('vonl.subs_user_is', 'Account: {name}', { name: os.username })}</span></div>` : html`<label class="vonl-field"><span>${t('vonl.subs_user', 'User name (optional, for more downloads a day)')}</span><input type="text" class="vonl-input" data-vonl="opensubtitles:username" autocomplete="off" spellcheck="false" maxlength="100"></label>`}
          ${secretRow('opensubtitles', 'password', t('vonl.subs_pw', 'Password'), os.password_set, 'autocomplete="new-password"')}
          ${!os.username || !os.password_set ? html`<div class="vapp-actions"><button type="button" class="btn-pill-toggle" data-vonl-save="opensubtitles">${t('vonl.save_account', 'Save account')}</button></div>` : ''}`
        : html`<div class="vapp-actions"><button type="button" class="btn-pill-toggle is-primary" data-vonl-save="opensubtitles">${t('vonl.save_it', 'Save key')}</button></div>`
    }
  </section>`;
}

/** The value a person's limit choice carries: "US:13", or "" for no limit. */
export function limitValue(lim) {
  return lim ? `${lim.country}:${lim.max_age}` : '';
}

function personHtml(p, choices) {
  const names = COUNTRY_NAMES();
  const v = limitValue(p.limit);
  return html`<li class="vonl-person">
    <span class="vonl-who"><span class="vlib-name">${p.display_name}</span><span class="vapp-sub">${p.username}</span></span>
    <span class="vonl-person-set">
      <label class="vonl-field is-inline"><span class="vonl-sr">${t('vonl.limit_for', 'Age limit for {name}', { name: p.display_name })}</span>
        <select class="vapp-select" data-vonl-limit="${p.username}">
          <option value="" ${v ? '' : 'selected'}>${t('vonl.no_limit', 'No limit')}</option>
          ${Object.entries(choices).map(
            ([c, list]) =>
              html`<optgroup label="${names[c] || c}">${list.map(
                (r) =>
                  html`<option value="${c}:${r.age}" ${v === `${c}:${r.age}` ? 'selected' : ''}>${t('vonl.up_to', 'Up to {rating}', { rating: r.rating })} (${names[c] || c})</option>`
              )}</optgroup>`
          )}
        </select></label>
      <label class="vonl-check"><input type="checkbox" data-vonl-unrated="${p.username}" ${p.limit && p.limit.unrated ? 'checked' : ''} ${p.limit ? '' : 'disabled'}> ${t('vonl.unrated', 'Allow videos without a rating')}</label>
    </span>
  </li>`;
}

function limitsHtml(r) {
  return html`<section class="vonl-card" aria-labelledby="vonl-limits">
    <h4 class="vapp-h" id="vonl-limits">${t('vonl.limits_title', 'Age limits')}</h4>
    <p class="vapp-note is-top">${t('vonl.limits_desc', 'On top of folder permissions: a person with a limit sees and plays only films and shows rated up to it, in Videos and in File Explorer. Nobody has a limit until you set one. Home videos always show when their folder is marked as home videos (or is a camera folder such as DCIM); other videos without a known rating count as unrated.')}</p>
    ${r.details_on ? '' : html`<p class="vonl-warn" data-vonl-nokey>${t('vonl.limits_nodetails', 'Without a TMDb key no video has a rating, so a person with a limit sees only what “Allow videos without a rating” lets through.')}</p>`}
    <ul class="vonl-people" role="list">${(r.people || []).map((p) => personHtml(p, r.choices || {}))}</ul>
  </section>`;
}

/** The whole view. d = loadOnline()'s {online, ratings}. */
export function onlineHtml(d) {
  if (!d || (!d.online && !d.ratings)) {
    return html`<div class="vapp-empty"><p>${t('vonl.not_allowed', 'Only administrators set these.')}</p></div>`;
  }
  return html`<div class="vonl">
    ${d.online ? tmdbHtml(d.online) : ''}
    ${d.online ? subsHtml(d.online) : ''}
    ${d.ratings ? limitsHtml(d.ratings) : ''}
  </div>`;
}

/** What Save sends for a service: only the fields typed in. */
export function typed(body, service) {
  /** @type {Record<string, string>} */
  const out = {};
  body.querySelectorAll(`[data-vonl^="${service}:"]`).forEach((el) => {
    const input = /** @type {HTMLInputElement} */ (el);
    const field = String(input.dataset.vonl).split(':')[1];
    const value = field === 'password' ? input.value : input.value.trim();
    if (value) out[field] = value;
  });
  return out;
}

/** The view's behaviour inside host.body; host.reload() reads it again. Returns {destroy()}. */
export function bindOnline(host) {
  const put = (body) => api.put('/api/videos/online', body);

  async function act(fn, ok) {
    try {
      await fn();
      if (ok) showToast(ok, 'success');
      host.reload();
    } catch (err) {
      showToast(
        t('vonl.failed', 'Could not save: {error}', { error: /** @type {any} */ (err)?.message || '' }),
        'error'
      );
    }
  }

  function save(service) {
    const change = typed(host.body, service);
    if (!Object.keys(change).length) {
      showToast(t('vonl.type_first', 'Type it in first.'), 'error');
      return;
    }
    act(() => put({ [service]: change }), t('vonl.saved', 'Saved.'));
  }

  function remove(service, field) {
    const what =
      service === 'tmdb'
        ? t('vonl.remove_tmdb', 'Fetching stops. Details already fetched stay until they are pruned.')
        : t('vonl.remove_subs', 'People without their own account can no longer find subtitles online.');
    showDangerConfirm(
      t('vonl.remove_title', 'Remove it?'),
      what,
      () => act(() => put({ [service]: { [field]: '' } }), t('vonl.removed', 'Removed.')),
      null,
      { okText: t('vonl.remove', 'Remove') }
    );
  }

  function setLimit(name) {
    const sel = /** @type {HTMLSelectElement | null} */ (
      host.body.querySelector(`[data-vonl-limit="${CSS.escape(name)}"]`)
    );
    const box = /** @type {HTMLInputElement | null} */ (
      host.body.querySelector(`[data-vonl-unrated="${CSS.escape(name)}"]`)
    );
    const [country, age] = String(sel?.value || '').split(':');
    const body = country
      ? { country, max_age: Number(age), unrated: Boolean(box?.checked) }
      : { country: null, max_age: null, unrated: false };
    act(
      () => api.put(`/api/videos/ratings/${encodeURIComponent(name)}`, body),
      t('vonl.limit_saved', 'Age limit saved.')
    );
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest('[data-vonl-save],[data-vonl-remove],[data-vonl-fetch]');
    if (!el) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vonlSave) save(d.vonlSave);
    else if (d.vonlRemove) {
      const [service, field] = d.vonlRemove.split(':');
      remove(service, field);
    } else if ('vonlFetch' in d)
      act(() => api.post('/api/videos/online/fetch', {}), t('vonl.fetch_soon', 'Fetching starts in a moment.'));
  }

  function onChange(e) {
    const el = /** @type {HTMLInputElement} */ (e.target);
    const d = el.dataset || {};
    if (d.vonlSwitch) {
      const [service, field] = d.vonlSwitch.split(':');
      act(() => put({ [service]: { [field]: el.checked } }));
    } else if ('vonlCountry' in d) act(() => put({ tmdb: { country: el.value } }));
    else if (d.vonlLimit) setLimit(d.vonlLimit);
    else if (d.vonlUnrated) setLimit(d.vonlUnrated);
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('change', onChange);
  return {
    destroy() {
      host.body.removeEventListener('click', onClick);
      host.body.removeEventListener('change', onChange);
    },
  };
}
