# ADR 0020: Searching inside files from the File Explorer

- **Status:** Proposed (File Explorer phase 3, design only; nothing here is built)
- **Date:** 2026-12-03
- **Decides:** how the File Explorer finds "the PDF about the car insurance" by what is inside,
  which index answers, who sees which results, and what it does with sleeping disks and
  encrypted folders

## Problem

The File Explorer's search box finds names. `GET /api/fs/search` (`api/files/search.py`) walks
the folder with `os.scandir` (at most 10,000 entries), answers for a sleeping disk only from the
names the AI index knows, and keeps the result for a minute. Phase 2 adds paging, type, date and
size filters and "here / everywhere" (the File Explorer contract).

Searching *inside* files already exists, half hidden:

- Kib's index (`services/rag_schema.py`, `rag_index.db` in the data folder, normally on the SSD)
  holds every indexed file (`indexed_files`) and its text in chunks (`document_chunks`) with an
  FTS5 keyword index over it (`rag_chunks_fts`, `porter unicode61 remove_diacritics 2`), a
  character-pair index for Chinese, Japanese and Korean (`services/rag_cjk.py`), exact codes and
  quoted phrases (`services/rag_exact.py`), and vectors.
- It reads PDF, Word, Excel, PowerPoint, OpenDocument, e-books, e-mail, RTF, text and code
  (`services/rag_documents.py`, `services/rag_office.py`), and the text in photos and scanned PDFs
  when a vision model is installed (`docs/RAG.md`).
- Every chunk carries `visibility_tier`, `owner_username`, `share_name` and `allowed_users_csv`.
  `RagSearchMixin._build_rbac_clause` (`services/rag_engine_search.py`) filters in SQL (fails closed
  without a person), and `path_access.indexed_path_checker` checks each file again without touching
  a disk (`share_access.file_level`).
- Only folders under **AI → Watched folders** are read; a new install watches nothing
  (`rag_engine.py`, "empty means Kib reads nothing"). Open encrypted folders are never indexed
  (`rag_engine_indexing.in_encrypted`, NSEC-3). Files on a sleeping disk wait until it wakes
  (`services/rag_standby.py`).
- The File Explorer reaches it today only when a query starts with `?` or `ai:`, or in its AI
  search mode (`components/file-manager.js`, `executeBackendSearch`), through `POST /api/media/search`.
  That route sits behind `ai_access.require_ai_search`, which is off by default for the roles
  `kid` and `guest` (`ai_access.OFF_BY_DEFAULT`).

So the gap is not an index. It is: content search is hard to find, it answers only for watched
folders without saying so, results show no line of the text, and it is tied to the AI switch even
when no AI model is involved.

## What others do

- **QNAP Qsirch:** a separate full-text search app; indexes contents of documents, mail and
  photos (OCR); results respect folder permissions; File Station links into it.
- **Synology Universal Search:** indexes chosen folders' contents (off by default per folder);
  File Station's search can use the index.
- **TrueNAS WebShare:** a web file manager that indexes names and contents for fast search.
- **Nextcloud:** full-text search through an add-on (Elasticsearch), heavy to run.
- **Windows and macOS:** indexed content search in the file manager's own search box.

All of them index chosen folders, filter results by the searcher's permissions, and show a line
of the text that matched.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. Read files at search time** | grep-like walk | No index | Reads every file: slow, wakes disks, PDFs and Office files need parsing |
| **B. A second index for the File Explorer** | A new FTS database | Separate from AI | Indexes everything twice, two sets of rules for sleep and access |
| **C. Kib's index, keyword side** | FTS5 + character pairs + exact codes over `document_chunks` | Already built, already access-filtered and sleep-safe, on the SSD, no model needed | Answers only for watched folders |
| **D. Kib's index, meaning side** | The vector search `/api/ai/search` does | Finds wording that differs | Needs an embedding model for good results; a different kind of answer (ranked by meaning) |

## Proposed design

**Option C in the File Explorer's search box, with D one click away**, and the index's coverage
said out loud.

### 1. One search box, two kinds

The search box gets a choice beside it: **Names** (today) and **Names and text inside**. The `?`
prefix keeps working. "Text inside" asks the same `/api/fs/search` with `match=content`; the server
answers names from the walk as today, and texts from the index's keyword side only (FTS5, the CJK
pairs, exact codes). No AI model runs. A link under the results, "Ask Kib about this", opens Kib with
the query and the folder for meaning-based search (option D, under the AI switches as now).

### 2. What a result shows

- The file (icon, name, folder, size, date), and one line of the text with the words marked:
  FTS5's `snippet()` on `chunk_text`, the page for PDFs (`document_chunks.page`), the line for text
  (`line_start`). Several chunks of one file make one result (its best one shown, "3 more places"
  expands).
- A badge "Asleep" when the file's disk sleeps (`indexed_files.backing_dev` passed to
  `rag_standby.is_backing_disk_in_standby`, one cached answer per disk; no path is resolved). Opening it follows the usual rule: the
  person is asked before a disk wakes.
- The marked text is escaped first, then marked (the snippet uses private-use characters as
  markers, replaced after escaping), so text inside a file can never become markup.

### 3. Coverage said out loud

Above the results: "Text is searched in: Documents, Paperwork, your home folder." When the folder
being searched is not indexed: "Text inside files here is not searched yet." An administrator sees
**Search text in this folder too**, which adds the folder to Watched folders (the existing
`POST /api/ai/folders`) and starts indexing under the sleep rules. Others see "Ask an administrator
to add this folder."

