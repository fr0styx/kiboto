/**
 * Error codes in plain words (UX-14): every API error says what happened (the server's detail)
 * and what to do next, keyed by the error slug the server sends (backend/errors.py).
 */
import { getLanguage, t } from './i18n.js';
import { serverSaid } from './server-text.js';

const NEXT_STEP = {
  forbidden: () => t('err.next_forbidden', 'Ask the owner of this server if you need access.'),
  not_found: () => t('err.next_not_found', 'Refresh the page: it may have been moved or deleted.'),
  // most refusals with 409 are not about a name (busy, already running, a setting missing): only a name clash
  // asks for another name (OS10-UI-6)
  conflict: () => t('err.next_conflict', 'Refresh to see the current state, then try again.'),
  user_exists: () => t('err.next_name', 'Choose another name.'),
  payload_too_large: () =>
    t('err.next_too_large', 'Try a smaller file, or upload from Files, which sends large files in parts.'),
  rate_limited: () => t('err.next_rate_limited', 'Wait a minute, then try again.'),
  unavailable: () =>
    t('err.next_unavailable', 'That part of the server is starting or stopped. Try again in a moment.'),
  timeout: () =>
    t('err.next_timeout', 'The server may be busy. Try again; if it keeps happening, check that it is running.'),
  // OS9-UI-8: a full disk or quota is not "something went wrong on the server"
  over_quota: () =>
    t('err.next_over_quota', 'Delete files you no longer need, or ask an administrator for more space.'),
  disk_full: () => t('err.next_disk_full', 'Free some space, or ask an administrator to add a drive.'),
  insufficient_storage: () => t('err.next_disk_full', 'Free some space, or ask an administrator to add a drive.'),
  bad_gateway: () =>
    t('err.next_bad_gateway', 'Check the connection to the internet or to the other device, then try again.'),
};

/** The sentence to add after the server's message, or ''. */
export function nextStep(error, body = null) {
  if (error === 'internal_error') {
    const ref = body && body.reference ? String(body.reference) : '';
    return ref
      ? t(
          'err.next_internal_ref',
          'Try again. If it keeps happening, download a diagnostics bundle (Settings → About) and mention reference {ref}.',
          { ref }
        )
      : t('err.next_internal', 'Try again. If it keeps happening, download a diagnostics bundle (Settings → About).');
  }
  const fn = NEXT_STEP[error];
  return fn ? fn() : '';
}

