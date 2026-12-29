/**
 * "Find a setting", one app setting at a time (setcv-f, the SettingsApps board): each app's own settings
 * by name, with the way there ("Apps › Videos › Settings › Household") and what it is set to now. A
 * result, and its value, are found only by someone who may open that part of the app's Settings: the
 * same rights the app checks before it draws the part. A value is read from what the app's page itself
 * reads for that person (their own preferences, or the same request the page makes, which the server
 * answers only for who may open it), once they search, and kept for a minute.
 * Opening a result opens the app at its Settings, then lights up the setting.
 */
import { t } from '../../i18n.js';
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { canOpen, hasScope } from '../../route-access.js';

const ADMIN = ['system:config'];
const ON = ['nas_name.btn_on', 'On'];
const OFF = ['nas_name.btn_off', 'Off'];
const SUBS = ['video.subtitles', 'Subtitles'];
const LOOKS = ['phs.looks', 'Looks'];
const DAYS = 'd'; // a number of days
const HOUR = 'h'; // an hour of the day, 0–23
const NUM = 'n'; // a number as it is
const PCT = '%';
const SECRET = 'k'; // a key or password: only whether one is saved

/**
 * The apps, each with: the place whose rights open it, rights its Settings need beyond that (Drive
 * Health's, for those who manage the drives or the alerts), roles it is never for, its name, the rights
 * its Household part needs, and what its page reads (a value's source `g<n>:` is the n-th of them).
 * @type {Record<string, {route: string, need?: string[], out?: string[], name: [string, string], house: string[], houseOut?: string[], gets: string[], one?: boolean}>}
 */
export const APPS = {
  videos: {
    route: 'videos',
    name: ['vapp.title', 'Cinema'],
    house: ADMIN,
    gets: ['/api/videos/online', '/api/videos/gpu'],
  },
  photos: {
    route: 'photos',
    name: ['photos.title', 'Photos'],
    house: ADMIN,
    gets: ['/api/photos/settings', '/api/photos/faces'],
  },
  calendar: {
    route: '',
    out: ['guest'], // guests have no calendar (backend/api/calendar_app.py)
    name: ['mgmt.sidebar_calendar', 'Calendar'],
    house: ADMIN,
    gets: ['/api/calendar/prefs', '/api/calendar/phones'],
  },
  containers: {
    route: 'apps',
    name: ['dock.containers', 'Apps'],
    house: ['containers:manage', 'containers:admin'], // apps-settings.js canManageApps
    gets: ['/api/docker/app-center/settings'],
  },
  'drive-health': {
    route: 'drives',
    need: ['storage:admin', 'system:config'], // its Settings open only for them (drive-health.js)
    name: ['dh.title', 'Drive Health'],
    house: ['storage:admin', 'system:config'],
    gets: ['/api/drives/strictness', '/api/notifications/config', '/api/drives/ssd-limits'],
  },
  activity: {
    route: '',
    name: ['actapp.title', 'History'],
    house: ['audit:read', 'activity:files'], // activity-app.js maySeeActivity, not for kids
    houseOut: ['kid'],
    gets: ['/api/activity/options'],
  },
  fm: {
    route: 'files',
    name: ['dock.file_manager', 'Files'],
    house: ['shares:manage', 'storage:admin'], // /api/fs/settings can_change
    gets: ['/api/fs/settings'],
  },
  notif: {
    route: '',
    name: ['notifc.title', 'Notifications'],
    house: ADMIN,
    gets: ['/api/notifications/config', '/api/notifications/alerts'],
  },
  kib: {
    route: '',
    name: ['kibw.title', 'Kib'],
    house: ['ai:manage'],
    gets: ['/api/ai/config'],
  },
  vm: {
    route: 'vms',
    name: ['mgmt.sidebar_vms', 'Machines'],
    house: [], // one page, every card for whoever opens the window
    gets: ['/api/vms/household'],
    one: true,
  },
};

/**
 * The settings: [app, part (me | house, or alerts: Notifications' own part for administrators), name key, English, the control's selector in the app, where its
 * value is (`p:` the person's preferences, `g<n>:` the n-th of the app's reads; `|x` the value when
 * none is saved), how it is shown (b0/b1 a switch off/on by default, a map of values, d h n % k, or a
 * fixed [key, English]), more words (or a list of them and of [key, English]), rights beyond the part's, the card's name where the setting's own
 * is short].
 * @type {any[][]}
 */
