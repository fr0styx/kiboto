/**
 * Why a light machine could not be made or did not start, in plain words first: the known failures of
 * making one (the image list and image downloads, their signature checks, lxc-create) and of starting
 * one (lxc-start) are each said as one sentence with what to do; anything else says Kiboto could not
 * make (or start) it. Below, root's own words in full, selectable, with a Copy button; then Try again
 * (the same settings) and Delete. The tile's red line opens it (lxc-cards.js). Its words are a part of
 * their own ("lxcwhy").
 */
import { api } from '../../api.js';
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
// the machines' helpers come through the Machines window's first module, so that their words stay in its part
import { openVmDialog, refusalText } from '../vm-manager.js';
// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "lxcwhy")
await loadTexts('lxcwhy');

/** A tool's name in root's words: "Missing required tool: xz", "No such file or directory: 'lxc-create'". */
function toolIn(text) {
  const m =
    text.match(/missing required tool:?\s*([\w.+-]+)/i) ||
    text.match(/no such file or directory:\s*'([\w.+-]+)'/i) ||
    text.match(/([\w.+-]+):\s*(?:command )?not found/i);
  return m ? m[1] : '';
}

/**
 * The known failures, in the order they are told apart (the first that matches wins): each a test on
 * root's words; `make` ones come only from making one (the downloads and their checks).
 * @type {{ id: string, test: RegExp, make?: boolean }[]}
 */
const KNOWN = [
  {
    id: 'tool',
    test: /missing required tool|command not found|: not found\b|no such file or directory: '[\w.+-]+'$/im,
  },
  { id: 'space', test: /no space left|disk quota|\benospc\b|not enough (?:free )?space/i },
  { id: 'newer', test: /newer image of that system came out/i, make: true },
  { id: 'gone', test: /not in the signed image list/i, make: true },
  {
    id: 'signature',
    test: /signature|not signed|signed sums|image key|key server gave|more than an image holds|images come only from/i,
    make: true,
  },
  {
    id: 'offline',
    test: /name or service not known|temporary failure in name resolution|nodename nor servname|network is unreachable|no route to host|getaddrinfo/i,
    make: true,
  },
  {
    id: 'server',
    test: /timed? ?out|connection (?:refused|reset|aborted)|http error \d{3}|urlopen error|remote end closed|certificate verify failed|\bssl\b/i,
    make: true,
  },
  { id: 'kept', test: /already on that pool \(kept from before\)/i, make: true },
  { id: 'taken', test: /is already there/i, make: true },
  { id: 'full', test: /light machines fit on one nas/i, make: true },
  { id: 'folder', test: /is not a shared folder here|is not a plain folder|encrypted/i },
  { id: 'network', test: /lxcbr0|\bveth|bridge|lxc-net/i },
  {
    id: 'rights',
    test: /cgroup|apparmor|permission denied|operation not permitted|newuidmap|newgidmap|subuid|subgid/i,
  },
];

/** Which known failure root's words are, or '' for one Kiboto does not know. */
export function failureKind(text, when = 'create') {
  const words = String(text || '');
  return KNOWN.find((k) => (when === 'create' || !k.make) && k.test.test(words))?.id || '';
}

/**
 * The failure in plain words: a sentence (`what`) and what to do (`fix`), for making one (`when`
 * "create") or starting one ("start").
 * @param {string} text root's words
 * @param {'create' | 'start'} [when]
 * @param {{ pool?: string }} [ct] the light machine (its pool for "out of space")
 */
