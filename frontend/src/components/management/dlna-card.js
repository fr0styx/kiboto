/**
 * Network → "TVs and consoles at home (DLNA)": an administrator's switch for Kiboto's media server
 * (off by default; turning it on is confirmed), the folders TVs may see (none picked at first; each
 * folder added is confirmed), the warning that DLNA has no sign-in, and how the server stands.
 * GET/PUT /api/dlna. The list of folders comes from Kib's index, so nothing here reads a drive.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { cardTrouble } from './card-state.js';

const MOUNT = 'dlna-card';

/** The status line under the title. */
export function dlnaStatus(st) {
  if (!st || !st.enabled) return t('dlna.status_off', 'Off: TVs at home do not see Kiboto.');
  if (st.error) return st.error;
  if (!st.folders || !st.folders.length)
    return t('dlna.status_no_folders', 'On, but no folder is picked yet: TVs see an empty list.');
  return t('dlna.status_on', 'On: TVs at home list it as “{name}”.', { name: st.name || 'Kiboto' });
}

/** Where it answers and who asked, in words. */
export function dlnaDetails(st) {
  if (!st || !st.enabled || !st.running) return '';
  const where =
    st.how === 'helper'
      ? t('dlna.where_helper', 'A small helper on the host’s network announces it and passes the TVs on to Kiboto.')
      : t('dlna.where_self', 'Answering on {addresses}, port {port}.', {
          addresses: (st.addresses || []).join(', ') || '—',
          port: st.port,
        });
  const asked = t('dlna.devices_recent', 'Devices that asked in the last day: {count}.', {
    count: st.devices_recent || 0,
  });
  return `${where} ${asked}`;
}

/**
 * Every folder to offer: the ones picked, then the ones suggested (Kib's folders, folders with videos).
 * @param {any} st
 * @returns {{ path: string, name: string, videos: number | null, picked: boolean }[]}
 */
export function folderChoices(st) {
  const picked = (st?.folders || []).map((f) => ({
    path: String(f.path),
    name: String(f.name || f.path),
    videos: null,
    picked: true,
  }));
  for (const s of st?.suggested || []) {
    const hit = picked.find((p) => p.path === String(s.path));
    if (hit) hit.videos = Number(s.videos) || 0;
    else
      picked.push({
        path: String(s.path),
        name: String(s.name || s.path),
        videos: Number(s.videos) || 0,
        picked: false,
      });
  }
  return picked;
}

function foldersHtml(st) {
  const rows = folderChoices(st);
  if (!rows.length)
    return html`<p class="kibf-empty">${t('dlna.no_folders_found', 'No folders with videos found yet. Let Kib read your film folders under Settings, Kib first.')}</p>`;
  return html`<ul class="kibf-list" aria-labelledby="dlna-folders-title">
    ${rows.map(
      (r, n) => html`<li class="kibf-row${r.picked ? ' is-chosen' : ''}">
        <input type="checkbox" id="dlna-f-${n}" data-dlna-folder="${r.path}"${r.picked ? ' checked' : ''}>
        <label for="dlna-f-${n}" class="kibf-name"><strong>${r.name}</strong><span class="kibf-path">${r.path}</span></label>
        ${r.videos === null ? '' : html`<span class="kibf-state">${t('dlna.videos', '{count, plural, one {# video} other {# videos}}', { count: r.videos })}</span>`}
      </li>`
    )}
  </ul>`;
}

function cardHtml(st) {
  const on = Boolean(st && st.enabled);
  return html`<div class="nsv-row-3">
      <div class="nsv-row-4">
        <svg class="ic nsv-ic" aria-hidden="true"><use href="#i-video"/></svg>
        <div>
          <div class="nsv-fs13-bold-strong" id="dlna-title">${t('dlna.title', 'TVs and consoles at home (DLNA)')}</div>
          <div class="nsv-xs-muted" id="dlna-status" aria-live="polite">${dlnaStatus(st)}</div>
        </div>
      </div>
      <input type="checkbox" role="switch" class="sth-switch" id="dlna-toggle" aria-labelledby="dlna-title"${on ? ' checked' : ''}>
    </div>
    <div class="nsv-xs-muted-2">${t(
      'dlna.help',
      'Smart TVs, game consoles and media players at home find Kiboto in their media or sources menu and play the films in the folders you pick, with no app. Only the home network can reach it, never the internet.'
    )}</div>
    <div class="kb-note--warn kb-box dlna-warn" role="note"><svg class="ic dlna-warn-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg><span>${t(
      'dlna.warning',
      'DLNA has no sign-in. Every device on your home network can see and play the folders you pick: guests’ phones, children’s TVs and anything else on your Wi-Fi. Pick only folders everyone in the house may watch.'
    )}</span></div>
    ${on ? onHtml(st) : ''}`;
}

/** What only matters while it is on (the SettingsNetwork board): the folders TVs see, and the notes. */
function onHtml(st) {
  return html`<div class="kibf-sub nsv-fs13-bold-strong" id="dlna-folders-title">${t('dlna.folders_title', 'Folders TVs can see')}</div>
    <div id="dlna-folders">${foldersHtml(st)}</div>
    <div class="nsv-xs-muted-2">${t(
      'dlna.index_note',
      'TVs see the videos Kib has read in these folders, so going through the lists never wakes a sleeping drive; only playing a film does.'
    )}</div>
    <div class="nsv-xs-muted-2">${t(
      'dlna.formats_note',
      'Films play as they are: Kiboto does not convert them for TVs yet. Many TVs can’t play MKV, HEVC (H.265), AV1, WebM or DTS sound; such films are listed but may not play.'
    )}</div>
    <div class="nsv-xs-muted" id="dlna-details" aria-live="polite">${dlnaDetails(st)}</div>`;
}

const S = { st: /** @type {any} */ (null) };

async function put(card, body) {
  try {
    draw(card, { ...(await api.put('/api/dlna', body)), suggested: S.st?.suggested || [] });
  } catch (e) {
    if (/** @type {any} */ (e)?.error !== 'cancelled')
      showToast(
        /** @type {Error} */ (e).message || t('dlna.save_failed', 'The media server could not be changed.'),
        'error'
      );
    draw(card, S.st); // the boxes as they were
  }
}

function onChange(card, e) {
  const box = /** @type {HTMLInputElement} */ (e.target);
  const path = box?.dataset?.dlnaFolder;
  if (!path) return;
  const now = (S.st?.folders || []).map((f) => String(f.path)).filter((p) => p !== path);
  put(card, { folders: box.checked ? [...now, path] : now });
}

/** @param {HTMLElement} card @param {any} st */
export function draw(card, st) {
  S.st = st;
  card.innerHTML = cardHtml(st);
  card.querySelector('#dlna-toggle')?.addEventListener('change', () => put(card, { enabled: !(st && st.enabled) }));
}

/** Draws the card into Network's services (administrators; the mount is admin-only). */
export async function loadDlnaCard(doc = document) {
  const card = doc.getElementById(MOUNT);
  if (!card) return;
  try {
    const st = await api.get('/api/dlna', { dedupe: false });
    card.hidden = false;
    if (!card.dataset.dlnaWired) {
      card.dataset.dlnaWired = '1'; // the card is drawn again on each change; its listener is added once
      card.addEventListener('change', (e) => onChange(card, e));
    }
    draw(card, st);
  } catch (err) {
    cardTrouble(card, err, () => loadDlnaCard(doc), t('dlna.title', 'TVs and consoles at home (DLNA)'));
  }
}