export const APP_SETS = [
  // Videos (videos-settings.js)
  ...[
    [
      'subSize',
      'vsg.size',
      'Size',
      {
        s: ['player.size_s', 'Small'],
        m: ['player.size_m', 'Medium'],
        l: ['player.size_l', 'Large'],
        xl: ['player.size_xl', 'Extra large'],
      },
      'm',
    ],
    [
      'subBg',
      'vsg.background',
      'Background',
      { shadow: ['player.bg_shadow', 'Shadow'], box: ['player.bg_box', 'Dark box'], none: ['player.bg_none', 'None'] },
      'shadow',
    ],
    [
      'subPos',
      'player.position',
      'Position',
      {
        bottom: ['player.pos_bottom', 'Bottom'],
        raised: ['player.pos_raised', 'Higher'],
        top: ['player.pos_top', 'Top'],
      },
      'bottom',
    ],
  ].map(([pref, key, en, show, dflt]) => [
    'videos',
    'me',
    key,
    en,
    `select[data-vset-pref="${pref}"]`,
    `p:player.${pref}|${dflt}`,
    show,
    'subtitles, captions',
    undefined,
    SUBS,
  ]),
  [
    'videos',
    'me',
    'vsg.quality',
    'Quality when converting',
    'select[data-vset-pref="quality"]',
    'p:player.quality|auto',
    {
      auto: ['player.q_auto', 'Automatic'],
      original: ['player.q_original', 'Original'],
      1080: '1080p',
      720: '720p',
      phone: ['player.q_phone', 'Phone (small)'],
    },
  ],
  [
    'videos',
    'me',
    'player.surround',
    'Keep surround sound (5.1)',
    'input[data-vset-pref="surround"]',
    'p:player.surround',
    'b0',
    'audio',
  ],
  [
    'videos',
    'me',
    'vsg.night',
    'Night mode: clearer voices',
    'input[data-vset-pref="night"]',
    'p:player.night',
    'b0',
    'audio, dialogue',
  ],
  [
    'videos',
    'me',
    'vsg.autoskip',
    'Skip intros by themselves',
    'input[data-vset-pref="autoSkip"]',
    'p:player.autoSkip',
    'b0',
  ],
  [
    'videos',
    'me',
    'vsg.all_audio',
    'All audio tracks in one stream',
    'input[data-vset-pref="allAudio"]',
    'p:player.allAudio',
    'b0',
    'sound track, language',
  ],
  [
    'videos',
    'me',
    'vshow.hide_spoilers',
    'Hide spoilers',
    'input[data-vset-view="spoilers"]',
    'p:videos.spoilers',
    'b0',
  ],
  [
    'videos',
    'house',
    'vonl.tmdb_field',
    'TMDb API key',
    '[data-vonl="tmdb:key"], [data-vonl-remove="tmdb:key"]',
    'g0:tmdb.key_set',
    SECRET,
    'posters, tmdb',
  ],
  [
    'videos',
    'house',
    'vonl.fetch',
    'Fetch details in the background',
    'input[data-vonl-switch="tmdb:fetch"]',
    'g0:tmdb.fetch',
    'b0',
    'posters, tmdb',
  ],
  [
    'videos',
    'house',
    'vsg.tvmaze',
    'Episode names from TVmaze',
    'input[data-vonl-switch="tmdb:tvmaze"]',
    'g0:tmdb.tvmaze',
    'b0',
  ],
  [
    'videos',
    'house',
    'vsg.country',
    'Age ratings from',
    'select[data-vonl-country]',
    'g0:tmdb.country',
    {
      US: ['vonl.c_us', 'United States'],
      GB: ['vonl.c_gb', 'United Kingdom'],
      DE: ['vonl.c_de', 'Germany'],
      FR: ['vonl.c_fr', 'France'],
      ES: ['vonl.c_es', 'Spain'],
    },
  ],
  [
    'videos',
    'house',
    'vonl.subs_field',
    'OpenSubtitles API key',
    '[data-vonl="opensubtitles:key"], [data-vonl-remove="opensubtitles:key"]',
    'g0:opensubtitles.key_set',
    SECRET,
    'subtitles, captions',
  ],
  [
    'videos',
    'house',
    'vgpu.use',
    'Use the graphics chip',
    'input[data-vgpu-on]',
    'g1:on',
    'b0',
    'gpu, transcode, converting',
  ],
  // Photos (photos-app/settings.js)
  [
    'photos',
    'me',
    'phs.start',
    'Photos opens on',
    'select[data-pref="start"]',
    'g0:me.start|timeline',
    { timeline: ['phb.library', 'Library'], folders: ['phs.folders', 'Folders'] },
  ],
  [
    'photos',
    'me',
    'phs.order',
    'Order',
    'select[data-pref="order"]',
    'g0:me.order|newest',
    { newest: ['phs.newest', 'Newest first'], oldest: ['phs.oldest', 'Oldest first'] },
    'sort',
    undefined,
    LOOKS,
  ],
  [
    'photos',
    'me',
    'phs.group',
    'Group photos by',
    'select[data-pref="group"]',
    'g0:me.group|day',
    { day: ['phs.day', 'Day'], month: ['phs.month', 'Month'], year: ['phs.year', 'Year'] },
  ],
  ['photos', 'me', 'photos.square', 'Square tiles', 'input[data-pref="square"]', 'g0:me.square', 'b0'],
  ['photos', 'me', 'phs.show_people', 'Show People', 'input[data-pref="people"]', 'g0:me.people', 'b1', 'faces'],
  ['photos', 'me', 'phb.show_memories', 'Show Memories', 'input[data-pref="memories"]', 'g0:me.memories', 'b1'],
  ['photos', 'me', 'phs.on_this_day', 'Show On this day', 'input[data-pref="on_this_day"]', 'g0:me.on_this_day', 'b1'],
  [
    'photos',
    'me',
    'phs.year_albums',
    'Show an album for each year',
    'input[data-pref="year_albums"]',
    'g0:me.year_albums',
    'b0',
  ],
  ['photos', 'me', 'phs.show_map', 'Show the map', 'input[data-pref="map"]', 'g0:me.map', 'b1', 'places, gps'],
  [
    'photos',
    'me',
    'phs.my_uploads',
    'Show the photos I send from my phone',
    'input[data-pref="my_uploads"]',
    'g0:me.my_uploads',
    'b1',
  ],
  [
    'photos',
    'me',
    'phs.link_days',
    'A new album link ends after',
    'select[data-pref="link_days"]',
    'g0:me.link_days|30',
    { 7: ['phs.days7', '7 days'], 30: ['phs.days30', '30 days'], 0: ['phs.never', 'Never (needs a password)'] },
    'sharing',
  ],
  [
    'photos',
    'me',
    'phs.link_password',
    'Ask for a password for new links',
    'input[data-pref="link_password"]',
    'g0:me.link_password',
    'b0',
    'sharing',
  ],
  [
    'photos',
    'house',
    'phs.raw',
    'Also read RAW files from other cameras (through the preview inside them)',
    'input[data-house="raw"]',
    'g0:household.raw',
    'b0',
    'cr2, nef, arw, dng',
  ],
  [
    'photos',
    'house',
    'phs.jxl',
    'Also read JPEG XL photos',
    'input[data-house="jxl"]',
    'g0:household.jxl',
    'b0',
    'jxl',
  ],
  [
    'photos',
    'house',
    'phs.auto_add',
    'Add Phone uploads folders and import destinations to Photos by themselves',
    'input[data-house="auto_add"]',
    'g0:household.auto_add',
    'b1',
  ],
  [
    'photos',
    'house',
    'phset.faces',
    'Find faces in photos',
    'input[data-faces="on"]',
    'g1:enabled',
    'b0',
    'face recognition, people',
  ],
  [
    'photos',
    'house',
    'phs.immich',
    'Show each person’s own Immich photos in Photos’ search',
    'input[data-house="immich"]',
    'g0:household.immich',
    'b0',
    'immich',
  ],
  // Calendar (calendar-app/cal-settings.js)
  [
    'calendar',
    'me',
    'calx.week_starts',
    'Week starts on',
    'button[data-calx-pref="week_start"][aria-pressed="true"]',
    'g0:prefs.week_start|mon',
    { mon: ['calx.monday', 'Monday'], sun: ['calx.sunday', 'Sunday'] },
  ],
  [
    'calendar',
    'me',
    'calx.day_starts',
    'Day starts at',
    'select[data-calx-prefsel="day_start"]',
    'g0:prefs.day_start|08:00',
    NUM,
  ],
  [
    'calendar',
    'me',
    'calx.holidays',
    'Public holidays',
    'select[data-calx-prefsel="holidays"]',
    'g0:prefs.holidays|auto',
    { auto: ['calx.hol_auto', 'From my time zone'], off: ['calx.hol_off', 'Not shown'] },
  ],
  [
    'calendar',
    'me',
    'calx.week_numbers',
    'Week numbers',
    'button[data-calx-pref="week_numbers"]',
    'g0:prefs.week_numbers',
    'b1',
  ],
  [
    'calendar',
    'me',
    'calx.notify_me',
    'Also notify me from Kiboto',
    'button[data-calx-pref="notify_kiboto"]',
    'g0:prefs.notify_kiboto',
    'b1',
    'reminders',
  ],
  [
    'calendar',
    'house',
    'calx.let_phones',
    'Let phones sync calendars',
    'button[data-calx-phone="switch"]',
    'g1:on',
    'b0',
    'caldav, iphone, android',
  ],
  [
    'calendar',
    'house',
    'calx.let_contacts',
    'Let phones sync contacts',
    'button[data-calx-phone="contacts"]',
    'g1:contacts',
    'b0',
    'carddav, iphone, android, thunderbird',
  ],
  // App Center (apps-settings.js)
  ['containers', 'me', 'apps.show_details', 'Show Docker details', '#aps-set-details', 'p:apps_details', 'b0'],
  [
    'containers',
    'me',
    'apset.view',
    'Show my apps as',
    '#aps-set-view',
    'p:apps_view|table',
    { table: ['apv.view_table', 'List'], cards: ['apv.view_cards', 'Cards'] },
  ],
  [
    'containers',
    'house',
    'mgmt.docker_filter_updates',
    'Updates',
    'input[name="aps-set-policy"]:checked',
    'g0:default_policy|notify',
    {
      notify: ['apset.pol_notify', 'Tell me only'],
      auto: ['apset.pol_auto', 'Install them by themselves'],
      off: ['apset.pol_off', "Don't look for them"],
    },
    'automatic updates',
  ],
  [
    'containers',
    'house',
    'apset.hour',
    'Look for new versions at',
    '#aps-set-hour',
    'g0:check_hour',
    { '': ['apset.hour_any', 'Every 24 hours'], _: HOUR },
    'updates',
  ],
  [
    'containers',
    'house',
    'acv.backup_first',
    'Back up its data first',
    '#aps-set-upd .aps-set-kv',
    'g0:',
    ['acv.always', 'Always'],
    'updates, backup',
  ],
  [
    'containers',
    'house',
    'acv.keep_old',
    'Keep the old version',
    '#aps-set-keep',
    'g0:keep_days|7',
    { 1: ['acv.keep_1', '1 day'], 7: ['acv.keep_7', '7 days'], 30: ['acv.keep_30', '30 days'] },
    'rollback, updates',
  ],
  [
    'containers',
    'house',
    'acv.tidy',
    'Tidy up when removing an app',
    '#aps-set-tidy',
    'g0:tidy_on_remove',
    'b0',
    'clean up',
    ADMIN,
  ],
  [
    'containers',
    'house',
    'acv.unused',
    'Unused images',
    '#aps-set-cleanup',
    'g0:image_cleanup|off',
    {
      off: ['acv.clean_off', 'When I ask'],
      daily: ['acv.clean_daily', 'Every day, 04:00'],
      weekly: ['acv.clean_weekly', 'Sundays, 04:00'],
    },
    'clean up, prune',
    ADMIN,
  ],
  [
    'containers',
    'house',
    'acv.install_apps',
    'Install apps',
    '#aps-set-install',
    'g0:install_by|admins',
    { admins: ['acv.install_who', 'Administrators and app managers'], adults: ['fmcfg.who_adults', 'Adults'] },
    'who may install',
  ],
  ['containers', 'house', 'acv.may_ask', 'Others may ask for an app', '#aps-set-may-ask', 'g0:others_may_ask', 'b0'],
  [
    'containers',
    'house',
    'acv.new_open',
    'A new app opens for',
    '#aps-set-new-open',
    'g0:new_open|admins',
    { admins: ['appaccess.who_admins', 'Only administrators'], everyone: ['apset.who_all', 'Everyone'] },
  ],
  [
    'containers',
    'house',
    'acv.new_reach',
    'New apps can be reached from',
    '#aps-set-new-reach',
    'g0:new_reach|home',
    { home: ['appaccess.home', 'Home only'], private: ['appaccess.private', 'Your private network'] },
    '',
    ADMIN,
  ],
  [
    'containers',
    'house',
    'acv.sign_in_front',
    'Kiboto sign-in in front',
    '#aps-set-sign-in',
    'g0:new_sign_in',
    'b0',
    'login, proxy',
    ADMIN,
  ],
  // Drive Health (drive-health-settings.js)
  [
    'drive-health',
    'me',
    'dhh.st_unit',
    'Temperatures in',
    'input[name="dh-unit"]:checked',
    'p:drives.unit|c',
    { c: '°C', f: '°F' },
    'celsius, fahrenheit',
  ],
  ['drive-health', 'me', 'dhh.st_tech', 'Open technical details', '#dh-set-tech', 'p:drives.technical', 'b0', 'smart'],
  [
    'drive-health',
    'house',
    'dhk.title',
    'How strict Drive Health is',
    'input[name="dh-strict"]:checked',
    'g0:mode|home',
    { home: ['dhk.home', 'Home'], careful: ['dhk.careful', 'Careful'] },
    '',
    ['storage:admin'],
  ],
  [
    'drive-health',
    'house',
    'dhh.st_all',
    'All drive alerts',
    '[data-dh-set="notify_on_smart"]',
    'g1:notify_on_smart',
    'b0',
    'smart, notifications',
    ADMIN,
  ],
  [
    'drive-health',
    'house',
    'alerts.drive_digest',
    'Send a drive report on the 1st of each month',
    '[data-dh-set="drive_digest"]',
    'g1:drive_digest',
    'b0',
    'report',
    ADMIN,
  ],
  [
    'drive-health',
    'house',
    'dhh.st_ssd_life',
    'Warn when life left is at',
    '#dh-set-life',
    'g2:life_warn_pct',
    PCT,
    'ssd, wear',
  ],
  // Activity (activity-settings.js)
  [
    'activity',
    'me',
    'actv.times_as',
    'Show times as',
    '.actset-me input[name="times"]:checked',
    'p:activity.times|friendly',
    { friendly: ['actv.friendly', 'Friendly'], exact: ['actv.times_exact', 'Exact'] },
  ],
  [
    'activity',
    'house',
    'actv.rec_system',
    'System events in the list',
    '.actset-rec input[name="show_system"]',
    'g0:show_system',
    'b0',
  ],
  [
    'activity',
    'house',
    'actv.ask_pw',
    'Ask for my password first',
    '.actset-who input[name="ask_password"]',
    'g0:ask_password',
    'b0',
  ],
  [
    'activity',
    'house',
    'actv.keep_signins',
    'Sign-ins and changes',
    'select[name="signins"]',
    'g0:retention.signins',
    {
      90: ['actv.keep_90', '90 days'],
      365: ['actv.keep_365', '1 year'],
      730: ['actv.keep_730', '2 years'],
      0: ['actv.keep_0', 'Until deleted'],
    },
    'retention, history',
    undefined,
    ['actv.keep_for', 'Keep history for'],
  ],
  // Files (fm-settings.js)
  [
    'fm',
    'me',
    'fmcfg.start',
    'Start in',
    '[data-ctl="start"]',
    'p:files.start|home',
    { last: ['fmcfg.last', 'Where I left off'], home: ['fmcfg.home', 'Home'] },
  ],
  ['fm', 'me', 'fmcfg.tabs', 'Reopen my tabs', 'input[data-cfg="reopen_tabs"]', 'p:files.reopen_tabs', 'b1'],
  [
    'fm',
    'me',
    'fmcfg.photo_grid',
    'Photo folders open as a grid',
    'input[data-cfg="photo_grid"]',
    'p:files.photo_grid',
    'b1',
  ],
  ['fm', 'me', 'fmcfg.hidden', 'Show hidden files', 'input[data-cfg="hidden"]', 'p:files.hidden', 'b0', 'dotfiles'],
  [
    'fm',
    'me',
    'fmcfg.endings',
    'Show name endings',
    'input[data-cfg="endings"]',
    'p:files.endings',
    'b1',
    'extensions',
  ],
  [
    'fm',
    'me',
    'fmcfg.ask_bin',
    'Ask before moving to Trash',
    'input[data-cfg="ask_bin"]',
    'p:files.ask_bin',
    'b0',
    'delete, recycle bin',
  ],
  [
    'fm',
    'me',
    'fmcfg.warn_ending',
    'Warn before changing a name ending',
    'input[data-cfg="warn_ending"]',
    'p:files.warn_ending',
    'b1',
    'extensions',
  ],
  [
    'fm',
    'me',
    'fmcfg.clash',
    'When a name is taken',
    '[data-ctl="conflict"]',
    'p:files.conflict|ask',
    {
      ask: ['fmcfg.clash_ask', 'Ask me'],
      keep_both: ['fmcfg.clash_both', 'Keep both'],
      skip: ['fmcfg.clash_skip', 'Skip'],
    },
    'conflict, overwrite',
  ],
  [
    'fm',
    'me',
    'fmcfg.drag_other',
    'Dragging to another drive',
    '[data-ctl="drag_other"]',
    'p:files.drag_other|copy',
    { copy: ['fmcfg.drag_copies', 'Copies'], move: ['fmcfg.drag_moves', 'Moves'], ask: ['fmcfg.clash_ask', 'Ask me'] },
  ],
  [
    'fm',
    'house',
    'fmcfg.keep',
    'Keep deleted items',
    '[data-ctl="bin.keep_days"]',
    'g0:bin.keep_days',
    DAYS,
    'recycle bin, trash',
  ],
  [
    'fm',
    'house',
    'fmcfg.who_links',
    'Who may make links',
    '[data-ctl="links.who"]',
    'g0:links.who',
    {
      admins: ['fmcfg.who_admins', 'Administrators'],
      adults: ['fmcfg.who_adults', 'Adults'],
      everyone: ['fmcfg.who_all', 'Everyone who can open the folder'],
    },
    'sharing',
  ],
  [
    'fm',
    'house',
    'fmcfg.link_days',
    'New links stop after',
    '[data-ctl="links.default_days"]',
    'g0:links.default_days',
    DAYS,
    'sharing, expiry',
  ],
  [
    'fm',
    'house',
    'fmcfg.no_end',
    'Allow links with no end',
    'input[data-cfg="links.allow_no_end"]',
    'g0:links.allow_no_end',
    'b0',
    'sharing',
  ],
  [
    'fm',
    'house',
    'fmcfg.always_pw2',
    'Always ask for a password',
    'input[data-cfg="links.always_password"]',
    'g0:links.always_password',
    'b0',
    'sharing, links',
  ],
  [
    'fm',
    'house',
    'fmcfg.unfinished',
    'Keep unfinished uploads',
    '[data-ctl="uploads.unfinished_days"]',
    'g0:uploads.unfinished_days',
    DAYS,
  ],
  // Notifications (notif-center/settings.js)
  [
    'notif',
    'me',
    'notifc.quiet_title',
    'Quiet hours',
    'button[data-ncs="quiet-on"]',
    'p:notif.quiet.on',
    'b0',
    'do not disturb',
  ],
  [
    'notif',
    'me',
    'alerts.language',
    'Write alerts in',
    'select[data-ncs="lang"]',
    'p:notif.lang|',
    { '': ['notifc.my_language', 'My language'] },
  ],
  ['notif', 'house', 'mgmt.notif_master_label', 'Send alerts', '#notif-master-enabled', 'g0:enabled', 'b0'],
  [
    'notif',
    'house',
    'alerts.weekly_report',
    'Send a weekly health report on Sunday mornings',
    '#notif-weekly-report',
    'g0:weekly_report',
    'b1',
    'report',
  ],
  [
    'notif',
    'alerts',
    'nalt.kiboto',
    'Kiboto’s alerts',
    '#nal-h',
    'g1:alerts.length',
    NUM,
    [
      'cpu, temperature, silence, turn off',
      ['nalt.a_cpu_temp', 'The processor gets too hot'],
      ['nalt.a_drive_temp', 'A drive gets too hot'],
      ['nalt.a_fan_stop', 'A fan stops'],
      ['nalt.a_app_trouble', 'An app stops or keeps restarting'],
      ['nalt.a_backup_ok', 'A backup finished'],
      ['nalt.a_backup_failed', 'A backup failed'],
      ['nalt.a_pool_full', 'A pool is filling up'],
      ['nalt.a_docker_down', 'Docker stops answering'],
      ['nalt.a_copy_failed', 'A card copy failed'],
      ['nalt.a_copy_ok', 'A card copy finished'],
      ['nalt.a_app_updates', 'New versions of apps'],
      ['nalt.a_memory', 'Memory is nearly full'],
      ['nalt.a_cpu_load', 'The processor is busy'],
      ['nalt.a_fan_slow', 'A fan turns slowly'],
    ],
  ],
  [
    'notif',
    'alerts',
    'nalt.own',
    'My own alerts',
    '#nal-own-h',
    'g1:own.length',
    NUM,
    'custom, trigger, rule, level, new alert',
  ],
  [
    'notif',
    'house',
    'mw.cpu_temp_threshold_c',
    'Processor: alert at (°C)',
    '#notif-input-cpu-temp',
    'g0:cpu_temp_threshold|80',
    NUM,
    'cpu, temperature',
  ],
  // Kib (kib-settings.js)
  ['kib', 'me', 'kibs2.own', 'Kib reads my own files', '#kibs-own', 'p:kib.own_files', 'b1', 'ai'],
  ['kib', 'me', 'kibs2.web', 'Web on in new chats', '#kibs-web', 'p:kib.web_new_chats', 'b0', 'ai, internet'],
  ['kib', 'me', 'kibs2.sources', 'Show sources under answers', '#kibs-sources', 'p:kib.sources', 'b1', 'ai'],
  ['kib', 'me', 'kibs2.buddy', 'Kib’s little helper', '#kibs-buddy', 'p:kib.buddy', 'b1', 'ai, desktop'],
  ['kib', 'me', 'kibs2.start', 'Ask Kib from Start search', '#kibs-start', 'p:kib.start_search', 'b1', 'ai'],
  [
    'kib',
    'house',
    'kibs2.vision',
    'Describe photos, read their text',
    '#kibs-vision',
    'g0:vision_captions|auto',
    { off: OFF, _: ON },
    'ai, ocr, captions',
  ],
  // Virtual Machines (vm/settings-page.js)
  [
    'vm',
    'house',
    'vmhs.memory',
    'Memory this Kiboto keeps',
    'input[name="vmset-memory"]:checked',
    'g0:settings.memory|auto',
    { auto: ['vmhs.mem_auto', 'Automatic'], fixed: ['vmhs.mem_fixed', 'A fixed amount'] },
    'ram',
  ],
  [
    'vm',
    'house',
    'vmset.network',
    'Network for new machines',
    'input[name="vmset-network"]:checked',
    'g0:settings.network|private',
    { private: ['vmhs.net_private', 'Private'], home: ['vmhs.net_home', 'On my home network'] },
    'bridge, nat',
  ],
  [
    'vm',
    'house',
    'vmhs.down',
    'When this Kiboto shuts down',
    'input[name="vmset-shutdown_mode"]:checked',
    'g0:settings.shutdown_mode|shutdown',
    { shutdown: ['vmhs.down_shut', 'Shut the machines down'], save: ['vmhs.down_save', 'Save them as they are'] },
  ],
  [
    'vm',
    'house',
    'vmhs.start_off',
    'Don’t start any machines',
    'input[data-house="start_none"]',
    'g0:settings.start_none',
    'b0',
    'autostart',
  ],
  [
    'vm',
    'house',
    'vmhs.who_make',
    'Make new machines',
    'select[data-house="makers"]',
    'g0:settings.makers|admins',
    { admins: ['apset.who_admins', 'Administrators'], adults: ['calx.adults', 'Adults'] },
  ],
  [
    'vm',
    'house',
    'vmhs.clip',
    'Copy and paste',
    'input[data-house="clipboard"]',
    'g0:settings.clipboard',
    'b0',
    'clipboard',
  ],
  [
    'vm',
    'house',
    'vmhs.snaps',
    'Automatic snapshots',
    'input[data-house="auto_snapshots"]',
    'g0:settings.auto_snapshots',
    'b0',
  ],
];