// UX-22: what each error code means, in the person's language. The server's own sentence
// (English) goes under "Details". In English the server's sentence is shown as it is: it says
// more than the code does.
const MESSAGES = {
  calendar_person_only: () => t('err.calendar_person_only', 'Calendar is for people signed in with their own account.'),
  calendar_no_guests: () => t('err.calendar_no_guests', 'Guests have no calendar.'),
  calendar_bad_window: () => t('err.calendar_bad_window', 'Calendar reads at most 62 days at a time.'),
  calendar_bad_day: () => t('err.calendar_bad_day', 'That is not a day.'),
  calendar_phones_off: () =>
    t('calx.phones_off', 'Phones don’t sync here yet. An administrator turns it on under Household.'),
  calendar_profile_where: () =>
    t(
      'err.calendar_profile_where',
      'Open Kiboto at its https:// address at home or through Tailscale, then get the set-up file.'
    ),
  calendar_not_office: () =>
    t(
      'calx.office_link',
      'First add its family calendar under My calendars › Add a link… (in the office suite: Calendar › Share › Copy subscription link).'
    ),
  calendar_office_unread: () =>
    t(
      'err.calendar_office_unread',
      'The office suite’s family calendar could not be read just now. Nothing was copied.'
    ),
  calendar_phones_full: () =>
    t('err.calendar_phones_full', 'At most 20 phone passwords each. Remove one you no longer use first.'),
  music_phones_full: () =>
    t('err.calendar_phones_full', 'At most 20 phone passwords each. Remove one you no longer use first.'),
  music_server_off: () =>
    t(
      'err.music_server_off',
      'Kiboto’s music server is off. An administrator turns it on in Video settings › Music on your phone.'
    ),
  music_not_for_you: () => t('err.music_not_for_you', 'Guests and helpers don’t use the music server.'),
  calendar_full: () =>
    t('err.calendar_full', 'At most 20,000 events and tasks each. Delete some you no longer need first.'),
  calendar_mail_cap: () =>
    t(
      'err.calendar_mail_cap',
      'You have sent a lot of invitations by e-mail today, so Kiboto holds further ones for a while to keep the household’s mail account from being blocked. Try again in an hour.'
    ),
  bad_request: () => t('err.bad_request', "The server couldn't use that request."),
  invalid_request: () => t('err.bad_request', "The server couldn't use that request."),
  unauthorized: () => t('err.unauthorized', "You're signed out. Sign in again."),
  session_required: () => t('err.session_required', 'Please sign in first.'),
  not_private: () => t('err.not_private', "That is not another person's private folder."),
  forbidden: () => t('err.forbidden', "You don't have permission to do that."),
  not_found: () => t('err.not_found', "That wasn't found."),
  method_not_allowed: () => t('err.bad_request', "The server couldn't use that request."),
  conflict: () => t('err.conflict', "That can't be done right now."),
  payload_too_large: () => t('err.payload_too_large', 'That is too large to send.'),
  // the household's link rules (Files' Settings, filesui-c)
  link_password_needed: () =>
    t('err.link_password_needed', 'Your household asks for a password on every link anyone makes.'),
  link_no_end_off: () => t('err.link_no_end_off', 'Links in your household always end. Choose when this one stops.'),
  share_link_admins: () => t('err.share_link_admins', 'Only administrators make links in this household.'),
  link_upload_over: () =>
    t('err.link_upload_over', "An upload link here takes at most the household's limit. Pick a smaller size."),
  // the household's largest single upload (filescv-c)
  file_too_large: () => t('err.file_too_large', 'This file is larger than the largest upload your household allows.'),
  unsupported_media_type: () => t('err.unsupported', "The server can't use that kind of file."),
  validation_error: () => t('err.validation_error', "Some of the values aren't valid."),
  rate_limited: () => t('err.rate_limited', 'Too many attempts.'),
  remote_not_confirmed: () =>
    t(
      'err.remote_not_confirmed',
      'The other machine could not be confirmed: it did not answer, or its identity (SSH host key) is not the one expected.'
    ),
  internal_error: () => t('err.internal_error', 'Something went wrong on the server.'),
  unavailable: () => t('err.unavailable', "That part of the server isn't available right now."),
  timeout: () => t('err.timeout', "The server didn't answer in time."),
  network: () => t('err.network', "The server couldn't be reached."),
  invalid_credentials: () => t('err.invalid_credentials', 'The name or password is wrong.'),
  weak_password: () => t('err.weak_password', 'That password is too weak.'),
  role_too_high: () => t('err.role_too_high', "You can't give someone more rights than you have."),
  invalid_mfa_code: () => t('err.invalid_mfa_code', 'That sign-in code is wrong or has expired.'),
  invalid_mfa_token: () => t('err.invalid_mfa_token', 'The sign-in step expired. Start again.'),
  csrf_blocked: () => t('err.csrf_blocked', 'The request was blocked for safety. Reload the page and try again.'),
  page_key_missing: () => t('err.page_key_missing', "This page's sign-in has run out. Sign in again."),
  account_disabled: () => t('err.account_disabled', 'This account is turned off.'),
  vm_start_failed: () => t('err.vm_start_failed', "The virtual machine didn't start."),
  user_exists: () => t('err.user_exists', 'Someone with that name already exists.'),
  password_change_required: () => t('err.password_change_required', 'Change your password before you continue.'),
  mfa_setup_required: () =>
    t('err.mfa_setup_required', 'Turn on two-step sign-in before you continue: your role requires it.'),
  idp_account: () => t('err.idp_account', 'This account signs in through your identity provider.'),
  disks_not_safe: () => t('err.disks_not_safe', "The disks aren't in a safe state for that."),
  confirmation_required: () => t('err.confirmation_required', 'Please confirm this first.'),
  bad_action: () => t('err.bad_action', "That action isn't available."),
  ai_search_off_for_role: () =>
    t(
      'err.ai_search_off_for_role',
      'AI search is turned off for your account. An administrator can turn it on in AI settings.'
    ),
  // NUX-1: causes that a status code alone would misstate
  wrong_password: () => t('err.wrong_password', 'That password is wrong.'),
  folder_busy: () => t('err.folder_busy', 'Something still has a file open in it. Close it and try again.'),
  already_running: () => t('err.already_running', 'That is already running.'),
  not_ready: () => t('err.not_ready', "That isn't ready yet."),
  gone: () => t('err.gone', 'That is no longer available.'),
  bad_gateway: () => t('err.bad_gateway', "Kiboto couldn't reach the service it needed."),
  insufficient_storage: () => t('err.insufficient_storage', "There isn't enough space for that."),
  over_quota: () => t('err.over_quota', 'That would go over your space.'),
  disk_full: () => t('err.disk_full', "The disk doesn't have room for that."),
  rights_not_changed: () => t('err.rights_not_changed', 'The rights of some items could not be changed.'),
  passkey_failed: () => t('err.passkey_failed', "The passkey didn't work. Try again, or sign in with your password."),
  // OS9-UI-18: every other slug the server sends without a sentence of its own
  outside_signin_hours: () => t('err.outside_signin_hours', "This account can't sign in at this time."),
  not_needed: () => t('err.not_needed', 'Your account password already opens the network shares.'),
  smb_unavailable: () =>
    t('err.smb_unavailable', "The file-sharing service didn't take the password. Try again later."),
  desktop_too_large: () => t('err.desktop_too_large', 'The desktop settings are too large to keep.'),
  unknown_role: () => t('err.unknown_role', 'There is no role of that name.'),
  no_recipient: () => t('err.no_recipient', 'Choose who gets the files.'),
  own_account: () => t('err.own_account', 'For your own account, use My account.'),
  nothing_chosen: () => t('err.nothing_chosen', 'Choose what to do first.'),
  bad_timezone: () => t('err.bad_timezone', "Kiboto doesn't know that time zone."),
  bad_signin_hours: () => t('err.bad_signin_hours', "Those sign-in hours can't be used."),
  person_session_required: () =>
    t('err.person_session_required', "Another person's password can only be changed while signed in to Kiboto."),
  not_video: () => t('err.not_video', 'Only a video can be watched together.'),
  watch_role: () => t('err.watch_role', "Kids and guests can't start Watch together."),
  // Videos' My list and family lists (OS10-UI-17b)
  list_bad_name: () => t('err.list_bad_name', 'A list needs a name, not too long.'),
  list_not_allowed: () => t('err.list_not_allowed', 'Only grown-ups in the household change family lists.'),
  list_too_many: () => t('err.list_too_many', 'There are already as many family lists as there can be.'),
  list_no_list: () => t('err.list_no_list', 'That list no longer exists.'),
  list_full: () => t('err.list_full', 'That list is full.'),
  offline_off: () => t('err.offline_off', 'Offline copies are turned off.'),
  offline_encrypted: () => t('err.offline_encrypted', 'Videos in an encrypted folder can’t be copied.'),
  push_taken: () =>
    t(
      'err.push_taken',
      "This browser already gets another person's alerts. They can turn them off for this device in My account first."
    ),
  control_not_shared: () => t('err.control_not_shared', 'Only the host pauses and seeks.'),
  busy_jobs: () => t('err.busy_jobs', 'Something is still running that this would cut off.'),
  dlna_folder: () => t('err.dlna_folder', "That folder can't be shared with TVs."),
  firewall_not_loaded: () => t('err.firewall_not_loaded', "The firewall rules couldn't be loaded."),
  vm_failed: () => t('err.vm_failed', "The virtual machine couldn't do that."),
  vm_start_refused: () => t('err.vm_start_refused', "The virtual machine can't start yet."),
  vm_settings_changed: () =>
    t('err.vm_settings_changed', "This machine's devices, shares or disks changed since its settings were opened."),
  vm_force_off_failed: () =>
    t('err.vm_force_off_failed', 'The virtual machine is still running. Try again in a moment.'),
  vm_restart_failed: () => t('err.vm_restart_failed', "The virtual machine didn't restart. Try again in a moment."),
  vm_plan_gone: () => t('err.vm_plan_gone', 'That backup plan is gone. Choose another one.'),
  vm_household_refused: () => t('err.vm_household_refused', "That setting can't be saved like this."),
  vm_place_not_offered: () => t('err.vm_place_not_offered', 'Pick a place on a pool.'),
  vm_move_refused: () => t('err.vm_move_refused', 'A machine can’t move there now. Open the list again to see why.'),
  vm_free_refused: () => t('err.vm_free_refused', 'Its disk can’t be made smaller now.'),
  vm_kept_copy_stays: () =>
    t('err.vm_kept_copy_stays', 'The kept copy stays until the machine has started from its smaller disk.'),
  vm_old_copies_kept: () =>
    t('err.vm_old_copies_kept', 'The old copies stay until the machine has started from its new place.'),
  vm_disk_format: () =>
    t('err.vm_disk_format', "The virtual machine's disk isn't in the format its settings say, so it wasn't started."),
  faces_off: () => t('err.faces_off', 'People in photos is off on this NAS.'),
  raw_develop_off: () => t('err.raw_develop_off', 'Developing RAW photos is off on this NAS.'),
  not_raw: () => t('err.not_raw', 'Only a RAW photo can be adjusted here.'),
  faces_guest: () => t('err.faces_guest', "Kids and guests can't name or hide people."),
  person_not_found: () => t('err.person_not_found', 'This person is not in photos you can open.'),
  not_a_person: () => t('err.not_a_person', 'Passkeys belong to a person signed in to Kiboto.'),
  last_second_step: () =>
    t('err.last_second_step', 'Your role requires two-step sign-in: turn on the code first, or add another passkey.'),
  app_use_people_only: () => t('err.app_use_people_only', 'Only a person signed in to Kiboto has apps of their own.'),
  invalid_app_name: () => t('err.invalid_app_name', "That isn't an app name Kiboto can use."),
  invalid_job_id: () => t('err.invalid_job_id', "That task isn't known."),
  recovery_key: () => t('err.recovery_key', 'That is not the recovery key.'),
  restore_busy: () =>
    t(
      'err.restore_busy',
      'Another settings restore is under way or waits for the next start. Apply or discard it first.'
    ),
  recovery_key_needed: () =>
    t('err.recovery_key_needed', 'Type the recovery key of the machine these settings come from.'),
  boot_promote: () =>
    t('err.boot_promote', "The copy couldn't be made the main system. The next start uses the current system."),
  ssh_admin: () => t('err.ssh_admin', "SSH sign-in for the administrator can't be changed like that."),
  restored_settings: () => t('err.restored_settings', "The restored settings can't be used that way."),
  ask: () => t('err.ask', 'That needs an answer from you first.'),
  not_on_this_host: () =>
    t('err.not_on_this_host', "This is changed in the host system's own settings, not in Kiboto."),
  removed: () => t('err.removed', 'That has been removed from Kiboto.'),
  netbird_failed: () => t('err.netbird_failed', "NetBird couldn't be set up."),
  media_pool_os_only: () => t('err.media_pool_os_only', 'Media pools are available on Kiboto OS.'),
  media_pool_refused: () => t('err.media_pool_refused', "The media pool can't do that with these drives now."),
  media_pool_failed: () => t('err.media_pool_failed', "The machine couldn't finish that for the media pool."),
  turned_off: () => t('err.turned_off', 'That is turned off.'),
  busy: () => t('err.busy', 'That is busy right now. Try again when it has finished.'),
  unreachable: () => t('err.unreachable', "The service couldn't be reached."),
  no_lock: () => t('err.no_lock', "Only a person's own sign-in can be unlocked."),
  start_role_invalid: () => t('err.start_role_invalid', 'That is not a role.'),
  start_role_not_found: () => t('err.start_role_not_found', 'There is no role of that name.'),
  start_pins_invalid: () => t('err.start_pins_invalid', "Those pinned apps can't be saved."),
  desktop_failed: () => t('err.desktop_failed', "The desktop couldn't be opened."),
  admin_copy_refused: () => t('err.admin_copy_refused', "A copy of the administrator account can't be made like that."),
  not_an_image: () => t('err.not_an_image', 'This is not a disc image.'),
  use_my_account: () => t('err.use_my_account', 'Change your own name and e-mail address in My account.'),
  kid_email: () => t('err.kid_email', "A kid's e-mail address is changed by an adult."),
  bad_email: () => t('err.bad_email', "This doesn't look like an e-mail address."),
  email_taken: () => t('err.email_taken', 'Another person at home uses this address.'),
  bad_name: () => t('err.bad_name', 'Enter a name of 1 to 64 characters, without control characters.'),
  guest: () => t('err.guest', "A guest account can't change its profile."),
  not_a_picture: () => t('err.not_a_picture', "This file isn't a picture Kiboto can read."),
  too_many_pixels: () => t('err.too_many_pixels', 'This picture has too many pixels.'),
  too_large: () => t('err.too_large', 'This picture is too large (at most 20 MB).'),
  bad_crop: () => t('err.bad_crop', 'The part of the picture you chose lies outside it. Choose it again.'),
  no_access: () => t('err.no_access', "You can't open this photo."),
  bad_account: () => t('err.bad_account', 'This is not an account Kiboto knows.'),
  not_a_kid: () => t('err.not_a_kid', "Only a kid's picture can be removed here."),
  no_picture: () => t('err.no_picture', 'There is no picture to remove.'),
  unknown_preset: () => t('err.unknown_preset', 'There is no such ready-made picture.'),
  too_many_uploads: () =>
    t('err.too_many_uploads', "You have many uploads that haven't finished. Let them finish or cancel some."),
  too_much_staged: () =>
    t('err.too_much_staged', 'Your unfinished uploads already hold a lot of space. Let them finish or cancel some.'),
  bin_admin_only: () =>
    t(
      'err.bin_admin_only',
      'Only an administrator can delete items in the Recycle Bin for good. You can still restore them.'
    ),
  terms_not_accepted: () =>
    t(
      'err.terms_not_accepted',
      "HTTPS at home was not turned on: it needs a yes to the Let's Encrypt Subscriber Agreement first. Turn it on again and accept."
    ),
  chunk_checksum: () => t('err.chunk_checksum', 'A piece of the upload arrived damaged. Send it again.'),
  chunk_changed: () => t('err.chunk_changed', 'A piece of this upload changed after it arrived. Send it again.'),
  boot_bring_back: () => t('err.boot_bring_back', 'The folders could not be brought back. They are still in the copy.'),
  not_a_photo_folder: () => t('err.not_a_photo_folder', 'This folder is not one of the folders Photos reads.'),
  door_refused: () => t('err.door_refused', 'The root service did not take the change, so nothing changed. Try again.'),
  start_failed: () => t('err.start_failed', "Docker couldn't start the app."),
  wire_plan_changed: () => t('err.wire_plan_changed', 'What would be sent changed since you looked. Look at it again.'),
  wire_refused: () => t('err.wire_refused', "The other app didn't take the details, so nothing changed."),
  mountpoints_outside: () =>
    t(
      'err.mountpoints_outside',
      "Some of this pool's file systems would mount outside its folder. Agree to move them first."
    ),
  pool_locked: () => t('err.pool_locked', "A snapshot on this pool is locked, so the pool can't be erased yet."),
  pool_in_use: () => t('err.pool_in_use', 'Programs still have files open on this pool.'),
  pool_mount_failed: () =>
    t('err.pool_mount_failed', 'The pool was found but could not be mounted, so nothing was taken in.'),
  app_center_no_registry: () => t('err.app_no_registry', 'No sign-in is saved for that registry.'),
  app_center_bad_registry: () =>
    t(
      'err.app_bad_registry',
      "That sign-in can't be saved: check the registry address, the user name and the password."
    ),
  app_center_bad_setting: () => t('err.app_bad_setting', "That value can't be used for App Center."),
  app_center_admins_only: () => t('actv.admins_only', 'Only administrators can change this.'),
  app_center_bad_place: () => t('err.app_bad_place', "New apps can't keep their data there. Pick another pool."),
  app_center_bad_offered: () => t('err.app_bad_offered', "That shared folder can't be offered to new apps."),
  app_install_not_yours: () => t('aask.needs_admin', 'An administrator installs this app. Ask for it instead.'),
  app_install_needs_admin: () => t('aask.needs_admin', 'An administrator installs this app. Ask for it instead.'),
  app_install_there: () => t('aask.there', 'This app is installed already.'),
  invalid_app_id: () => t('err.app_bad_id', 'That is not an app of the catalog.'),
  invalid_request_id: () => t('err.app_bad_request_id', 'That request for an app was not found.'),
  app_request_installs: () =>
    t('err.app_request_installs', 'You can install apps yourself, so there is nothing to ask.'),
  app_request_people_only: () => t('err.app_request_people_only', 'Only a person signed in can ask for an app.'),
  app_request_open: () => t('aask.already', 'You asked for this app already.'),
  app_request_no_app: () => t('err.app_bad_id', 'That is not an app of the catalog.'),
  app_request_not_found: () => t('err.app_bad_request_id', 'That request for an app was not found.'),
  app_request_decided: () => t('err.app_request_decided', 'Someone answered this request already.'),
};

