/**
 * Pure view renderers for Kiboto's first-party Music app (auto-escaped via `html`).
 *
 * Views: Setup / Empty, Home, Albums, Album Detail, Artists, Artist Detail, Playlists, Search.
 */
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { coverArtUrl } from './audio-engine.js';
import { formatTime } from './lyrics-drawer.js';

function artImg(coverId, size, cls) {
  const url = coverArtUrl(coverId, size);
  if (url) return html`<img class="${cls}" src="${url}" alt="" decoding="async" loading="lazy" />`;
  return html`<span class="${cls} mus-art-fallback" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-disc-3"/></svg></span>`;
}

function formatPill(track) {
  const fmt = String(track.suffix || '').toUpperCase();
  const kbps = track.bitrate ? `${track.bitrate}k` : '';
  const text = [fmt, kbps].filter(Boolean).join(' · ');
  return text ? html`<span class="mus-fmt-pill">${text}</span>` : '';
}

function albumCard(al) {
  return html`<article class="mus-album-card" data-mus-open-album="${al.id}">
    <div class="mus-album-art-wrap">
      <button type="button" class="mus-album-open" data-mus-open-album="${al.id}" aria-label="${al.name}">
        ${artImg(al.cover_id, 300, 'mus-album-art')}
      </button>
      <button type="button" class="mus-card-play" data-mus-play-album="${al.id}" title="${t('musapp.play_album', 'Play album')}" aria-label="${t('musapp.play_album', 'Play album')}">
        <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>
      </button>
    </div>
    <button type="button" class="mus-card-title" data-mus-open-album="${al.id}">${al.name}</button>
    <div class="mus-card-sub">
      <button type="button" class="mus-link-sub" data-mus-open-artist="${al.artist_id}">${al.artist}</button>
      ${al.year ? html`<span class="mus-dot" aria-hidden="true">·</span><span>${al.year}</span>` : ''}
    </div>
  </article>`;
}

export function trackRowHtml(tr, idx, currentTrackId, opts = {}) {
  const active = tr.id === currentTrackId;
  const ctx = opts.ctx || 'list';
  const showAlbum = !!opts.showAlbum;
  const playlistRemIdx = typeof opts.removeIndex === 'number' ? opts.removeIndex : -1;
  return html`<div class="mus-track-row ${active ? 'is-playing' : ''}" role="listitem" data-track-id="${tr.id}">
    <button type="button" class="mus-tr-play" data-mus-play-idx="${idx}" data-mus-ctx="${ctx}" aria-label="${t('musapp.play_track', 'Play {title}', { title: tr.title })}">
      <span class="mus-tr-num">${active ? html`<svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>` : tr.track || idx + 1}</span>
      ${showAlbum ? artImg(tr.cover_id, 64, 'mus-tr-thumb') : ''}
      <span class="mus-tr-main">
        <span class="mus-tr-title">${tr.title}</span>
        <span class="mus-tr-sub">${tr.artist}${showAlbum && tr.album ? ` · ${tr.album}` : ''}</span>
      </span>
    </button>
    <div class="mus-tr-meta">
      ${formatPill(tr)}
      <span class="mus-tr-dur">${formatTime(tr.duration)}</span>
      <button type="button" class="mus-icon-btn ${tr.starred ? 'is-starred' : ''}" data-mus-star="${tr.id}" aria-pressed="${tr.starred ? 'true' : 'false'}" title="${tr.starred ? t('musapp.unstar', 'Remove favorite') : t('musapp.star', 'Add to favorites')}" aria-label="${tr.starred ? t('musapp.unstar', 'Remove favorite') : t('musapp.star', 'Add to favorites')}">
        <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-star"/></svg>
      </button>
      <button type="button" class="mus-icon-btn" data-mus-queue-track="${tr.id}" data-mus-ctx="${ctx}" data-mus-idx="${idx}" title="${t('musapp.add_to_queue', 'Add to queue')}" aria-label="${t('musapp.add_to_queue', 'Add to queue')}">+</button>
      <button type="button" class="mus-icon-btn" data-mus-add-pl="${tr.id}" title="${t('musapp.add_to_playlist', 'Add to playlist')}" aria-label="${t('musapp.add_to_playlist', 'Add to playlist')}">
        <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-clipboard-list"/></svg>
      </button>
      ${
        playlistRemIdx >= 0
          ? html`<button type="button" class="mus-icon-btn" data-mus-pl-remove="${playlistRemIdx}" title="${t('musapp.remove_from_playlist', 'Remove from playlist')}" aria-label="${t('musapp.remove_from_playlist', 'Remove from playlist')}">×</button>`
          : ''
      }
    </div>
  </div>`;
}

