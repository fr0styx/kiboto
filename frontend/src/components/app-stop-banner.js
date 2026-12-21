/** Hiding an Installed banner is personal. The separate Dismiss action acknowledges
 * a stop for everyone and changes the Needs a look count. */
import { condInfo, conditionOf, needsLook } from './app-condition.js';

const temporary = new Map();
const fallback = new Map();
const crashed = (part) => needsLook(part) && ['crashed', 'dead'].includes(conditionOf(part));

function account() {
  const user = /** @type {any} */ (globalThis).kibotoUser;
  return user?.username || user?.user?.username || '';
}

function saved(key) {
  if (fallback.has(key)) return fallback.get(key);
  try {
    const list = JSON.parse(localStorage.getItem(key) || '[]');
    if (Array.isArray(list)) return list.filter((s) => typeof s === 'string');
  } catch {
    // A private browser or damaged preference starts with every warning visible.
  }
  return [];
}

function store(key, list) {
  try {
    localStorage.setItem(key, JSON.stringify(list));
    fallback.delete(key);
  } catch {
    fallback.set(key, list);
  }
}

// A stack and its detailed rows refer to the same stops. A new timestamp or a
// replacement container must always be eligible for a fresh banner.
function stopped(row) {
  return (row.__app ? row.parts : [row]).filter(crashed);
}

const token = (part) => JSON.stringify([part.id || part.name, condInfo(part).finished_at]);

export function nextStop(list) {
  const who = account();
  const hidden = new Set(who ? saved('kiboto_hidden_stops:' + who) : []);
  const transient = new Set(temporary.get(who) || []);
  const current = new Set();
  let next;
  for (const row of list) {
    for (const part of stopped(row)) {
      const id = token(part);
      if (transient.has(id)) current.add(id);
      else if (!hidden.has(id) && !next) next = row;
    }
  }
  // With no stop time we can only remember until this page sees the app recover.
  if (transient.size !== current.size) temporary.set(who, [...current]);
  return next;
}

export function hideStop(row) {
  const who = account();
  const key = 'kiboto_hidden_stops:' + who;
  const parts = stopped(row);
  const ids = parts.map(token);
  const durable = parts.filter((part) => who && condInfo(part).finished_at).map(token);
  if (durable.length) store(key, [...new Set([...saved(key), ...durable])].slice(-256));
  const rest = ids.filter((id) => !durable.includes(id));
  if (rest.length) temporary.set(who, [...(temporary.get(who) || []), ...rest]);
  return () => {
    if (durable.length)
      store(
        key,
        saved(key).filter((id) => !ids.includes(id))
      );
    if (rest.length)
      temporary.set(
        who,
        (temporary.get(who) || []).filter((id) => !ids.includes(id))
      );
  };
}
