/**
 * Dockge-style Visual <-> YAML Compose editor helper (Wave 2).
 * Parses and surgically patches only the edited Compose service field (image, restart,
 * mem_limit, ports, volumes, environment) while preserving unknown YAML fields, indentation,
 * ordering, and comments verbatim on round-trip. Unsupported syntax (long-syntax mappings,
 * flow arrays/maps, merge keys, block scalars, deploy-scoped memory, custom restart policies,
 * host-passthrough env vars) is detected per section and kept read-only with a YAML hint.
 */
import { html } from '../html.js';
import { t } from '../i18n.js';

const RESTART_OPTIONS = ['', 'unless-stopped', 'always', 'on-failure', 'no'];
const SAFE_MAP_KEY_RE = /^[A-Za-z_][A-Za-z0-9_.-]*$/;
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/;

/** Counts leading spaces on a line. */
function indentOf(line) {
  let n = 0;
  while (n < line.length && line[n] === ' ') n += 1;
  return n;
}

/** Strips CR/LF and control characters from single-line fields to prevent YAML injection. */
function cleanSingleLine(val) {
  return String(val ?? '')
    .replace(/\s*[\r\n]+\s*/g, ' ')
    .replace(/[\x00-\x1f\x7f]/g, '')
    .trim();
}

/** Strips matching single/double quotes from a YAML scalar string. */
function unquote(val) {
  const s = String(val ?? '').trim();
  if (s.length >= 2 && ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'")))) {
    const inner = s.slice(1, -1);
    return s.startsWith('"') ? inner.replace(/\\"/g, '"').replace(/\\\\/g, '\\') : inner.replace(/''/g, "'");
  }
  return s;
}

/** Strips trailing inline `# comment` outside quotes. */
function stripInlineComment(raw) {
  let inSingle = false;
  let inDouble = false;
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (ch === "'" && !inDouble) inSingle = !inSingle;
    else if (ch === '"' && !inSingle && raw[i - 1] !== '\\') inDouble = !inDouble;
    else if (ch === '#' && !inSingle && !inDouble && (i === 0 || /\s/.test(raw[i - 1]))) {
      return raw.slice(0, i).trimEnd();
    }
  }
  return raw.trimEnd();
}

