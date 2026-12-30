// The parts of Kib's chat the KibChat and KibPhone boards add around the conversation (kibcv-a):
// what Kib can see, the asks Kib suggests ("Try"), Pin chat and More, the phone's own row, how long
// chats are kept, and the buttons under each answer (Copy, Save as a note, Good / Wrong answer, how
// Kib answered, Open all in Photos, Make an album). What Kib can see is read from the index alone.
import { api } from '../api.js';
import { t, getLanguage } from '../i18n.js';
import { escapeHtml } from '../utils.js';
import { showActionToast, showToast } from '../toast.js';
import { KibotoEventBus } from '../event-bus.js';
import { ki } from './kib-icons.js';
import { watchSideScroll } from '../side-scroll.js';

const esc = (s) => escapeHtml(String(s ?? ''));
const ai = () => import('./management/ai.js');
const phone = () => document.body.classList.contains('phone-shell');

/** The person's own Kib settings (Kib → Settings → For me), as /api/auth/me gave them. */
export function myKib() {
  const u = /** @type {any} */ (globalThis).kibotoUser;
  const k = u?.preferences?.kib;
  return k && typeof k === 'object' ? k : {};
}

/** Words joined as the language joins a list ("a, b and c"). */
export function joinWords(items, type = 'conjunction') {
  const lang = getLanguage?.() || 'en';
  try {
    const fmt = new Intl.ListFormat(lang === 'en' ? 'en-GB' : lang, { type: /** @type {any} */ (type) });
    return fmt.format(items);
  } catch {
    return items.join(', ');
  }
}

/**
 * The line above the chat (desktop) or its short form (phone).
 * @param {any} sees GET /api/ai/sees
 * @param {boolean} webOn
 * @param {boolean} [short]
 */
export function seesHtml(sees, webOn, short = false) {
  const parts = [];
  if (sees?.own && sees?.reads_own !== false)
    parts.push(short ? t('kibc.p_files', 'your files') : t('kibc.p_own', 'your own files'));
  const n = Number(sees?.shared || 0);
  if (n === 1)
    parts.push(short ? t('kibc.p_share_s', '1 shared folder') : t('kibc.p_share_1', 'the shared folder you can open'));
  else if (n > 1)
    parts.push(
      short
        ? t('kibc.p_shares_s', '{many} shared folders', { many: n })
        : t('kibc.p_shares', 'the {many} shared folders you can open', { many: n })
    );
  if (sees?.photos) parts.push(t('kibc.p_photos', 'your photos'));
  const what = parts.length ? `${joinWords(parts)}.` : t('kibc.p_none', 'nothing yet: no folder is chosen for Kib.');
  const notes = [];
  const others = Array.isArray(sees?.others) ? sees.others : [];
  if (others.length && (short || others.length > 3)) notes.push(t('kibc.not_any', 'Not others’ own files.'));
  else if (others.length)
    notes.push(
      t('kibc.not_others', 'Not {names} own files.', {
        names: joinWords(
          others.map((name) => t('kibc.whose', '{name}’s', { name })),
          'disjunction'
        ),
      })
    );
  const asleep = Number(sees?.asleep || 0);
  if (!short && asleep === 1) notes.push(t('kibc.asleep_1', '1 folder on a sleeping drive is read when it wakes.'));
  else if (!short && asleep > 1)
    notes.push(t('kibc.asleep_n', '{many} folders on a sleeping drive are read when it wakes.', { many: asleep }));
  const web = webOn ? t('kibc.web_on', 'Web on') : t('kibc.web_off', 'Web off');
  const lead = short ? t('kibc.sees_short', 'Kib sees') : t('kibc.sees_lead', 'What Kib can see:');
  return `<span class="kibw-sees-eye">${ki('eye', 18)}</span>
    <span class="kibw-sees-text"><b>${esc(lead)}</b> ${esc(what)}${notes.length ? ` <span class="kibw-sees-note">${esc(notes.join(' '))}</span>` : ''}</span>
    <span class="kibw-sees-web" data-kib-web-pill>${short ? '' : ki('globe', 13)}${esc(web)}</span>
    ${short ? '' : `<button type="button" class="kibw-link" data-kibw="which">${esc(t('kibc.which', 'Which folders'))} ›</button>`}`;
}

