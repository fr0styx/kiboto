/**
 * Video settings → Online details and Age limits and family (Videos P2), for administrators:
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
 * (users:write). Loaded only when Video settings open (videos-settings.js puts the cards in its sections).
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
        <button type="button" class="vset-link" data-vonl-remove="${service}:${field}">${t('vonl.remove', 'Remove')}</button></div>`
    : html`<label class="vonl-field"><span>${label}</span>
        <input type="password" class="vonl-input" data-vonl="${service}:${field}" autocomplete="off" spellcheck="false" maxlength="1000" ${extra}></label>`;
}

const sw = (service, field, on) =>
  html`<input type="checkbox" role="switch" class="vset-sw" data-vonl-switch="${service}:${field}" ${on ? 'checked' : ''}>`;

function lineHtml(label, note, control) {
  return html`<label class="vset-line"><span class="vset-l"><b>${label}</b>${note ? html`<small>${note}</small>` : ''}</span>${control}</label>`;
}

/** TMDb: the key (set, with Remove; or a field and Save key), fetching, TVmaze, ratings' country. */
export function tmdbHtml(o) {
  const tm = o.tmdb || {};
  const names = COUNTRY_NAMES();
  if (!tm.key_set)
    return html`<div class="vset-box">
      <p class="vset-n">${t('vonl.tmdb_desc', 'Posters, plots, genres and age ratings from TMDb for the films and shows in your folders. Kiboto sends only the titles and years it reads from the file names, never a file. Nothing is written into your folders. Get a free key at themoviedb.org.')}</p>
      ${secretRow('tmdb', 'key', t('vonl.tmdb_field', 'TMDb API key'), false)}
      <div class="vset-acts"><button type="button" class="vset-btn is-primary" data-vonl-save="tmdb">${t('vonl.save_it', 'Save key')}</button></div>
    </div>
    ${lineHtml(
      t('vsg.tvmaze_full', 'TV show details from TVmaze'),
      t('vsg.tvmaze_note', 'Show posters, plots, genres, episode names, air dates and summaries. No key needed.'),
      sw('tmdb', 'tvmaze', tm.tvmaze)
    )}
    ${
      tm.tvmaze
        ? html`<p class="vset-n" role="status" aria-live="polite" data-vonl-status>${statusText(o.status)}</p>
          <div class="vset-acts"><button type="button" class="vset-btn" data-vonl-fetch>${t('vonl.fetch_now', 'Fetch now')}</button></div>`
        : ''
    }`;
  return html`<div class="vset-box is-row"><span class="vset-l"><b>${t('vonl.tmdb_field', 'TMDb API key')}</b><small class="vset-mono">${t('vonl.is_set', 'set')}</small></span>
      <button type="button" class="vset-link" data-vonl-remove="tmdb:key">${t('vonl.remove', 'Remove')}</button></div>
    ${lineHtml(t('vonl.fetch', 'Fetch details in the background'), t('vsg.fetch_note', 'Posters, plots and age ratings.'), sw('tmdb', 'fetch', tm.fetch))}
    ${lineHtml(t('vsg.tvmaze', 'Episode names from TVmaze'), t('vsg.no_key', 'No key needed.'), sw('tmdb', 'tvmaze', tm.tvmaze))}
    ${lineHtml(
      t('vsg.country', 'Age ratings from'),
      '',
      html`<select class="vapp-select vset-select" data-vonl-country>${(o.countries || Object.keys(names)).map((c) => html`<option value="${c}" ${tm.country === c ? 'selected' : ''}>${names[c] || c}</option>`)}</select>`
    )}
    <p class="vset-n" role="status" aria-live="polite" data-vonl-status>${statusText(o.status)}</p>
    <div class="vset-acts"><button type="button" class="vset-btn" data-vonl-fetch title="${tm.fetch ? '' : t('vonl.fetch_off', 'Turn on “Fetch details in the background” first')}" ${tm.fetch ? '' : 'disabled'}>${t('vonl.fetch_now', 'Fetch now')}</button></div>`;
}