/** Escapes a double-quoted YAML string safely, including CR, LF, TAB, and control chars. */
function escapeDoubleQuoted(str) {
  return str
    .replace(/\\/g, '\\\\')
    .replace(/"/g, '\\"')
    .replace(/\r/g, '\\r')
    .replace(/\n/g, '\\n')
    .replace(/\t/g, '\\t')
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

/** Quotes a YAML scalar whenever needed for safety against YAML injection or ambiguity. */
export function yamlScalar(val) {
  const s = String(val ?? '');
  if (!s) return '""';
  if (
    CONTROL_CHAR_RE.test(s) ||
    /^\s|\s$/.test(s) ||
    /^[-?+=!&*%@`|>{}[\],#]/.test(s) ||
    /[:#{}[\],&*?|>!%@`"'\\]/.test(s) ||
    /^(true|false|yes|no|on|off|null|~)$/i.test(s)
  ) {
    return `"${escapeDoubleQuoted(s)}"`;
  }
  return s;
}

/** Returns true if a YAML value header indicates flow syntax or a block scalar. */
function hasFlowOrBlockHeader(valueRaw) {
  const clean = stripInlineComment(valueRaw || '').trim();
  return Boolean(clean && (/^[[{|>]/.test(clean) || clean.startsWith('<<')));
}

/** Parses a port mapping string like "8080:80" or "127.0.0.1:8080:80/tcp". */
function parsePort(raw) {
  const clean = unquote(stripInlineComment(raw));
  const lastColon = clean.lastIndexOf(':');
  if (lastColon === -1) return { host: '', container: clean, raw: clean };
  return {
    host: clean.slice(0, lastColon),
    container: clean.slice(lastColon + 1),
    raw: clean,
  };
}

/** Parses a volume mapping string like "/host/path:/container:ro". */
function parseVolume(raw) {
  const clean = unquote(stripInlineComment(raw));
  const parts = clean.split(':');
  if (parts.length >= 3 && (parts[parts.length - 1] === 'ro' || parts[parts.length - 1] === 'rw')) {
    return {
      source: parts.slice(0, -2).join(':'),
      target: parts[parts.length - 2],
      mode: parts[parts.length - 1],
      raw: clean,
    };
  }
  if (parts.length >= 2) {
    return {
      source: parts[0],
      target: parts.slice(1).join(':'),
      mode: 'rw',
      raw: clean,
    };
  }
  return { source: clean, target: '', mode: 'rw', raw: clean };
}

/** Parses a single environment list entry like "KEY=VAL". */
function parseEnvItem(raw) {
  const clean = unquote(stripInlineComment(raw));
  const eq = clean.indexOf('=');
  if (eq === -1) return { key: clean, value: '', passthrough: true };
  return { key: clean.slice(0, eq), value: clean.slice(eq + 1), passthrough: false };
}

/** Detects whether a list item line uses long-syntax YAML mapping (e.g. `- target: 80` or `- { ... }`). */
function isLongListEntry(itemContent) {
  const s = stripInlineComment(itemContent || '').trim();
  if (!s) return true;
  if (s.startsWith('{') || s.startsWith('[') || s.startsWith('|') || s.startsWith('>')) return true;
  if (s.startsWith('"') || s.startsWith("'")) return false;
  return /^[A-Za-z_][A-Za-z0-9_.-]*\s*:\s*/.test(s);
}

/** Finds line ranges of all services inside the top-level `services:` block. */
function findServiceRanges(lines) {
  let servicesStart = -1;
  let servicesIndent = 0;
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    if (/^services\s*:\s*(?:#.*)?$/.test(trimmed) && indentOf(lines[i]) === 0) {
      servicesStart = i;
      servicesIndent = indentOf(lines[i]);
      break;
    }
  }
  if (servicesStart === -1) return [];

  let servicesEnd = lines.length;
  for (let i = servicesStart + 1; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    if (indentOf(lines[i]) <= servicesIndent) {
      servicesEnd = i;
      break;
    }
  }

  let svcIndent = -1;
  const starts = [];
  for (let i = servicesStart + 1; i < servicesEnd; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const ind = indentOf(lines[i]);
    if (svcIndent === -1) svcIndent = ind;
    if (ind === svcIndent) {
      const m = /^([a-zA-Z0-9._-]+)\s*:\s*(?:#.*)?$/.exec(trimmed);
      if (m) starts.push({ name: m[1], start: i, indent: ind });
    }
  }

  return starts.map((s, idx) => ({
    name: s.name,
    start: s.start,
    end: idx + 1 < starts.length ? starts[idx + 1].start : servicesEnd,
    indent: s.indent,
  }));
}

/** Locates top-level keys inside a single service block and detects indentation step. */
function findServiceKeys(lines, range) {
  let keyIndent = -1;
  let indentStep = 0;
  const keys = [];
  for (let i = range.start + 1; i < range.end; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const ind = indentOf(lines[i]);
    if (ind <= range.indent) break;
    if (keyIndent === -1) keyIndent = ind;
    if (ind === keyIndent) {
      const m = /^([a-zA-Z0-9_.-]+|<<)\s*:(.*)$/.exec(trimmed);
      if (m) {
        keys.push({ key: m[1], start: i, valueRaw: m[2] || '', indent: ind });
      }
    } else if (ind > keyIndent && indentStep === 0) {
      indentStep = ind - keyIndent;
    }
  }
  const effectiveIndent = keyIndent > range.indent ? keyIndent : range.indent + 2;
  const effectiveStep = indentStep > 0 ? indentStep : Math.max(2, effectiveIndent - range.indent);
  return {
    keyIndent: effectiveIndent,
    indentStep: effectiveStep,
    keys: keys.map((k, idx) => ({
      ...k,
      end: idx + 1 < keys.length ? keys[idx + 1].start : range.end,
    })),
  };
}

/** Inspects a section's lines for unsupported YAML syntax (flow, block scalars, merge keys, long mappings). */
function inspectSequenceSection(lines, k, kind) {
  if (hasFlowOrBlockHeader(k.valueRaw)) return { unsupported: true, items: [] };
  const items = [];
  let itemIndent = -1;
  for (let i = k.start + 1; i < k.end; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const ind = indentOf(lines[i]);
    if (trimmed.startsWith('<<:')) return { unsupported: true, items: [] };
    if (itemIndent === -1) itemIndent = ind;
    if (ind > itemIndent) return { unsupported: true, items: [] }; // nested long-syntax mapping lines
    const m = /^-\s+(.+)$/.exec(trimmed);
    if (!m) return { unsupported: true, items: [] };
    if (isLongListEntry(m[1])) return { unsupported: true, items: [] };
    if (kind === 'ports') items.push(parsePort(m[1]));
    else if (kind === 'volumes') items.push(parseVolume(m[1]));
  }
  return { unsupported: false, items };
}

/** Inspects an environment section (list or map) and detects unsupported syntax cleanly. */
function inspectEnvSection(lines, k) {
  if (hasFlowOrBlockHeader(k.valueRaw)) return { unsupported: true, envStyle: 'list', items: [] };
  const items = [];
  let envStyle = '';
  let childIndent = -1;
  for (let i = k.start + 1; i < k.end; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const ind = indentOf(lines[i]);
    if (trimmed.startsWith('<<:')) return { unsupported: true, envStyle: 'map', items: [] };
    if (childIndent === -1) childIndent = ind;
    if (ind > childIndent) return { unsupported: true, envStyle: envStyle || 'map', items: [] };
    const listMatch = /^-\s+(.+)$/.exec(trimmed);
    if (listMatch) {
      if (envStyle === 'map' || isLongListEntry(listMatch[1])) {
        return { unsupported: true, envStyle: 'list', items: [] };
      }
      envStyle = 'list';
      const parsed = parseEnvItem(listMatch[1]);
      if (parsed.passthrough) return { unsupported: true, envStyle: 'list', items: [] };
      items.push({ key: parsed.key, value: parsed.value });
      continue;
    }
    const mapMatch = /^([A-Za-z_][A-Za-z0-9_.-]*)\s*:(.*)$/.exec(trimmed);
    if (mapMatch) {
      if (envStyle === 'list' || hasFlowOrBlockHeader(mapMatch[2])) {
        return { unsupported: true, envStyle: 'map', items: [] };
      }
      envStyle = 'map';
      items.push({ key: mapMatch[1], value: unquote(stripInlineComment(mapMatch[2] || '')) });
      continue;
    }
    return { unsupported: true, envStyle: envStyle || 'list', items: [] };
  }
  return { unsupported: false, envStyle: envStyle || 'list', items };
}

/** Parses common service fields from a Compose YAML document with per-section safety checks. */
export function parseComposeServices(yamlText) {
  const lines = String(yamlText ?? '')
    .replace(/\r\n/g, '\n')
    .split('\n');
  const ranges = findServiceRanges(lines);
  return ranges.map((range) => {
    const { keys } = findServiceKeys(lines, range);
    const svc = {
      name: range.name,
      image: '',
      restart: '',
      mem_limit: '',
      ports: /** @type {Array<{ host: string, container: string, raw: string }>} */ ([]),
      volumes: /** @type {Array<{ source: string, target: string, mode: string, raw: string }>} */ ([]),
      environment: /** @type {Array<{ key: string, value: string }>} */ ([]),
      envStyle: 'list',
      unsupported: {
        image: false,
        restart: false,
        mem_limit: false,
        ports: false,
        volumes: false,
        environment: false,
      },
    };

    let hasTopMemLimit = false;
    for (const k of keys) {
      const inlineVal = unquote(stripInlineComment(k.valueRaw));
      if (k.key === 'image') {
        if (hasFlowOrBlockHeader(k.valueRaw)) svc.unsupported.image = true;
        else svc.image = inlineVal;
      } else if (k.key === 'restart') {
        if (hasFlowOrBlockHeader(k.valueRaw) || (inlineVal && !RESTART_OPTIONS.includes(inlineVal))) {
          svc.restart = inlineVal;
          svc.unsupported.restart = true;
        } else {
          svc.restart = inlineVal;
        }
      } else if (k.key === 'mem_limit') {
        hasTopMemLimit = true;
        if (hasFlowOrBlockHeader(k.valueRaw)) svc.unsupported.mem_limit = true;
        else svc.mem_limit = inlineVal;
      } else if (k.key === 'deploy' && !hasTopMemLimit) {
        for (let i = k.start + 1; i < k.end; i += 1) {
          const m = /^\s*memory\s*:\s*(.+)$/.exec(lines[i]);
          if (m) {
            svc.mem_limit = unquote(stripInlineComment(m[1]));
            svc.unsupported.mem_limit = true;
            break;
          }
        }
      } else if (k.key === 'ports') {
        const res = inspectSequenceSection(lines, k, 'ports');
        svc.unsupported.ports = res.unsupported;
        svc.ports = /** @type {Array<{ host: string, container: string, raw: string }>} */ (res.items);
      } else if (k.key === 'volumes') {
        const res = inspectSequenceSection(lines, k, 'volumes');
        svc.unsupported.volumes = res.unsupported;
        svc.volumes = /** @type {Array<{ source: string, target: string, mode: string, raw: string }>} */ (res.items);
      } else if (k.key === 'environment') {
        const res = inspectEnvSection(lines, k);
        svc.unsupported.environment = res.unsupported;
        svc.envStyle = res.envStyle;
        svc.environment = res.items;
      }
    }
    return svc;
  });
}

/** Formats replacement lines for a scalar or sequence/map key inside a service block. */
function renderKeyLines(key, value, keyIndent, indentStep = 2, envStyle = 'list') {
  const pad = ' '.repeat(keyIndent);
  const itemPad = ' '.repeat(keyIndent + indentStep);
  if (key === 'image' || key === 'restart' || key === 'mem_limit') {
    const clean = cleanSingleLine(value);
    if (!clean) return [];
    return [`${pad}${key}: ${yamlScalar(clean)}`];
  }
  if (key === 'ports') {
    const rows = (Array.isArray(value) ? value : [])
      .map((p) => {
        const host = cleanSingleLine(p.host);
        const container = cleanSingleLine(p.container);
        if (!host && !container) return '';
        return host ? `${host}:${container}` : container;
      })
      .filter(Boolean);
    if (!rows.length) return [];
    return [`${pad}ports:`, ...rows.map((r) => `${itemPad}- ${yamlScalar(r)}`)];
  }
  if (key === 'volumes') {
    const rows = (Array.isArray(value) ? value : [])
      .map((v) => {
        const source = cleanSingleLine(v.source);
        const target = cleanSingleLine(v.target);
        const mode = cleanSingleLine(v.mode) === 'ro' ? 'ro' : 'rw';
        if (!source && !target) return '';
        if (!target) return source;
        return mode === 'ro' ? `${source}:${target}:ro` : `${source}:${target}`;
      })
      .filter(Boolean);
    if (!rows.length) return [];
    return [`${pad}volumes:`, ...rows.map((r) => `${itemPad}- ${yamlScalar(r)}`)];
  }
  if (key === 'environment') {
    const rows = (Array.isArray(value) ? value : [])
      .map((e) => ({
        key: cleanSingleLine(e.key),
        value: String(e.value ?? ''),
      }))
      .filter((e) => e.key);
    if (!rows.length) return [];
    if (envStyle === 'map') {
      return [
        `${pad}environment:`,
        ...rows.map((e) => {
          const safeKey = SAFE_MAP_KEY_RE.test(e.key) ? e.key : yamlScalar(e.key);
          return `${itemPad}${safeKey}: ${yamlScalar(e.value)}`;
        }),
      ];
    }
    return [`${pad}environment:`, ...rows.map((e) => `${itemPad}- ${yamlScalar(`${e.key}=${e.value}`)}`)];
  }
  return [];
}

/**
 * Surgically patches ONLY the keys provided in `patch` for one service inside `yamlText`,
 * keeping comments, indentation, blank lines, other services, and unknown YAML fields intact.
 * @param {string} yamlText
 * @param {string} serviceName
 * @param {{ image?: string, restart?: string, mem_limit?: string, ports?: any[], volumes?: any[], environment?: any[] }} patch
 */
export function patchComposeService(yamlText, serviceName, patch) {
  const lines = String(yamlText ?? '')
    .replace(/\r\n/g, '\n')
    .split('\n');
  const parsed = parseComposeServices(yamlText).find((s) => s.name === serviceName);
  const envStyle = parsed?.envStyle || 'list';

  for (const field of ['image', 'restart', 'mem_limit', 'ports', 'volumes', 'environment']) {
    if (!(field in patch)) continue;
    const ranges = findServiceRanges(lines);
    const range = ranges.find((r) => r.name === serviceName);
    if (!range) return lines.join('\n');
    const { keyIndent, indentStep, keys } = findServiceKeys(lines, range);
    const existing = keys.find((k) => k.key === field);
    const nextLines = renderKeyLines(field, patch[field], keyIndent, indentStep, envStyle);

    if (existing) {
      let blockEnd = existing.end;
      while (blockEnd > existing.start + 1) {
        const prev = lines[blockEnd - 1].trim();
        if (!prev || prev.startsWith('#')) blockEnd -= 1;
        else break;
      }
      lines.splice(existing.start, blockEnd - existing.start, ...nextLines);
    } else if (nextLines.length) {
      let insertAt = range.end;
      while (insertAt > range.start + 1) {
        const prev = lines[insertAt - 1].trim();
        if (!prev || prev.startsWith('#')) insertAt -= 1;
        else break;
      }
      lines.splice(insertAt, 0, ...nextLines);
    }
  }
  return lines.join('\n');
}

/** Renders the Dockge-style visual editor HTML for all services in `yamlText`. */
export function visualEditorHtml(yamlText, { readOnly = false } = {}) {
  const services = parseComposeServices(yamlText);
  if (!services.length) {
    return html`<div class="apc-vis-empty">
      <p class="apc-note">${t('apcv.vis_empty', 'No services could be read from this Compose file. Switch to YAML to edit it directly.')}</p>
      <button type="button" class="aps-pill" data-apc-mode="yaml">${t('apcv.mode_yaml', 'YAML')}</button>
    </div>`;
  }
  const roTitle = readOnly ? t('apcv.ro_hint', 'This Compose file is read-only here.') : '';
  const disAttr = readOnly ? html`disabled title="${roTitle}"` : '';
  const advHint = t('apcv.vis_advanced_yaml', 'Uses advanced YAML syntax — edit this section in YAML.');

  return html`<div class="apc-vis-list">
    ${services.map(
      (svc) => html`
        <section class="apc-vis-card" data-vis-service="${svc.name}">
          <header class="apc-vis-head">
            <h4 class="apc-vis-name">${svc.name}</h4>
            <span class="apc-vis-badge">${t('apcv.vis_service', 'Service')}</span>
          </header>

          <div class="apc-vis-grid">
            <label class="apc-vis-field apc-vis-wide">
              <span class="apc-vis-label">${t('apcv.vis_image', 'Image')}</span>
              <input type="text" class="tz-select-input" data-vis-field="image" value="${svc.image}" placeholder="nginx:latest" ${svc.unsupported.image ? html`disabled title="${advHint}"` : disAttr} />
            </label>
            <label class="apc-vis-field">
              <span class="apc-vis-label">${t('apcv.vis_restart', 'Restart policy')}</span>
              ${
                svc.unsupported.restart
                  ? html`<input type="text" class="tz-select-input" value="${svc.restart}" disabled title="${advHint}" />`
                  : html`<select class="tz-select-input" data-vis-field="restart" ${disAttr}>
                      ${RESTART_OPTIONS.map(
                        (opt) =>
                          html`<option value="${opt}" ${svc.restart === opt ? 'selected' : ''}>${opt || t('apcv.vis_default', 'Default')}</option>`
                      )}
                    </select>`
              }
            </label>
            <label class="apc-vis-field">
              <span class="apc-vis-label">${t('apcv.vis_memory', 'Memory limit')}</span>
              <input type="text" class="tz-select-input" data-vis-field="mem_limit" value="${svc.mem_limit}" placeholder="512m" ${svc.unsupported.mem_limit ? html`disabled title="${advHint}"` : disAttr} />
            </label>
          </div>

          <div class="apc-vis-sec" data-vis-list="ports">
            <div class="apc-vis-sec-head">
              <span class="apc-vis-label">${t('apcv.vis_ports', 'Ports')}</span>
              ${svc.unsupported.ports ? '' : html`<button type="button" class="aps-pill" data-vis-add="ports" ${disAttr}>+ ${t('apcv.vis_add_port', 'Add port')}</button>`}
            </div>
            ${
              svc.unsupported.ports
                ? html`<p class="apc-note" data-vis-unsupported="ports">${advHint}</p>`
                : html`<div class="apc-vis-rows" data-vis-rows="ports">
                    ${svc.ports.map(
                      (p) => html`<div class="apc-vis-row" data-vis-row="ports">
                        <input type="text" class="tz-select-input" data-vis-part="host" value="${p.host}" placeholder="${t('apcv.vis_host_port', 'Host port')}" aria-label="${t('apcv.vis_host_port', 'Host port')}" ${disAttr} />
                        <span class="apc-vis-sep" aria-hidden="true">:</span>
                        <input type="text" class="tz-select-input" data-vis-part="container" value="${p.container}" placeholder="${t('apcv.vis_container_port', 'Container port')}" aria-label="${t('apcv.vis_container_port', 'Container port')}" ${disAttr} />
                        <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}" ${disAttr}>✕</button>
                      </div>`
                    )}
                  </div>`
            }
          </div>

          <div class="apc-vis-sec" data-vis-list="volumes">
            <div class="apc-vis-sec-head">
              <span class="apc-vis-label">${t('apcv.vis_volumes', 'Volumes')}</span>
              ${svc.unsupported.volumes ? '' : html`<button type="button" class="aps-pill" data-vis-add="volumes" ${disAttr}>+ ${t('apcv.vis_add_volume', 'Add volume')}</button>`}
            </div>
            ${
              svc.unsupported.volumes
                ? html`<p class="apc-note" data-vis-unsupported="volumes">${advHint}</p>`
                : html`<div class="apc-vis-rows" data-vis-rows="volumes">
                    ${svc.volumes.map(
                      (v) => html`<div class="apc-vis-row" data-vis-row="volumes">
                        <input type="text" class="tz-select-input" data-vis-part="source" value="${v.source}" placeholder="${t('apcv.vis_vol_source', 'Host path or volume')}" aria-label="${t('apcv.vis_vol_source', 'Host path or volume')}" ${disAttr} />
                        <span class="apc-vis-sep" aria-hidden="true">:</span>
                        <input type="text" class="tz-select-input" data-vis-part="target" value="${v.target}" placeholder="${t('apcv.vis_vol_target', 'Container path')}" aria-label="${t('apcv.vis_vol_target', 'Container path')}" ${disAttr} />
                        <select class="tz-select-input apc-vis-mode" data-vis-part="mode" aria-label="${t('apcv.vis_vol_mode', 'Access mode')}" ${disAttr}>
                          <option value="rw" ${v.mode !== 'ro' ? 'selected' : ''}>rw</option>
                          <option value="ro" ${v.mode === 'ro' ? 'selected' : ''}>ro</option>
                        </select>
                        <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}" ${disAttr}>✕</button>
                      </div>`
                    )}
                  </div>`
            }
          </div>

          <div class="apc-vis-sec" data-vis-list="environment">
            <div class="apc-vis-sec-head">
              <span class="apc-vis-label">${t('apcv.vis_env', 'Environment variables')}</span>
              ${svc.unsupported.environment ? '' : html`<button type="button" class="aps-pill" data-vis-add="environment" ${disAttr}>+ ${t('apcv.vis_add_env', 'Add variable')}</button>`}
            </div>
            ${
              svc.unsupported.environment
                ? html`<p class="apc-note" data-vis-unsupported="environment">${advHint}</p>`
                : html`<div class="apc-vis-rows" data-vis-rows="environment">
                    ${svc.environment.map(
                      (e) => html`<div class="apc-vis-row" data-vis-row="environment">
                        <input type="text" class="tz-select-input" data-vis-part="key" value="${e.key}" placeholder="KEY" aria-label="${t('apcv.vis_env_key', 'Variable name')}" ${disAttr} />
                        <span class="apc-vis-sep" aria-hidden="true">=</span>
                        <input type="text" class="tz-select-input" data-vis-part="value" value="${e.value}" placeholder="value" aria-label="${t('apcv.vis_env_val', 'Variable value')}" ${disAttr} />
                        <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}" ${disAttr}>✕</button>
                      </div>`
                    )}
                  </div>`
            }
          </div>
        </section>
      `
    )}
    <p class="apc-note">${t('apcv.vis_preserve_note', 'Other YAML fields and comments are preserved when switching back to YAML.')}</p>
  </div>`;
}

/** Reads only the single edited field or list section from a service card DOM node. */
function readSingleFieldPatch(card, field) {
  if (field === 'image' || field === 'restart' || field === 'mem_limit') {
    const el = /** @type {HTMLInputElement | HTMLSelectElement | null} */ (
      card.querySelector(`[data-vis-field="${field}"]`)
    );
    return el && !el.disabled ? { [field]: el.value ?? '' } : null;
  }
  if (field === 'ports') {
    return {
      ports: [...card.querySelectorAll('[data-vis-row="ports"]')].map((row) => ({
        host: /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="host"]'))?.value || '',
        container:
          /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="container"]'))?.value || '',
      })),
    };
  }
  if (field === 'volumes') {
    return {
      volumes: [...card.querySelectorAll('[data-vis-row="volumes"]')].map((row) => ({
        source: /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="source"]'))?.value || '',
        target: /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="target"]'))?.value || '',
        mode: /** @type {HTMLSelectElement | null} */ (row.querySelector('[data-vis-part="mode"]'))?.value || 'rw',
      })),
    };
  }
  if (field === 'environment') {
    return {
      environment: [...card.querySelectorAll('[data-vis-row="environment"]')].map((row) => ({
        key: /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="key"]'))?.value || '',
        value: /** @type {HTMLInputElement | null} */ (row.querySelector('[data-vis-part="value"]'))?.value || '',
      })),
    };
  }
  return null;
}