// the asks Kib suggests, by the kinds of document the person's files hold (GET /api/ai/tags)
const ASKS = {
  insurance: ['kibt.insurance', 'When does the insurance end?'],
  bill: ['kibt.bill', 'Which bills are due soon?'],
  school: ['kibt.school', 'Sum up the latest school letter'],
  car: ['kibt.car', 'When is the car’s next service?'],
  recipe: ['kibt.recipe', 'Find a recipe for tonight'],
  contract: ['kibt.contract', 'When does a contract end?'],
  manual: ['kibt.manual', 'What does a manual say about an error code?'],
  travel: ['kibt.travel', 'When is our next trip?'],
  tax: ['kibt.tax', 'Where are last year’s tax papers?'],
  medical: ['kibt.medical', 'When was the last letter from the doctor?'],
  payslip: ['kibt.payslip', 'Sum up my last payslip'],
  bank: ['kibt.bank', 'What did the last bank statement say?'],
  home: ['kibt.home', 'Find the papers about our home'],
};

/**
 * Up to four asks: the kinds of document most common in the person's files, then the NAS.
 * @param {any} tags GET /api/ai/tags
 * @param {boolean} photos whether Kib reads photos for them
 */
export function tryAsks(tags, photos) {
  const kinds = (Array.isArray(tags?.kinds) ? tags.kinds : [])
    .filter((k) => ASKS[k.tag])
    .sort((a, b) => (b.count || 0) - (a.count || 0))
    .map((k) => t(ASKS[k.tag][0], ASKS[k.tag][1]));
  const out = kinds.slice(0, 2);
  if (photos) out.push(t('kibt.photos', 'Photos from last summer'));
  out.push(t('kibt.drive', 'Is any drive getting old?'));
  return out.slice(0, 4);
}

/** The Try row's markup. */
export function tryHtml(asks) {
  if (!asks.length) return '';
  return `<span class="kibc-try-word">${esc(t('kibc.try', 'Try'))}</span>${asks
    .map(
      (a) =>
        `<button type="button" class="kibc-chip ai-chat-starter-chip" data-chat-prompt="${esc(a)}">${ki('spark', 13)}<span>${esc(a)}</span></button>`
    )
    .join('')}`;
}

/** "Chats not used for 90 days are deleted…", for the person's own time. */
export function keepNote(days) {
  const n = Number(days) || 90;
  return n >= 365
    ? t('kibc.keep_year', 'Chats not used for a year are deleted. Pinned ones stay. Only you can read your chats.')
    : t(
        'kibc.keep_days',
        'Chats not used for {many} days are deleted. Pinned ones stay. Only you can read your chats.',
        {
          many: n,
        }
      );
}

let _sees = null;

/** Draws the parts that come from the server: what Kib can see, Try, the keep note, the pin. */
export async function refreshChatLook(win) {
  const webEl = /** @type {HTMLInputElement | null} */ (document.getElementById('ai-chat-web-toggle'));
  // a phone's one-line box has room for the short invitation only (KibPhone board)
  const input = /** @type {HTMLTextAreaElement | null} */ (document.getElementById('ai-chat-input'));
  if (input)
    input.placeholder = phone()
      ? `${t('ai.tab_chat', 'Ask Kib')}…`
      : t('kibc.placeholder', 'Ask about your files, photos or Kiboto…');
  const [sees, tags] = await Promise.all([
    api.get('/api/ai/sees').catch(() => null),
    api.get('/api/ai/tags').catch(() => null),
  ]);
  _sees = sees;
  const box = /** @type {HTMLElement | null} */ (win.querySelector('#kib-sees'));
  if (box && sees) {
    box.innerHTML = seesHtml(sees, Boolean(webEl?.checked), phone());
    box.hidden = false;
  }
  if (webEl && sees && sees.web === false) {
    webEl.checked = false;
    webEl.disabled = true; // kids and guests never use the web
    webEl.closest('label')?.setAttribute('title', t('kibc.web_never', 'Kids and guests never use the web.'));
  }
  const tryBox = document.getElementById('kib-try');
  if (tryBox) {
    const asks = tryAsks(tags, Boolean(sees?.photos));
    tryBox.innerHTML = tryHtml(asks);
    tryBox.hidden = !asks.length;
    watchSideScroll(tryBox); // on a phone the asks scroll sideways, with the arrow where more is
  }
  const note = document.getElementById('kib-keep-note');
  if (note) note.textContent = keepNote(sees?.keep);
  win.classList.toggle('no-sources', myKib().sources === false);
  await markPin(win);
}