/** The rights a setting needs, each list one of whose rights is enough. */
export function needOf(app, part, extra) {
  const a = APPS[app];
  return [a.need, part === 'me' ? null : a.house, extra].filter((n) => n && n.length);
}

/** Whether this person may find a setting (and see its value): known, the app's place, its part. */
export function mayFindSet(item, user) {
  if (!user || !item.set) return false; // nobody is known yet: nothing of an app's own is offered
  const role = String(user.role_id || '');
  const a = APPS[item.set.app];
  if (a.out?.includes(role) || (item.set.part !== 'me' && a.houseOut?.includes(role))) return false;
  if (a.route && !canOpen(a.route, user)) return false;
  return item.need.every((any) => any.some((s) => hasScope(user.scopes, s)));
}

/**
 * The settings as entries of "Find a setting" (settings-index.js SettingsEntry, kind 'a').
 * @param {boolean} english
 */
export function appSetEntries(english) {
  const words = (s) =>
    Array.isArray(s)
      ? s.flatMap((w) => (Array.isArray(w) ? [t(w[0], w[1])] : words(w)))
      : String(s || '')
          .split(',')
          .map((w) => w.trim())
          .filter(Boolean);
  const apps = t('setx.apps', 'Apps');
  const settings = t('mgmt.title', 'Settings');
  return APP_SETS.map(([app, part, key, en, sel, src, show, more, need, card]) => {
    const a = APPS[app];
    const name = t(a.name[0], a.name[1]);
    const parts = {
      me: ['setb.for_me', 'For me'],
      house: ['setb.household', 'Household'],
      alerts: ['notifc.alerts', 'Alerts'],
    };
    const partName = a.one ? '' : t(parts[part][0], parts[part][1]);
    return {
      id: `aset|${app}|${key}`,
      kind: /** @type {'a'} */ ('a'),
      key,
      name: t(key, en),
      alt: english ? undefined : en,
      keys: words(more), // not the app's name: "videos" finds the app's own entry, not each of its settings
      sub: card ? t(card[0], card[1]) : '', // the card's name, where the setting's own is short ("Size")
      path: [apps, name, settings, partName].filter(Boolean).join(' › '),
      section: '',
      pane: '',
      anchor: '',
      route: '',
      flags: 0,
      app: name,
      need: needOf(app, part, need),
      set: { app, part, sel, src, show },
    };
  });
}

