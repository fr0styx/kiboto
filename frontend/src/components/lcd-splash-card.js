import '../error-text.js';
/**
 * Start-up and shutdown animation on the front screen (Front Panel -> Screen, or Settings -> Hardware):
 * off by default; Kiboto's logo, Kib (contrib/splash), nine built-in 640 x 172 OLED scenes, or an own
 * animation from a GIF, animated PNG or WebP. The preview is made from the frames that play, and
 * "Play on the screen" shows it on the front screen itself.
 */
import { api, ApiError } from '../api.js';
import { html } from '../html.js';
import { loadTexts, t } from '../i18n.js';

await loadTexts('splash');

const WHICH = [
  ['startup', 'lcs.startup', 'When Kiboto starts'],
  ['shutdown', 'lcs.shutdown', 'When Kiboto stops'],
];

/** Ordered list of all selectable start-up / shutdown animation choices. */
export const SPLASH_CHOICES = [
  'off',
  'logo',
  'kib',
  'tape_deck',
  'split_flap',
  'cad_cutaway',
  'led_matrix',
  'vector_scope',
  'swiss_ribbon',
  'kib_peek',
  'kib_spark',
  'kib_hello',
  'own',
];

/** @type {WeakMap<HTMLElement, { gen: number, previewGen: Record<string, number> }>} */
const _cardState = new WeakMap();

function stateFor(card) {
  let s = _cardState.get(card);
  if (!s) {
    s = { gen: 0, previewGen: { startup: 0, shutdown: 0 } };
    _cardState.set(card, s);
  }
  return s;
}

function revokePreviews(card) {
  card.querySelectorAll('img[data-url]').forEach((el) => {
    const img = /** @type {HTMLImageElement} */ (el);
    if (img.dataset.url) {
      URL.revokeObjectURL(img.dataset.url);
      delete img.dataset.url;
    }
  });
}

/** The words for one slot's choice. */
export function choiceLabel(choice) {
  switch (choice) {
    case 'logo':
      return t('lcs.logo', "Kiboto's logo");
    case 'kib':
      return t('lcs.kib', 'Kib');
    case 'tape_deck':
      return t('lcs.tape_deck', 'OP-1 Tape Deck');
    case 'split_flap':
      return t('lcs.split_flap', 'Braun Split-Flap');
    case 'cad_cutaway':
      return t('lcs.cad_cutaway', 'CAD Drive Cutaway');
    case 'led_matrix':
      return t('lcs.led_matrix', 'Sharp LED Matrix');
    case 'vector_scope':
      return t('lcs.vector_scope', 'Vector Oscilloscope');
    case 'swiss_ribbon':
      return t('lcs.swiss_ribbon', 'Swiss Ribbon Cut');
    case 'kib_peek':
      return t('lcs.kib_peek', 'Kib Peek-a-Boo Rise');
    case 'kib_spark':
      return t('lcs.kib_spark', 'Kib Pulse & i-Dot Toss');
    case 'kib_hello':
      return t('lcs.kib_hello', 'Kib HELLO → kiboto Wink');
    case 'own':
      return t('lcs.own', 'Your own animation');
    default:
      return t('lcs.off', 'Off');
  }
}

/** One slot (start-up or shutdown): its choice, its own animation, preview and play. */
export function slotHtml(which, label, st) {
  const choice = (st.choices || {})[which] || 'off';
  const own = (st.own || {})[which];
  const options = SPLASH_CHOICES.map(
    (c) =>
      html`<option value="${c}" ${c === choice ? 'selected' : ''} ${(c === 'own' && !own) || (c === 'kib' && st.kib === false) ? 'disabled' : ''}>${choiceLabel(c)}</option>`
  );
  const ownLine = own
    ? t('lcs.own_is', 'Your animation: {seconds} s.', { seconds: own.seconds })
    : t('lcs.own_none', 'No own animation yet.');
  return html`<div class="lcs-slot" data-lcs="${which}">
    <label class="lcs-choose"
      ><span>${label}</span>
      <select class="tz-select-input" data-lcs-choice="${which}">${options}</select></label
    >
    <div class="lcs-preview" data-lcs-preview="${which}" ${choice === 'off' ? 'hidden' : ''}>
      <img alt="${t('lcs.preview_alt', 'What the front screen shows')}" width="320" height="86" decoding="async" />
    </div>
    <p class="fw-status">${ownLine}</p>
    <div class="lcs-actions">
      <label class="btn-pill-toggle lcs-upload"
        >${t('lcs.upload', 'Upload a GIF or animated PNG')}
        <input type="file" accept="image/gif,image/png,image/webp" data-lcs-file="${which}" hidden
      /></label>
      ${own ? html`<button type="button" class="btn-pill-toggle" data-lcs-remove="${which}">${t('lcs.remove', 'Remove it')}</button>` : ''}
      <button type="button" class="btn-pill-toggle" data-lcs-play="${which}" ${choice === 'off' ? html`disabled data-i18n-title="lcs.play_off" title="${t('lcs.play_off', 'Choose an animation first')}"` : ''}>
        ${t('lcs.play', 'Play on the screen')}
      </button>
    </div>
  </div>`;
}

