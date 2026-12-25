// Kib's own Settings (kibcv-a, the KibSettings board): one page with For me (every person, their
// account only) and Household (those who manage Kib), each as a few cards in plain words. The model,
// the index, the helper servers and everything else technical stay reachable under one For experts
// row: Settings' old Kib pane, taken in with its handlers, so no setting is lost and old search links
// still land there.
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { loadTexts, t } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { showToast } from '../toast.js';
import { formatNumber, formatDate } from '../format.js';
import { formatRole } from './role-names.js';
import { ki } from './kib-icons.js';
import { wireTablists } from './tab-a11y.js';
import { kibState } from './management/kib-status-line.js';
import { folderRows, folderState, folderName } from './management/kib-folders.js';
import { modelOf } from './management/kib-model-choice.js';
import { forMeHtml, adoptExperts, syncKibPaper } from './kib-window.js';

await loadTexts('kibset');

const esc = (s) => escapeHtml(String(s ?? ''));
/** The times a person may keep chats for, in days; the household's cap stops the list. */
export const KEEP_CHOICES = [7, 30, 90, 180, 365];
/** The household's longest times. */
export const CAP_CHOICES = [30, 90, 180, 365];
/** A person's Kib settings before they change any. */
export const KIB_DEFAULTS = {
  web_new_chats: false,
  sources: true,
  keep_days: 90,
  buddy: true,
  start_search: true,
  own_files: true,
  skip: [],
  immich_search: true,
  // A missing skin follows the desktop collection. Only a manual selection sets style.
  season: 'auto',
};

/** "90 days", "1 year". */
export function daysWords(n) {
  return n >= 365 ? t('kibs2.year', '1 year') : t('kibs2.days', '{many} days', { many: n });
}

/** The person's own settings, with the defaults filled in. */
export function myKibPrefs() {
  const u = /** @type {any} */ (globalThis).kibotoUser;
  return { ...KIB_DEFAULTS, ...(u?.preferences?.kib || {}) };
}

let _kibSaveSeq = 0;
let _kibSaveQueue = Promise.resolve();

/** Saves the person's settings (serialized so a stale failed PUT never overwrites a newer edit). */
export async function saveMyKib(change) {
  const u = /** @type {any} */ (globalThis).kibotoUser;
  const before = myKibPrefs();
  const next = { ...before, ...change };
  const token = ++_kibSaveSeq;
  // kept here at once, so a second change right after the first builds on it
  const keep = (k) => {
    if (u) u.preferences = { ...(u.preferences || {}), kib: k };
    document.getElementById('kib-window')?.classList.toggle('no-sources', k.sources === false);
    document.getElementById('kib-buddy')?.toggleAttribute('hidden', k.buddy === false);
    KibotoEventBus.emit('boot:shown', { name: 'nokib', shown: k.buddy === false });
    KibotoEventBus.emit('kib:look-changed', { style: k.style, season: k.season, buddy: k.buddy !== false });
  };
  keep(next);
  const samePerson = () => u?.id === /** @type {any} */ (globalThis).kibotoUser?.id;
  const run = _kibSaveQueue.then(async () => {
    if (!samePerson()) return;
    try {
      await api.put('/api/auth/me/preferences', { kib: change });
    } catch (err) {
      if (!samePerson()) return;
      if (token === _kibSaveSeq) keep(before);
      throw err;
    }
    return next;
  });
  _kibSaveQueue = run.catch(() => {});
  return run;
}

/** A switch row: words on the left, the switch on the right. */
function switchRow(id, title, note, on, extra = '') {
  return `<label class="kibs-row" for="${id}">
      <span class="kibs-row-words"><b>${esc(title)}</b>${note ? `<span>${esc(note)}</span>` : ''}</span>
      <input class="kibc-switch" type="checkbox" role="switch" id="${id}"${on ? ' checked' : ''}${extra}>
    </label>`;
}

/** A card with an icon and a title. */
function card(icon, title, body, cls = '') {
  return `<section class="kibs-card ${cls}"><h3>${ki(icon, 16)}<span>${esc(title)}</span></h3>${body}</section>`;
}