When an open encrypted folder is in scope: "Text inside encrypted folders is not searched." (They
stay out of the index on purpose: the index is not encrypted with them.)

### 4. Who sees which results

- SQL filter: `_build_rbac_clause` as today (a person's home, shares they may read, restricted
  shares they are listed on; an API token limited to folders only inside them).
- Then per file: `indexed_path_checker`, as the name search's index hits already do.
- Then the scope: `path_prefix` from "here", or the person's readable roots for "everywhere".
- Kids and guests: they get only what their own listing would show, because the same two checks
  run. Whether they get content search at all is a switch (open question 2).
- Results never reveal that a file exists where the person cannot list: no counts of hidden
  results, no "3 more results you can't see".

### 5. Keeping it fresh, never waking a disk

- Search reads `rag_index.db` only. It never opens the files to answer.
- Indexing stays as it is: watched folders, standby-safe learning, a changed file re-indexed when
  its disk is awake.
- With live folders (ADR 0019), a change event in a watched folder that a window shows queues that
  file for re-indexing (only on an awake disk; the event itself proves it is awake). Not a watch on
  every watched folder: the index's own rescans cover the rest.
- A result whose file has gone since: opening it says "This file was moved or deleted. It will
  leave the search results at the next index run," and the index forgets it (`/api/ai/index/forget`
  exists).

### Data

No new tables. The FTS5 index exists. One new setting in the AI config:
`content_search_roles` (the roles that may use keyword content search), defaulting to every role
except `guest` (see open question 2). The AI search switches stay as they are for option D.

### API sketch

- `GET /api/fs/search` gains `match=name|content` (default `name`). With `content`, each result
  may carry `text: {snippet, page, line, more}`, and the answer carries
  `coverage: {indexed: [paths shown to this person], here_indexed: bool, encrypted_skipped: bool}`.
  Phase 2's `offset`, `type`, `modified_after`, `size_min`, `size_max` and `scope` apply to both.
- A new `RagSearchMixin.keyword_search(query, path_prefix, principal, limit, offset, filters)`
  returns per-file hits with snippets; the route stays thin.
- Refusals: `content_search_off_for_role` (403) when the person's role is off.

### UI sketch

```
[ insurance car           ] (Names | Names and text inside)  [Here ▾] [Type ▾] [Date ▾]
Text is searched in: Documents, Paperwork, your home folder.
 📄 Car insurance 2026.pdf        Paperwork/Car        412 KB   3 Mar
    … the policy for the car runs out on 31 March; renewal … (page 2)   · 2 more places
 📄 Insurance letters.docx       Paperwork            38 KB    12 Jan
    … car insurance: new number from April …
Ask Kib about this →
```

Phones: the choice is a toggle under the search field; results are the phase 1 cards with the
text line under the name.

## Kiboto's rules

- **Sleeping disks:** search never reads files; indexing waits for awake disks; results on sleeping
  disks are marked and opening them asks first.
- **Per-person access:** SQL filter plus a per-file check, both without disk reads; tokens limited to
  folders stay limited.
- **Kids and guests:** same filters as their listings; a role switch decides whether they have
  content search.
- **Encrypted folders:** never indexed, and the results say so.
- **Phones out:** nothing; the keyword side needs no model, and Kib's meaning side keeps its own
  switches.

## Editions

Kiboto OS and Companion alike. The index is on the data folder (the SSD on both).

## Effort

**M** (keyword search with snippets and grouping M, route and coverage S, File Explorer choice,
result rows and phone cards M, role switch in AI settings S).

## Risks

- **Coverage surprises:** people expect everything to be searched. Mitigation: the coverage line,
  and the admin's one-click "Search text in this folder too".
- **Index size:** adding large document folders grows `rag_index.db`. Mitigation: the AI page
  already shows the index; the add button says how many files the folder has when it knows.
- **Snippet leaks:** a snippet comes from a chunk the person may read; the per-file check runs before
  a snippet is built, not after.
- **Ranking:** keyword-only results order by BM25 with a name boost; the eval set
  (`tests/rag_eval`) gains file-explorer style queries ("car insurance pdf") so changes are measured.

## What to test

1. Unit: snippet escaping (a file containing `<script>` shows as text), grouping per file, paging,
   the role switch, coverage for a person with one share.
2. Access: a kid searches "insurance" and gets only files in their home and the shares granted to
   them; a token limited to one folder gets results only there; a person removed from a restricted
   share stops getting its results without a re-index.
3. Encrypted folder in scope: no results from it, the note shown.
4. Sleep: a watched folder's disk asleep; search answers from the index, `hdparm -C` stays standby,
   results carry "Asleep".
5. CJK and exact codes: a Chinese phrase and an invoice number find their files (reuses the eval
   files).
6. Performance on the test machine with 50,000 indexed files: first page under 300 ms.

## Open questions for the owner

1. **Make "Names and text inside" a visible choice in the search box** (recommended), or keep the
   `?` prefix and the AI mode only?
2. **Who gets keyword content search:** every role except guests, kids included, with results limited
   to what each may open (recommended: no AI model is involved, and it is the same access as browsing),
   or tie it to the AI search switch, which is off for kids and guests today?
3. **Home folders in the index:** offer an "Index everyone's home folder" tick in Watched folders, each
   home searchable only by its owner and admins (recommended, off until ticked), or leave homes to be
   added one by one?
4. **Admins adding folders from the File Explorer** with "Search text in this folder too"
   (recommended), or only from the AI page?
