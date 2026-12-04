/**
 * Watch together, the host's side: a panel over the player to start a session for this film, copy
 * its link, share control, let people outside join, see who watches, remove someone, chat, and end
 * it. Removing someone asks nothing: their row says "Removed" with Undo for UNDO_MS, and only then
 * is the removal sent (final: their browser can't join again with the link); until then nothing has
 * changed for them, so Undo simply keeps them in. While a session runs the player stays in step with it (./watch-sync.js): the host leads, and
 * follows anyone's pause or seek while control is shared. The session ends when the player closes.
 */
import '../../styles/watch-together-lazy.css';
import { api } from '../../api.js';
import { html } from '../../html.js';
import { rememberDetails } from '../../error-text.js';
import { t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
import { createSync } from './watch-sync.js';

export const UNDO_MS = 5000;

/** The sentence for an answer of the NAS that refused something. */
export function errorWords(err) {
  const words = {
    busy: t('wtg.err_busy', 'Too many sessions are running. End one first.'),
    not_video: t('wtg.err_not_video', 'Only a video can be watched together.'),
    forbidden: t('wtg.err_forbidden', 'Only an admin can let people outside join.'),
    watch_role: t('wtg.err_role', "Kids and guests can't start Watch together."),
    not_found: t('wtg.err_gone', 'That person has already left.'),
    ended: t('wtg.ended', 'The session has ended.'),
  };
  return words[(err && err.error) || ''] || t('wtg.err_failed', 'That did not work. Try again.');
}

/**
 * Why "Let people outside join" could not be turned on (or off): Funnel's missing steps, or what went
 * wrong in the reader's language. Tailscale's own words stay under the toast's "Details".
 */
export function outsideProblem(result) {
  if (!result || result.ok !== false) return '';
  const f = result.funnel;
  if (f && !f.ready) {
    if (!f.connected) return t('wtg.funnel_connect', 'Connect this NAS to Tailscale first (Network).');
    if (!f.https) return t('wtg.funnel_https', 'Turn on HTTPS certificates in your Tailscale admin console first.');
    return t('wtg.funnel_allow', 'Allow Funnel for this NAS in your Tailscale admin console first.');
  }
  const words = {
    not_connected: () => t('wtg.funnel_connect', 'Connect this NAS to Tailscale first (Network).'),
    others_on_port: () =>
      t(
        'wtg.err_port_taken',
        'Tailscale already puts something else on the internet on this port. Move it to another port first.'
      ),
    not_off: () => t('wtg.err_not_off', 'Tailscale did not confirm that the page is off the internet. Try again.'),
    tailscale_failed: () => t('wtg.err_tailscale', 'Tailscale did not put the page on the internet. Try again.'),
  };
  const said = words[result.code || '']?.() || t('wtg.err_failed', 'That did not work. Try again.');
  rememberDetails(said, String(result.error || ''));
  return said;
}

export function timeLeft(expiresAt, now = Date.now() / 1000) {
  const mins = Math.max(0, Math.round((Number(expiresAt) - now) / 60));
  return mins >= 60
    ? t('wtg.left_hours', '{n, plural, one {# hour} other {# hours}} left', { n: Math.round(mins / 60) })
    : t('wtg.left_minutes', '{n, plural, one {# minute} other {# minutes}} left', { n: mins });
}

function peopleList(people, host = true, pending = new Set()) {
  return html`${people.map((p) =>
    pending.has(p.id)
      ? html`<li class="kbt-person is-removed" data-id="${p.id}">
          <span class="kbt-person-name" role="status">${t('wtg.removed', '{name} removed.', { name: p.name })}</span>
          <button type="button" class="kbt-link-btn" data-undo="${p.id}" aria-label="${t('wtg.undo_label', 'Undo removing {name}', { name: p.name })}">${t('wtg.undo', 'Undo')}</button>
        </li>`
      : html`<li class="kbt-person${p.online ? '' : ' is-away'}" data-id="${p.id}">
        <span class="kbt-person-name">${p.name}</span>
        ${p.host ? html`<span class="kbt-tag">${t('wtg.host', 'host')}</span>` : ''}
        ${p.outside ? html`<span class="kbt-tag">${t('wtg.from_outside', 'From outside')}</span>` : ''}
        ${p.online ? '' : html`<span class="kbt-tag">${t('wtg.away', 'Away')}</span>`}
        ${host && !p.host ? html`<button type="button" class="kbt-link-btn kbt-remove" data-remove="${p.id}" aria-label="${t('wtg.remove_name', 'Remove {name}', { name: p.name })}">${t('wtg.remove', 'Remove')}</button>` : ''}
      </li>`
  )}`;
}

export function chatLine(m) {
  const li = document.createElement('li');
  li.className = m.host ? 'kbt-msg is-host' : 'kbt-msg';
  const who = document.createElement('b');
  who.textContent = `${m.name}: `;
  li.append(who, document.createTextNode(m.text));
  return li;
}

function startView() {
  return html`<p class="kbt-lead">${t('wtg.intro', 'Watch this film with others, in step. Anyone you send the link to can join: they see this film and the chat, nothing else.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-act="start">${t('wtg.start', 'Start watching together')}</button>`;
}

function outsideNote(s) {
  if (s.outside && s.approval_url)
    return html`${t('wtg.outside_approve', 'One step left: allow Funnel for this NAS in Tailscale. People outside can join once it is allowed.')}
      <a href="${s.approval_url}" target="_blank" rel="noopener" data-approve>${t('wtg.approve_link', 'Allow Funnel in Tailscale')}</a>`;
  return s.outside
    ? t('wtg.outside_on', 'People outside your home network can join with this link until the session ends.')
    : t('wtg.outside_off', 'Off: the link works only at home and in your tailnet.');
}

function sessionView(s, pending = new Set()) {
  return html`<label class="kbt-label" for="kbt-link">${t('wtg.link', 'Link to send')}</label>
    <div class="kbt-row"><input id="kbt-link" class="kbt-input" readonly value="${s.outside ? s.outside_url : new URL(s.link, window.location.origin).href}">
      <button type="button" class="btn-pill-toggle" data-act="copy">${t('wtg.copy', 'Copy')}</button></div>
    <p class="kbt-note">${timeLeft(s.expires_at)}</p>
    <label class="kbt-switch"><input type="checkbox" data-act="shared" ${s.shared ? 'checked' : ''}> ${t('wtg.shared', 'Everyone may pause and seek')}</label>
    <label class="kbt-switch"><input type="checkbox" data-act="outside" ${s.outside ? 'checked' : ''}> ${t('wtg.outside', 'Let people outside join')}</label>
    <p class="kbt-note" data-outside-note>${outsideNote(s)}</p>
    <h3 class="kbt-h">${t('wtg.people', 'Watching')}</h3>
    <ul class="kbt-people">${peopleList(s.people, true, pending)}</ul>
    <h3 class="kbt-h">${t('wtg.chat', 'Chat')}</h3>
    <ul class="kbt-chat" aria-live="polite"></ul>
    <form class="kbt-row" data-act="say"><input class="kbt-input" name="text" maxlength="500" autocomplete="off" aria-label="${t('wtg.message', 'Message')}" data-i18n-aria-label="wtg.message" placeholder="${t('wtg.message', 'Message')}">
      <button type="submit" class="btn-pill-toggle">${t('wtg.send', 'Send')}</button></form>
    <div class="kbt-row kbt-end">
      <button type="button" class="btn-pill-toggle" data-act="new_link">${t('wtg.new_link', 'New link')}</button>
      <button type="button" class="btn-pill-toggle is-danger" data-act="end">${t('wtg.end', 'End the session')}</button>
    </div>`;
}

function makePanel(root) {
  const panel = document.createElement('section');
  panel.className = 'kbt-panel';
  panel.id = 'kbp-together';
  panel.hidden = true;
  panel.setAttribute('aria-label', t('wtg.button', 'Watch together'));
  root.appendChild(panel);
  return panel;
}

/** People, chat and settings from the channel, shown in an open panel; `pending`: the ids whose
 *  removal can still be undone. */
function applyUpdate(panel, session, type, data, pending = new Set()) {
  if (type === 'people') {
    session.people = data.people;
    const ul = panel.querySelector('.kbt-people');
    if (ul) ul.innerHTML = peopleList(data.people, true, pending);
  }
  if (type === 'chat') {
    session.chat.push(data.message);
    panel.querySelector('.kbt-chat')?.appendChild(chatLine(data.message));
  }
  if (type === 'settings') Object.assign(session, data);
}

/** The panel's clicks, switches and chat box. on: {act(name, el), remove(id), undo(id), say(text) -> sent?} */
function wirePanel(panel, on) {
  panel.addEventListener('click', (e) => {
    e.stopPropagation();
    const el = /** @type {HTMLElement} */ (e.target);
    const who = el.closest('[data-remove]');
    if (who) return on.remove(who.getAttribute('data-remove'));
    const back = el.closest('[data-undo]');
    if (back) return on.undo(back.getAttribute('data-undo'));
    const a = el.closest('[data-act]');
    if (a && a.tagName !== 'FORM' && a.tagName !== 'INPUT') return on.act(a.getAttribute('data-act'), a);
    return undefined;
  });
  panel.addEventListener('change', (e) => {
    const el = /** @type {HTMLInputElement} */ (e.target);
    if (el.matches('input[type=checkbox][data-act]')) on.act(el.getAttribute('data-act'), el);
  });
  panel.addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = /** @type {HTMLInputElement} */ (panel.querySelector('form [name=text]'));
    const text = input.value.trim();
    if (text && (await on.say(text))) input.value = '';
  });
  panel.addEventListener('keydown', (e) => {
    e.stopPropagation(); // typing here never drives the player
    if (e.key === 'Escape') on.act('close');
  });
}

