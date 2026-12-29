# Kiboto design language

Read this before you change anything people see: a window, a settings page, a dialog, a phone
layout, the desktop, or the words on them. It is written for people and for AI agents alike.

The approved look of every redesigned app is drawn on **boards**, one picture per screen, in
[`docs/design/boards/`](design/boards/) (index at the end of this file). A change to a screen
that has a board should end with that screen looking like its board. Only the data may differ.

## 1. What Kiboto should feel like

Kiboto is a home NAS that a family uses. It should feel calm, plain and trustworthy, like a
well-made appliance, not like a server console or a generic dashboard template.

- **Plain words first.** Say what is going on and what the person can do, in a short sentence:
  "Two drives need a look: the SSD in Bay 4 is wearing faster than usual." Not a status code,
  not a heading with no sentence under it.
- **One main action per view.** It is the only primary (filled) button. Everything else is
  secondary or quiet.
- **Show the real thing when it helps.** Drive Health draws the NAS's own front with its bays;
  the Front panel shows the real screen's picture. A drawing beats a grid of identical cards.
- **Avoid the generic look.** No grids of identical icon cards, no small uppercase "eyebrow"
  label above every heading, no stock robot or chat-bubble icons, no near-black page lit by one
  accent colour.
- **Colour has a job.** The brand colour is for small interactive things and selection, never
  for large areas. Green, amber and red only mean healthy, needs a look and act now.
- **Mark an edge once.** A surface is set apart by a tone step, a line or a shadow, not all
  three at full strength.

## 2. Identity

| | |
|---|---|
| Name | Kiboto (always this spelling; the mascot face is called Kib) |
| Logo | The "front panel" mark: two stacked teal modules, a display with two lit eyes over a drive tray with one amber status light; lowercase `kiboto` wordmark with an amber dot on the i |
| Kib | The face on the display: a dark display tile with lit eyes and four expressions. Kib is never drawn as a chat bubble or a robot. In the app it is the `#i-kib` icon |
| Palette | "Lagoon": teal primary (about `#0a7a70` in light, `#33cdb8` in dark), amber accent (`#f2a93b` / `#f6b44c`), blue-green neutrals |
| Brand fonts | M PLUS Rounded 1c (display), Atkinson Hyperlegible Next (text), Atkinson Hyperlegible Mono (numbers and data) |

The boards and kiboto.net use the brand fonts. **The app itself uses the system font stack**
(`--font-sans`, `--font-mono` in `frontend/src/styles/00-tokens.css`) because a NAS must work
offline and the first load has a size budget. Match the boards' sizes, weights and spacing;
do not add web fonts to the app.

## 3. Colour, themes and tokens

Never write a colour literal in new CSS or JS. Tests count them and the count only goes down.

- **Themes are generated.** Nine colour palettes and thirteen optional collections, each with dark, light and true-black looks and a tint slider, are written by
  `scripts/themes.py` from `scripts/theme_palettes.json` into `frontend/src/styles/themes/`.
  Do not edit those files by hand.
- **Collections** preserve the approved desktop and phone layouts. Each combines a palette, a
  window and dock finish, Clear artwork for built-in apps, and an original 3840 × 2400 wallpaper.
  Keep thumbnails in the picker. The selected picture follows the existing per-person path.
  Leave the logo, third-party artwork and status colours intact. Respect custom wallpaper,
  dimming, blur, contrast, reduced transparency, Solid mode and scheduled colour modes.
- **Use the `--kb-*` tokens** from `frontend/src/styles/50-components.css` for text, status,
  lines, glazes and shades. They work in every theme and mode. The full list is in
  [`UI_PRIMITIVES.md`](UI_PRIMITIVES.md).
- **Light mode is built from roles.** `--role-n0` … `--role-n11` (neutrals tinted to the theme's
  hue, lightest first), `--role-primary` with `-hover`, `-pressed`, `-text`, `-strong`, `-soft`,
  `-selected`, the status roles (`--role-success`, `-warning`, `-danger`, `-info`, each with
  `-text` and `-soft`), `--role-border` and `--role-focus`. Content sits on the lightest surface;
  frames and sidebars are one step darker.
- **`--lt-*` tokens exist only in light mode.** Always give a fallback:
  `var(--lt-b-xxxxxx, <the dark value>)`, or the element is invisible in dark themes.
- `python scripts/light_theme.py convert` turns a colour you had to write into its token. A new
  `--lt-*` token needs `light_theme.py palette` and `themes.py write` run again, with the
  regenerated files in the same commit.
- **Shadows** use `--kb-elev-1` (cards) to `--kb-elev-4` (menus). Never a raw black shadow:
  light mode tints and softens them.
