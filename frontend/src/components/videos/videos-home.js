/**
 * The Videos app's home: Continue watching, Recently added and the person's video folders as
 * posters, a folder's videos and a search by name. Everything comes from GET /api/videos/* (the
 * NAS reads its index and the watch-progress list, never the folders), so opening the app wakes
 * no drive. A poster the NAS can't give without waking a drive is a plain card instead.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

export const SEARCH_DELAY_MS = 250;

/** The name without its extension, for a card. */
export function shownName(name) {
  return String(name || '').replace(/\.[^.]+$/, '') || String(name || '');
}

/** 0–100 in steps of 10, for the bar's width (CSS picks it by data-pct). */
export function pctStep(position, duration) {
  if (!duration || !position) return 0;
  return Math.max(10, Math.min(100, Math.round((position / duration) * 10) * 10));
}

function leftText(p) {
  if (!p || !p.duration || p.finished) return '';
  const left = Math.max(1, Math.ceil((p.duration - (p.position || 0)) / 60));
  return t('vapp.min_left', '{n} min left', { n: left });
}

function folderOf(path) {
  const parts = String(path || '').split('/');
  return parts.length > 2 ? parts[parts.length - 2] : '';
}

/** One film's card; `progress` is the person's place in it ({position, duration, finished}). */
export function cardHtml(item, sub = '') {
  const p = item.progress || (item.position != null ? item : null);
  const pct = p && !p.finished ? pctStep(p.position, p.duration) : 0;
  return html`<li class="vapp-item">
    <button type="button" class="vapp-card" data-vapp-open="${item.path}" data-vapp-name="${item.name}" title="${item.path}">
      <span class="vapp-poster" aria-hidden="true">
        ${item.poster_url ? html`<img class="vapp-img" src="${item.poster_url}" alt="" loading="lazy" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
        ${p && p.finished ? html`<span class="vapp-done">${t('vapp.watched', 'Watched')}</span>` : ''}
        ${pct ? html`<span class="vapp-bar"><span class="vapp-fill" data-pct="${pct}"></span></span>` : ''}
      </span>
      <span class="vapp-name">${shownName(item.name)}</span>
      ${sub ? html`<span class="vapp-sub">${sub}</span>` : ''}
    </button>
  </li>`;
}

export function folderCardHtml(f) {
  return html`<li class="vapp-item">
    <button type="button" class="vapp-card is-folder" data-vapp-folder="${f.path}" title="${f.path}">
      <span class="vapp-poster" aria-hidden="true">
        ${f.poster_url ? html`<img class="vapp-img" src="${f.poster_url}" alt="" loading="lazy" decoding="async">` : ''}
        <svg class="vapp-ph" viewBox="0 0 24 24"><use href="#i-video"/></svg>
      </span>
      <span class="vapp-name">${f.name}</span>
      <span class="vapp-sub">${[f.parent, t('vapp.count', '{n, plural, one {# video} other {# videos}}', { n: f.count || 0 })].filter(Boolean).join(' · ')}</span>
    </button>
  </li>`;
}

function section(key, title, cards, wide = false) {
  if (!cards.length) return '';
  return html`<section class="vapp-section" aria-labelledby="vapp-h-${key}">
    <h3 class="vapp-h" id="vapp-h-${key}">${title}</h3>
    <ul class="vapp-row${wide ? ' is-grid' : ''}" role="list">${cards}</ul>
  </section>`;
}

/** The home from GET /api/videos/home. */
export function homeHtml(data) {
  const d = data || {};
  const cont = (d.continue || []).map((i) => cardHtml(i, leftText(i)));
  const recent = (d.recent || []).map((i) => cardHtml(i, folderOf(i.path)));
  const folders = (d.folders || []).map(folderCardHtml);
  if (!cont.length && !recent.length && !folders.length) return emptyHtml(d.indexed);
  return html`${section('continue', t('vapp.continue', 'Continue watching'), cont)}
    ${section('recent', t('vapp.recent', 'Recently added'), recent)}
    ${section('folders', t('vapp.folders', 'Your video folders'), folders, true)}
    ${d.indexed ? '' : html`<p class="vapp-note">${t('vapp.not_indexed', 'Recently added and your folders appear once Kib has looked through your folders.')}</p>`}`;
}

export function emptyHtml(indexed) {
  return html`<div class="vapp-empty">
    <svg class="vapp-empty-ic" viewBox="0 0 24 24" aria-hidden="true"><use href="#i-video"/></svg>
    <p>${
      indexed
        ? t('vapp.none', 'No videos found in your folders yet.')
        : t(
            'vapp.none_unindexed',
            'Your videos show here once Kib has looked through your folders. Until then, open a film in File Explorer.'
          )
    }</p>
    <button type="button" class="btn-pill-toggle" data-vapp-files>${t('vapp.open_files', 'Open File Explorer')}</button>
  </div>`;
}

/** A folder's videos or search results as a grid. */
export function listHtml(items, emptyText) {
  if (!items.length) return html`<p class="vapp-note">${emptyText}</p>`;
  return html`<ul class="vapp-row is-grid" role="list">${items.map((i) => cardHtml(i, leftText(i.progress)))}</ul>`;
}

/**
 * The home's view in one element: home, a folder, or search results; moving between them and
 * opening a film. host: {body, heading, back, search, open(path, name, gallery), files(path)}.
 */
export function createHome(host, get = (u) => api.get(u)) {
  const st = { view: 'home', folder: '', seq: 0, timer: /** @type {any} */ (null), items: /** @type {any[]} */ ([]) };

  function say(markup) {
    host.body.innerHTML = String(markup);
    host.body.setAttribute('aria-busy', 'false');
  }

  function loading() {
    host.body.setAttribute('aria-busy', 'true');
  }

  function show(view, heading) {
    st.view = view;
    host.back.hidden = view === 'home';
    host.heading.textContent = heading;
  }

  async function home() {
    const my = ++st.seq;
    show('home', t('vapp.title', 'Videos'));
    loading();
    try {
      const data = await get('/api/videos/home');
      if (my !== st.seq) return;
      st.items = [...(data.continue || []), ...(data.recent || [])];
      say(homeHtml(data));
    } catch {
      if (my === st.seq)
        say(
          html`<p class="vapp-note" role="alert">${t('vapp.load_failed', "Your videos couldn't be loaded. Try again in a moment.")}</p>`
        );
    }
  }

  async function folder(path) {
    const my = ++st.seq;
    st.folder = path;
    show('folder', path.split('/').filter(Boolean).pop() || path);
    loading();
    try {
      const data = await get(`/api/videos/folder?path=${encodeURIComponent(path)}`);
      if (my !== st.seq) return;
      st.items = data.items || [];
      say(html`<div class="vapp-tools"><button type="button" class="btn-pill-toggle" data-vapp-files="${path}">${t('vapp.show_in_files', 'Show in File Explorer')}</button></div>
        ${listHtml(st.items, t('vapp.folder_empty', 'Kib knows no videos in this folder yet. Show it in File Explorer to see everything in it.'))}`);
    } catch {
      if (my === st.seq)
        say(
          html`<p class="vapp-note" role="alert">${t('vapp.load_failed', "Your videos couldn't be loaded. Try again in a moment.")}</p>`
        );
    }
  }

  async function search(q) {
    const words = String(q || '').trim();
    if (!words) return home();
    const my = ++st.seq;
    show('search', t('vapp.results', 'Videos named “{q}”', { q: words }));
    loading();
    try {
      const data = await get(`/api/videos/search?q=${encodeURIComponent(words)}`);
      if (my !== st.seq) return;
      st.items = data.items || [];
      say(listHtml(st.items, t('vapp.no_results', 'No video has that in its name.')));
    } catch {
      if (my === st.seq)
        say(
          html`<p class="vapp-note" role="alert">${t('vapp.load_failed', "Your videos couldn't be loaded. Try again in a moment.")}</p>`
        );
    }
  }

  function onClick(e) {
    const el = /** @type {HTMLElement} */ (e.target).closest('[data-vapp-open],[data-vapp-folder],[data-vapp-files]');
    if (!el) return;
    const d = /** @type {HTMLElement} */ (el).dataset;
    if (d.vappOpen) {
      // a folder's films play one after another in the window; elsewhere a film plays alone
      const gallery = st.view === 'folder' ? st.items.map((i) => ({ path: i.path, name: i.name })) : null;
      host.open(d.vappOpen, d.vappName || d.vappOpen.split('/').pop(), gallery);
    } else if (d.vappFolder) {
      folder(d.vappFolder);
    } else if ('vappFiles' in d) {
      host.files(d.vappFiles || null);
    }
  }

  function onInput() {
    clearTimeout(st.timer);
    st.timer = setTimeout(() => search(host.search.value), SEARCH_DELAY_MS);
  }

  function onSearchKey(e) {
    if (e.key === 'Escape' && host.search.value) {
      e.stopPropagation();
      host.search.value = '';
      home();
    }
  }

  // a poster the NAS could not give (its drive sleeps): the plain card shows instead
  function onImgError(e) {
    const img = /** @type {HTMLElement} */ (e.target);
    if (img && img.tagName === 'IMG') img.closest('.vapp-poster')?.classList.add('is-plain');
  }

  host.body.addEventListener('click', onClick);
  host.body.addEventListener('error', onImgError, true);
  host.search.addEventListener('input', onInput);
  host.search.addEventListener('keydown', onSearchKey);
  host.back.addEventListener('click', () => {
    host.search.value = '';
    home();
  });

  return {
    home,
    folder,
    search,
    get view() {
      return st.view;
    },
    get items() {
      return st.items;
    },
    destroy() {
      clearTimeout(st.timer);
      st.seq++;
    },
  };
}