/** Pin chat says whether the open chat is pinned; the phone row shows its title. */
export async function markPin(win) {
  const m = await ai();
  const chat = typeof m.activeChat === 'function' ? m.activeChat() : null;
  const pin = /** @type {HTMLElement | null} */ (win.querySelector('[data-kibw="pin"]'));
  if (pin) {
    const on = Boolean(chat?.pinned);
    pin.setAttribute('aria-pressed', on ? 'true' : 'false');
    const words = pin.querySelector('span');
    if (words) words.textContent = on ? t('kibc.unpin', 'Unpin chat') : t('kibc.pin', 'Pin chat');
    pin.toggleAttribute('disabled', !chat?.id);
  }
  const title = win.querySelector('[data-kibw-title]');
  if (title) title.textContent = chat?.id ? m.shownTitle(chat.title) : '';
  KibotoEventBus.emit?.('kib:title-updated', { title: title?.textContent || '' });
}

/** Pins or unpins the open chat. */
export async function togglePin(win) {
  const m = await ai();
  const chat = m.activeChat();
  if (!chat?.id) return;
  try {
    await api.patch(`/api/ai/conversations/${encodeURIComponent(chat.id)}`, { is_pinned: !chat.pinned });
    await m.fetchAndRenderAiConversations();
  } catch (err) {
    showToast(t('toast.pin_failed', 'Pin failed: {error}', { error: /** @type {any} */ (err)?.message }), 'error');
  }
  await markPin(win);
}

/** More for this chat: rename, the two downloads, clear, delete. */
export async function runMenu(act) {
  const m = await ai();
  const chat = m.activeChat();
  if (act === 'rename') await m.renameAiConversation(chat?.id);
  else if (act === 'md') await m.exportActiveAiThread('markdown');
  else if (act === 'json') await m.exportActiveAiThread('json');
  else if (act === 'clear') m.clearAiChatHistory();
  else if (act === 'delete' && chat?.id) await m.deleteAiConversation(chat.id);
}

function closeMenu(win) {
  const menu = /** @type {HTMLElement | null} */ (win.querySelector('.kibw-menu'));
  if (menu) menu.hidden = true;
  win.querySelector('[data-kibw="more"]')?.setAttribute('aria-expanded', 'false');
}

/** The window's chat buttons, wired once: they act on whatever chat is open. */
export function bindChatRow(win) {
  if (win.dataset.chatRow) return;
  win.dataset.chatRow = '1';
  win.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target);
    const act = /** @type {HTMLElement | null} */ (el.closest('[data-kibw]'))?.dataset.kibw;
    const menuAct = /** @type {HTMLElement | null} */ (el.closest('[data-kibw-menu]'))?.dataset.kibwMenu;
    const answer = /** @type {HTMLElement | null} */ (el.closest('[data-kibm]'));
    const chip = /** @type {HTMLElement | null} */ (el.closest('#kib-try [data-chat-prompt]'));
    if (act === 'pin') togglePin(win);
    else if (act === 'more') {
      const menu = /** @type {HTMLElement} */ (win.querySelector('.kibw-menu'));
      menu.hidden = !menu.hidden;
      win.querySelector('[data-kibw="more"]')?.setAttribute('aria-expanded', menu.hidden ? 'false' : 'true');
      return;
    } else if (act === 'chats') ai().then((m) => m.toggleAiSidebar());
    else if (act === 'new') ai().then((m) => m.createNewAiConversation());
    else if (act === 'which') import('./kib-window.js').then((m) => m.showKibSettings('me'));
    else if (menuAct) runMenu(menuAct);
    else if (answer) answerAction(answer);
    else if (el.closest('[data-kibu]')) userAction(/** @type {HTMLElement} */ (el.closest('[data-kibu]')));
    else if (chip) ai().then((m) => m.sendAiChatMessage(chip.dataset.chatPrompt || ''));
    if (!el.closest('.kibw-more-wrap')) closeMenu(win);
  });
  win.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeMenu(win);
  });
  win.addEventListener('change', (e) => {
    if (/** @type {HTMLElement} */ (e.target).id !== 'ai-chat-web-toggle') return;
    const pill = win.querySelector('[data-kib-web-pill]');
    if (pill && _sees) pill.outerHTML = seesPill(/** @type {HTMLInputElement} */ (e.target).checked);
  });
  KibotoEventBus.on?.('kib:chat', () => markPin(win));
}

