/**
 * Install on a PC, catalog systems (ADR 0032, pxe-2): the systems a readied PC can install over the
 * network besides Kiboto OS (Debian, Ubuntu, Fedora, Alpine, Arch). The server decides what may be
 * offered (backend/services/netboot_systems.py): a system's disc is served only after it passed its
 * distribution's signature check; this draws what it says. Words of their own (part nbsys), loaded
 * with the Install on a PC window.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';

await loadTexts('nbsys');

/** The button beside "Install Kiboto OS" that opens the list of systems for this PC. */
export function systemsButtonHtml(m) {
  return html`<button type="button" class="btn-pill-toggle" data-nbs-open="${m.id}">${t('nbs.open', 'Install another system')}</button>`;
}

/** A started job of a catalog system, in words. */
export function catalogJobText(job) {
  const n = (job.fetched || []).length;
  if (!n) return t('nbs.j_started', 'Started. The PC shows its menu now.');
  return t('nbs.j_files', 'Started. The installer is loading (file {n} of {total}).', {
    n,
    total: job.total || n,
  });
}

/** A refusal about systems, in the reader's language; '' for a code that is not one of these. */
export function systemsErrorText(code) {
  const words = {
    netboot_unchecked: () => t('nbs.e_unchecked', 'Check this system’s disc first.'),
    netboot_no_disc: () => t('nbs.e_no_disc', 'Download this system in Disc images first.'),
    netboot_check_busy: () => t('nbs.e_busy', 'Another disc is being checked. Try again when it is done.'),
    netboot_files: () =>
      t('nbs.e_files', 'Debian’s checked network installer is missing. Turn Install on a PC off and on again.'),
    netboot_no_such_system: () => t('nbs.e_none', 'This system cannot be installed over the network.'),
  };
  return code in words ? words[code]() : '';
}

/** Where a system's disc stands, in words. */
export function checkText(s) {
  const c = s.check || {};
  if (s.ready) return t('nbs.ready', 'Ready to install');
  if (!s.downloaded) return t('nbs.no_disc', 'Download it in Disc images first.');
  if (c.state === 'checking')
    return c.step === 'hashing'
      ? t('nbs.hashing', 'Checking the disc against the signed checksum…')
      : t('nbs.signing', 'Checking the distribution’s signature…');
  if (c.state === 'failed') return t('nbs.failed', 'The check failed: {error}', { error: c.error || '' });
  return t('nbs.unchecked', 'Its disc is checked with the distribution’s signature before a PC gets it.');
}

function rowHtml(s, m) {
  const hints = [t('nbs.ram', 'The PC needs at least {n} GB of memory.', { n: s.ram_gb })];
  if (!s.secure_boot && m.firmware !== 'bios')
    hints.push(t('nbs.sb_off', 'Turn off Secure Boot on this PC for the install.'));
  const c = s.check || {};
  let act = '';
  if (s.ready)
    act = html`<button type="button" class="btn-pill-toggle is-primary" data-nbs-arm="${s.id}" data-nbs-pc="${m.id}">${t('nbs.arm', 'Install this')}</button>`;
  else if (s.downloaded && c.state !== 'checking')
    act = html`<button type="button" class="btn-pill-toggle" data-nbs-check="${s.id}">${c.state === 'failed' ? t('nbs.check_again', 'Check again') : t('nbs.check', 'Check the disc')}</button>`;
  return html`<li class="nbt-pc" data-nbs-row="${s.id}">
    <div class="nbt-what">
      <span class="nbt-name" translate="no">${s.name}</span>
      ${
        c.state === 'checking'
          ? html`<span class="nbt-meta" role="status">${checkText(s)}</span>`
          : html`<span class="${c.state === 'failed' ? 'nbt-bad' : 'nbt-meta'}">${checkText(s)}</span>`
      }
      ${hints.map((h) => html`<span class="nbt-meta">${h}</span>`)}
    </div>
    <div class="nbt-acts">${act}</div>
  </li>`;
}

/** The systems a PC can install, under that PC. `list` is the server's {systems, others}, or null
 *  while it loads. */
export function chooserHtml(m, list) {
  if (!list)
    return html`<div class="nbt-choose"><p class="nbt-hint">${t('nbs.loading', 'Loading the systems…')}</p></div>`;
  const others = list.others || [];
  return html`<div class="nbt-choose">
    <h4 class="nbt-h">${t('nbs.title', 'Install a system on {name}', { name: m.name })}</h4>
    <ul class="nbt-list">${(list.systems || []).map((s) => rowHtml(s, m))}</ul>
    ${others.length ? html`<p class="nbt-hint">${t('nbs.others', 'The catalog’s other systems install from a USB stick.')}</p>` : ''}
    <button type="button" class="btn-pill-toggle" data-nbs-close>${t('nbs.close', 'Done')}</button>
  </div>`;
}

/** Whether a disc is being checked (the window asks again until it is done). */
export function checking(list) {
  return Boolean((list?.systems || []).some((s) => s.check?.state === 'checking'));
}