/** The card. */
export function cardHtml(st) {
  const slots = WHICH.map(([w, k, en]) => slotHtml(w, t(k, en), st));
  return html`<div class="fw-head">
      <div>
        <h3 class="account-h">${t('lcs.title', 'Start-up and shutdown animation')}</h3>
        <p class="fw-status">
          ${t('lcs.desc', 'What the front screen shows while Kiboto starts and stops. Your own animation: 640 × 172, at most 10 seconds.')}
        </p>
      </div>
    </div>
    ${slots}
    <p class="fw-error" data-lcs-error role="alert" hidden></p>`;
}

async function showPreview(card, which, choice) {
  const cs = stateFor(card);
  const seq = (cs.previewGen[which] = (cs.previewGen[which] || 0) + 1);
  const box = /** @type {HTMLElement | null} */ (card.querySelector(`[data-lcs-preview="${which}"]`));
  if (!box) return;
  box.hidden = choice === 'off';
  if (choice === 'off') return;
  const img = /** @type {HTMLImageElement | null} */ (box.querySelector('img'));
  if (!img) return;
  try {
    const res = await api.request(`/api/lcd/splash/${which}/preview.gif?choice=${encodeURIComponent(choice)}`);
    if (seq !== cs.previewGen[which] || !img.isConnected) return;
    if (!res.ok) return;
    const blob = await res.blob();
    if (seq !== cs.previewGen[which] || !img.isConnected) return;
    const url = URL.createObjectURL(blob);
    if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
    img.dataset.url = url;
    img.src = url;
  } catch {
    if (seq === cs.previewGen[which] && box.isConnected) box.hidden = true;
  }
}

function say(card, e) {
  const box = /** @type {HTMLElement | null} */ (card.querySelector('[data-lcs-error]'));
  if (!box) return;
  box.textContent = e instanceof Error ? e.message : String(e || '');
  box.hidden = !box.textContent;
}

/** Wires one drawing of the card; `redraw` draws it again from a new status. */
export function wire(card, st, redraw) {
  const cs = stateFor(card);
  for (const [which] of WHICH) showPreview(card, which, (st.choices || {})[which] || 'off');
  card.querySelectorAll('[data-lcs-choice]').forEach((sel) =>
    sel.addEventListener('change', async () => {
      const which = sel.getAttribute('data-lcs-choice');
      const next = /** @type {HTMLSelectElement} */ (sel).value;
      const seq = ++cs.gen;
      try {
        const updated = await api.put('/api/lcd/splash', { which, choice: next });
        if (seq !== cs.gen || !card.isConnected) return;
        redraw(updated);
      } catch (e) {
        if (seq === cs.gen && card.isConnected) say(card, e);
      }
    })
  );
  card.querySelectorAll('[data-lcs-file]').forEach((input) =>
    input.addEventListener('change', async () => {
      const which = input.getAttribute('data-lcs-file');
      const file = /** @type {HTMLInputElement} */ (input).files?.[0];
      if (!file) return;
      const seq = ++cs.gen;
      try {
        const res = await api.postRaw(`/api/lcd/splash/${which}/own`, file, {
          headers: { 'Content-Type': file.type || 'application/octet-stream' },
        });
        if (seq !== cs.gen || !card.isConnected) return;
        const body = await res.json().catch(() => ({}));
        if (seq !== cs.gen || !card.isConnected) return;
        if (!res.ok) {
          if (!body?.detail) throw new Error(t('lcs.upload_failed', 'That file could not be used.'));
          throw ApiError.fromBody(res.status, body); // in the reader's language (OS10-UI-17c)
        }
        const updated = await api.put('/api/lcd/splash', { which, choice: 'own' });
        if (seq !== cs.gen || !card.isConnected) return;
        redraw(updated);
      } catch (e) {
        if (seq === cs.gen && card.isConnected) say(card, e);
      }
    })
  );
  card.querySelectorAll('[data-lcs-remove]').forEach((b) =>
    b.addEventListener('click', async () => {
      const seq = ++cs.gen;
      try {
        const updated = await api.delete(`/api/lcd/splash/${b.getAttribute('data-lcs-remove')}/own`);
        if (seq !== cs.gen || !card.isConnected) return;
        redraw(updated);
      } catch (e) {
        if (seq === cs.gen && card.isConnected) say(card, e);
      }
    })
  );
  card.querySelectorAll('[data-lcs-play]').forEach((b) =>
    b.addEventListener('click', async () => {
      const which = b.getAttribute('data-lcs-play');
      try {
        await api.post(`/api/lcd/splash/${which}/play`, { which, choice: (st.choices || {})[which] });
      } catch (e) {
        if (card.isConnected) say(card, e);
      }
    })
  );
}

/** Draws the card into its place on the Front screen page. */
export async function renderLcdSplashCard(mount = document.getElementById('lcd-splash-card')) {
  if (!mount) return;
  const cs = stateFor(mount);
  const initSeq = ++cs.gen;
  const draw = (st) => {
    revokePreviews(mount);
    cs.previewGen.startup = (cs.previewGen.startup || 0) + 1;
    cs.previewGen.shutdown = (cs.previewGen.shutdown || 0) + 1;
    mount.innerHTML = cardHtml(st);
    mount.hidden = false;
    wire(mount, st, draw);
  };
  try {
    const st = await api.get('/api/lcd/splash');
    if (initSeq !== cs.gen || !mount.isConnected) return;
    draw(st);
  } catch {
    if (initSeq === cs.gen && mount.isConnected) mount.hidden = true;
  }
}