export function failureWords(text, when = 'create', ct = {}) {
  const kind = failureKind(text, when);
  const tool = toolIn(String(text || ''));
  const again = t('lxcw.fix_again', 'Try again. If it happens again, the technical details below say more.');
  switch (kind) {
    case 'tool':
      return {
        kind,
        what: tool
          ? t('lxcw.tool_named', 'This Kiboto is missing a tool that light machines need: {tool}.', { tool })
          : t('lxcw.tool', 'This Kiboto is missing a tool that light machines need.'),
        fix: t('lxcw.fix_tool', 'Update Kiboto: the light machines’ tools come with its updates. Then try again.'),
      };
    case 'space':
      return {
        kind,
        what: t('lxcw.space', 'There was not enough free space for its disk.'),
        fix: ct.pool
          ? t('lxcw.fix_space_on', 'Free some space on {pool}, or make it on another pool.', { pool: ct.pool })
          : t('lxcw.fix_space', 'Free some space, or make it on another pool.'),
      };
    case 'newer':
      return {
        kind,
        what: t('lxcw.newer', 'A newer build of its system came out while it was being made.'),
        fix: t('lxcw.fix_newer', 'Try again: Kiboto takes the newest build.'),
      };
    case 'gone':
      return {
        kind,
        what: t('lxcw.gone', 'The image server no longer offers this system.'),
        fix: t('lxcw.fix_gone', 'Delete it and make a new light machine with another system.'),
      };
    case 'signature':
      return {
        kind,
        what: t('lxcw.signature', 'The download did not pass its signature check, so nothing was made.'),
        fix: t(
          'lxcw.fix_signature',
          'The check keeps damaged or changed images off this Kiboto. Try again; if it happens again, the image server may have a broken image.'
        ),
      };
    case 'offline':
      return {
        kind,
        what: t('lxcw.offline', 'This Kiboto could not reach the internet.'),
        fix: t(
          'lxcw.fix_offline',
          'Check this Kiboto’s network and name server in Settings › Network, then try again.'
        ),
      };
    case 'server':
      return {
        kind,
        what: t('lxcw.server', 'The image server did not answer.'),
        fix: t('lxcw.fix_server', 'It may be busy or down for a while. Try again in a few minutes.'),
      };
    case 'kept':
      return {
        kind,
        what: t('lxcw.kept', 'A disk with this name is kept on that pool from before.'),
        fix: t('lxcw.fix_kept', 'Delete this one and make it again with another name.'),
      };
    case 'taken':
      return {
        kind,
        what: t('lxcw.taken', 'A light machine with this name is there already.'),
        fix: t('lxcw.fix_kept', 'Delete this one and make it again with another name.'),
      };
    case 'full':
      return {
        kind,
        what: t('lxcw.full', 'This Kiboto holds as many light machines as it can.'),
        fix: t('lxcw.fix_full', 'Delete a light machine you no longer use, then try again.'),
      };
    case 'folder':
      return {
        kind,
        what: t('lxcw.folder', 'One of its shared folders can’t be given to it.'),
        fix: t(
          'lxcw.fix_folder',
          'Open its Settings and switch off the folder that was moved, removed or encrypted, then try again.'
        ),
      };
    case 'network':
      return {
        kind,
        what: t('lxcw.network', 'Its network could not be set up.'),
        fix: t('lxcw.fix_network', 'Choose the private network in its Settings, then try again.'),
      };
    case 'rights':
      return {
        kind,
        what: t('lxcw.rights', 'This Kiboto did not give it the rights a light machine needs.'),
        fix: t(
          'lxcw.fix_rights',
          'Restart this Kiboto, then try again. If it happens again, the technical details below say more.'
        ),
      };
    default:
      return {
        kind: '',
        what:
          when === 'start'
            ? t('lxcw.unknown_start', 'Kiboto could not start it.')
            : t('lxcw.unknown_make', 'Kiboto could not make it.'),
        fix: again,
      };
  }
}

/** "web-1 did not start", "web-1 could not be made". */
const titleOf = (ct, when) =>
  when === 'start'
    ? t('lxcw.did_not_start', '{name} did not start', { name: ct.name })
    : t('lxcw.not_made', '{name} could not be made', { name: ct.name });

/**
 * The tile's red line: the plain sentence, a button that opens the details (keyboard and screen readers).
 * @param {any} ct
 * @param {string} text
 * @param {'create' | 'start'} [when]
 */
export function whyLineHtml(ct, text, when = 'create') {
  const words = failureWords(text, when, ct);
  return html`<button type="button" class="vmx-problem is-crit vmlx-why" data-ct-act="why" aria-haspopup="dialog"
    ><span class="vmx-crash-text">${words.what}</span><span class="vmlx-why-more">${t('lxcw.details', 'Show details')}</span></button>`;
}

/**
 * The details as markup: the sentence, what to do, root's words in a selectable block with Copy.
 * `named`: the light machine and what happened, above the sentence (a phone's sheet has no title bar).
 * @param {any} ct
 * @param {string} text
 * @param {'create' | 'start'} when
 * @param {boolean} [named]
 */
export function whyHtml(ct, text, when = 'create', named = false) {
  const words = failureWords(text, when, ct);
  const tech = String(text || '').trim();
  return html`<div class="vmlx-whybox">
    <div class="vmlx-why-head">
      <span class="vmlx-why-mark" aria-hidden="true">!</span>
      <div class="vmlx-why-t">
        ${named ? html`<span class="vmlx-why-state">${titleOf(ct, when)}</span>` : ''}
        <p class="vmlx-why-what">${words.what}</p>
      </div>
    </div>
    <section class="vmlx-why-fix" aria-label="${t('lxcw.what_to_do', 'What you can do')}">
      <h3>${t('lxcw.what_to_do', 'What you can do')}</h3>
      <p>${words.fix}</p>
    </section>
    ${
      tech
        ? html`<section class="vmlx-why-tech" aria-label="${t('lxcw.tech', 'Technical details')}">
      <div class="vmlx-why-tech-head"><h3>${t('lxcw.tech', 'Technical details')}</h3>
        <button type="button" class="btn-pill-toggle is-small" data-why="copy">${t('lxcw.copy', 'Copy')}</button></div>
      <pre class="vmlx-why-pre" tabindex="0" translate="no">${tech}</pre>
    </section>`
        : ''
    }
  </div>`;
}