export function setupViewHtml(status) {
  const isAdmin = !!status?.admin;
  const serverOn = !!status?.on;
  const hasFolders = !!status?.has_folders;
  const scanning = !!status?.scanning;
  return html`<section class="mus-setup">
    <div class="mus-setup-card">
      <div class="mus-setup-ic" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-music"/></svg></div>
      <h2 class="mus-setup-title">${t('musapp.setup_title', 'Your household Music library')}</h2>
      <p class="mus-setup-desc">
        ${
          !serverOn
            ? t(
                'musapp.setup_off',
                'Turn on Kiboto’s music server and point it at a Music shared folder to browse albums, play lossless audio, and stream to phones.'
              )
            : !hasFolders
              ? t(
                  'musapp.setup_no_folders',
                  'No Music folder is indexed yet. Create a shared folder named Music or add an existing folder in Music settings.'
                )
              : t(
                  'musapp.setup_empty',
                  'Your Music folder has no indexed tracks yet. Add audio files or run a library scan to build your collection.'
                )
        }
      </p>
      <div class="mus-setup-actions">
        <button type="button" class="btn-pill-toggle is-primary" data-mus-act="open-settings">
          ${t('musapp.open_music_settings', 'Open Music settings')}
        </button>
        ${
          isAdmin && serverOn
            ? html`<button type="button" class="btn-pill-toggle" data-mus-act="scan" ${scanning ? 'disabled' : ''} title="${scanning ? t('musapp.scanning', 'Library scan in progress') : t('musapp.scan_now', 'Scan Music folders')}">
                ${scanning ? t('musapp.scanning', 'Library scan in progress') : t('musapp.scan_now', 'Scan Music folders')}
              </button>`
            : ''
        }
      </div>
    </div>
    <div class="mus-setup-card mus-setup-phone">
      <div class="mus-setup-ic" aria-hidden="true"><svg class="zi"><use href="/zi-sprite.svg#zi-headphones"/></svg></div>
      <h3 class="mus-setup-sub">${t('musapp.phone_card_title', 'Listen on your phone too')}</h3>
      <p class="mus-setup-desc">
        ${t(
          'musapp.phone_card_desc',
          'Connect Symfonium, Amperfy, Tempo, or Feishin over OpenSubsonic with a QR code and phone password in My account › Music.'
        )}
      </p>
      <div class="mus-setup-actions">
        <button type="button" class="btn-pill-toggle" data-mus-act="open-phone-setup">
          ${t('musapp.open_phone_setup', 'Open phone & QR setup')}
        </button>
      </div>
    </div>
  </section>`;
}

