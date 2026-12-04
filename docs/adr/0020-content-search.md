# ADR 0020: Searching the text inside files from File Explorer

- **Status:** Accepted, built (3 Dec 2026), as the owner decided: a visible "Names / Names and
  text inside" choice; everyone but guests (kids included), only files they may open; "index
  everyone's home folder" offered to administrators, off; administrators add folders from File
  Explorer; encrypted folders stay out and the results say so. Not yet tried on a real machine
- **Date:** 2026-12-03
- **Decides:** how File Explorer's search finds files by the words inside them, from what, for
  whom, and what it never does

## Context

File Explorer's search matches names (`GET /api/fs/search`, a bounded walk plus Kib's index
for sleeping disks, PERF-25). Kib already keeps a keyword index of the text of documents in the
folders it reads (`rag_chunks_fts`, SQLite FTS5 over `document_chunks`, with the same access
columns as `indexed_files`) and filters every search by who may read what
(`_build_rbac_clause`, then a per-file check without disk access). AI search in File Explorer
(the "AI" button) asks Kib's meaning-based search; it can be off per role and answers "similar"
files. People asked for the plain thing: "which file says 'boiler'?".

## Decision

### The choice in the search box

A small select at the end of File Explorer's search box: **Names** (as before) or **Names and
text inside**. It is a separate control from the search filters (type, date, size) so the two
can change apart; the browser remembers the last choice. Changing it runs the search in the box
again. Guests do not see it.

### The search

`GET /api/fs/search?match=content` (default `match=names`):

1. Files whose text holds every word are looked up in Kib's FTS index: each word as itself, its
   simple plural or as a prefix (the index's own safe query builder, joined with AND), below the
   folder searched (or every storage folder), ranked by BM25.
2. Kib's access filter is applied in the query, then the per-file check: a person finds only files
   they may open. Kids search too; a kid finds only their own home and the shares they may read.
   An administrator, who may open every file, finds every indexed file.
3. The name matches follow, as before, without the files already found by text.
4. Nothing is read from the disks for the text part: place, size and time come from the index,
   so a sleeping disk stays asleep.

Each text hit carries `found_by: "text"`, `snippet` (plain) and `snippet_parts`
(`[{text, hit}]`, the matched words marked). The row shows the snippet under the name with the
words highlighted; the text is escaped, never inserted as HTML.

The answer's `text_index` says `state` (`ready`, or `none` when there is no index or it can't
be read: names only, never an error), `covered` (the folder lies in a folder Kib reads and was
not told to forget), `encrypted_skipped` (an encrypted folder this person may open lies in the
search), `text_hits`, `index_all_homes` and `homes`.

Guests asking for `match=content` get 403 ("Guests can search names only"). Kib's per-role
switches for AI search do not apply: this is a word search, and kids are included.

### Encrypted folders stay out

The indexer never reads an open encrypted folder (NSEC-3), the query excludes
`/mnt/encrypted/...` again, and a folder there cannot be added. When the search covers an
encrypted folder the person may open, a bar above the results says "Encrypted folders are never
searched for text."

Cloud folders and other servers (ADR 0021) stay out the same way, so indexing never pulls files
over the internet or from another server: the indexer never reads one (`refused_root`, status
`remote`) nor walks into the folder of remotes from a folder above it (`left_out`), the index is
not asked about one, it cannot be added (400), and a search inside one finds names only and says
so (`text_index.remote`; `content-index` answers `remote: true` and offers no "Add").

### What the index covers, and who adds to it

The text comes from the folders Kib reads (its watched folders). When the searched folder is not
one of them, the bar says "Text inside files is searched in the folders Kib reads. This folder
isn't one of them." An administrator who manages Kib (`ai:manage`) sees **Add this folder** there,
and **Add to text search** in the right-click menu of such a folder (or of empty space, for the
folder shown). Both go through `POST /api/fs/content-index`, which applies the rules of Kib's
own folder settings (`content_search.change_folder`): a folder inside one Kib was told to forget
is refused, the same list as Kib's settings is changed, and a folder on a sleeping disk waits
until its disk is awake.

### "Index everyone's home folder" (off)

Home folders are read only when someone adds them. The administrator's option adds the folder
that holds every home to Kib's folders, and takes it off again. It is off until turned on, and is
offered in the right-click menu of that folder ("Index everyone's home folder" / "Stop indexing
everyone's home folder") and in the bar while searching inside it. Each person still finds only
their own home's files (Kib's `user_home` access tier); administrators find all of them, as they
may open them. Its state is read from Kib's folder list, so the two never disagree. Turning it
off stops further reading; what was read stays in Kib's index until "Forget" in Kib's settings
removes it (forgetting the homes folder would refuse adding one person's home later).

## API

- `GET /api/fs/search?...&match=content` → as before plus `match`, per text hit `found_by`,
  `snippet`, `snippet_parts`, and `text_index {state, covered, encrypted_skipped, remote, text_hits,
  index_all_homes, homes}`.
- `GET /api/fs/content-index?path=` → `{allowed, covered, encrypted, remote, can_add,
  index_all_homes, homes}`.
- `POST /api/fs/content-index {path}` (`ai:manage`) → `{status, queued, ...the state}`; 400 for an
  encrypted folder, a cloud folder or another server.
- `PUT /api/fs/content-index/settings {index_all_homes: bool}` (`ai:manage`) → the state.

## Consequences

- One index, one access filter: File Explorer's text search and Kib's answers can never disagree
  about who may see a file.
- Only files Kib has read are found by text; a new folder is found once Kib read it.
- Chinese, Japanese and Korean words are matched through Kib's main index only (its separate
  CJK index is not used here yet).

## Built

`backend/services/content_search.py` (the query, snippets, coverage, encrypted check),
`backend/api/files/search.py` (`match=content`), `backend/api/files/content_index.py` (coverage,
add, the homes option); `frontend/src/components/fm-content-search.js` (the choice, snippets, the
bar, the right-click rows) with hooks in `file-manager.js` (search address, row snippet, bar) and
`file-manager-helpers.js` (the right-click offer). Tests: `tests/test_fe3_content_search.py`,
`frontend/src/__tests__/fe3_content_search.test.js`.
