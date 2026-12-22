/**
 * The subtitles a person sees: the CC menu (C key toggles), the look (size, background, position),
 * the sync offset (Z earlier, X later) and online search when the NAS has it turned on.
 * Cues sit on the media element's clock: file time + sync - where a converted stream started.
 * Styled tracks (ASS/SSA) are drawn with their own fonts and places by JASSUB (styled-subs.js), so
 * the look settings don't apply to them; where JASSUB can't run, their words show like any track.
 * Picture subtitle files beside the film (.sup, .idx+.sub) are drawn by libpgs-js (picture-subs.js,
 * loaded when one is chosen); they keep their own look too, and never start on their own.
 */
import { api, pageHeaders } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { signedUrl } from '../../signed-url.js';
import { SUB_BGS, SUB_POSITIONS, SUB_SIZES, cycle, savePrefs, syncFor } from './prefs.js';
import { closeMenu, openMenu } from './menu.js';
import { canStyle, fontUrls, startStyled } from './styled-subs.js';
import {
  choiceLabel,
  fillTrack,
  kindLabel,
  langName,
  normLang,
  parseVtt,
  pickInitial,
  pictureUrl,
  sidecarChoice,
  sidecarsFromNames,
  styledUrl,
  subtitleChoices,
  subtitleUrl,
  textChoices,
} from './subtitles.js';

const SIZE_NAMES = () => ({
  s: t('player.size_s', 'Small'),
  m: t('player.size_m', 'Medium'),
  l: t('player.size_l', 'Large'),
  xl: t('player.size_xl', 'Extra large'),
});
const BG_NAMES = () => ({
  shadow: t('player.bg_shadow', 'Shadow'),
  box: t('player.bg_box', 'Dark box'),
  none: t('player.bg_none', 'None'),
});
const POS_NAMES = () => ({
  bottom: t('player.pos_bottom', 'Bottom'),
  raised: t('player.pos_raised', 'Higher'),
  top: t('player.pos_top', 'Top'),
});
const SEARCH_LANGS = ['en', 'de', 'fr', 'es', 'zh', 'it', 'pt', 'nl', 'ja', 'ko', 'ru', 'pl', 'sv'];
const STEP = 0.25;

const _folderCache = new Map();

/** Subtitle files next to the video, from the folder listing (when the server doesn't list them itself). */
async function folderSidecars(path) {
  const dir = path.slice(0, path.lastIndexOf('/')) || '/';
  try {
    if (!_folderCache.has(dir)) {
      const res = await api.get(`/api/browse?path=${encodeURIComponent(dir)}&dirs_only=0`);
      _folderCache.set(
        dir,
        (res.dirs || []).filter((f) => !f.is_dir).map((f) => f.name)
      );
      if (_folderCache.size > 20) _folderCache.delete(_folderCache.keys().next().value);
    }
    return sidecarsFromNames(_folderCache.get(dir) || [], path);
  } catch {
    return [];
  }
}

export function searchEnabled(info) {
  const o = info && info.opensubtitles;
  return Boolean(info && (info.subtitle_search === true || o === true || (o && o.enabled === true)));
}

export function secondsText(v) {
  const n = Math.round(v * 100) / 100;
  return `${n > 0 ? '+' : n < 0 ? '−' : ''}${Math.abs(n)}`;
}