const seesPill = (on) =>
  `<span class="kibw-sees-web" data-kib-web-pill>${phone() ? '' : ki('globe', 13)}${esc(on ? t('kibc.web_on', 'Web on') : t('kibc.web_off', 'Web off'))}</span>`;

/** The answer a button belongs to: its message, its text, its place in the chat. */
function answerOf(btn) {
  const msg = /** @type {HTMLElement} */ (btn.closest('.ai-chat-msg'));
  const list = msg?.parentElement;
  const answers = list ? [...list.querySelectorAll(':scope > .ai-chat-msg-assistant')] : [];
  let question = msg?.previousElementSibling;
  while (question && !question.classList.contains('ai-chat-msg-user')) question = question.previousElementSibling;
  const body = /** @type {HTMLElement | null} */ (msg?.querySelector('.ai-chat-reply-body'));
  return {
    msg,
    index: answers.indexOf(msg),
    text: String(body?.innerText ?? body?.textContent ?? '').trim(), // innerText keeps the lines
    question: /** @type {HTMLElement | null} */ (question?.querySelector('.kibc-user-text'))?.textContent?.trim() || '',
    conv: msg?.dataset.convId || '',
  };
}

/** One of the buttons under an answer. */
export async function answerAction(btn) {
  const kind = btn.dataset.kibm || '';
  const a = answerOf(btn);
  if (kind === 'copy') {
    try {
      await navigator.clipboard.writeText(a.text);
      showToast(t('kibc.copied', 'The answer was copied.'), 'success');
    } catch {
      showToast(t('kibc.copy_failed', 'The answer could not be copied.'), 'error');
    }
  } else if (kind === 'note') await saveNote(a);
  else if (kind === 'regenerate') {
    if (!a.msg) return;
    await (await ai()).regenerateAiMessage(a.msg);
  } else if (kind === 'good' || kind === 'wrong') await mark(btn, a, kind === 'good');
  else if (kind === 'how') {
    const how = /** @type {HTMLElement | null} */ (a.msg?.querySelector('.kibc-how'));
    if (how) how.hidden = !how.hidden;
    btn.setAttribute('aria-expanded', how && !how.hidden ? 'true' : 'false');
  } else if (kind === 'photos-open') {
    const folder = btn.dataset.folder || '';
    import('./photos-app/photos-app.js').then((m) => m.openPhotos(folder ? { folder } : {})).catch(() => {});
  } else if (kind === 'album') await makeAlbum(btn, a);
}