/** Appends a blank editable row for ports, volumes, or environment. */
function appendBlankRow(card, listKind) {
  const rows = card.querySelector(`[data-vis-rows="${listKind}"]`);
  if (!rows) return;
  let markup;
  if (listKind === 'ports') {
    markup = String(html`<div class="apc-vis-row" data-vis-row="ports">
      <input type="text" class="tz-select-input" data-vis-part="host" value="" placeholder="${t('apcv.vis_host_port', 'Host port')}" aria-label="${t('apcv.vis_host_port', 'Host port')}" />
      <span class="apc-vis-sep" aria-hidden="true">:</span>
      <input type="text" class="tz-select-input" data-vis-part="container" value="" placeholder="${t('apcv.vis_container_port', 'Container port')}" aria-label="${t('apcv.vis_container_port', 'Container port')}" />
      <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}">✕</button>
    </div>`);
  } else if (listKind === 'volumes') {
    markup = String(html`<div class="apc-vis-row" data-vis-row="volumes">
      <input type="text" class="tz-select-input" data-vis-part="source" value="" placeholder="${t('apcv.vis_vol_source', 'Host path or volume')}" aria-label="${t('apcv.vis_vol_source', 'Host path or volume')}" />
      <span class="apc-vis-sep" aria-hidden="true">:</span>
      <input type="text" class="tz-select-input" data-vis-part="target" value="" placeholder="${t('apcv.vis_vol_target', 'Container path')}" aria-label="${t('apcv.vis_vol_target', 'Container path')}" />
      <select class="tz-select-input apc-vis-mode" data-vis-part="mode" aria-label="${t('apcv.vis_vol_mode', 'Access mode')}">
        <option value="rw" selected>rw</option>
        <option value="ro">ro</option>
      </select>
      <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}">✕</button>
    </div>`);
  } else {
    markup = String(html`<div class="apc-vis-row" data-vis-row="environment">
      <input type="text" class="tz-select-input" data-vis-part="key" value="" placeholder="KEY" aria-label="${t('apcv.vis_env_key', 'Variable name')}" />
      <span class="apc-vis-sep" aria-hidden="true">=</span>
      <input type="text" class="tz-select-input" data-vis-part="value" value="" placeholder="value" aria-label="${t('apcv.vis_env_val', 'Variable value')}" />
      <button type="button" class="aps-pill apc-vis-rm" data-vis-rm aria-label="${t('apcv.vis_remove', 'Remove')}">✕</button>
    </div>`);
  }
  rows.insertAdjacentHTML('beforeend', markup);
  const lastInput = /** @type {HTMLElement | null} */ (rows.lastElementChild?.querySelector('input'));
  lastInput?.focus();
}