- **Contrast:** body text at least 4.5:1, large text and control edges at least 3:1, in every
  theme and in light and dark. Accent colours keep their hue and change lightness per mode to
  reach that.

## 4. Space, shape and type

| Token | Value | Use |
|---|---|---|
| `--kb-space-1` … `--kb-space-6` | 4, 8, 12, 16, 24, 32 px | Gaps and padding; no other values |
| `--kb-radius`, `--kb-radius-sm` | 8, 6 px | Cards and controls; windows and sheets are rounder |
| `--kb-fs-xs` / `-sm` | 13 px | Small print, the grey line under a name |
| `--kb-fs` | 14 px | Body text |
| `--kb-fs-title` | 16 px | Card and row titles |
| `--kb-fs-lg` / `-heading` / `-display` | 18 / 20 / 24 px | Page and window headings |
| `--kb-btn-h`, `--kb-btn-h-sm` | 32, 28 px | Button heights (phones: 44 px targets) |

Numbers that change (temperatures, sizes, speeds) use the monospaced font so they don't jump.

## 5. Windows, glass and surfaces

- **Every window follows Appearance's see-through setting.** A window root (`.os-window`) takes
  the shared glass: `rgba(var(--win-tint), var(--glass-opacity))` with `blur(var(--glass-blur))`.
  Never give one window a solid background with an ID selector and `!important`.
- Glass that carries text is mostly opaque: windows never go below 0.88. Never put accent-coloured
  text on glass.
- Glass is for the floating layer (top bar, dock, sidebars, menus, popovers), not for content.
- Every translucent surface has an opaque fallback: under "reduce transparency", "More contrast"
  (`prefers-contrast: more`) and where `backdrop-filter` is missing, windows turn solid
  (`frontend/src/styles/03-performance-a11y.css`).
- The front panel's own screen (`#screen`, `#mini-lcd-canvas`, `/dev/fb0`) has its own palette.
  Desktop themes must never reach it.

## 6. Components

Build markup with the primitives in [`UI_PRIMITIVES.md`](UI_PRIMITIVES.md) (`uiButton`,
`uiField`, `uiCard`, `uiPaneHeader`, the `.kb-datatable` list, `.kb-tag`, `.kb-state`) instead of
new one-off classes or inline styles.

- **Buttons:** `is-primary` for the one main action, `is-danger` for deleting and other
  destructive actions, `is-ghost` for quiet toolbar actions, plain for everything else.
- **Selected tabs and segments** show an inset border and an accent underline, in every mode.
- **Statuses** are a coloured dot or tag plus words ("Healthy", "Keep an eye on it",
  "Replace soon", "Asleep", "Can't read"). Never colour alone.
- **Sheets, not stacks of dialogs.** Details open in a side sheet on a desktop and full screen on
  a phone.
- **Empty and error states** say what is missing and what to do, in a sentence, with the one
  button that fixes it.
- **Destructive actions** name exactly what will happen and whether it can be undone; the riskiest
  ones (erasing, removing a pool) also ask for an administrator's password.

## 7. Phones

Phone boards are drawn at 390 × 844 (the desktop ones at 1280 × 820).

- Touch targets are at least 44 px.
- A row that scrolls sideways shows that it does: `watchSideScroll` in
  `frontend/src/side-scroll.js` sets `data-more` and the edge fades.
- A list opens its items as a new page, not as a side panel.
- Toolbars wrap or move into a menu; nothing runs past the right edge.
- Check German as well as English: its words are longer.

## 8. Words

- Short sentences in the person's terms: "drive", "shared folder", "app", not "zpool", "SMB share",
  "container" (expert names may follow in a "For experts" fold).
- Say what happened, why, and what to do next. Name the drive, folder or app.
- Five languages ship: English, German, French, Spanish and Chinese. German speaks to people as
  "Sie", French as "vous", Spanish as "tú", Chinese as 你. Every new string goes into all five.
- Before adding locale keys, check that the key prefix isn't already used in
  `frontend/src/locales/en.js`.

## 9. Behaviour the design must respect

- **Nothing wakes a sleeping drive.** Show its last reading and the time it was taken, marked
  "Asleep". Never read sizes, thumbnails or health from a drive that is asleep.
- **New features start off.** Turning one on never changes what existing people see until they
  choose it.
- **Never draw a button the server will refuse.** Gate each action by the same permission the
  route checks, so kids, guests and helpers only see what they can do.
- **Kiboto never restarts the machine by itself**, with one exception a person chooses: the restart an
  update needs, at 03:00, planned for one night or switched on for every time (Kiboto OS, off by
  default). It is announced in the bell and can be called off.

## 10. Size budgets and checks

- The first page load has a budget (`npm run budget`), and so does English boot text. New app code
  goes in that app's lazy chunk, not the first load.