/**
 * Opens the details: a sheet from the bottom on a phone, a dialog elsewhere.
 * @param {any} ct the light machine
 * @param {{ text: string, when?: 'create' | 'start', retry?: () => Promise<boolean | void> | void,
 *   remove?: () => void }} o retry answers false when it did not get under way (the sheet stays open)
 */
export function openWhy(ct, o) {
  const when = o.when || 'create';
  const phone = !!globalThis.matchMedia?.('(max-width: 600px)').matches;
  const { modal, close } = openVmDialog({
    id: 'modal-vm-lxc-why',
    title: titleOf(ct, when),
    sheet: phone,
    body: html`${whyHtml(ct, o.text, when, phone)}<p class="vmx-note is-warn vmlx-why-said" role="alert" hidden></p>`,
    footer: html`${o.remove ? html`<button type="button" class="btn-pill-toggle is-small is-danger" data-why="delete">${t('lxcw.delete', 'Delete')}</button>` : ''}
      <span class="vmlx-why-gap"></span>
      <button type="button" class="btn-pill-toggle is-small" data-why="close">${t('lxcw.close', 'Close')}</button>
      ${o.retry ? html`<button type="button" class="btn-pill-toggle is-small is-primary" data-why="retry">${t('lxcw.retry', 'Try again')}</button>` : ''}`,
  });
  modal.classList.add('vmlx-why-dlg');
  const said = /** @type {HTMLElement} */ (modal.querySelector('.vmlx-why-said'));
  modal.addEventListener('click', async (e) => {
    const btn = /** @type {HTMLButtonElement | null} */ (/** @type {HTMLElement} */ (e.target).closest('[data-why]'));
    const act = btn?.dataset.why;
    if (!btn || !act) return;
    if (act === 'close') return close();
    if (act === 'copy') {
      try {
        await copyText(String(o.text || '').trim());
        showToast(t('lxcw.copied', 'The technical details are copied.'), 'success');
      } catch {
        showToast(t('lxcw.copy_failed', 'They could not be copied. Select them and copy them by hand.'), 'error');
      }
      return;
    }
    if (act === 'delete') {
      close();
      return void o.remove?.();
    }
    if (act === 'retry' && o.retry) {
      btn.disabled = true;
      said.hidden = true;
      const went = await Promise.resolve()
        .then(() => o.retry?.())
        .catch((err) => {
          said.textContent = String(err?.message || err || '');
          said.hidden = !said.textContent;
          return false;
        });
      btn.disabled = false;
      if (went !== false) close();
    }
  });
  /** @type {HTMLElement | null} */ (
    modal.querySelector(o.retry ? '[data-why="retry"]' : '[data-why="close"]')
  )?.focus();
  return { modal, close };
}

/** Root's words of a refused request (the server's detail), for the details. */
export const technicalOf = (err) => String(err?.body?.detail || err?.detail || err?.message || '');

/**
 * Try again with the same settings: the newest build of the same system and release from the signed
 * list (a newer one may have come out since), the failed one forgotten, then made again. Throws the
 * refusal in words when it can't be.
 * @param {any} ct the light machine whose making failed (its settings as the list keeps them)
 */
export async function makeAgain(ct) {
  const said = (err) => new Error(refusalText(err));
  const choices = await api.get('/api/containers/choices').catch((err) => {
    throw said(err);
  });
  const im = (choices?.images || []).find((i) => i.distro === ct.distro && i.release === ct.release);
  if (!im) throw new Error(t('lxcw.gone', 'The image server no longer offers this system.'));
  const body = {
    name: ct.name,
    distro: im.distro,
    release: im.release,
    serial: im.serial,
    pool: String(ct.pool || ''),
    cpus: Number(ct.cpus) || 1,
    memory_mb: Number(ct.memory_mb) || 1024,
    network: String(ct.network || 'nat'),
    shares: (Array.isArray(ct.shares) ? ct.shares : []).map((x) => ({
      path: x.path,
      target: x.target,
      read_only: x.read_only !== false,
    })),
    nesting: !!ct.nesting,
    autostart: !!ct.autostart,
  };
  const name = encodeURIComponent(ct.name);
  await api.delete(`/api/containers/${name}?keep_disk=false`).catch((err) => {
    throw said(err);
  });
  await api.post('/api/containers', body).catch((err) => {
    throw said(err);
  });
}