/** For me: My files, Answers, My chats, Kib on the desktop. */
export function forMeCardsHtml(p, sees, chats) {
  const folders = Array.isArray(sees?.own_folders) ? sees.own_folders : [];
  const skip = Array.isArray(p.skip) ? p.skip : [];
  const which = !p.own_files
    ? t('kibs2.none', 'None')
    : skip.length
      ? skip.length === 1
        ? t('kibs2.all_but_1', 'All but 1 folder')
        : t('kibs2.all_but_n', 'All but {many} folders', { many: skip.length })
      : t('kibs2.all', 'All of them');
  const folderList = folders.length
    ? folders
        .map(
          (f) =>
            `<label class="kibs-check"><input type="checkbox" data-kibs-skip="${esc(f)}"${skip.includes(f) ? '' : ' checked'}${p.own_files ? '' : ' disabled'}><span>${esc(f)}</span></label>`
        )
        .join('')
    : `<p class="kibs-note">${esc(t('kibs2.no_own', 'Kib has not read folders of yours yet.'))}</p>`;
  const skipped = skip.length
    ? `<p class="kibs-note">${esc(t('kibs2.skipped', 'Skipped: {list}', { list: skip.map((s) => `${t('kibs2.my_files', 'My files')} › ${s}`).join(', ') }))}</p>`
    : '';
  const noWeb = sees && sees.web === false;
  const keep = Math.min(Number(p.keep_days) || 90, Number(sees?.cap) || 365);
  const cap = Number(sees?.cap) || 365;
  const options = KEEP_CHOICES.filter((d) => d <= cap)
    .map((d) => `<option value="${d}"${d === keep ? ' selected' : ''}>${esc(daysWords(d))}</option>`)
    .join('');
  const count =
    chats === 1
      ? t('kibs2.chats_1', 'Pinned chats are kept. 1 chat now.')
      : t('kibs2.chats_n', 'Pinned chats are kept. {many} chats now.', { many: chats });
  return [
    card(
      'folder',
      t('kibs2.my_files', 'My files'),
      `${switchRow('kibs-own', t('kibs2.own', 'Kib reads my own files'), t('kibs2.own_2', 'Answers from them show only to you.'), p.own_files)}
       <details class="kibs-which"><summary><span>${esc(t('kibs2.which', 'Which ones'))}</span><span class="kibs-val">${esc(which)} ›</span></summary><div class="kibs-which-list">${folderList}</div></details>
       ${skipped}
       <div data-kibs-paper></div>`
    ),
    card(
      'spark',
      t('kibs2.answers', 'Answers'),
      `${switchRow(
        'kibs-web',
        t('kibs2.web', 'Web on in new chats'),
        noWeb
          ? t('kibc.web_never', 'Kids and guests never use the web.')
          : p.web_new_chats
            ? t('kibs2.web_on', 'On: each new chat may look things up on the web.')
            : t('kibs2.web_off', 'Off: Kib uses only this Kiboto until you turn Web on in a chat.'),
        p.web_new_chats && !noWeb,
        noWeb ? ` disabled title="${esc(t('kibc.web_never', 'Kids and guests never use the web.'))}"` : ''
      )}
       ${switchRow('kibs-sources', t('kibs2.sources', 'Show sources under answers'), '', p.sources)}`
    ),
    card(
      'doc',
      t('kibs2.chats', 'My chats'),
      `<label class="kibs-row" for="kibs-keep"><span class="kibs-row-words"><b>${esc(t('ai.retention_label', 'Delete chats not used for'))}</b><span>${esc(count)}</span></span>
         <select id="kibs-keep" class="kibs-select">${options}</select></label>
       <div class="kibs-btns">
         <button type="button" class="kibs-btn" data-kibs="download">${ki('down', 15)}<span>${esc(t('kibs2.download', 'Download my chats'))}</span></button>
         <button type="button" class="kibs-btn is-danger" data-kibs="delete-all">${esc(t('kibs2.delete_all', 'Delete all…'))}</button>
       </div>`
    ),
    card(
      'spark',
      t('kibs2.desktop', 'Kib on the desktop'),
      `${switchRow('kibs-buddy', t('kibs2.buddy', 'Kib’s little helper'), t('kibs2.buddy_2', 'The spark in the corner with tips'), p.buddy)}
       ${switchRow('kibs-start', t('kibs2.start', 'Ask Kib from Start search'), t('kibs2.start_2', 'A question in search goes to Kib'), p.start_search)}
       <div class="kibs-btns">
         <button type="button" class="kibs-btn" data-kibs="customize-kib">${ki('palette', 15)}<span>${esc(t('kibs2.customize', 'Customize Kib →'))}</span></button>
       </div>`
    ),
  ].join('');
}