const cache = new Map(); // a request's answer: {at, data}, for a minute
const TTL = 60000;
let cachedFor = '';

/** The person's own preferences (session.js fills them from /api/auth/me). */
const prefs = () => /** @type {any} */ (globalThis).kibotoUser?.preferences || {};

const dig = (obj, path) =>
  String(path || '')
    .split('.')
    .filter(Boolean)
    .reduce((o, k) => (o == null ? undefined : o[k]), obj);

/** Where a setting's value is: the preferences, or the n-th read of its app (url). */
function sourceOf(set) {
  const [where, dflt] = String(set.src).split('|');
  const m = /^g(\d):(.*)$/.exec(where);
  return {
    url: m ? APPS[set.app].gets[Number(m[1])] : '',
    path: m ? m[2] : where.replace(/^p:/, ''),
    dflt: dflt === undefined ? undefined : dflt,
  };
}

/** A value in words, as the app shows it. */
export function shown(show, value) {
  const word = (w) => (Array.isArray(w) ? t(w[0], w[1]) : String(w));
  if (Array.isArray(show)) return word(show); // the same for everyone ("Always")
  if (show === 'b0' || show === 'b1') {
    const on = value === undefined || value === null ? show === 'b1' : Boolean(value);
    return word(on ? ON : OFF);
  }
  if (value === undefined || value === null || value === '') {
    if (show && typeof show === 'object' && show['']) return word(show['']);
    return '';
  }
  if (show === SECRET) return value ? t('appaccess.saved', 'Saved') : t('apv.stk_unsaved', 'Not saved');
  if (show === DAYS) return t('fmcfg.days', '{n, plural, one {# day} other {# days}}', { n: Number(value) });
  if (show === HOUR || (show && show._ === HOUR && !show[String(value)]))
    return `${String(Number(value)).padStart(2, '0')}:00`;
  if (show === PCT) return `${value} %`;
  if (show && typeof show === 'object') {
    const w = show[String(value)] ?? show._;
    return w === undefined ? String(value) : word(w);
  }
  return String(value);
}