/** P: the player's shared state (see player.js). */
export function createSubtitles(P) {
  const st = {
    choices: [{ id: 'off', kind: 'off' }],
    current: 'off',
    lastOn: null,
    tracks: new Map(),
    cues: new Map(),
    raw: new Map(), // ASS/SSA text by choice
    /** @type {{setOffset: (s: number) => void, destroy: () => void} | null} */
    styled: null, // JASSUB drawing the current choice
    /** @type {{setOffset: (s: number) => void, destroy: () => void} | null} */
    pictures: null, // libpgs drawing the current choice (a picture subtitle file)
    seq: 0, // counts selections: a styled start that finishes after another choice is dropped
    over: false,
  };
  let sync = syncFor(P.prefs, P.path);
  /** more entries for the list (Make captions): {items(): menu items, shown(): bool} */
  const extras = [];

  const shift = () => sync - P.offset();
  const choice = (id) => st.choices.find((c) => c.id === id);

  function applyLook() {
    P.root.dataset.subSize = P.prefs.subSize;
    P.root.dataset.subBg = P.prefs.subBg;
  }

  function refresh() {
    if (st.styled) st.styled.setOffset(-shift());
    if (st.pictures) st.pictures.setOffset(-shift());
    const track = st.tracks.get(st.current);
    const cues = st.cues.get(st.current);
    if (track && cues) fillTrack(track, cues, shift(), P.prefs.subPos);
  }

  function stopStyled() {
    st.styled?.destroy();
    st.styled = null;
    st.pictures?.destroy();
    st.pictures = null;
  }

  /** Draws the picture subtitle file `c` (libpgs, loaded now); false when it can't be shown. */
  async function showPictures(c, seq, quiet) {
    try {
      const { startPictures } = await import('./picture-subs.js');
      if (seq !== st.seq || st.over) return true;
      const ctl = await startPictures(/** @type {HTMLVideoElement} */ (P.media), pictureUrl(c), {
        offset: -shift(),
        fill: c.format === 'vobsub', // a DVD's subtitles take the film's shape (picture-subs.js)
      });
      if (seq !== st.seq || st.over) ctl.destroy();
      else st.pictures = ctl;
      return true;
    } catch (err) {
      console.warn('Picture subtitles unavailable:', err);
      if (!quiet && seq === st.seq)
        P.announce(err?.message || t('player.subs_failed', "These subtitles couldn't be loaded."));
      return false;
    }
  }

  /** Draws choice `c` with its styles; false when that can't be done here (then its words show). */
  async function showStyled(c, seq) {
    const url = styledUrl(c);
    // "In my style" (Video settings): the same words as plain subtitles in the person's own look
    if (!url || P.prefs.subStyle === 'mine' || !canStyle(P.media)) return false;
    try {
      if (!st.raw.has(c.id)) {
        const r = await fetch(url, { credentials: 'same-origin', headers: pageHeaders() });
        if (!r.ok) throw new Error(String(r.status));
        st.raw.set(c.id, await r.text());
      }
      if (seq !== st.seq) return true; // another choice came meanwhile
      const fonts = fontUrls(P.info && P.info.fonts, (u) => signedUrl(u));
      const ctl = await startStyled(/** @type {HTMLVideoElement} */ (P.media), st.raw.get(c.id), {
        fonts,
        offset: -shift(),
      });
      if (seq !== st.seq || st.over) ctl.destroy();
      else st.styled = ctl;
      return true;
    } catch (err) {
      console.warn('Styled subtitles unavailable, showing their words instead:', err);
      return false;
    }
  }

  function trackFor(c) {
    if (st.tracks.has(c.id)) return st.tracks.get(c.id);
    if (typeof P.media.addTextTrack !== 'function') return null;
    try {
      const tr = P.media.addTextTrack('subtitles', choiceLabel(c), normLang(c.language) || '');
      if (tr) st.tracks.set(c.id, tr);
      return tr || null;
    } catch {
      return null;
    }
  }

  async function cuesFor(c) {
    if (st.cues.has(c.id)) return st.cues.get(c.id);
    const r = await fetch(subtitleUrl(P.path, c), { credentials: 'same-origin', headers: pageHeaders() });
    if (!r.ok) throw new Error(String(r.status));
    const cues = parseVtt(await r.text());
    st.cues.set(c.id, cues);
    return cues;
  }

  /** Shows choice `c` as cues on a text track; false when they couldn't be loaded. */
  async function showWords(c, id) {
    try {
      const cues = await cuesFor(c);
      if (st.current !== id) return true;
      const tr = trackFor(c);
      if (tr) {
        fillTrack(tr, cues, shift(), P.prefs.subPos);
        tr.mode = 'showing';
      }
      return true;
    } catch {
      return false;
    }
  }

  function hideAll() {
    st.tracks.forEach((tr) => {
      tr.mode = 'disabled';
    });
  }

  function remember(c) {
    const lang = c.kind === 'off' ? 'off' : normLang(c.language);
    if (!lang) return;
    const key = normLang(P.audioLang()) || '*';
    Object.assign(P.prefs, savePrefs({ subsByAudio: { ...(P.prefs.subsByAudio || {}), [key]: lang }, subsLang: lang }));
  }

  async function select(id, { save = true, quiet = false } = {}) {
    const c = choice(id);
    if (!c) return;
    const wasBurn = P.choice.burn != null;
    st.current = id;
    const seq = ++st.seq;
    hideAll();
    stopStyled();
    if (c.kind === 'image') {
      P.replan({ burn: c.index });
      if (!quiet)
        P.announce(
          t('player.subs_burn_on', 'This Kiboto draws these subtitles into the picture, so the video is converted.')
        );
    } else {
      if (wasBurn) P.replan({ burn: null });
      if (pictureUrl(c)) {
        st.lastOn = id;
        const shown = await showPictures(c, seq, quiet);
        if (seq !== st.seq || !shown) return;
      } else if (c.kind !== 'off') {
        st.lastOn = id;
        const styled = await showStyled(c, seq);
        if (seq !== st.seq) return;
        if (!styled) {
          if (!(await showWords(c, id))) {
            if (!quiet) P.announce(t('player.subs_failed', "These subtitles couldn't be loaded."));
            return;
          }
          if (st.current !== id) return;
        }
      }
      if (!quiet)
        P.announce(
          c.kind === 'off'
            ? t('player.subs_now_off', 'Subtitles off')
            : t('player.subs_now', 'Subtitles: {name}', { name: choiceLabel(c) })
        );
    }
    P.root.querySelector('#kbp-cc-btn')?.classList.toggle('active', c.kind !== 'off');
    if (save) remember(c);
  }

  async function init() {
    applyLook();
    const listed = Array.isArray(P.info && P.info.sidecar_subtitles);
    const sidecars = listed ? P.info.sidecar_subtitles : await folderSidecars(P.path);
    st.choices = subtitleChoices(P.info, sidecars);
    showButton();
    const first = pickInitial(st.choices, P.prefs, P.audioLang());
    if (first !== 'off') await select(first, { save: false, quiet: true });
  }

  function showButton() {
    const btn = P.root.querySelector('#kbp-cc-btn');
    if (btn) btn.hidden = st.choices.length < 2 && !searchEnabled(P.info) && !extras.some((x) => x.shown());
  }

  /** True when the film has subtitles that are text (files next to it or tracks inside). */
  function hasText() {
    return textChoices(st.choices).length > 0;
  }

  function addExtra(extra) {
    extras.push(extra);
    showButton();
  }

  function toggle() {
    if (st.choices.length < 2) return;
    if (st.current !== 'off') return select('off');
    const text = textChoices(st.choices);
    const next = st.lastOn || pickInitial(st.choices, { subsLang: P.prefs.subsLang }, P.audioLang());
    return select(next !== 'off' ? next : (text[0] || st.choices[1]).id);
  }

  function nudge(delta) {
    sync = delta === 0 ? 0 : Math.round((sync + delta) * 100) / 100;
    Object.assign(P.prefs, savePrefs({ sync: { ...(P.prefs.sync || {}), [P.path]: sync } }));
    refresh();
    const text =
      sync === 0
        ? t('player.sync_reset', 'Subtitles in their own timing')
        : t('player.sync_now', 'Subtitle delay {s} s', { s: secondsText(sync) });
    P.badge(text);
    P.announce(text);
  }

  function setLook(patch) {
    Object.assign(P.prefs, savePrefs(patch));
    applyLook();
    refresh();
  }

  function sections(btn) {
    const reopen = (key, fn) => () => {
      fn();
      closeMenu();
      menu(btn, key);
    };
    /** @type {{title: string, items: Array<{label: string, checked?: boolean, radio?: boolean, onSelect: () => any}>}} */
    const list = {
      title: t('video.subtitles', 'Subtitles'),
      items: st.choices.map((c) => ({
        label: choiceLabel(c),
        hint: kindLabel(c),
        checked: st.current === c.id,
        onSelect: () => select(c.id),
      })),
    };
    extras.forEach((x) => {
      if (x.shown()) list.items.push(...x.items());
    });
    if (searchEnabled(P.info)) {
      list.items.push({
        label: t('player.subs_search', 'Find subtitles online…'),
        radio: false,
        onSelect: () => {
          openSearch();
        },
      });
    }
    const look = {
      title: t('player.subs_look', 'Look'),
      items: [
        {
          label: t('player.size', 'Size: {v}', { v: SIZE_NAMES()[P.prefs.subSize] }),
          radio: false,
          key: 'size',
          keepOpen: true,
          onSelect: reopen('size', () => setLook({ subSize: cycle(SUB_SIZES, P.prefs.subSize) })),
        },
        {
          label: t('player.background', 'Background: {v}', { v: BG_NAMES()[P.prefs.subBg] }),
          radio: false,
          key: 'bg',
          keepOpen: true,
          onSelect: reopen('bg', () => setLook({ subBg: cycle(SUB_BGS, P.prefs.subBg) })),
        },
        {
          label: t('player.place', 'Position: {v}', { v: POS_NAMES()[P.prefs.subPos] }),
          radio: false,
          key: 'pos',
          keepOpen: true,
          onSelect: reopen('pos', () => setLook({ subPos: cycle(SUB_POSITIONS, P.prefs.subPos) })),
        },
      ],
    };
    const timing = {
      title: t('player.subs_sync', 'Timing ({s} s)', { s: secondsText(sync) }),
      items: [
        {
          label: t('player.earlier', 'Earlier'),
          hint: 'Z',
          radio: false,
          key: 'earlier',
          keepOpen: true,
          onSelect: reopen('earlier', () => nudge(-STEP)),
        },
        {
          label: t('player.later', 'Later'),
          hint: 'X',
          radio: false,
          key: 'later',
          keepOpen: true,
          onSelect: reopen('later', () => nudge(STEP)),
        },
        ...(sync
          ? [
              {
                label: t('player.sync_zero', 'Reset timing'),
                radio: false,
                key: 'later',
                keepOpen: true,
                onSelect: reopen('later', () => nudge(0)),
              },
            ]
          : []),
      ],
    };
    return st.styled || st.pictures ? [list, timing] : [list, look, timing]; // styled and picture subtitles keep their own look
  }

  function menu(btn, focusKey = null) {
    openMenu(btn, P.root, sections(btn), t('video.subtitles', 'Subtitles'), focusKey);
  }

  function addSidecar(s) {
    const c = sidecarChoice(s);
    st.choices = st.choices.filter((x) => x.id !== c.id).concat(c);
    showButton();
    return select(c.id);
  }

  function openSearch() {
    const card = document.createElement('div');
    card.className = 'kbp-card kbp-search';
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-label', t('player.subs_search', 'Find subtitles online…'));
    const ui = (document.documentElement.lang || 'en').slice(0, 2);
    card.innerHTML = html`<div class="kbp-card-title">${t('player.subs_search', 'Find subtitles online…')}</div>
      <label class="kbp-search-row">${t('player.language', 'Language')}
        <select class="kbp-search-lang">${SEARCH_LANGS.map((l) => html`<option value="${l}" ${l === ui ? 'selected' : ''}>${langName(l) || l}</option>`)}</select>
      </label>
      <div class="kbp-search-results" aria-live="polite"></div>
      <div class="kbp-card-actions">
        <button type="button" class="btn-pill-toggle kbp-primary" data-act="search">${t('player.search', 'Search')}</button>
        <button type="button" class="btn-pill-toggle" data-act="close">${t('common.close', 'Close')}</button>
      </div>`;
    P.root.appendChild(card);
    const out = card.querySelector('.kbp-search-results');
    const say = (text) => {
      out.textContent = text;
    };
    card.addEventListener('keydown', (e) => {
      e.stopPropagation(); // typing here never plays, pauses or closes the viewer
      if (e.key === 'Escape') card.remove();
    });
    card.addEventListener('click', async (e) => {
      e.stopPropagation();
      const b = /** @type {HTMLElement} */ (e.target).closest('button');
      if (!b) return;
      if (b.dataset.act === 'close') return card.remove();
      if (b.dataset.act === 'search') return search(card, say, out);
      if (b.dataset.file) {
        say(t('player.subs_fetching', 'Downloading…'));
        try {
          const language = b.dataset.lang || '';
          const r = await api.post('/api/fs/subtitles/download', {
            path: P.path,
            file_id: b.dataset.file, // the server reads a number from it
            language,
          });
          const s = (r && (r.sidecar || r)) || {};
          if (!s.path) throw new Error('no file');
          card.remove();
          await addSidecar({
            path: s.path,
            saved: s.saved || undefined, // kept in Kiboto's data folder when the folder isn't writable
            url: s.url,
            language: s.language || language,
            label: s.label || '',
            format: s.format || 'srt',
          });
        } catch (err) {
          say(err.message || t('player.subs_failed', "These subtitles couldn't be loaded."));
        }
      }
    });
    card.querySelector('select')?.focus();
  }

  async function search(card, say, out) {
    const language = /** @type {HTMLSelectElement} */ (card.querySelector('.kbp-search-lang')).value;
    say(t('player.searching', 'Searching…'));
    try {
      const r = await api.post('/api/fs/subtitles/search', { path: P.path, language });
      const list = (r && (r.results || r.items)) || (Array.isArray(r) ? r : []);
      if (!list.length) return say(t('player.subs_none', 'No subtitles found in this language.'));
      out.innerHTML = html`<ul class="kbp-search-list">${list
        .slice(0, 12)
        .map(
          (x) =>
            html`<li><button type="button" class="kbp-menu-item" data-file="${x.file_id}" data-lang="${x.language || language}">${x.name || x.release || x.file_name || x.file_id}${x.downloads ? html` <span class="kbp-menu-hint">${t('player.downloads', '{n, plural, one {# download} other {# downloads}}', { n: x.downloads })}</span>` : ''}</button></li>`
        )}</ul>`;
    } catch (err) {
      say(err.message || t('player.subs_failed', "These subtitles couldn't be loaded."));
    }
  }

  /** The player closed: JASSUB's worker and canvas go with it. */
  function destroy() {
    st.over = true;
    st.seq++;
    stopStyled();
  }

  return {
    init,
    destroy,
    refresh,
    toggle,
    nudge,
    menu,
    select,
    addSidecar,
    addExtra,
    hasText,
    showButton,
    get current() {
      return st.current;
    },
    get styled() {
      return Boolean(st.styled);
    },
    get choices() {
      return st.choices;
    },
  };
}