export function homeViewHtml(browse, currentTrackId) {
  const stats = browse?.stats || {};
  const added = browse?.recently_added || [];
  const played = browse?.recently_played || [];
  const freq = browse?.frequent || [];
  const starred = browse?.starred_tracks || [];
  const genres = browse?.genres || [];

  return html`<div class="mus-home">
    <section class="mus-hero">
      <div class="mus-hero-copy">
        <h2 class="mus-hero-title">${t('musapp.home_heading', 'Listen now')}</h2>
        <p class="mus-hero-stats">
          ${t(
            'musapp.library_stats',
            '{songs, plural, one {# track} other {# tracks}} · {albums, plural, one {# album} other {# albums}} · {artists, plural, one {# artist} other {# artists}}',
            {
              songs: stats.songs || 0,
              albums: stats.albums || 0,
              artists: stats.artists || 0,
            }
          )}
        </p>
      </div>
      <div class="mus-hero-actions">
        <button type="button" class="btn-pill-toggle is-primary" data-mus-act="shuffle-all">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>
          <span>${t('musapp.shuffle_all', 'Shuffle mix')}</span>
        </button>
        <button type="button" class="btn-pill-toggle" data-mus-act="open-phone-setup">
          <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-headphones"/></svg>
          <span>${t('musapp.phone_qr_btn', 'Phone apps')}</span>
        </button>
      </div>
    </section>

    ${
      added.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head">
              <h3>${t('musapp.recently_added', 'Recently added')}</h3>
              <button type="button" class="btn-pill-toggle is-small is-ghost" data-mus-nav="albums">${t('musapp.see_all', 'See all')}</button>
            </div>
            <div class="mus-album-grid">${added.map(albumCard)}</div>
          </section>`
        : ''
    }

    ${
      played.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head"><h3>${t('musapp.recently_played', 'Recently played')}</h3></div>
            <div class="mus-album-grid">${played.map(albumCard)}</div>
          </section>`
        : ''
    }

    ${
      freq.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head"><h3>${t('musapp.most_played', 'Most played')}</h3></div>
            <div class="mus-album-grid">${freq.map(albumCard)}</div>
          </section>`
        : ''
    }

    ${
      starred.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head">
              <h3>${t('musapp.favorites', 'Favorites')}</h3>
              <button type="button" class="btn-pill-toggle is-small" data-mus-play-ctx="starred">${t('musapp.play_all', 'Play all')}</button>
            </div>
            <div class="mus-track-list" role="list">
              ${starred.map((tr, i) => trackRowHtml(tr, i, currentTrackId, { ctx: 'starred', showAlbum: true }))}
            </div>
          </section>`
        : ''
    }

    ${
      genres.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head"><h3>${t('musapp.genres', 'Genres')}</h3></div>
            <div class="mus-genre-chips">
              ${genres.map(
                (g) =>
                  html`<button type="button" class="btn-pill-toggle is-small" data-mus-genre="${g.name}">${g.name} <span class="mus-chip-cnt">${g.album_count}</span></button>`
              )}
            </div>
          </section>`
        : ''
    }
  </div>`;
}

export function albumsViewHtml(data, sort, query, genre) {
  const items = data?.items || [];
  const total = data?.total || 0;
  const offset = data?.offset || 0;
  const limit = data?.limit || 48;
  const hasPrev = offset > 0;
  const hasNext = offset + items.length < total;
  const sorts = [
    ['newest', t('musapp.sort_newest', 'Recently added')],
    ['alphabeticalByName', t('musapp.sort_title', 'A–Z')],
    ['alphabeticalByArtist', t('musapp.sort_artist', 'By artist')],
    ['frequent', t('musapp.sort_frequent', 'Most played')],
    ['recent', t('musapp.sort_recent', 'Recently played')],
    ['starred', t('musapp.sort_starred', 'Favorites')],
  ];
  return html`<div class="mus-albums-page">
    <div class="mus-toolbar">
      <div class="mus-sort-pills" role="tablist" aria-label="${t('musapp.sort_by', 'Sort albums')}">
        ${sorts.map(
          ([k, label]) =>
            html`<button type="button" class="btn-pill-toggle is-small ${sort === k && !genre ? 'is-primary' : ''}" data-mus-album-sort="${k}">${label}</button>`
        )}
        ${
          genre
            ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-mus-clear-genre="1">${genre} ×</button>`
            : ''
        }
      </div>
      <input type="search" class="mus-filter-in" data-mus-album-q value="${query}" placeholder="${t('musapp.filter_albums', 'Filter albums…')}" aria-label="${t('musapp.filter_albums', 'Filter albums…')}" />
    </div>
    ${
      items.length
        ? html`<div class="mus-album-grid">${items.map(albumCard)}</div>`
        : html`<div class="mus-empty-inline">${t('musapp.no_albums', 'No albums match your filter.')}</div>`
    }
    ${
      total > limit
        ? html`<div class="mus-pager">
            <button type="button" class="btn-pill-toggle is-small" data-mus-page="prev" ${!hasPrev ? 'disabled' : ''} title="${!hasPrev ? t('musapp.first_page', 'Already on first page') : t('musapp.prev_page', 'Previous')}">${t('musapp.prev_page', 'Previous')}</button>
            <span class="mus-pager-info">${offset + 1}–${Math.min(total, offset + items.length)} / ${total}</span>
            <button type="button" class="btn-pill-toggle is-small" data-mus-page="next" ${!hasNext ? 'disabled' : ''} title="${!hasNext ? t('musapp.last_page', 'Already on last page') : t('musapp.next_page', 'Next')}">${t('musapp.next_page', 'Next')}</button>
          </div>`
        : ''
    }
  </div>`;
}