/** What a setting is set to now, in words; '' while its app's answer is not here (or never comes). */
export function setValue(item) {
  const set = item.set;
  if (!set) return '';
  if (Array.isArray(set.show)) return shown(set.show, null);
  const { url, path, dflt } = sourceOf(set);
  let value;
  if (url) {
    const got = cache.get(url);
    if (!got || !got.data) return '';
    value = dig(got.data, path);
  } else value = dig(prefs(), path);
  if ((value === undefined || value === null) && dflt !== undefined) value = dflt;
  return shown(set.show, value);
}

/**
 * Reads what the results' apps read (each once, for whoever may find them); resolves true when an
 * answer came that was not here before, so the list is drawn again with the values.
 * @param {any[]} items the results shown
 */
export async function loadSetValues(items, user = /** @type {any} */ (null)) {
  const who = String(user?.id ?? user?.username ?? '');
  if (who !== cachedFor) {
    cache.clear(); // another person: nothing of the last one's stays
    cachedFor = who;
  }
  const now = Date.now();
  const urls = new Set();
  for (const item of items) {
    if (!item.set || Array.isArray(item.set.show)) continue;
    const { url } = sourceOf(item.set);
    const got = url && cache.get(url);
    if (url && (!got || now - got.at > TTL)) urls.add(url);
  }
  if (!urls.size) return false;
  const answers = await Promise.all(
    [...urls].map((url) => {
      cache.set(url, { at: now, data: null }); // asked once, even when the answer is a no
      return api
        .get(url)
        .then((data) => {
          cache.set(url, { at: now, data });
          return true;
        })
        .catch(() => false);
    })
  );
  return answers.some(Boolean);
}