/**
 * Wires delegated visual editor handlers on `root` once, surgically patching only the edited field/section.
 * @param {HTMLElement} root
 * @param {{ getYaml: () => string, onYamlChange: (next: string) => void }} hooks
 */
export function bindVisualEditor(root, hooks) {
  if (!root || root.dataset.visBound === '1') return;
  root.dataset.visBound = '1';

  const syncField = (card, field) => {
    const name = card?.dataset?.visService;
    if (!name || !field) return;
    const patch = readSingleFieldPatch(card, field);
    if (!patch) return;
    const next = patchComposeService(hooks.getYaml(), name, patch);
    hooks.onYamlChange(next);
  };

  const onEdit = (e) => {
    const el = e.target instanceof HTMLElement ? e.target : null;
    const card = /** @type {HTMLElement | null} */ (el?.closest('[data-vis-service]'));
    if (!card || !el) return;
    const directField = el.dataset.visField;
    if (directField) return syncField(card, directField);
    const row = /** @type {HTMLElement | null} */ (el.closest('[data-vis-row]'));
    if (row?.dataset.visRow) syncField(card, row.dataset.visRow);
  };
  root.addEventListener('input', onEdit);
  root.addEventListener('change', onEdit);

  root.addEventListener('click', (e) => {
    const el = e.target instanceof Element ? e.target : null;
    if (!el) return;
    const addBtn = /** @type {HTMLButtonElement | null} */ (el.closest('[data-vis-add]'));
    if (addBtn && !addBtn.disabled) {
      const card = /** @type {HTMLElement | null} */ (addBtn.closest('[data-vis-service]'));
      if (card) appendBlankRow(card, addBtn.dataset.visAdd || '');
      return;
    }
    const rmBtn = /** @type {HTMLButtonElement | null} */ (el.closest('[data-vis-rm]'));
    if (rmBtn && !rmBtn.disabled) {
      const row = /** @type {HTMLElement | null} */ (rmBtn.closest('[data-vis-row]'));
      const listKind = row?.dataset.visRow || '';
      const card = /** @type {HTMLElement | null} */ (rmBtn.closest('[data-vis-service]'));
      row?.remove();
      if (card && listKind) syncField(card, listKind);
    }
  });
}