const TIER = { quick: 'fast', balanced: 'auto', thorough: 'best' };

/** Which of Quick, Balanced and Thorough the model choice is ("" when a model was picked by name). */
export function thinkOf(choice) {
  const c = String(choice || 'auto');
  if (c === 'fast') return 'quick';
  if (c === 'best') return 'thorough';
  return c === 'manual' ? '' : 'balanced';
}

/** Where Kib runs, from the hardware it found: the first chip it has, then the rest in order. */
export function runsOn(accel) {
  const name = {
    NPU: t('kibs2.npu', 'The AI chip'),
    GPU: t('kibs2.gpu', 'The graphics chip'),
    CPU: t('kibs2.cpu', 'The processor'),
  };
  const chain = (Array.isArray(accel?.fallback_chain) ? accel.fallback_chain : []).filter((c) => c.available);
  const first = chain[0]?.type || 'CPU';
  const rest = chain.slice(1).map((c) => String(name[c.type] || c.type).toLowerCase());
  return { first: name[first] || first, rest };
}

/** "About 18 words a second, measured today." */
export function speedWords(bench, model) {
  const r = (bench?.results || []).find((x) => x.name === model);
  const tps = Number(r?.tokens_per_s || 0);
  if (!tps) return t('kibs2.not_measured', 'Its speed is not measured yet.');
  const words = Math.max(1, Math.round(tps * 0.75)); // a word is about four thirds of a token
  const at = Number(bench?.finished_at || 0);
  const today = at && new Date(at * 1000).toDateString() === new Date().toDateString();
  return today
    ? t('kibs2.speed_today', 'About {rate} words a second, measured today.', { rate: words })
    : t('kibs2.speed_on', 'About {rate} words a second, measured {date}.', {
        rate: words,
        date: at ? formatDate(at * 1000) : '—',
      });
}

/** How Kib thinks: Quick / Balanced / Thorough, where it runs and its measured speed. */
function thinksCard(cfg, bench, status) {
  const now = thinkOf(cfg?.model_choice);
  const row = (key, title, note) => {
    const tier = TIER[key];
    const off = tier !== 'auto' && !modelOf(tier, bench, cfg?.active_model || '').name;
    return `<label class="kibs-radio${off ? ' is-off' : ''}"${off ? ` title="${esc(t('kibs2.measure_first', 'Measure the speed first.'))}"` : ''}>
        <input type="radio" name="kibs-think" value="${key}"${now === key ? ' checked' : ''}${off ? ' disabled' : ''}>
        <span class="kibs-row-words"><b>${esc(title)}</b><span>${esc(note)}</span></span></label>`;
  };
  const run = runsOn(status?.acceleration || status?.hardware);
  const then = run.rest.length ? t('kibs2.then', 'Then {list} if busy.', { list: run.rest.join(', ') }) : '';
  const manual = now
    ? ''
    : `<p class="kibs-note">${esc(t('kibm.manual', 'You picked {model} by name. Choose one above to let Kiboto pick again.', { model: cfg?.active_model || '' }))}</p>`;
  return card(
    'spark',
    t('kibs2.thinks', 'How Kib thinks'),
    `<div class="kibs-radios" role="radiogroup" aria-label="${esc(t('kibs2.thinks', 'How Kib thinks'))}">
       ${row('quick', t('kibs2.quick', 'Quick'), t('kibs2.quick_2', 'Short answers in a second or two.'))}
       ${row('balanced', t('kibs2.balanced', 'Balanced'), t('kibs2.balanced_2', 'Good answers, a few seconds. Best on this Kiboto.'))}
       ${row('thorough', t('kibs2.thorough', 'Thorough'), t('kibs2.thorough_2', 'The most careful answers. Can take half a minute.'))}
     </div>${manual}
     <div class="kibs-runs"><span class="kibs-runs-on">${esc(t('kibs2.runs_on', 'Runs on'))}</span><b>${esc(run.first)}</b></div>
     <p class="kibs-note">${esc([then, speedWords(bench, cfg?.active_model)].filter(Boolean).join(' '))}
       <button type="button" class="kibw-link" data-kibs="measure">${esc(t('kibs2.measure', 'Measure again'))}</button></p>`
  );
}