/** Opens an app's Settings, at the part that holds the setting where the app can. */
function openApp(app, part) {
  const house = part === 'house';
  if (app === 'calendar')
    return import('../calendar-app/calendar-app.js').then((m) => m.openCalendarApp({ view: 'settings' }));
  if (app === 'notif') return import('../notif-center/settings.js').then((m) => m.openNotifSettings(part));
  if (app === 'photos')
    return import('../photos-app/photos-app.js').then((m) => m.openPhotos({ settings: house ? 'household' : 'me' }));
  KibotoEventBus.emit('app:open', { id: app, view: 'settings' });
  return Promise.resolve();
}

/** Resolves with the first element that matches, once it is in the page and shown; null after `ms`. */
export function waitFor(sel, doc = document, ms = 8000) {
  const find = () => {
    const el = /** @type {HTMLElement | null} */ (doc.querySelector(sel));
    return el && !el.closest('[hidden]') ? el : null;
  };
  const now = find();
  if (now) return Promise.resolve(now);
  return new Promise((resolve) => {
    const obs = new MutationObserver(() => {
      const el = find();
      if (el) done(el);
    });
    const timer = setTimeout(() => done(find()), ms);
    function done(/** @type {HTMLElement | null} */ el) {
      obs.disconnect();
      clearTimeout(timer);
      resolve(el);
    }
    obs.observe(doc.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['hidden'] });
  });
}

/**
 * Opens a result: the app at its Settings (the part that holds it), then the setting lit up.
 * @param {any} item
 * @param {(el: Element) => Element | null} light settings-index.js highlight
 */
export async function openAppSet(item, light, doc = document) {
  const { app, part, sel } = item.set;
  await openApp(app, part).catch(() => {});
  const el = await waitFor(sel, doc);
  return el ? light(el) : null;
}
