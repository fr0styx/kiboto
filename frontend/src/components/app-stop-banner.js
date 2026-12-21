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
      else if (!hidden.has(id) && !next) next = part;
    }
  }
  // With no stop time we can only remember until this page sees the app recover.
  if (transient.size !== current.size) temporary.set(who, [...current]);
  return next;
}

// Only the incident named in the banner can be hidden or restored. A stack's
// summary may still describe another part that this person has already hidden.
export function hideStop(part) {
  const who = account();
  const key = 'kiboto_hidden_stops:' + who;
  const id = token(part);
  const durable = who && condInfo(part).finished_at;
  const read = () => (durable ? saved(key) : temporary.get(who) || []);
  const write = (list) => (durable ? store(key, list) : temporary.set(who, list));
  const previous = read();
  if (previous.includes(id)) return () => {};
  write([...previous, id].slice(-256));
  return () => write(read().filter((entry) => entry !== id));
}