function openChannel(ES, url, onEvent) {
  if (!ES) return null;
  const source = new ES(url);
  for (const type of ['hello', 'state', 'people', 'chat', 'settings', 'ended']) {
    source.addEventListener(type, (e) => onEvent(type, JSON.parse(e.data)));
  }
  return source;
}

function togglePanel(panel, button, draw, force) {
  const open = typeof force === 'boolean' ? force : panel.hidden;
  const hadFocus = panel.contains(document.activeElement);
  if (open) draw();
  panel.hidden = !open;
  button.setAttribute('aria-expanded', String(open));
  if (open) /** @type {HTMLElement | null} */ (panel.querySelector('button, input'))?.focus();
  else if (hadFocus) button.focus(); // closing from inside the panel goes back to its button
}

/**
 * host: {path, name, now(), duration(), playing(), play(), pause(), seek(s)}
 * deps (tests): {api, EventSource, copy}
 */
export function createTogether(root, host, button, deps = {}) {
  const net = deps.api || api;
  const ES = deps.EventSource || globalThis.EventSource;
  const copy = deps.copy || copyText;
  const panel = makePanel(root);
  let session = null;
  let source = null;
  let sync = null;
  let gone = false;
  /** @type {Map<string, any>} removals that can still be undone: id -> their timer */
  const pending = new Map();
  const base = () => `/api/watch/sessions/${session.id}`;
  const later = deps.setTimeout || globalThis.setTimeout;
  const cancel = deps.clearTimeout || globalThis.clearTimeout;

  function draw() {
    const body = session ? sessionView(session, new Set(pending.keys())) : startView();
    panel.innerHTML = html`<header class="kbt-head"><h2>${t('wtg.button', 'Watch together')}</h2>
      <button type="button" class="kbt-close" data-act="close" aria-label="${t('wtg.close', 'Close')}" data-i18n-aria-label="wtg.close">×</button></header>${body}`;
    if (session) panel.querySelector('.kbt-chat').replaceChildren(...session.chat.map(chatLine));
  }

  function fail(err) {
    showToast(errorWords(err));
  }

  function onEvent(type, data) {
    if (!session || gone) return;
    if (data.now) sync?.setOffset(data.now - Date.now() / 1000);
    if (type === 'state') sync?.receive(data.state); // the host leads: only others' changes are applied
    applyUpdate(panel, session, type, data, new Set(pending.keys()));
    if (type === 'ended') stopped(t('wtg.ended', 'The session has ended.'));
  }

  function begin(s) {
    session = s;
    sync = createSync({
      player: host,
      host: true,
      me: 'host',
      send: (action, position) => net.post(`${base()}/control`, { action, position }).catch(() => {}),
    });
    sync.receive({ ...s.state, action: 'tick' });
    // the film's place right now, so people who join see where it is
    net.post(`${base()}/control`, { action: host.playing() ? 'play' : 'pause', position: host.now() }).catch(() => {});
    sync.start();
    source = openChannel(ES, `${base()}/events`, onEvent);
    button.classList.add('is-active');
    root.dataset.together = 'on'; // the player skips "Up next" at the end while people watch with it
    draw();
  }

  function stopped(message) {
    for (const timer of pending.values()) cancel(timer); // the session is over: nobody to remove
    pending.clear();
    sync?.stop();
    source?.close();
    sync = null;
    source = null;
    session = null;
    button.classList.remove('is-active');
    delete root.dataset.together;
    if (message) showToast(message, 'info');
    if (!gone) draw();
  }

  async function act(name, el) {
    if (name === 'close') return toggle(false);
    try {
      if (name === 'start') return begin(await net.post('/api/watch/sessions', { path: host.path }));
      if (name === 'copy') {
        await copy(/** @type {HTMLInputElement} */ (panel.querySelector('#kbt-link')).value);
        return showToast(t('wtg.copied', 'Link copied'), 'success');
      }
      if (name === 'shared' || name === 'outside') return await setSwitch(name, el.checked);
      if (name === 'new_link') {
        session = { ...session, ...(await net.post(`${base()}/link`, {})) };
        return draw();
      }
      if (name === 'end') {
        await net.delete(base());
        return stopped('');
      }
    } catch (err) {
      fail(err);
      if (el && 'checked' in el) el.checked = !el.checked;
    }
    return undefined;
  }

  async function setSwitch(name, on) {
    const res = await net.put(base(), { [name]: on });
    const problem = outsideProblem(res.result);
    session = { ...session, ...res };
    // Funnel still waits for the tailnet owner's OK: the panel shows where to give it
    if (name === 'outside') session.approval_url = (on && res.result?.approval_url) || '';
    draw();
    if (problem) showToast(problem);
  }

  function redrawPeople() {
    const ul = panel.querySelector('.kbt-people');
    if (ul && session) ul.innerHTML = peopleList(session.people || [], true, new Set(pending.keys()));
  }

  /** "Removed. Undo" at once; the removal itself is sent when the undo time is over. */
  function remove(id) {
    if (!session || pending.has(id)) return;
    pending.set(
      id,
      later(() => finish(id), UNDO_MS)
    );
    redrawPeople();
    /** @type {HTMLElement | null} */ (panel.querySelector(`[data-undo="${id}"]`))?.focus();
  }

  function undo(id) {
    if (!pending.has(id)) return;
    cancel(pending.get(id));
    pending.delete(id);
    redrawPeople();
    /** @type {HTMLElement | null} */ (panel.querySelector(`[data-remove="${id}"]`))?.focus();
  }

  async function finish(id) {
    if (!pending.delete(id) || !session) return;
    let out = true;
    try {
      await net.delete(`${base()}/people/${encodeURIComponent(id)}`);
    } catch (err) {
      out = err?.error === 'not_found'; // gone by themselves meanwhile: nothing to say
      if (!out) fail(err);
    }
    if (out && session) session.people = (session.people || []).filter((p) => p.id !== id);
    redrawPeople();
  }

  async function say(text) {
    if (!session) return false;
    try {
      await net.post(`${base()}/chat`, { text });
      return true;
    } catch (err) {
      fail(err);
      return false;
    }
  }

  wirePanel(panel, { act, remove, undo, say });

  const toggle = (force) => togglePanel(panel, button, draw, force);

  return {
    panel,
    toggle,
    get session() {
      return session;
    },
    destroy() {
      gone = true;
      if (session) {
        net.delete(base(), { keepalive: true }).catch(() => {});
        stopped('');
      }
      panel.remove();
    },
  };
}