export function albumDetailHtml(detail, currentTrackId) {
  const al = detail?.album;
  const tracks = detail?.tracks || [];
  if (!al) return html`<div class="mus-empty-inline">${t('musapp.album_missing', 'Album not found.')}</div>`;
  const discs = new Set(tracks.map((tr) => tr.disc || 1));
  const multiDisc = discs.size > 1;
  let lastDisc = null;
  return html`<div class="mus-detail">
    <div class="mus-detail-top">
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-mus-back="1">← ${t('musapp.back', 'Back')}</button>
    </div>
    <header class="mus-detail-hero">
      <div class="mus-detail-cover">${artImg(al.cover_id, 512, 'mus-detail-img')}</div>
      <div class="mus-detail-info">
        <div class="mus-detail-kicker">${al.compilation ? t('musapp.compilation', 'Compilation') : t('musapp.album', 'Album')}</div>
        <h2 class="mus-detail-title">${al.name}</h2>
        <div class="mus-detail-sub">
          <button type="button" class="mus-link-strong" data-mus-open-artist="${al.artist_id}">${al.artist}</button>
          ${al.year ? html`<span class="mus-dot" aria-hidden="true">·</span><span>${al.year}</span>` : ''}
          ${al.genre ? html`<span class="mus-dot" aria-hidden="true">·</span><span>${al.genre}</span>` : ''}
          <span class="mus-dot" aria-hidden="true">·</span>
          <span>${t('musapp.tracks_dur', '{count, plural, one {# track} other {# tracks}} · {dur}', { count: tracks.length, dur: formatTime(al.duration) })}</span>
        </div>
        <div class="mus-detail-actions">
          <button type="button" class="btn-pill-toggle is-primary" data-mus-play-ctx="album" ${!tracks.length ? 'disabled' : ''} title="${!tracks.length ? t('musapp.no_tracks', 'No tracks available') : t('musapp.play', 'Play')}">
            <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>
            <span>${t('musapp.play', 'Play')}</span>
          </button>
          <button type="button" class="btn-pill-toggle" data-mus-shuffle-ctx="album" ${!tracks.length ? 'disabled' : ''} title="${!tracks.length ? t('musapp.no_tracks', 'No tracks available') : t('musapp.shuffle', 'Shuffle')}">
            ${t('musapp.shuffle', 'Shuffle')}
          </button>
          <button type="button" class="btn-pill-toggle" data-mus-queue-ctx="album" ${!tracks.length ? 'disabled' : ''} title="${!tracks.length ? t('musapp.no_tracks', 'No tracks available') : t('musapp.add_to_queue', 'Add to queue')}">
            ${t('musapp.add_to_queue', 'Add to queue')}
          </button>
        </div>
      </div>
    </header>
    <div class="mus-track-list" role="list">
      ${tracks.map((tr, i) => {
        const d = tr.disc || 1;
        const head =
          multiDisc && d !== lastDisc
            ? html`<div class="mus-disc-head">${t('musapp.disc_num', 'Disc {n}', { n: d })}</div>`
            : '';
        lastDisc = d;
        return html`${head}${trackRowHtml(tr, i, currentTrackId, { ctx: 'album' })}`;
      })}
    </div>
  </div>`;
}