/** What Kib may read: the folders, photos and voice memos. */
function readsCard(cfg, status) {
  const rows = folderRows(status || {});
  const list = rows.length
    ? rows
        .map((r) => {
          const st = folderState(r.path, status, r.info);
          const words = !r.chosen
            ? ''
            : st.key === 'asleep'
              ? t('kibs2.asleep_later', 'asleep · later')
              : st.key === 'reading'
                ? t('kibs2.reading', 'reading')
                : t('kibs2.read', 'read');
          return `<label class="kibs-check"><input type="checkbox" data-kibs-folder="${esc(r.path)}"${r.chosen ? ' checked' : ''}><span>${esc(folderName(r.path))}</span><span class="kibs-state is-${esc(st.key)}">${esc(words)}</span></label>`;
        })
        .join('')
    : `<p class="kibs-note">${esc(t('kibs.no_folder', 'No folder is chosen, so Kib reads nothing.'))}</p>`;
  const noVoice = !cfg?.transcribe_endpoint;
  return card(
    'folder',
    t('kibs2.reads', 'What Kib may read'),
    `<div class="kibs-folders">${list}</div>
     ${switchRow('kibs-vision', t('kibs2.vision', 'Describe photos, read their text'), '', String(cfg?.vision_captions || 'auto') !== 'off')}
     ${switchRow(
       'kibs-voice',
       t('kibs2.voice', 'Voice memos to text'),
       noVoice ? t('kibs2.voice_none', 'Needs a speech to text server, under For experts.') : '',
       !noVoice && cfg?.transcribe_audio !== false,
       noVoice
         ? ` disabled title="${esc(t('kibs2.voice_none', 'Needs a speech to text server, under For experts.'))}"`
         : ''
     )}
     <p class="kibs-note kibs-moon">${ki('moon', 14)}<span>${esc(t('kibs2.idle', 'Reads when this Kiboto is idle, and only while a drive is awake.'))}</span></p>`
  );
}

/** Who may use Kib, person by person. */
function whoCard(access) {
  const people = Array.isArray(access?.people) ? access.people : [];
  const rows = people
    .map((p) => {
      const role = formatRole(p.role, p.role_name);
      const sub = `${role} · ${p.web ? t('kibs2.with_web', 'with web') : t('kibs2.no_web', 'no web')}`;
      const fixed = p.fixed
        ? ` disabled title="${esc(t('kibs2.fixed', 'Those who run this Kiboto always may use Kib.'))}"`
        : '';
      return `<label class="kibs-person" for="kibs-p-${esc(p.id)}"><span class="kibs-face" aria-hidden="true">${esc(
        String(p.name || '?')
          .slice(0, 1)
          .toUpperCase()
      )}</span>
        <span class="kibs-row-words"><b>${esc(p.name)}</b><span>${esc(sub)}</span></span>
        <input class="kibc-switch" type="checkbox" role="switch" id="kibs-p-${esc(p.id)}" data-kibs-person="${esc(p.id)}"${p.on ? ' checked' : ''}${fixed}></label>`;
    })
    .join('');
  return card(
    'eye',
    t('kibs2.who', 'Who may use Kib'),
    `<div class="kibs-people">${rows}</div>
     <p class="kibs-note">${esc(t('kibs2.who_2', 'Kids and guests never use the web. Kib sees only what each person can open.'))}</p>`
  );
}