/** The household's OpenSubtitles account: its fields, then Save (what the box's Change opens). */
function subsFields(os) {
  return html`${secretRow('opensubtitles', 'key', t('vonl.subs_field', 'OpenSubtitles API key'), os.key_set)}
    ${
      os.key_set
        ? html`${os.username ? '' : html`<label class="vonl-field"><span>${t('vonl.subs_user', 'User name (optional, for more downloads a day)')}</span><input type="text" class="vonl-input" data-vonl="opensubtitles:username" autocomplete="off" spellcheck="false" maxlength="100"></label>`}
          ${secretRow('opensubtitles', 'password', t('vonl.subs_pw', 'Password'), os.password_set, 'autocomplete="new-password"')}
          ${!os.username || !os.password_set ? html`<div class="vset-acts"><button type="button" class="vset-btn" data-vonl-save="opensubtitles">${t('vonl.save_account', 'Save account')}</button></div>` : ''}`
        : html`<div class="vset-acts"><button type="button" class="vset-btn is-primary" data-vonl-save="opensubtitles">${t('vonl.save_it', 'Save key')}</button></div>`
    }`;
}

/** Subtitles online: a box with the account (and Change, which opens its fields), or the fields. */
export function subsHtml(o) {
  const os = o.opensubtitles || {};
  if (!os.key_set)
    return html`<div class="vset-box"><span class="vset-l"><b>${t('vonl.subs_title', 'Subtitles online')}</b></span>
      <p class="vset-n">${t('vonl.subs_desc', 'One OpenSubtitles account for the household, so everyone can find subtitles from a film’s page or the player. People who set their own account in My account keep using it. Found subtitles are kept on this Kiboto, never in your video folders.')}</p>
      ${subsFields(os)}</div>`;
  const who = os.username
    ? t('vsg.subs_account', 'OpenSubtitles · account {name}', { name: os.username })
    : t('vsg.subs_key', 'OpenSubtitles · key set');
  return html`<div class="vset-box"><div class="vset-row"><span class="vset-l"><b>${t('vonl.subs_title', 'Subtitles online')}</b><small>${who}</small></span>
      <button type="button" class="vset-link" data-vset-toggle="vset-subs" aria-controls="vset-subs" aria-expanded="false">${t('myac.change', 'Change')}</button></div>
    <div class="vset-more" id="vset-subs" hidden>${subsFields(os)}</div></div>`;
}

/** The Online details card: TMDb, then the household's subtitle account. */
export function onlineHtml(o) {
  return html`<div class="vonl">${tmdbHtml(o)}${subsHtml(o)}</div>`;
}

/** The value a person's limit choice carries: "US:13", or "" for no limit. */
export function limitValue(lim) {
  return lim ? `${lim.country}:${lim.max_age}` : '';
}

const COLORS = ['teal', 'amber', 'violet', 'blue', 'green', 'coral'];

function personHtml(p, choices, i) {
  const names = COUNTRY_NAMES();
  const v = limitValue(p.limit);
  const letter = (String(p.display_name || p.username).match(/[\p{L}\p{N}]/u) || ['?'])[0].toUpperCase();
  return html`<li class="vonl-person">
      <span class="vset-av" data-avatar-color="${p.color || COLORS[i % COLORS.length]}" aria-hidden="true">${letter}</span>
      <span class="vlib-name" title="${p.username}">${p.display_name}</span>
      <select class="vapp-select vset-select" data-vonl-limit="${p.username}" aria-label="${t('vonl.limit_for', 'Age limit for {name}', { name: p.display_name })}">
        <option value="" ${v ? '' : 'selected'}>${t('vonl.no_limit', 'No limit')}</option>
        ${Object.entries(choices).map(
          ([c, list]) =>
            html`<optgroup label="${names[c] || c}">${list.map(
              (r) =>
                html`<option value="${c}:${r.age}" ${v === `${c}:${r.age}` ? 'selected' : ''}>${t('vonl.up_to', 'Up to {rating}', { rating: r.rating })} (${names[c] || c})</option>`
            )}</optgroup>`
        )}
      </select>
    </li>
    ${
      p.limit
        ? html`<li class="vonl-unrated"><label class="vset-line"><span class="vset-l"><b>${t('vonl.unrated', 'Allow videos without a rating')}</b></span>
          <input type="checkbox" role="switch" class="vset-sw" data-vonl-unrated="${p.username}" aria-label="${t('vsg.unrated_for', '{name}: allow videos without a rating', { name: p.display_name })}" ${p.limit.unrated ? 'checked' : ''}></label></li>`
        : ''
    }`;
}

/** Age limits: each person with their limit; a person with one gets "Allow videos without a rating". */
export function limitsHtml(r) {
  return html`${r.details_on ? '' : html`<p class="vonl-warn" data-vonl-nokey>${t('vonl.limits_nodetails', 'Without a TMDb key no video has a rating, so a person with a limit sees only what “Allow videos without a rating” lets through.')}</p>`}
    <ul class="vonl-people" role="list">${(r.people || []).map((p, i) => personHtml(p, r.choices || {}, i))}</ul>`;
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
