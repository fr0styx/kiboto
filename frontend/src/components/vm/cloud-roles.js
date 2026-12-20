/**
 * The ready-made role a cloud image starts as (the server's vm_cloud_recipes): none (the default),
 * a Docker host, a k3s server, a k3s agent (asks for the server's address and its join token) or a
 * dev box (asks for a language). The chooser sits in the new-machine wizard's cloud details.
 */
import { html } from '../../html.js';
import { loadTexts, t } from '../../i18n.js';
// the new-machine wizard's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('vmnew');

export const ROLE_IDS = ['none', 'docker', 'k3s_server', 'k3s_agent', 'devbox'];
export const RUNTIME_IDS = ['none', 'python', 'node', 'go', 'rust'];
// product names, the same in every language
const RUNTIME_NAMES = { python: 'Python', node: 'Node.js', go: 'Go', rust: 'Rust' };

/** A fresh answer: no role. */
export const newRole = () => ({ kind: 'none', runtime: 'none', serverUrl: '', token: '' });

/** Each role's name and what it puts in. */
function roleWords() {
  return {
    none: [t('vmci.none', 'No role'), t('vmci.none_d', 'Just the system, your user and the guest tools.')],
    docker: [
      t('vmci.docker', 'Docker host'),
      t('vmci.docker_d', 'Docker Engine and Compose; your user runs docker without sudo.'),
    ],
    k3s_server: [
      t('vmci.k3s_server', 'k3s server'),
      t(
        'vmci.k3s_server_d',
        'A small Kubernetes. Other machines join it with the token in /var/lib/rancher/k3s/server/node-token (on this machine).'
      ),
    ],
    k3s_agent: [
      t('vmci.k3s_agent', 'k3s agent'),
      t('vmci.k3s_agent_d', 'Joins a k3s server you already have, with its address and join token.'),
    ],
    devbox: [
      t('vmci.devbox', 'Dev box'),
      t('vmci.devbox_d', 'Git, compilers and a language you choose. You sign in over SSH with your key.'),
    ],
  };
}

/** A role's name for the review, with the dev box's language. */
export function roleName(role) {
  const kind = ROLE_IDS.includes(role?.kind) ? role.kind : 'none';
  const name = roleWords()[kind][0];
  return kind === 'devbox' && RUNTIME_NAMES[role.runtime] ? `${name} · ${RUNTIME_NAMES[role.runtime]}` : name;
}

/** The wizard's plan line and review row for a chosen role; none for no role. */
export function roleStep(role) {
  if (!role?.kind || role.kind === 'none') return null;
  return t('vmci.do_role', 'Install the role on its first start: {role}', { role: roleName(role) });
}

export function roleReviewRow(role) {
  if (!role?.kind || role.kind === 'none') return null;
  return [t('vmci.legend', 'Ready-made role'), roleName(role)];
}

/** The chooser: the roles as radios, then the language (dev box) or the server and token (k3s agent). */
export function roleChooserHtml(role) {
  const r = role || newRole();
  const words = roleWords();
  return html`<fieldset class="vmx-choices"><legend>${t('vmci.legend', 'Ready-made role')}</legend>
      ${ROLE_IDS.map(
        (id) => html`<label class="vmx-radio">
          <input type="radio" name="vmx-ci-role" value="${id}" ${r.kind === id ? 'checked' : ''} />
          <span><strong>${words[id][0]}</strong><span class="vmx-hint">${words[id][1]}</span></span>
        </label>`
      )}
      <p class="vmx-hint">${t('vmci.internet', 'A role is installed from the internet on the first start, which then takes a few minutes longer.')}</p>
    </fieldset>
    <div data-ci-role="devbox" ${r.kind === 'devbox' ? '' : 'hidden'}>
      <label class="vmx-label" for="vmx-ci-runtime">${t('vmci.runtime', 'Language')}</label>
      <select id="vmx-ci-runtime" class="tz-select vmx-select">${RUNTIME_IDS.map(
        (id) =>
          html`<option value="${id}" ${r.runtime === id ? 'selected' : ''}>${RUNTIME_NAMES[id] || t('vmci.runtime_none', 'Only Git and the build tools')}</option>`
      )}</select>
    </div>
    <div data-ci-role="k3s_agent" ${r.kind === 'k3s_agent' ? '' : 'hidden'}>
      <label class="vmx-label" for="vmx-ci-k3s-url">${t('vmci.server_url', 'The k3s server’s address')}</label>
      <input id="vmx-ci-k3s-url" class="vmx-input" type="url" value="${r.serverUrl}" placeholder="https://192.0.2.10:6443" autocomplete="off" data-sample />
      <label class="vmx-label" for="vmx-ci-k3s-join">${t('vmci.join_code', 'Join token')}</label>
      <input id="vmx-ci-k3s-join" class="vmx-input" type="password" value="${r.token}" autocomplete="off" aria-describedby="vmx-ci-k3s-join-hint" />
      <p class="vmx-hint" id="vmx-ci-k3s-join-hint">${t('vmci.join_hint', 'On the server: sudo cat /var/lib/rancher/k3s/server/node-token. It goes only onto the machine’s first-start disc, never into a log.')}</p>
    </div>`;
}

/** Shows the language or the server fields for the role that is ticked. */
export function syncRoleFields(root) {
  const kind = /** @type {HTMLInputElement | null} */ (root.querySelector('input[name="vmx-ci-role"]:checked'))?.value;
  root.querySelectorAll('[data-ci-role]').forEach((box) => {
    /** @type {HTMLElement} */ (box).hidden = /** @type {HTMLElement} */ (box).dataset.ciRole !== kind;
  });
}

/** The answers on the page. */
export function readRole(root) {
  const val = (sel) => /** @type {HTMLInputElement | null} */ (root.querySelector(sel))?.value || '';
  const kind = val('input[name="vmx-ci-role"]:checked');
  return {
    kind: ROLE_IDS.includes(kind) ? kind : 'none',
    runtime: val('#vmx-ci-runtime') || 'none',
    serverUrl: val('#vmx-ci-k3s-url').trim(),
    token: val('#vmx-ci-k3s-join').trim(),
  };
}

/**
 * What is wrong with the role's answers, or "".
 * @param {any} role
 * @param {{ keys: string[] }} cloud
 */
export function roleProblem(role, cloud) {
  if (role?.kind === 'devbox' && !cloud.keys.length)
    return t('vmci.need_key', 'Add your SSH key (a dev box is reached over SSH only).');
  if (role?.kind !== 'k3s_agent') return '';
  if (!/^https:\/\/[^\s/?#@]+\/?$/i.test(role.serverUrl || ''))
    return t('vmci.bad_url', 'Write the server’s address like https://192.0.2.10:6443.');
  if (!/^[\x21-\x7e]{8,512}$/.test(role.token || ''))
    return t('vmci.bad_join', 'Paste the join token from the server’s node-token file.');
  return '';
}

/** The role as POST /api/vms takes it inside cloud_init, or null for none. */
export function rolePayload(role) {
  if (!role || !ROLE_IDS.includes(role.kind) || role.kind === 'none') return null;
  if (role.kind === 'devbox') return { kind: 'devbox', runtime: role.runtime || 'none' };
  if (role.kind === 'k3s_agent') return { kind: 'k3s_agent', server_url: role.serverUrl, token: role.token };
  return { kind: role.kind };
}