/** Kept and forgotten: the household's longest time for chats, and Start over. */
function keptCard(cfg) {
  const raw = Number(cfg?.conversation_retention_days || 0);
  const cap = raw > 0 ? Math.min(raw, 365) : 365;
  const options = CAP_CHOICES.map(
    (d) => `<option value="${d}"${d === cap ? ' selected' : ''}>${esc(daysWords(d))}</option>`
  ).join('');
  return card(
    'moon',
    t('kibs2.kept', 'Kept and forgotten'),
    `<label class="kibs-row" for="kibs-cap"><span class="kibs-row-words"><b>${esc(t('kibs2.cap', 'Keep chats at most'))}</b></span>
       <select id="kibs-cap" class="kibs-select">${options}</select></label>
     <p class="kibs-note">${esc(t('kibs2.cap_2', 'Each person may choose shorter. Chats are stored locked on this Kiboto.'))}</p>
     <div class="kibs-row is-stack"><span class="kibs-row-words"><b>${esc(t('kib4.start_over_h', 'Start over'))}</b><span>${esc(t('kibs2.start_over_2', 'Kib forgets what it read and reads the folders again. Files and chats are not touched.'))}</span></span>
       <button type="button" class="kibs-btn is-danger" data-kib-flush>${esc(t('kibs2.forget', 'Forget and read again…'))}</button></div>`
  );
}

/** The page's top: Back, the two parts, "Changes save at once", Kib's state and Find a setting. */
function headHtml(may, status) {
  const s = status ? kibState(status) : null;
  const files = Number(status?.indexed_count ?? status?.index_stats?.total_files ?? 0) || 0;
  const pill = s
    ? `<span class="kibs-pill is-${esc(s.key)}" role="status">${esc(s.key === 'ready' ? `${s.title} · ${files === 1 ? t('kibs2.read_1', 'read 1 file') : t('kibs2.read_n', 'read {many} files', { many: formatNumber(files) })}` : s.title)}</span>`
    : '';
  const seg = may
    ? `<div class="kibs-seg" role="tablist" aria-label="${esc(t('kibs2.parts', 'Parts of Kib’s settings'))}">
         <button type="button" class="kibs-seg-btn" role="tab" data-kibset="me" aria-selected="true">${esc(t('setb.for_me', 'For me'))}</button>
         <button type="button" class="kibs-seg-btn" role="tab" data-kibset="house" aria-selected="false">${esc(t('setb.household', 'Household'))}</button>
       </div>`
    : '';
  return `<div class="kibs-head">
      <button type="button" class="kibw-ico" data-kibw="back" title="${esc(t('setb.kib_back', 'Back to Kib'))}" aria-label="${esc(t('setb.kib_back', 'Back to Kib'))}">${ki('back', 18)}</button>
      <h2>${esc(t('kibs2.settings', 'Settings'))}</h2>
      ${seg}
      <span class="kibs-saved">${ki('check', 14)}${esc(t('kibs2.saves', 'Changes save at once'))}</span>
      <span class="kibw-grow"></span>
      ${pill}
      <label class="kibs-find">${ki('search', 14)}<input type="search" id="kibs-find" placeholder="${esc(t('kibs2.find', 'Find a setting'))}" aria-label="${esc(t('kibs2.find', 'Find a setting'))}"></label>
    </div>`;
}

/** The whole page: its head, For me, and Household for those who may change it. */
function pageHtml({ may, status, me, p, sees, chats, cfg, bench, access }) {
  return `${headHtml(may, status)}
    <div class="kibs-page">
      <section id="kib-set-me" class="kibs-part" aria-labelledby="kibs-me-h">
        <h2 id="kibs-me-h">${esc(t('setb.for_me', 'For me'))}</h2>
        <p class="kibs-lead">${esc(t('kibs2.me_lead', 'Only your account. Nobody else can read your chats, administrators included.'))}</p>
        ${me && (me.allowed === false || me.search === false) ? forMeHtml(me) : ''}
        <div class="kibs-grid">${forMeCardsHtml(p, sees, chats)}</div>
      </section>
      ${may ? houseHtml(cfg, bench, status, access) : ''}
    </div>`;
}

