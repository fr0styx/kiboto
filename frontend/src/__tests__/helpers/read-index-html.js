import fs from 'node:fs';
import path from 'node:path';

// Mission Control's markup lives in src/windows/management-window.html and is inserted into
// the page when first needed (FE-04), as are the drawer and the dialogs in src/windows/. Tests
// that check the page's markup read them all, put together the way the browser ends up with them.
const FRONTEND = path.resolve(__dirname, '..', '..', '..');

const TEMPLATE_SLOTS = [
  ['led-drawer-slot', 'drawer.html'],
  ['smart-modal-slot', 'smart-dialog.html'],
  ['setup-wizard-slot', 'setup-wizard.html'],
  ['diagnostics-preview-slot', 'diagnostics-preview.html'],
  ['event-detail-slot', 'event-detail.html'],
  ['fan-presets-slot', 'fan-presets.html'],
  ['folder-browser-slot', 'folder-browser.html'],
  ['user-dialogs-slot', 'user-dialogs.html'],
  ['cloud-remote-slot', 'cloud-remote.html'],
  ['console-window-slot', 'console-window.html'],
  ['desktop-menus-slot', 'desktop-menus.html'],
];

export function readIndexHtml() {
  const mc = fs.readFileSync(path.join(FRONTEND, 'src', 'windows', 'management-window.html'), 'utf8');
  let html = fs
    .readFileSync(path.join(FRONTEND, 'index.html'), 'utf8')
    .replace(/<template id="management-window-slot">[\s\S]*?<\/template>/, mc);
  for (const [slot, file] of TEMPLATE_SLOTS) {
    const part = fs.readFileSync(path.join(FRONTEND, 'src', 'windows', file), 'utf8');
    html = html.replace(`<template id="${slot}"></template>`, part);
  }
  return html;
}