export function artistsViewHtml(data, query) {
  const items = data?.items || [];
  const total = data?.total || 0;
  const offset = data?.offset || 0;
  const limit = data?.limit || 60;
  const hasPrev = offset > 0;
  const hasNext = offset + items.length < total;
  return html`<div class="mus-artists-page">
    <div class="mus-toolbar">
      <h2 class="mus-page-title">${t('musapp.artists', 'Artists')} <span class="mus-count-muted">${total}</span></h2>
      <input type="search" class="mus-filter-in" data-mus-artist-q value="${query}" placeholder="${t('musapp.filter_artists', 'Filter artists…')}" aria-label="${t('musapp.filter_artists', 'Filter artists…')}" />
    </div>
    ${
      items.length
        ? html`<div class="mus-artist-grid">
            ${items.map(
              (ar) => html`<button type="button" class="mus-artist-card" data-mus-open-artist="${ar.id}">
                <span class="mus-artist-art">${artImg(ar.cover_id, 200, 'mus-artist-img')}</span>
                <span class="mus-artist-name">${ar.name}</span>
                <span class="mus-artist-sub">${t('musapp.artist_counts', '{albums, plural, one {# album} other {# albums}} · {songs, plural, one {# track} other {# tracks}}', { albums: ar.album_count, songs: ar.song_count })}</span>
              </button>`
            )}
          </div>`
        : html`<div class="mus-empty-inline">${t('musapp.no_artists', 'No artists match your filter.')}</div>`
    }
    ${
      total > limit
        ? html`<div class="mus-pager">
            <button type="button" class="btn-pill-toggle is-small" data-mus-artist-page="prev" ${!hasPrev ? 'disabled' : ''} title="${!hasPrev ? t('musapp.first_page', 'Already on first page') : t('musapp.prev_page', 'Previous')}">${t('musapp.prev_page', 'Previous')}</button>
            <span class="mus-pager-info">${offset + 1}–${Math.min(total, offset + items.length)} / ${total}</span>
            <button type="button" class="btn-pill-toggle is-small" data-mus-artist-page="next" ${!hasNext ? 'disabled' : ''} title="${!hasNext ? t('musapp.last_page', 'Already on last page') : t('musapp.next_page', 'Next')}">${t('musapp.next_page', 'Next')}</button>
          </div>`
        : ''
    }
  </div>`;
}