/** The Household part: the four cards and For experts (filled by adoptExperts). */
function houseHtml(cfg, bench, status, access) {
  return `<section id="kib-set-house" class="kibs-part" aria-labelledby="kibs-house-h">
        <h2 id="kibs-house-h">${esc(t('setb.household', 'Household'))}</h2>
        <p class="kibs-lead">${esc(t('kibs2.house_lead', 'Applies to everyone. Only administrators can change these; others don’t see this part.'))}</p>
        <div class="kibs-grid">${thinksCard(cfg, bench, status)}${readsCard(cfg, status)}${whoCard(access)}${keptCard(cfg)}</div>
        <button type="button" class="kibs-experts" id="kib-experts" data-kibs="experts" aria-controls="kib-set-experts">
          <span class="kibs-row-words"><b>${esc(t('kibs2.experts', 'For experts'))}</b><span>${esc(t('kibs2.experts_2', 'The answering model and more from Hugging Face, the reading model and index size, sorting helper, photo search by meaning, speech to text server'))}</span></span>
          <span class="kibs-val" aria-hidden="true">›</span></button>
      </section>
      <section id="kib-set-experts" class="kibs-part kexp-part" aria-labelledby="kibs-exp-h" hidden>
        <div class="kexp-crumb"><button type="button" class="kibw-link" data-kibset="house">${esc(t('setb.household', 'Household'))} ›</button>
          <h2 id="kibs-exp-h">${esc(t('kibs2.experts', 'For experts'))}</h2>
          <p class="kibs-lead">${esc(t('kexp.lead', 'Administrators only. Bigger choices here can make Kib slower or use more memory; Kiboto warns first.'))}</p></div>
        <div class="kibs-experts-body"></div>
      </section>`;
}

/**
 * Draws the page into the box and wires it.
 * @param {HTMLElement} box
 * @param {{ may: boolean, view?: string }} opts may: the person manages Kib
 */
export async function drawKibSettings(box, { may, view = 'me' }) {
  const p = myKibPrefs();
  const get = (url) => api.get(url).catch(() => null);
  const [me, sees, list, status, cfg, bench, access] = await Promise.all([
    get('/api/ai/access/me'),
    get('/api/ai/sees'),
    get('/api/ai/conversations'),
    get('/api/media/status'),
    may ? get('/api/ai/config') : null,
    may ? get('/api/ai/models/benchmark') : null,
    may ? get('/api/ai/access') : null,
  ]);
  const chats = Array.isArray(list?.conversations) ? list.conversations.length : 0;
  // the old pane under For experts keeps its handlers: it waits outside while the page is drawn again
  let hold = document.getElementById('kib-hold');
  if (!hold)
    hold = document.body.appendChild(Object.assign(document.createElement('div'), { id: 'kib-hold', hidden: true }));
  box.querySelectorAll('#mgmt-pane-ai-index, #kib-more-mount').forEach((n) => hold.appendChild(n));
  box.innerHTML = pageHtml({ may, status, me, p, sees, chats, cfg, bench, access });
  bindPage(box, { may });
  // Paperwork's switch: its words and view are a part of their own (later-paperwork)
  await import('./management/kib-paperwork.js')
    .then((m) => m.mountPaperSwitch(box, saveMyKib, () => syncKibPaper()))
    .catch(() => {});
  wireTablists(box); // For me and Household by the arrow keys too (A11-UX-24)
  if (may) await adoptExperts(/** @type {HTMLElement} */ (box.querySelector('.kibs-experts-body'))).catch(() => {});
  if (view === 'house' && may) scrollToPart(box, 'house');
}

