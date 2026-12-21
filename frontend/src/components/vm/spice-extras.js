/**
 * The SPICE extras shared by "Screen with sound" (spice-view.js) and the Desktop app dialog
 * (desktop-app.js), ADR 0031: how the SPICE guest agent goes into the machine (B3), and the Desktop app
 * dialog's choices for USB devices from the viewer's computer and more screens (B4). The server says
 * how the agent goes in ({system, command, commands, exe}: vm_guest_tools.spice_agent); this module
 * only puts it in words, with a Copy for each line. Its words are a part of their own ("vmspx").
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
import { showToast } from '../../toast.js';
import { copyText } from '../../utils.js';
// this module's words, before anything of it draws (frontend/scripts/locale-parts.mjs "vmspx")
await loadTexts('vmspx');

const EXE = 'virtio-win-guest-tools.exe';

/** The lines to paste for the machine's system: one when its family is known, else every family's. */
export function agentLines(agent) {
  const a = agent && typeof agent === 'object' ? agent : {};
  if (a.command) return [String(a.command)];
  return Array.isArray(a.commands) ? a.commands.map(String).filter(Boolean) : [];
}

function linesHtml(lines) {
  return html`<ul class="vmx-cmds vm-spice-lines">
    ${lines.map(
      (line, i) => html`<li><code translate="no">${line}</code>
          <button type="button" class="btn-pill-toggle is-small" data-spice-copy="${i}">
            ${t('vmspx.copy', 'Copy the line')}
          </button></li>`
    )}
  </ul>`;
}

/**
 * How to put the SPICE agent in, as markup: "" for a system Kiboto has no line for (the caller then
 * says it in its own words). Windows: the guest tools disc from the machine's page.
 */
export function agentHintHtml(agent) {
  const a = agent && typeof agent === 'object' ? agent : {};
  if (a.system === 'windows') {
    return html`<p class="vmx-hint">
      ${t(
        'vmspx.agent_win',
        "Install the SPICE guest tools in this machine for a screen that follows the window, and copy and paste in Remote Viewer: put in the guest tools disc from the machine's page and run {file}. It also brings the QXL display driver.",
        { file: a.exe || EXE }
      )}
    </p>`;
  }
  const lines = agentLines(a);
  if (!lines.length) return '';
  if (a.command) {
    return html`<p class="vmx-hint">
        ${t(
          'vmspx.agent_one',
          'Install the SPICE guest tools in this machine for a screen that follows the window, and copy and paste in Remote Viewer. Paste this line into its terminal, then sign in to its desktop again:'
        )}
      </p>
      ${linesHtml(lines)}`;
  }
  return html`<p class="vmx-hint">
      ${t(
        'vmspx.agent_any',
        'Install the SPICE guest tools in this machine for a screen that follows the window, and copy and paste in Remote Viewer. Paste the line for its system into its terminal, then sign in to its desktop again:'
      )}
    </p>
    <details class="vm-spice-each">
      <summary>${t('vmspx.show_lines', 'Show the lines')}</summary>
      ${linesHtml(lines)}
    </details>`;
}

/** Copies the line a [data-spice-copy] button stands for; says so either way. */
export async function copyAgentLine(btn, agent) {
  const line = agentLines(agent)[Number(btn?.dataset?.spiceCopy)];
  if (!line) return false;
  try {
    await copyText(line);
    showToast(t('vmspx.copied', 'The line is copied.'), 'success');
    return true;
  } catch {
    showToast(t('vmspx.copy_failed', 'The line could not be copied. Select it and copy it by hand.'), 'error');
    return false;
  }
}

// ---- USB devices from the viewer's computer, and more screens (B4): Remote Viewer only, set per
// machine by those who manage it, used from its next start ----

const USB_CHOICES = [
  [0, () => t('vmspx.usb_off', 'Off')],
  [2, () => t('vmspx.usb_2', 'Two at a time')],
  [4, () => t('vmspx.usb_4', 'Four at a time')],
];

function choiceHtml(key, value, choices) {
  return html`<select class="vmx-select vm-spice-select" data-spice-opt="${key}" data-was="${value}" id="vmdesk-${key}">
    ${choices.map(([n, words]) => html`<option value="${n}" ${n === value ? 'selected' : ''}>${words()}</option>`)}
  </select>`;
}

function screensHtml(info) {
  const layout = String(info.screen_layout || 'one');
  if (layout === 'gpu') {
    return html`<p class="vmx-hint">
      ${t(
        'vmspx.screens_gpu',
        'This machine shows its screen on a graphics card of its own, so SPICE carries its sound, input and USB devices only.'
      )}
    </p>`;
  }
  if (layout === 'one') {
    return html`<p class="vmx-hint">
      ${t(
        'vmspx.screens_one',
        "This machine's display shows one screen. For more, choose Virtio (Linux) or QXL (Windows) as its display in its settings."
      )}
    </p>`;
  }
  const screens = [1, 2, 3, 4].map((n) => [n, () => String(n)]);
  return html`<label class="vm-spice-opt" for="vmdesk-spice_screens">
      <span>${t('vmspx.screens', 'Screens in Remote Viewer')}</span>
      ${choiceHtml('spice_screens', Number(info.spice_screens) || 1, screens)}
    </label>
    <p class="vmx-hint">
      ${t(
        'vmspx.screens_hint',
        "Remote Viewer shows each screen in a window of its own; the browser and the console show the first. From the machine's next start."
      )}
    </p>`;
}

/** The Desktop app dialog's USB and screen choices: "" unless SPICE is on and this person manages the machine. */
export function optionsHtml(info, manage) {
  if (!manage || !info?.spice || !info.spice_module) return '';
  return html`<label class="vm-spice-opt" for="vmdesk-spice_usb">
      <span>${t('vmspx.usb', 'USB devices from your computer')}</span>
      ${choiceHtml('spice_usb', Number(info.spice_usb) || 0, USB_CHOICES)}
    </label>
    <p class="vmx-hint">
      ${t(
        'vmspx.usb_hint',
        "Remote Viewer's USB menu then hands a device plugged into your computer to the machine: only the ones you pick, never by itself. Not in the browser. From the machine's next start."
      )}
    </p>
    ${screensHtml(info)}`;
}

/**
 * Saves a changed choice (PUT …/desktop with its number); `done` gets the machine's settings back. A
 * refused change puts the choice back and says why.
 */
export async function saveOption(select, put, done) {
  const key = select.dataset.spiceOpt;
  const before = select.dataset.was || '';
  try {
    done(await put({ [key]: Number(select.value) }));
    select.dataset.was = select.value;
  } catch (err) {
    select.value = before;
    showToast(err?.message || String(err), 'error');
  }
}

/** Screen with sound's note for a machine with more than one screen: the browser shows the first. */
export function firstScreenHtml(info) {
  return Number(info?.spice_screens) > 1
    ? html`<p class="vmx-hint">
        ${t(
          'vmspx.first_screen',
          'This machine has more than one screen: the browser shows the first, Remote Viewer shows them all.'
        )}
      </p>`
    : '';
}