export function artistDetailHtml(detail, currentTrackId) {
  const ar = detail?.artist;
  if (!ar) return html`<div class="mus-empty-inline">${t('musapp.artist_missing', 'Artist not found.')}</div>`;
  const albums = detail.albums || [];
  const top = detail.top_tracks || [];
  const sim = detail.similar_tracks || [];
  return html`<div class="mus-detail">
    <div class="mus-detail-top">
      <button type="button" class="btn-pill-toggle is-small is-ghost" data-mus-back="1">← ${t('musapp.back', 'Back')}</button>
    </div>
    <header class="mus-detail-hero">
      <div class="mus-detail-cover is-round">${artImg(ar.cover_id, 300, 'mus-detail-img')}</div>
      <div class="mus-detail-info">
        <div class="mus-detail-kicker">${t('musapp.artist', 'Artist')}</div>
        <h2 class="mus-detail-title">${ar.name}</h2>
        <div class="mus-detail-sub">
          <span>${t('musapp.artist_counts', '{albums, plural, one {# album} other {# albums}} · {songs, plural, one {# track} other {# tracks}}', { albums: ar.album_count, songs: ar.song_count })}</span>
        </div>
        <div class="mus-detail-actions">
          <button type="button" class="btn-pill-toggle is-primary" data-mus-play-ctx="artist-top" ${!top.length ? 'disabled' : ''} title="${!top.length ? t('musapp.no_tracks', 'No tracks available') : t('musapp.play_top', 'Play top tracks')}">
            <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>
            <span>${t('musapp.play_top', 'Play top tracks')}</span>
          </button>
          ${
            sim.length
              ? html`<button type="button" class="btn-pill-toggle" data-mus-play-ctx="artist-similar">${t('musapp.similar_mix', 'Similar mix')}</button>`
              : ''
          }
        </div>
      </div>
    </header>
    ${
      top.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head"><h3>${t('musapp.top_tracks', 'Top tracks')}</h3></div>
            <div class="mus-track-list" role="list">
              ${top.map((tr, i) => trackRowHtml(tr, i, currentTrackId, { ctx: 'artist-top', showAlbum: true }))}
            </div>
          </section>`
        : ''
    }
    ${
      albums.length
        ? html`<section class="mus-section">
            <div class="mus-sec-head"><h3>${t('musapp.albums', 'Albums')}</h3></div>
            <div class="mus-album-grid">${albums.map(albumCard)}</div>
          </section>`
        : ''
    }
  </div>`;
}

export function playlistsViewHtml(items, activeDetail, currentTrackId) {
  if (activeDetail && activeDetail.playlist) {
    const pl = activeDetail.playlist;
    const tracks = activeDetail.tracks || [];
    return html`<div class="mus-detail">
      <div class="mus-detail-top">
        <button type="button" class="btn-pill-toggle is-small is-ghost" data-mus-pl-back="1">← ${t('musapp.playlists', 'Playlists')}</button>
      </div>
      <header class="mus-detail-hero">
        <div class="mus-detail-cover">${artImg(pl.cover_id, 300, 'mus-detail-img')}</div>
        <div class="mus-detail-info">
          <div class="mus-detail-kicker">${pl.shared ? t('musapp.shared_playlist', 'Shared playlist') : t('musapp.playlist', 'Playlist')}</div>
          <h2 class="mus-detail-title">${pl.name}</h2>
          <div class="mus-detail-sub">
            <span>${pl.owner}</span>
            <span class="mus-dot" aria-hidden="true">·</span>
            <span>${t('musapp.tracks_dur', '{count, plural, one {# track} other {# tracks}} · {dur}', { count: tracks.length, dur: formatTime(pl.duration) })}</span>
          </div>
          <div class="mus-detail-actions">
            <button type="button" class="btn-pill-toggle is-primary" data-mus-play-ctx="playlist" ${!tracks.length ? 'disabled' : ''} title="${!tracks.length ? t('musapp.playlist_empty', 'Playlist has no tracks yet.') : t('musapp.play', 'Play')}">
              <svg class="zi" aria-hidden="true"><use href="/zi-sprite.svg#zi-play"/></svg>
              <span>${t('musapp.play', 'Play')}</span>
            </button>
            <button type="button" class="btn-pill-toggle" data-mus-shuffle-ctx="playlist" ${!tracks.length ? 'disabled' : ''} title="${!tracks.length ? t('musapp.playlist_empty', 'Playlist has no tracks yet.') : t('musapp.shuffle', 'Shuffle')}">
              ${t('musapp.shuffle', 'Shuffle')}
            </button>
            ${
              pl.editable
                ? html`<button type="button" class="btn-pill-toggle" data-mus-pl-share="${pl.id}" data-shared="${pl.shared ? '1' : '0'}">${pl.shared ? t('musapp.unshare_playlist', 'Stop sharing') : t('musapp.share_playlist', 'Share with household')}</button>
                  <button type="button" class="btn-pill-toggle is-danger" data-mus-pl-delete="${pl.id}">${t('musapp.delete_playlist', 'Delete')}</button>`
                : ''
            }
          </div>
        </div>
      </header>
      ${
        tracks.length
          ? html`<div class="mus-track-list" role="list">
              ${tracks.map((tr, i) =>
                trackRowHtml(tr, i, currentTrackId, {
                  ctx: 'playlist',
                  showAlbum: true,
                  removeIndex: pl.editable ? i : -1,
                })
              )}
            </div>`
          : html`<div class="mus-empty-inline">${t('musapp.playlist_empty', 'Playlist has no tracks yet.')}</div>`
      }
    </div>`;
  }

  return html`<div class="mus-playlists-page">
    <form class="mus-pl-create" data-mus-pl-create>
      <input type="text" class="mus-filter-in" name="name" maxlength="200" required placeholder="${t('musapp.new_playlist_ph', 'New playlist name…')}" aria-label="${t('musapp.new_playlist_ph', 'New playlist name…')}" />
      <button type="submit" class="btn-pill-toggle is-primary">${t('musapp.create_playlist', 'Create playlist')}</button>
    </form>
    ${
      items.length
        ? html`<div class="mus-pl-grid">
            ${items.map(
              (pl) => html`<button type="button" class="mus-pl-card" data-mus-open-pl="${pl.id}">
                <span class="mus-pl-art">${artImg(pl.cover_id, 200, 'mus-pl-img')}</span>
                <span class="mus-pl-meta">
                  <span class="mus-pl-name">${pl.name}</span>
                  <span class="mus-pl-sub">${pl.owner} · ${t('musapp.tracks_count', '{count, plural, one {# track} other {# tracks}}', { count: pl.song_count })}${pl.shared ? ` · ${t('musapp.shared_badge', 'Shared')}` : ''}</span>
                </span>
              </button>`
            )}
          </div>`
        : html`<div class="mus-empty-inline">${t('musapp.no_playlists', 'Create a playlist to collect favorite tracks.')}</div>`
    }
  </div>`;
}

export function searchViewHtml(query, results, currentTrackId) {
  const artists = results?.artists || [];
  const albums = results?.albums || [];
  const tracks = results?.tracks || [];
  const hasAny = artists.length || albums.length || tracks.length;
  return html`<div class="mus-search-page">
    <div class="mus-search-bar">
      <input type="search" id="mus-search-input" class="mus-search-in" data-mus-search-in value="${query}" placeholder="${t('musapp.search_ph', 'Search songs, albums, artists…')}" aria-label="${t('musapp.search_ph', 'Search songs, albums, artists…')}" />
    </div>
    ${
      !query.trim()
        ? html`<div class="mus-empty-inline">${t('musapp.search_hint', 'Type to search your Music library instantly.')}</div>`
        : !hasAny
          ? html`<div class="mus-empty-inline">${t('musapp.search_empty', 'No results for "{query}".', { query })}</div>`
          : html`${
              artists.length
                ? html`<section class="mus-section">
                    <div class="mus-sec-head"><h3>${t('musapp.artists', 'Artists')}</h3></div>
                    <div class="mus-artist-grid">
                      ${artists.map(
                        (ar) => html`<button type="button" class="mus-artist-card" data-mus-open-artist="${ar.id}">
                          <span class="mus-artist-art">${artImg(ar.cover_id, 200, 'mus-artist-img')}</span>
                          <span class="mus-artist-name">${ar.name}</span>
                          <span class="mus-artist-sub">${t('musapp.artist_counts', '{albums, plural, one {# album} other {# albums}} · {songs, plural, one {# track} other {# tracks}}', { albums: ar.album_count, songs: ar.song_count })}</span>
                        </button>`
                      )}
                    </div>
                  </section>`
                : ''
            }
            ${
              albums.length
                ? html`<section class="mus-section">
                    <div class="mus-sec-head"><h3>${t('musapp.albums', 'Albums')}</h3></div>
                    <div class="mus-album-grid">${albums.map(albumCard)}</div>
                  </section>`
                : ''
            }
            ${
              tracks.length
                ? html`<section class="mus-section">
                    <div class="mus-sec-head">
                      <h3>${t('musapp.tracks', 'Tracks')}</h3>
                      <button type="button" class="btn-pill-toggle is-small" data-mus-play-ctx="search">${t('musapp.play_all', 'Play all')}</button>
                    </div>
                    <div class="mus-track-list" role="list">
                      ${tracks.map((tr, i) => trackRowHtml(tr, i, currentTrackId, { ctx: 'search', showAlbum: true }))}
                    </div>
                  </section>`
                : ''
            }`
    }
  </div>`;
}
