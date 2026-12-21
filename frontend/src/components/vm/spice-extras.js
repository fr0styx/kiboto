/**
 * The SPICE extras shared by "Screen with sound" (spice-view.js) and the Desktop app dialog
 * (desktop-app.js), ADR 0031: how the SPICE guest agent goes into the machine (B3). The server says
 * how ({system, command, commands, exe}: vm_guest_tools.spice_agent); this module only puts it in
 * words, with a Copy for each line. Its words are a part of their own ("vmspx"), loaded with it.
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
