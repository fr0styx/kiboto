/**
 * The installs under way in this page (appui-a): the install dialog (management/docker.js) writes
 * each step here, and App Center's cards and app page read it, so an install's progress is still
 * shown after its dialog was closed and App Center was opened again. Only lazy code imports this.
 */
import { KibotoEventBus } from '../event-bus.js';

/** @typedef {{ id: string, name: string, percent: number, done: boolean, ok: boolean, url: string }} AppInstall */

/** @type {Map<string, AppInstall>} */
const _installs = new Map();

/** What is known of the install of one catalog app, or null. */
export function installOf(id) {
  return _installs.get(String(id || '')) || null;
}

/** The install still running, if any (one at a time: the dialog shows one). */
export function runningInstall() {
  for (const job of _installs.values()) if (!job.done) return job;
  return null;
}

/**
 * Notes a step of an install and tells App Center ('apps:install').
 * @param {string} id the catalog app
 * @param {Partial<AppInstall>} step
 */
export function noteInstall(id, step) {
  const key = String(id || '');
  if (!key) return null;
  const was = _installs.get(key) || { id: key, name: key, percent: 0, done: false, ok: false, url: '' };
  const job = { ...was, ...step, id: key };
  job.percent = Math.max(0, Math.min(100, Math.round(Number(job.percent) || 0)));
  _installs.set(key, job);
  KibotoEventBus.emit('apps:install', job);
  return job;
}

/** Forgets every install (tests). */
export function _resetInstallsForTesting() {
  _installs.clear();
}