/** For experts as its own view, under Household (the KibExperts board); For me and Household step aside. */
export function showExperts(box, on = true) {
  box.classList.toggle('is-experts', on);
  const part = box.querySelector('#kib-set-experts');
  if (part) /** @type {HTMLElement} */ (part).hidden = !on;
  box.querySelectorAll('#kib-set-me, #kib-set-house').forEach((el) => {
    /** @type {HTMLElement} */ (el).hidden = on;
  });
  box.querySelectorAll('.kibs-seg-btn[data-kibset]').forEach((b) => {
    const house = /** @type {HTMLElement} */ (b).dataset.kibset === 'house';
    if (on) b.setAttribute('aria-selected', house ? 'true' : 'false');
  });
  if (on) box.querySelector('#kib-set-experts')?.scrollIntoView?.({ block: 'start' });
}

/** Scrolls to For me or Household and marks its part of the switch. */
function scrollToPart(box, part) {
  if (box.classList.contains('is-experts')) showExperts(box, false);
  box.querySelectorAll('.kibs-seg-btn[data-kibset]').forEach((b) => {
    b.setAttribute('aria-selected', /** @type {HTMLElement} */ (b).dataset.kibset === part ? 'true' : 'false');
  });
  box.querySelector(part === 'house' ? '#kib-set-house' : '#kib-set-me')?.scrollIntoView({ block: 'start' });
}

/**
 * Find a setting: cards and rows whose words do not match are left out (A11-UX-19: dimmed ones stayed
 * focusable but could not be read); the first match is shown. Words nothing matches leave all shown.
 */
export function findSetting(box, words) {
  const q = String(words || '')
    .trim()
    .toLowerCase();
  let first = null;
  const all = [...box.querySelectorAll('.kibs-card, .kibs-experts')];
  const hits = all.filter((el) => !q || (el.textContent || '').toLowerCase().includes(q));
  all.forEach((el) => {
    el.classList.toggle('is-dim', hits.length > 0 && !hits.includes(el));
    if (q && !first && hits.includes(el)) first = el;
  });
  const hit = /** @type {HTMLElement | null} */ (first);
  // a setting under For experts opens that view, and its folded card
  const experts = Boolean(hit && (hit.classList.contains('kibs-experts') || hit.closest('#kib-set-experts')));
  if (q && experts !== box.classList.contains('is-experts')) showExperts(box, experts);
  if (hit instanceof HTMLDetailsElement) hit.open = true;
  hit?.scrollIntoView?.({ block: 'nearest' });
  return first;
}

/** A change saved, or what went wrong. */
async function saved(work) {
  try {
    await work();
  } catch (err) {
    showToast(t('kibs2.not_saved', 'Not saved: {error}', { error: /** @type {any} */ (err)?.message || '' }), 'error');
  }
}

