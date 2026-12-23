/**
 * Opening a backup without Kiboto (later-backup-guide): the steps per computer with the copy's own
 * address, where the key is kept, and the recovery sheet, which holds the key only when ticked.
 */
import axe from 'axe-core';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api.js';
import * as guide from '../components/backup-guide.js';

const usb = {
  id: 'usb',
  name: 'USB at home',
  location: '/mnt/disks/BACKUP1/kiboto',
  paths: ['/mnt/user/Documents', '/mnt/user/Photos'],
  initialized: true,
  kit_saved_at: 1786000000,
};
const KEY = 'c0rrect-h0rse-battery-staple-0123456789';

afterEach(() => {
  document.getElementById('bkg-dialog')?.remove();
  document.getElementById('bkg-print-frame')?.remove();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

const codes = (steps) => steps.map((s) => s.code).filter(Boolean);

describe('opening a backup without Kiboto', () => {
  it('finds a USB copy where each computer shows the disk, and quotes it for that shell', () => {
    expect(guide.whereOn(usb.location, 'windows')).toEqual({ repo: 'D:\\kiboto', kind: 'disk', disk: 'BACKUP1' });
    expect(guide.whereOn(usb.location, 'mac').repo).toBe('/Volumes/BACKUP1/kiboto');
    expect(guide.whereOn(usb.location, 'linux').repo).toBe('/media/$USER/BACKUP1/kiboto');
    expect(guide.whereOn('/mnt/remotes/den/copies', 'mac')).toMatchObject({ kind: 'network-disk', disk: 'den' });
    expect(guide.whereOn('rest:http://192.0.2.10:8000/sam/', 'linux').kind).toBe('rest');
    expect(guide.whereOn('rclone:b2:bucket/kiboto', 'windows').kind).toBe('cloud');
    expect(guide.whereOn('/mnt/user/copies', 'linux').kind).toBe('here');
    expect(guide.whereOn('s3:somewhere', 'linux').kind).toBe('other');
    expect(guide.quote("Sam's disk", 'windows')).toBe("'Sam''s disk'");
    expect(guide.quote("Sam's disk", 'mac')).toBe("'Sam'\\''s disk'");
    expect(guide.guessOs('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe('windows');
    expect(guide.guessOs('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)')).toBe('mac');
    expect(guide.guessOs('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)')).toBe('linux');
    expect(guide.guessOs('Mozilla/5.0 (X11; Linux x86_64)')).toBe('linux');
  });

  it('gives each system its install line and the same read-only restic commands', () => {
    const win = codes(guide.stepsFor(usb, 'windows'));
    expect(win[0]).toBe('winget install --exact --id restic.restic');
    expect(win).toContain("restic -r 'D:\\kiboto' snapshots --tag kiboto");
    expect(win).toContain('restic -r \'D:\\kiboto\' restore latest --tag kiboto --target "$HOME\\Restored"');
    expect(win.at(-1)).toContain("--include '/mnt/user/Documents'");
    const mac = codes(guide.stepsFor(usb, 'mac'));
    expect(mac[0]).toBe('brew install restic');
    expect(mac).toContain("restic -r '/Volumes/BACKUP1/kiboto' restore latest --tag kiboto --target ~/Restored");
    const linux = codes(guide.stepsFor(usb, 'linux'));
    expect(linux[0]).toBe('sudo apt install restic');
    expect(linux).toContain('restic -r "/media/$USER/BACKUP1/kiboto" snapshots --tag kiboto');
    // the key is never in a command: restic asks for it
    for (const c of [...win, ...mac, ...linux]) expect(c).not.toMatch(/RESTIC_PASSWORD/);
  });

  it('adds rclone and its settings for a cloud copy, and the sign-in for a backup server', () => {
    const cloud = { ...usb, location: 'rclone:b2:bucket/kiboto' };
    const steps = guide.stepsFor(cloud, 'windows');
    expect(steps[0].code).toContain('Rclone.Rclone');
    expect(steps[1].code).toBe('$env:RCLONE_CONFIG = "$HOME\\Downloads\\rclone.conf"');
    expect(guide.stepsFor(cloud, 'mac')[0].code).toBe('brew install restic rclone');
    expect(guide.stepsFor(cloud, 'linux')[1].code).toBe('export RCLONE_CONFIG=~/Downloads/rclone.conf');
    const rest = { ...usb, location: 'rest:http://192.0.2.10:8000/sam/', rest_user: 'sam', has_rest_password: true };
    const signIn = guide.stepsFor(rest, 'linux')[1];
    expect(signIn.code).toBe("export RESTIC_REST_USERNAME='sam'\nexport RESTIC_REST_PASSWORD='<…>'");
    expect(guide.stepsFor(rest, 'windows')[1].code).toContain("$env:RESTIC_REST_USERNAME = 'sam'");
    expect(guide.stepsFor({ ...usb, location: 'rest:http://192.0.2.10:8000/x/' }, 'mac')[1].code).toBe('');
    expect(guide.stepsFor({ ...usb, location: '/mnt/user/copies' }, 'mac')[1].text).toContain('own disks');
    expect(guide.stepsFor({ ...usb, location: '/mnt/remotes/den/c' }, 'mac')[1].text).toContain('network folder');
    expect(guide.stepsFor({ ...usb, paths: [] }, 'mac').some((s) => s.code.includes('--include'))).toBe(false);
  });

  it('says where the key is, in the warning colour while the kit was never saved', () => {
    expect(guide.keyWhere(usb)).toContain('recovery kit you saved on');
    expect(guide.keyWhere({ ...usb, kit_saved_at: null })).toContain('only in this Kiboto');
    document.body.innerHTML = `<dialog open>${guide.guideHtml({ ...usb, kit_saved_at: null }, 'mac')}</dialog>`;
    expect(document.querySelector('.bkg-key.is-warn')).toBeTruthy();
  });

  it('opens the guide, switches computers, and passes axe-core', async () => {
    const onKit = vi.fn();
    const dlg = guide.openBackupGuide(usb, { onKit, os: 'windows' });
    expect(dlg.textContent).toContain('Open “USB at home” without Kiboto');
    expect(dlg.querySelector('[data-bkg-os="windows"]').getAttribute('aria-pressed')).toBe('true');
    expect(dlg.textContent).toContain('winget install');
    dlg.querySelector('[data-bkg-os="linux"]').click();
    expect(dlg.querySelector('[data-bkg-os="linux"]').getAttribute('aria-pressed')).toBe('true');
    expect(dlg.textContent).toContain('sudo apt install restic');
    expect(dlg.textContent).not.toContain('winget');
    dlg.querySelector('[data-bkg="kit"]').click();
    expect(onKit).toHaveBeenCalled();
    const tick = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-bkg-key]'));
    expect(/** @type {HTMLElement} */ (dlg.querySelector('[data-bkg-key-warn]')).hidden).toBe(true);
    tick.checked = true;
    tick.dispatchEvent(new Event('change', { bubbles: true }));
    expect(/** @type {HTMLElement} */ (dlg.querySelector('[data-bkg-key-warn]')).hidden).toBe(false);
    expect((await axe.run(dlg)).violations).toEqual([]);
    dlg.querySelector('[data-bkg="close"]').click();
    expect(dlg.open).toBe(false);
  });

  it('prints the sheet without the key unless it is ticked, and reads the key only then', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ key: KEY });
    const dlg = guide.openBackupGuide(usb, { os: 'mac' });
    dlg.querySelector('[data-bkg="sheet"]').click();
    await vi.waitFor(() => expect(document.getElementById('bkg-print-frame')).toBeTruthy());
    const plain = document.getElementById('bkg-print-frame').getAttribute('srcdoc');
    expect(get).not.toHaveBeenCalled();
    expect(plain).not.toContain(KEY);
    expect(plain).toContain('The recovery key is not on this sheet.');
    expect(plain).toContain('Where I keep the recovery kit:');
    expect(plain).toContain('/mnt/disks/BACKUP1/kiboto');
    expect(plain).toContain('/mnt/user/Documents, /mnt/user/Photos');
    for (const s of ['Windows', 'Mac', 'Linux', 'winget install', 'brew install restic', 'sudo apt install restic'])
      expect(plain).toContain(s);

    const tick = /** @type {HTMLInputElement} */ (dlg.querySelector('[data-bkg-key]'));
    tick.checked = true;
    dlg.querySelector('[data-bkg="sheet"]').click();
    await vi.waitFor(() => expect(document.getElementById('bkg-print-frame')?.getAttribute('srcdoc')).toContain(KEY));
    expect(get).toHaveBeenCalledWith('/api/offsite/repos/usb/key');
    expect(document.querySelectorAll('#bkg-print-frame')).toHaveLength(1);
    expect(dlg.innerHTML).not.toContain(KEY);
    // closing the guide takes the page with the key away
    dlg.dispatchEvent(new Event('close'));
    expect(document.getElementById('bkg-print-frame')).toBeNull();
  });

  it('says so when the key can’t be read, and prints nothing', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('No such backup.'), { status: 404 }));
    const toast = await import('../toast.js');
    const shown = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    const dlg = guide.openBackupGuide(usb, { os: 'linux' });
    /** @type {HTMLInputElement} */ (dlg.querySelector('[data-bkg-key]')).checked = true;
    dlg.querySelector('[data-bkg="sheet"]').click();
    await vi.waitFor(() => expect(shown).toHaveBeenCalledWith('No such backup.', 'error'));
    expect(document.getElementById('bkg-print-frame')).toBeNull();
  });

  it('prints from the hidden frame once it has loaded', () => {
    const frame = guide.printSheet('<!DOCTYPE html><p>x</p>');
    const win = { print: vi.fn(), focus: vi.fn(), addEventListener: vi.fn() };
    Object.defineProperty(frame, 'contentWindow', { value: win });
    frame.dispatchEvent(new Event('load'));
    expect(win.print).toHaveBeenCalled();
    expect(win.addEventListener).toHaveBeenCalledWith('afterprint', expect.any(Function));
    win.addEventListener.mock.calls[0][1]();
    expect(document.getElementById('bkg-print-frame')).toBeNull();
  });

  it('adds Open without Kiboto beside each set-up copy’s recovery kit, once', () => {
    document.body.innerHTML = `<div id="m">
      <div><button data-off="kit" data-id="usb">Recovery kit</button></div>
      <div><button data-off="kit" data-id="new">Recovery kit</button></div></div>`;
    const mount = document.getElementById('m');
    const onKit = vi.fn();
    const repos = [usb, { ...usb, id: 'new', initialized: false }];
    guide.addGuideButtons(mount, repos, onKit);
    guide.addGuideButtons(mount, repos, onKit);
    const btns = mount.querySelectorAll('[data-off-guide]');
    expect(btns).toHaveLength(1);
    expect(btns[0].textContent).toBe('Open without Kiboto');
    expect(btns[0].previousElementSibling?.getAttribute('data-off')).toBe('kit');
    /** @type {HTMLElement} */ (btns[0]).click();
    const dlg = document.getElementById('bkg-dialog');
    expect(dlg?.textContent).toContain('USB at home');
    dlg.querySelector('[data-bkg="kit"]').click();
    expect(onKit).toHaveBeenCalledWith(usb);
  });
});