/** Inline edit & resend controls on a prior user question bubble. */
export async function userAction(btn) {
  const kind = btn.dataset.kibu || '';
  const msg = /** @type {HTMLElement | null} */ (btn.closest('.ai-chat-msg-user'));
  if (!msg) return;
  const textEl = /** @type {HTMLElement | null} */ (msg.querySelector('.kibc-user-text'));
  if (kind === 'edit') {
    if (msg.querySelector('.kibc-edit-form')) return;
    const orig = String(textEl?.textContent || '').trim();
    const form = document.createElement('div');
    form.className = 'kibc-edit-form';
    const ta = document.createElement('textarea');
    ta.className = 'kibc-edit-input';
    ta.rows = 2;
    ta.setAttribute('aria-label', t('kibc.edit_prompt_label', 'Edit message'));
    ta.value = orig;
    const acts = document.createElement('div');
    acts.className = 'kibc-edit-acts';
    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'kibc-act';
    cancelBtn.dataset.kibu = 'cancel';
    cancelBtn.textContent = t('common.cancel', 'Cancel');
    const resendBtnEl = document.createElement('button');
    resendBtnEl.type = 'button';
    resendBtnEl.className = 'kibc-act is-primary';
    resendBtnEl.dataset.kibu = 'resend';
    resendBtnEl.textContent = t('kibc.resend', 'Resend');
    acts.append(cancelBtn, resendBtnEl);
    form.append(ta, acts);
    ta?.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        form.remove();
        if (textEl) textEl.hidden = false;
      } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        const resendBtn = /** @type {HTMLElement | null} */ (form.querySelector('[data-kibu="resend"]'));
        if (resendBtn) void userAction(resendBtn);
      }
    });
    if (textEl) textEl.hidden = true;
    msg.appendChild(form);
    ta?.focus();
    ta?.setSelectionRange(orig.length, orig.length);
  } else if (kind === 'cancel') {
    msg.querySelector('.kibc-edit-form')?.remove();
    if (textEl) textEl.hidden = false;
  } else if (kind === 'resend') {
    const ta = /** @type {HTMLTextAreaElement | null} */ (msg.querySelector('.kibc-edit-input'));
    const next = String(ta?.value || '').trim();
    if (!next) {
      showToast(t('ai.enter_question', 'Type a question first.'), 'warn');
      return;
    }
    msg.querySelector('.kibc-edit-form')?.remove();
    if (textEl) {
      textEl.textContent = next;
      textEl.hidden = false;
    }
    await (await ai()).editAndResendAiMessage(msg, next);
  }
}

async function saveNote(a) {
  const title = (a.question || t('kibc.note_title', 'From Kib')).slice(0, 200);
  try {
    const res = await api.post('/api/notes', {
      scope: 'personal',
      title,
      body: a.text,
      tags: ['kib'],
    });
    const noteId = res?.note?.id ? String(res.note.id) : '';
    showActionToast(t('kibc.noted_notes', 'Saved to Notes.'), t('kibc.open_in_notes', 'Open in Notes'), () =>
      import('./notes-app/notes-app.js').then((m) => m.openNotesApp(noteId ? { noteId } : {})).catch(() => {})
    );
  } catch (err) {
    showToast(
      t('kibc.note_failed', 'The note was not saved: {error}', { error: /** @type {any} */ (err)?.message }),
      'error'
    );
  }
}

async function mark(btn, a, good) {
  if (!a.conv || a.index < 0) return;
  const was = btn.getAttribute('aria-pressed') === 'true';
  try {
    await api.patch(`/api/ai/conversations/${encodeURIComponent(a.conv)}`, {
      mark: { answer: a.index, good: was ? null : good },
    });
  } catch (err) {
    showToast(
      t('kibc.mark_failed', 'The mark was not kept: {error}', { error: /** @type {any} */ (err)?.message }),
      'error'
    );
    return;
  }
  a.msg
    .querySelectorAll('[data-kibm="good"], [data-kibm="wrong"]')
    .forEach((b) => b.setAttribute('aria-pressed', 'false'));
  btn.setAttribute('aria-pressed', was ? 'false' : 'true');
}

async function makeAlbum(btn, a) {
  const paths = [...a.msg.querySelectorAll('.ai-chat-photo-card[data-path]')].map(
    (el) => /** @type {HTMLElement} */ (el).dataset.path || ''
  );
  if (!paths.length) return;
  const title = (a.question || t('kibc.album_title', 'Found by Kib')).slice(0, 200);
  btn.setAttribute('disabled', '');
  try {
    const made = await api.post('/api/photos/shared-albums', { title });
    const id = made?.id || made?.album?.id;
    if (id) await api.post(`/api/photos/shared-albums/${encodeURIComponent(id)}/photos`, { paths });
    showToast(t('kibc.album_made', 'The album “{title}” is in Photos.', { title }), 'success');
  } catch (err) {
    showToast(
      t('kibc.album_failed', 'The album was not made: {error}', { error: /** @type {any} */ (err)?.message }),
      'error'
    );
  } finally {
    btn.removeAttribute('disabled');
  }
}