/** Downloads all the person's chats as one file, made in the browser. */
export async function downloadChats() {
  const list = await api.get('/api/ai/conversations', { limit: 500 });
  const convs = Array.isArray(list?.conversations) ? list.conversations : [];
  const full = [];
  for (const c of convs) {
    const one = await api.get(`/api/ai/conversations/${encodeURIComponent(c.id)}`).catch(() => null);
    if (one?.conversation) full.push(one.conversation);
  }
  const blob = new Blob([JSON.stringify({ chats: full }, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = Object.assign(document.createElement('a'), { href: url, download: 'kib-chats.json' });
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  return full.length;
}

function bindPage(box, { may }) {
  const on = (sel, ev, fn) => box.querySelector(sel)?.addEventListener(ev, fn);
  const checked = (e) => /** @type {HTMLInputElement} */ (e.target).checked;
  on('#kibs-own', 'change', (e) => {
    const v = checked(e);
    box
      .querySelectorAll('[data-kibs-skip]')
      .forEach((x) => /** @type {HTMLInputElement} */ (x).toggleAttribute('disabled', !v));
    saved(() => saveMyKib({ own_files: v }));
  });
  box.querySelectorAll('[data-kibs-skip]').forEach((el) =>
    el.addEventListener('change', () => {
      const skip = [...box.querySelectorAll('[data-kibs-skip]')]
        .filter((x) => !(/** @type {HTMLInputElement} */ (x).checked))
        .map((x) => /** @type {HTMLElement} */ (x).dataset.kibsSkip || '');
      saved(() => saveMyKib({ skip }));
    })
  );
  on('#kibs-web', 'change', (e) => saved(() => saveMyKib({ web_new_chats: checked(e) })));
  on('#kibs-sources', 'change', (e) => saved(() => saveMyKib({ sources: checked(e) })));
  on('#kibs-buddy', 'change', (e) => saved(() => saveMyKib({ buddy: checked(e) })));
  on('#kibs-start', 'change', (e) => saved(() => saveMyKib({ start_search: checked(e) })));
  on('#kibs-keep', 'change', (e) =>
    saved(() => saveMyKib({ keep_days: Number(/** @type {HTMLSelectElement} */ (e.target).value) }))
  );
  on('[data-kibs="download"]', 'click', () => saved(downloadChats));
  on('[data-kibs="delete-all"]', 'click', () => import('./management/ai.js').then((m) => m.clearAllAiConversations()));
  on('#kibs-find', 'input', (e) => findSetting(box, /** @type {HTMLInputElement} */ (e.target).value));
  on('[data-kibs="experts"]', 'click', () => showExperts(box));
  on('[data-kibs="customize-kib"]', 'click', async () => {
    await Promise.all([
      Promise.resolve(/** @type {any} */ (window).openManagementSection?.('settings/you/look')),
      import('../management-dom.js').then((m) => m.ensureManagementSection?.('mgmt-sec-wallpaper')).catch(() => {}),
    ]);
    const card = document.getElementById('mgmt-pane-kib-look');
    if (card) {
      card.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
      card.classList.remove('is-highlighted');
      void card.offsetWidth;
      card.classList.add('is-highlighted');
      setTimeout(() => card.classList.remove('is-highlighted'), 1600);
    }
    KibotoEventBus.emit('kib:focus-look');
  });
  box
    .querySelectorAll('[data-kibset]')
    .forEach((b) =>
      b.addEventListener('click', () => scrollToPart(box, /** @type {HTMLElement} */ (b).dataset.kibset || 'me'))
    );
  if (!may) return;
  box.querySelectorAll('input[name="kibs-think"]').forEach((el) =>
    el.addEventListener('change', () =>
      saved(async () => {
        const tier = TIER[/** @type {HTMLInputElement} */ (el).value] || 'auto';
        const res = await api.post('/api/ai/models/benchmark/apply', { tier });
        showToast(t('kibm.now', 'Kib now answers with {model}.', { model: res?.active_model || '' }), 'success');
      })
    )
  );
  on('[data-kibs="measure"]', 'click', () =>
    saved(async () => {
      await api.post('/api/ai/models/benchmark');
      showToast(t('kibs2.measuring', 'Kib is measuring its speed. This takes a few minutes.'), 'info');
    })
  );
  box.querySelectorAll('[data-kibs-folder]').forEach((el) =>
    el.addEventListener('change', () => {
      const input = /** @type {HTMLInputElement} */ (el);
      const path = input.dataset.kibsFolder || '';
      import('./management/ai.js').then((m) =>
        input.checked ? m.addAiWatchedFolder(path) : m.removeAiWatchedFolder(path)
      );
    })
  );
  const putConfig = (change) => saved(() => api.put('/api/media/config', change));
  on('#kibs-vision', 'change', (e) => putConfig({ vision_captions: checked(e) ? 'auto' : 'off' }));
  on('#kibs-voice', 'change', (e) => putConfig({ transcribe_audio: checked(e) }));
  on('#kibs-cap', 'change', (e) =>
    putConfig({ conversation_retention_days: Number(/** @type {HTMLSelectElement} */ (e.target).value) })
  );
  box.querySelectorAll('[data-kibs-person]').forEach((el) =>
    el.addEventListener('change', () => {
      const input = /** @type {HTMLInputElement} */ (el);
      saved(() => api.put('/api/ai/access', { people: { [input.dataset.kibsPerson || '']: input.checked } }));
    })
  );
  import('./management/ai.js').then((m) => m.bindStartOver(box)).catch(() => {});
}