- `frontend/scripts/css-budget.json` counts `!important`, hard-coded colours and inline styles per
  file; new style sheets start at zero.
- `python scripts/ui_ratchets.py` reports any file that gained inline styles or unstyled buttons.

## 11. Checking a screen against its board

1. Run the app with realistic sample data (sample people: Sam, Alex, Jo; the cache pool "Den").
2. Open the screen at the board's size: 1280 × 820 for a desktop board, 390 × 844 with touch for
   a phone board.
3. Put your screenshot beside the board picture and list every difference. Fix everything except
   the data, or write down why a difference stays.
4. Check light and dark, and German.

If no board exists for the screen you are changing, follow the nearest board of the same kind
(a settings page, a list with a details sheet, a phone page) and these rules.

## 12. Boards

The boards are rendered from the design canvas, where they are drawn and approved. Each picture
is at the size it was drawn. Names in them are sample people; addresses are example addresses.

<!-- boards-index:start -->
### Desktop

| Board | Size |
|---|---|
| [Videos: Home](design/boards/Main.webp) | desktop 1280 × 820 |

### Videos

| Board | Size |
|---|---|
| [Videos: Settings](design/boards/VideosSettings.webp) | desktop 1280 × 820 |
| [Videos: a show's page](design/boards/VideosShow.webp) | desktop 1280 × 820 |
| [Videos on a phone](design/boards/VideosPhone.webp) | phone 390 × 844 |

### Photos

| Board | Size |
|---|---|
| [Photos: Albums](design/boards/PhotosAlbums.webp) | desktop 1280 × 820 |
| [Photos: Library](design/boards/Photos.webp) | desktop 1280 × 820 |
| [Photos: Map](design/boards/PhotosMap.webp) | desktop 1280 × 820 |
| [Photos: Settings](design/boards/PhotosSettings.webp) | desktop 1280 × 820 |
| [Photos: viewer with info](design/boards/PhotosViewer.webp) | desktop 1280 × 820 |
| [Photos Settings on a phone](design/boards/PhotosSettingsPhone.webp) | phone 390 × 844 |
| [Photos on a phone](design/boards/PhotosPhone.webp) | phone 390 × 844 |

### App Center

| Board | Size |
|---|---|
| [App Center: Add your own app](design/boards/AppsAddOwn.webp) | desktop 1280 × 820 |
| [App Center: Discover](design/boards/AppsDiscover.webp) | desktop 1280 × 820 |
| [App Center: Installed](design/boards/AppsInstalled.webp) | desktop 1280 × 820 |
| [App Center: Logs, Terminal, Compose](design/boards/AppsInspector.webp) | desktop 1280 × 820 |
| [App Center: Settings](design/boards/AppsSettings.webp) | desktop 1280 × 820 |
| [App Center: an app's page](design/boards/AppsDetail.webp) | desktop 1280 × 820 |
| [App Center on a phone](design/boards/AppsPhone.webp) | phone 390 × 844 |
| [App Center on a phone: Logs](design/boards/AppsInspectorPhone.webp) | phone 390 × 844 |

### Virtual machines

| Board | Size |
|---|---|
| [Virtual Machines: Backups of all machines](design/boards/VMBackupsAll.webp) | desktop 1280 × 820 |
| [Virtual Machines: Disc images](design/boards/VMDiscs.webp) | desktop 1280 × 820 |
| [Virtual Machines: Library](design/boards/VMLibrary.webp) | desktop 1280 × 820 |
| [Virtual Machines: New machine](design/boards/VMCreate.webp) | desktop 1280 × 820 |
| [Virtual Machines: Other ways in](design/boards/VMConnect.webp) | desktop 1280 × 820 |
| [Virtual Machines: Settings](design/boards/VMSettings.webp) | desktop 1280 × 820 |
| [Virtual Machines: a machine's page](design/boards/VMDetail.webp) | desktop 1280 × 820 |
| [Disc images on a phone](design/boards/VMDiscsPhone.webp) | phone 390 × 844 |
| [Virtual Machines on a phone](design/boards/VMPhone.webp) | phone 390 × 844 |

### Files

| Board | Size |
|---|---|
| [File Explorer: Home](design/boards/FilesHome.webp) | desktop 1280 × 820 |
| [File Explorer: Settings](design/boards/FilesSettings.webp) | desktop 1280 × 820 |
| [File Explorer: a folder with a selection](design/boards/FilesFolder.webp) | desktop 1280 × 820 |
| [File Explorer: sharing and conflicts](design/boards/FilesShare.webp) | desktop 1280 × 820 |
| [Files: Bring photos home](design/boards/FilesImport.webp) | desktop 1280 × 820 |
| [Files: Shared by me](design/boards/FilesShared.webp) | desktop 1280 × 820 |
| [Files: the Bin](design/boards/FilesBin.webp) | desktop 1280 × 820 |
| [File Explorer on a phone](design/boards/FilesPhone.webp) | phone 390 × 844 |

### Settings

| Board | Size |
|---|---|
| [Settings: About and name](design/boards/SettingsSystem.webp) | desktop 1280 × 820 |
| [Settings: Apps and search](design/boards/SettingsApps.webp) | desktop 1280 × 820 |
| [Settings: Away from home](design/boards/SettingsAway.webp) | desktop 1280 × 820 |
| [Settings: Diagnostics](design/boards/SettingsTools.webp) | desktop 1280 × 820 |
| [Settings: Look](design/boards/SettingsLook.webp) | desktop 1280 × 820 |
| [Settings: a section page (Storage)](design/boards/SettingsPage.webp) | desktop 1280 × 820 |
| [Settings: overview](design/boards/SettingsHome.webp) | desktop 1280 × 820 |
| [Settings: the new organization (decide here)](design/boards/SettingsMap.webp) | desktop 1280 × 820 |
| [Settings Look on a phone](design/boards/SettingsPagePhone2.webp) | phone 390 × 844 |
| [Settings on a phone](design/boards/SettingsPhone.webp) | phone 390 × 844 |
| [Settings on a phone: a page](design/boards/SettingsPhonePage.webp) | phone 390 × 844 |

### Activity

| Board | Size |
|---|---|
| [Activity: Household (admins)](design/boards/ActivityHousehold.webp) | desktop 1280 × 820 |
| [Activity: My activity](design/boards/ActivityMine.webp) | desktop 1280 × 820 |
| [Activity: Settings](design/boards/ActivitySettings.webp) | desktop 1280 × 820 |
| [Activity on a phone](design/boards/ActivityPhone.webp) | phone 390 × 844 |

### Drive Health

| Board | Size |
|---|---|
| [Drive health: Compare all drives](design/boards/DrivesCompare.webp) | desktop 1280 × 820 |
| [Drive health: Full new-drive check](design/boards/DriveBurnIn.webp) | desktop 1280 × 820 |
| [Drive health: Settings](design/boards/DriveSettings.webp) | desktop 1280 × 820 |
| [Drive health: drawn NAS front](design/boards/DrivesFront.webp) | desktop 1280 × 820 |
| [Drive health: one drive](design/boards/DriveDetail.webp) | desktop 1280 × 820 |
| [Drive health: overview](design/boards/DrivesHome.webp) | desktop 1280 × 820 |
| [Drive health: replacing a drive](design/boards/DriveReplace.webp) | desktop 1280 × 820 |
| [Drive health on a phone](design/boards/DrivesPhone.webp) | phone 390 × 844 |
| [Drive health on a phone: drawn front](design/boards/DrivesFrontPhone.webp) | phone 390 × 844 |

### Kib

| Board | Size |
|---|---|
| [Kib Settings: For experts](design/boards/KibExperts.webp) | desktop 1280 × 820 |
| [Kib: Find photos and files](design/boards/KibFind.webp) | desktop 1280 × 820 |
| [Kib: Settings](design/boards/KibSettings.webp) | desktop 1280 × 820 |
| [Kib: chat with sources](design/boards/KibChat.webp) | desktop 1280 × 820 |
| [Kib on a phone](design/boards/KibPhone.webp) | phone 390 × 844 |

### Calendar

| Board | Size |
|---|---|
| [Calendar: Settings and phones](design/boards/CalendarSettings.webp) | desktop 1280 × 820 |
| [Calendar: an event](design/boards/CalendarEvent.webp) | desktop 1280 × 820 |
| [Calendar: week](design/boards/CalendarWeek.webp) | desktop 1280 × 820 |
| [Calendar on a phone](design/boards/CalendarPhone.webp) | phone 390 × 844 |

### Notification Center

| Board | Size |
|---|---|
| [Notification Center: Settings](design/boards/NotifSettings.webp) | desktop 1280 × 820 |
| [Notification Center: the panel](design/boards/NotifCenter.webp) | desktop 1280 × 820 |
| [Notifications on a phone](design/boards/NotifPhone.webp) | phone 390 × 844 |

### Jobs

| Board | Size |
|---|---|
| [Jobs: now, waiting and coming up](design/boards/Jobs.webp) | desktop 1280 × 820 |
| [Jobs on a phone](design/boards/JobsPhone.webp) | phone 390 × 844 |

### Front panel

| Board | Size |
|---|---|
| [Front screen: preview, pages and brightness](design/boards/FrontScreen.webp) | desktop 1280 × 820 |
<!-- boards-index:end -->