// The server's own words for a message shown in another language, for the toast's "Details"
const DETAILS = new Map();

/** Keeps the server's own words behind a translated message, for the toast's "Details". */
export function rememberDetails(message, detail) {
  if (!detail || message.includes(detail)) return;
  if (DETAILS.size >= 50) DETAILS.delete(DETAILS.keys().next().value);
  DETAILS.set(message, detail);
}

/** The server's wording behind an error message, when the message is a translation. */
export function detailsFor(message) {
  return DETAILS.get(String(message || '')) || '';
}

function byStatus(body) {
  const code = Number(body && body.code) || 0;
  if (code >= 500) return MESSAGES.internal_error();
  if (code >= 400) return t('err.request_failed', "The request couldn't be completed.");
  return '';
}

/** "What happened. What to do." */
export function explain(detail, error, body = null) {
  // whole messages the interface knows in every language
  if (error === 'ai_off_for_role')
    return t(
      'err.ai_off_for_role',
      'Kib is turned off for your account. An administrator can turn it on in AI settings.'
    );
  // a sentence the server described (text: {msg_key, params}) is shown in the reader's language
  const described = body && body.text && body.text.msg_key ? serverSaid(body, String(detail || '').trim()) : '';
  if (described) return described;
  const what = String(detail || '').trim();
  const step = nextStep(error, body);
  if (getLanguage() !== 'en') {
    const known = MESSAGES[error] ? MESSAGES[error]() : byStatus(body);
    if (known) {
      const message = step ? `${known.replace(/[.!]?$/, '.')} ${step}` : known;
      rememberDetails(message, what);
      return message;
    }
  }
  if (!step || what.includes(step)) return what;
  return what ? `${what.replace(/[.!]?$/, '.')} ${step}` : step;
}
