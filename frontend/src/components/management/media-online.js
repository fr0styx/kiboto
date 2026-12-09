/**
 * Video settings → For you → your own TMDb and OpenSubtitles accounts (My account had them until
 * setui-b; it now links here): each person's own switches for the video player's two
 * outside services (GET/PUT /api/media/online). TMDb adds posters and plots, OpenSubtitles finds
 * subtitles; both are off until the person turns them on with their own key. A key is sent once and
 * never comes back: the card only says one is set. Kids and guests see that it isn't for them.
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { t } from '../../i18n.js';

const CARD_ID = 'media-online-card';

function keyPlaceholder(set) {
  return set ? t('mediaon.key_set', 'Key set. Type a new one to replace it.') : t('mediaon.key_none', 'Paste your key');
}

function serviceHtml(id, title, desc, st) {
  return html`<fieldset class="kb-form media-online-service" data-service="${id}">
    <legend class="kb-title">${title}</legend>
    <p class="kb-muted">${desc}</p>
    <label class="kb-toggle"><input type="checkbox" data-mo="enabled" ${st.enabled ? 'checked' : ''}> ${t('mediaon.on', 'On')}</label>
    <label class="kb-field">${t('mediaon.key', 'API key')}
      <input type="password" data-mo="key" autocomplete="off" spellcheck="false" maxlength="1000" placeholder="${keyPlaceholder(st.key_set)}"></label>
    ${
      id === 'opensubtitles'
        ? html`<label class="kb-field">${t('mediaon.user', 'OpenSubtitles user name (optional)')}
            <input type="text" data-mo="username" autocomplete="off" spellcheck="false" maxlength="100" value="${st.username || ''}"></label>
          <label class="kb-field">${t('mediaon.pass', 'OpenSubtitles password (optional, for more downloads a day)')}
            <input type="password" data-mo="password" autocomplete="new-password" maxlength="200" placeholder="${st.password_set ? t('mediaon.pass_set', 'Password set') : ''}"></label>`
        : ''
    }
    <div class="kb-row">
      <button type="button" class="btn-pill-toggle is-primary" data-mo="save">${t('mediaon.save', 'Save')}</button>
      ${st.key_set ? html`<button type="button" class="btn-pill-toggle" data-mo="remove">${t('mediaon.remove', 'Remove key')}</button>` : ''}
      <span class="kb-muted" data-mo="said" role="status" aria-live="polite"></span>
    </div>
  </fieldset>`;
}

/** The card's inside for the state from GET /api/media/online. */
export function mediaOnlineHtml(st) {
  if (!st || st.allowed === false) {
    return html`<p class="kb-muted">${t('mediaon.not_allowed', 'Outside services are not available for this account.')}</p>`;
  }
  const off = { enabled: false, key_set: false };
  return html`<p class="kb-muted">${t(
    'mediaon.desc',
    'The video player can show posters and plots from TMDb and find subtitles on OpenSubtitles. Both are off until you turn them on with your own free key from each site. Pictures and details next to your videos always come first.'
  )}</p>
    ${serviceHtml(
      'tmdb',
      t('mediaon.tmdb', 'Posters and plots from TMDb'),
      t('mediaon.tmdb_desc', "TMDb is sent the film's or show's name and year from the file name, never the file."),
      st.tmdb || off
    )}
    ${serviceHtml(
      'opensubtitles',
      t('mediaon.osub', 'Subtitles from OpenSubtitles'),
      t(
        'mediaon.osub_desc',
        'When you search, OpenSubtitles is sent a fingerprint of the video, the words of its file name and the language.'
      ),
      st.opensubtitles || off
    )}`;
}

/** What Save sends for one service: only what the person typed or changed. */
export function changesFrom(box) {
  const val = (k) => /** @type {HTMLInputElement | null} */ (box.querySelector(`[data-mo="${k}"]`));
  /** @type {Record<string, any>} */
  const change = { enabled: Boolean(val('enabled')?.checked) };
  const key = val('key')?.value.trim();
  if (key) change.key = key;
  const user = val('username');
  if (user) change.username = user.value.trim();
  const pass = val('password')?.value;
  if (pass) change.password = pass;
  return change;
}

async function send(card, service, change) {
  const box = card.querySelector(`[data-service="${service}"]`);
  const said = box?.querySelector('[data-mo="said"]');
  try {
    const st = await api.put('/api/media/online', { [service]: change });
    draw(card, st);
    const again = card.querySelector(`[data-service="${service}"] [data-mo="said"]`);
    if (again)
      again.textContent = change.key === '' ? t('mediaon.removed', 'Key removed.') : t('mediaon.saved', 'Saved.');
  } catch (e) {
    if (said) said.textContent = t('mediaon.failed', 'Could not save: {error}', { error: e?.message || '' });
  }
}

function draw(card, st) {
  card.innerHTML = String(mediaOnlineHtml(st));
  card.querySelectorAll('[data-service]').forEach((box) => {
    const service = /** @type {HTMLElement} */ (box).dataset.service;
    box.querySelector('[data-mo="save"]')?.addEventListener('click', () => send(card, service, changesFrom(box)));
    box
      .querySelector('[data-mo="remove"]')
      ?.addEventListener('click', () => send(card, service, { enabled: false, key: '', password: '' }));
  });
}

/** Video settings: draws the card into its place (once). */
export async function installMediaOnline(mount = document.querySelector('[data-vset-own-online]')) {
  if (!mount || mount.querySelector(`#${CARD_ID}`)) return;
  let st;
  try {
    st = await api.get('/api/media/online');
  } catch {
    return; // a server without the player's outside services: no card
  }
  const card = Object.assign(document.createElement('div'), { id: CARD_ID, className: 'kb-card kb-card--divided' });
  mount.append(card);
  draw(card, st);
}
