/**
 * "Find subtitles online" from a film's page (Videos P2): a small dialog in the Videos window that
 * searches OpenSubtitles in a language (POST /api/videos/subtitles/search) with the person's own
 * account or the household's, and keeps the chosen subtitle (POST /api/videos/subtitles/download).
 * The NAS keeps it in its own data folder by the video's path, never next to the video, and the
 * player lists it from then on. While the drive sleeps the NAS searches by the name only, so
 * opening this wakes nothing. Loaded only when the button is pressed.
 */
import { api } from '../../api.js';
import { currentLocale, formatNumber } from '../../format.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const LANGS = ['en', 'de', 'fr', 'es', 'zh', 'it', 'pt', 'nl', 'ja', 'ko', 'ru', 'pl', 'sv', 'tr', 'ar'];

function langName(code) {
  try {
    return new Intl.DisplayNames([currentLocale()], { type: 'language' }).of(code) || code;
  } catch {
    return code;
  }
}

/** The dialog's inside before a search. */
export function subsHtml(title, lang) {
  return html`<div class="vapp-dialog-card">
    <h4 class="vapp-h" id="vsubs-title">${t('vmeta.subs_title', 'Subtitles for {title}', { title })}</h4>
    <div class="vapp-tools">
      <label class="vapp-field"><span>${t('vmeta.subs_lang', 'Language')}</span>
        <select class="vapp-select" data-vsubs-lang>${LANGS.map((l) => html`<option value="${l}" ${l === lang ? 'selected' : ''}>${langName(l)}</option>`)}</select>
      </label>
      <button type="button" class="btn-pill-toggle is-primary" data-vsubs-search>${t('vmeta.subs_search', 'Search')}</button>
      <button type="button" class="btn-pill-toggle is-ghost" data-vsubs-close>${t('vmeta.subs_close', 'Close')}</button>
    </div>
    <p class="vapp-note is-top" data-vsubs-said role="status" aria-live="polite"></p>
    <ul class="vsubs-list" role="list" data-vsubs-results></ul>
    <p class="vapp-note">${t('vmeta.subs_kept', 'Subtitles you choose are kept on this Kiboto for everyone who may watch this video, never in its folder. The player lists them under Subtitles.')}</p>
  </div>`;
}

/** The found subtitles (the NAS puts the ones made for this very file first). */
export function resultsHtml(results) {
  return html`${results.slice(0, 20).map(
    (r) => html`<li class="vsubs-row">
      <span class="vsubs-text">
        <span class="vsubs-name">${r.name || r.release || String(r.file_id)}</span>
        <span class="vapp-sub">${[
          langName(r.language || ''),
          r.hash_match ? t('vmeta.subs_match', 'Made for this file') : '',
          r.hearing_impaired ? t('vmeta.subs_hi', 'For the hard of hearing') : '',
          r.downloads ? t('vmeta.subs_downloads', 'Downloads: {n}', { n: formatNumber(r.downloads) }) : '',
        ]
          .filter(Boolean)
          .join(' · ')}</span>
      </span>
      <button type="button" class="btn-pill-toggle is-small" data-vsubs-get="${r.file_id}" data-vsubs-lang-of="${r.language || ''}">${t('vmeta.subs_get', 'Keep')}</button>
    </li>`
  )}`;
}

/**
 * Opens the dialog over the window's content. opts: {root, path, title, opener?}; returns {close()}.
 */
export function openSubs(opts) {
  const box = document.createElement('div');
  box.className = 'vapp-dialog';
  box.setAttribute('role', 'dialog');
  box.setAttribute('aria-modal', 'true');
  box.setAttribute('aria-labelledby', 'vsubs-title');
  const ui = String(currentLocale() || 'en').slice(0, 2);
  box.innerHTML = String(subsHtml(opts.title, LANGS.includes(ui) ? ui : 'en'));
  opts.root.appendChild(box);
  const said = /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-said]'));
  const list = /** @type {HTMLElement} */ (box.querySelector('[data-vsubs-results]'));
  const lang = () => /** @type {HTMLSelectElement} */ (box.querySelector('[data-vsubs-lang]')).value;
  const say = (text) => {
    said.textContent = text;
  };

  async function search() {
    say(t('vmeta.subs_searching', 'Searching…'));
    list.innerHTML = '';
    try {
      const r = await api.post('/api/videos/subtitles/search', { path: opts.path, language: lang() });
      const results = (r && r.results) || [];
      if (!results.length) return say(t('vmeta.subs_none', 'No subtitles found in this language.'));
      say(
        r.by_name
          ? t('vmeta.subs_by_name', 'The drive is asleep, so the search went by the name only.')
          : t('vmeta.subs_found', 'Subtitles found: {n}', { n: results.length })
      );
      list.innerHTML = String(resultsHtml(results));
    } catch (err) {
      say(t('vmeta.subs_failed', 'The search failed: {error}', { error: /** @type {any} */ (err)?.message || '' }));
    }
  }

  async function keep(btn) {
    btn.disabled = true;
    say(t('vmeta.subs_getting', 'Downloading…'));
    try {
      const r = await api.post('/api/videos/subtitles/download', {
        path: opts.path,
        file_id: Number(btn.dataset.vsubsGet),
        language: btn.dataset.vsubsLangOf || lang(),
      });
      say(
        t('vmeta.subs_kept_one', 'Kept as {name}. Play the video and choose it under Subtitles.', {
          name: r.saved || '',
        })
      );
    } catch (err) {
      btn.disabled = false;
      say(
        t('vmeta.subs_failed_get', 'It could not be downloaded: {error}', {
          error: /** @type {any} */ (err)?.message || '',
        })
      );
    }
  }

  function close() {
    box.remove();
    opts.opener?.focus?.();
  }

  box.addEventListener('keydown', (e) => {
    e.stopPropagation(); // typing here never reaches the window's own keys
    if (e.key === 'Escape') close();
  });
  box.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    if (el === box || el.closest('[data-vsubs-close]')) return close();
    if (el.closest('[data-vsubs-search]')) return search();
    const get = /** @type {HTMLButtonElement | null} */ (el.closest('[data-vsubs-get]'));
    if (get) keep(get);
  });
  /** @type {HTMLElement | null} */ (box.querySelector('[data-vsubs-lang]'))?.focus();
  return { close };
}
