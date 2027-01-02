# Changelog

## Unreleased

### Changed
- **The little words of a title and of a question come from `cogno_homeo.vocabulary`**, which several packages read,
  and the package depends on `cogno-homeo>=0.1.3,<0.2`; `cogno-synapse` already brought it. The words are the same, and
  so is every answer, but for `ShadowLimits(ceiling_s=…)` with an integer no float can hold, which is refused.

### Security
- **`web_fetch` counts a page as it opens.** The limit of 2 MB holds while a page is being read. A page is asked for in
  gzip, and one in another coding is refused as `content_type`. A page under the limit reads as it did, and no answer a
  model reads changed.
- **A page that names a charset no page is written in is read as UTF-8**, as one that names an unknown charset is.

### Added
- **`cogno_cortex.documents.did_you_mean`** (extra `documents`): «Did you mean: A / B?» after a search of a
  company's documents that found nothing, and the reading of the answer. The name of a document says that it
  exists, so `readable_names` is the only source of names and asks the store as ONE asker (company, persona,
  role, room, seal), with a `withheld` of the host's for the documents whose name may not be offered; none of
  them has a default, and a rule that is absent or cannot be read gives no name. `offer_for_turn` decides for
  one turn: the sections the reading itself cut, or the headings close to what the person wrote that
  `consult_documents` was seen to open. An `Offer` is
  `offered`, `nothing_close`, `not_allowed` or `too_vague`; the last three show the asker the same nothing.
  Closeness is a `search_name` of the host; without one only an equal name counts, and `shared_words` (whole
  words after one fold of accents and case) is passed by name. At most 3 names, and names that fit alike go
  together or not at all.
- The question and what the models read are tables the host fills (`DidYouMeanWording`, `AnswerWording`), and
  what the person wrote is quoted only through a `guard`. `offer_record`, `pending_offer` and `carry_offer` keep
  the names for the next message of the same reader, inside an `OfferLife` and while each of them may still be
  told; `picked` says in code which one was chosen, by its name or by a message that is only its
  place in the list («2», «the 2nd»). An «I want» before an article or an option, and a please, may be around
  that place («quero a 2, por favor»), so over titles numbered «01/2023» and «02/2024» «sí, prefiero el 1» picks
  the first, as «sí, el 1» does. A number that a title prints is part of its name and a code is read whole,
  whatever the `search_name` drops: «level 1» is not «Level 12», and «yes, T4.18» is no yes to «T4.17 - Knots».
  What two names could mean picks neither: «knots» over «Knots-2» and «Knots for sailors». «2 years» is not the
  «2nd year», and in «quero saber do primeiro» the ordinal is not the word of «Primeiros nós».
  Two new WARNING lines, `documents_names_unreadable` and `documents_name_search_failed`, carry the
  class of the error only. Contract: `docs/COMPANY_DOCUMENTS.md`; wiring:
  `docs/HOST_INTEGRATION.md` § 12.

- **`search_history`** (`cogno_cortex.skills.search_history`, no extra): the executor searches what
  THIS contact said before, through a `HistorySearcher` the host injects. One dated line per hit, at
  most 8, or an explicit "nothing found"; a failed lookup never reads as "nothing on record".
- **`knowledge_search`** (`cogno_cortex.skills.knowledge_search`, no extra): the executor looks up the
  relations the business has recorded, through a `KnowledgeLookup` the host injects and AS the reader
  the host names (`META_AUDIENCE`); with no reader it refuses to read. An optional second path
  (`KnowledgeShadowPort`) runs in parallel to be measured, within a ceiling, and changes the answer
  only when it brings one.
- The model fills neither the scope nor the reader. The schemas and the answers a model reads are
  pinned by digest in `tests/unit/test_search_history.py` and `tests/unit/test_knowledge_search.py`.
  Wiring: `docs/HOST_INTEGRATION.md` § 9.
- **`cogno_cortex.skills.web_search_provider`** (extra `web`): a ready `SearchProvider` for
  `web_search`. `BraveSearchProvider` (one attempt, the key in a header only), a daily allowance per
  tenant in memory (`DailySearchQuota`) or over a store the host injects (`PersistedSearchQuota`),
  `QuotaSearchProvider` in front of the provider, and `probe_brave_key` to check a key when it is
  saved. A store that fails never refuses a search: the call is counted in memory and told to
  `on_store_unavailable`. `web_search` itself is unchanged and still takes any provider.
- **`cogno_cortex.skills.doc_catalog`** (no extra, and no skill: no tool and no manifest): a closed
  catalog of the markdown topics of a folder the host gives (`KnowledgeCatalog`), the port that ranks
  them for a question (`KnowledgeIndex`) with a deterministic one ready (`LexicalIndex`), and the list
  of topics a model reads (`format_topic_list`). The folder, the text fold and the tokenizer are
  parameters, and an empty folder argument is a `ValueError`, never the current directory. In the folder's
  place a `source` answers topics that change while the process runs: the same object is not parsed again,
  and one that raises keeps the last good set, with the WARNING `doc_catalog_source_failed`. A search ranks by
  one set, whatever another thread reads meanwhile. A topic is
  found by a key and never by a path; no text of a file is logged; the list passes `sanitize_untrusted` with the
  turn's tool names, each line and then all of them, so a file cannot take another topic out of it.
  Wiring: `docs/HOST_INTEGRATION.md` § 10.
- **`cogno_cortex.skills.pdf_docs`** (new extra `pdf`, for `fpdf2`; no tool and no manifest): a
  statement of amounts and an agenda as PDF bytes (`render_statement`, `render_agenda`). Pure: the
  date the document was generated is a parameter and must carry its time zone, so the same data
  renders the same bytes on any machine. Every word on the page, the dates and the amounts are the
  host's (`PdfLabels`, with plain English defaults); amounts are integer cents (`format_cents`). `fpdf2`
  is imported when a document is rendered. Wiring: `docs/HOST_INTEGRATION.md` § 11.
- **`ConsultRecord.best_cut`**: when `consult_documents` answers *nothing relevant*, the scores of the
  best passage it cut (`BestCut`: the score, its meaning and words halves, and the threshold it missed),
  so a host can record why nothing came back. Numbers only. The answers, the passages and their order
  do not change. `docs/CONSULT_DOCUMENTS.md`.
- **`cogno_cortex.documents`** (extra `documents`): a company's own documents, and who reads each of them.
  `readers` holds the host's roles, the owner keys and the labels; `view` is a `DocumentStore` that each
  persona asks as itself; `company` marks a document for personas, readers and rooms; `turn` puts
  `consult_documents` on the table of ONE reader, with a ceiling of readings per turn, a record without text
  and the usage handed to `on_usage`; `team` is four tools to arrange the documents in a conversation;
  `intake` checks the type, the title and the PDF reader of a new file; `shadow` measures a second path for
  `knowledge_search`. The host's names, numbers and sentences are arguments, and what would open a document
  when it is forgotten has no default: the `room` a turn is in, and the `seal` over what no model may read
  (`model_reads_every_document` says that there is nothing to seal). Contract:
  `docs/COMPANY_DOCUMENTS.md`; wiring: `docs/HOST_INTEGRATION.md` § 12.
- **`cogno_cortex.google`** (extra `web`): one company's Google account, read for one person of it at a time and
  never written to. `workspace` is the tool `google_workspace` (courses, students, grades, announcements,
  calendars, an agenda); `drive` lists and brings a file for a panel; `report` is the tool `export_report`, a
  PDF of a period. The report is declared `destructive`, so it is made only after the yes, and a period longer
  than the desk's `max_days` is refused. The company's token goes to Google and to nobody else, a role nobody
  declared reads nothing, and who a person is in the account is compared exactly with what an administrator
  wrote down. Whatever somebody else wrote is cut, passes the prompt guard and loses the key of a call, and an
  answer has at most `max_rows` rows and `max_answer_chars` characters of them. Roles, scopes, limits, the time
  zone, the connection, the rule for names and every text are arguments: a table of texts with one missing does
  not build. A result is `ok` only when it holds everything that was asked for, and `partial` otherwise.
  Contract: `docs/GOOGLE_ACCOUNT.md`; wiring: `docs/HOST_INTEGRATION.md` § 13.
- **`WorkspaceAccess(every_assignment_read=True)`** (`cogno_cortex.google`): a course larger than an answer is
  counted whole and each of its assignments is named. By default Google is asked for no other assignment once the
  answer is full, so the number in `grades_head` is of what was read. With the option an assignment is no row,
  `grades_more` is how many submissions are not listed, and the titles have their room in `max_answer_chars` before
  the grades. The limits and who reads what stay the same. A call makes one list of requests for each assignment.
  `docs/GOOGLE_ACCOUNT.md`, «The grades of a large course».
- **`cogno_cortex.public_profile`** (extra `web`; no skill, no tool and no manifest): what one public GitHub profile
  shows, read with no key. `PublicProfileReader(account, repository, …).read(login)` gives a `ProfileRead`: whose
  page it is, its bio, whether it follows that account and starred that repository. A fact nobody could read is
  `None`, never a "no", with a closed word in `reason`; it never raises. One fixed host, no redirect, no compressed
  answer, ceilings of bytes, seconds, pages and questions. The transport is required and is the host's, the one that
  refuses private addresses, and so are the two limits of an hour and the digest (`who`) that one person's reads are
  counted by. It writes no log line and keeps no cookie. `docs/WEB_TOOLS.md`.

### Changed (stricter: read this before upgrading)
- **`documents_for_turn(withheld=…)`** and **`DocumentsAccess.suggestible`**: the documents whose name may not be
  offered, and the headings nobody may be told, take no place among the sections a reading that found nothing
  records. **Breaking:** `withheld` is REQUIRED with `TurnSettings(suggest_sections=True)`, and a call without it is
  a `TypeError`; a host that keeps no name back passes `every_name_may_be_offered`. `suggestible` is `None` by
  default, and then nothing changes. One limit: a document kept back that was indexed by another embedder still
  changes which sections are recorded.

- **`discover()` refuses a `SKILL.md` whose header is there and cannot be read.** A title or any text
  before the first `---`, that line missing, a header that never closes or that is a list, a sentence or
  `{...}`: every field used to be lost in silence, and a tool declared `destructive` loaded as harmless.
  The folder is skipped now with one `event=skill_load_failed`, and `load_skill_dir` raises
  `ValueError`. Only a line of `---` and nothing else closes a header; `---- notes ----` used to.
- **A `SKILL.md` that gives neither `mutating` nor `destructive` is a skill to be confirmed first.** No
  header, an empty one, a name and a description, or another format's words (`policy: destructive`,
  `read_only: false`): it loaded as harmless, and loads now with both `True` and one
  `event=skill_undeclared`. **A skill that only reads has to say `mutating: false`.** With one of the two
  given, the other keeps its default, `False`.
- **A name speaks for one skill.** The last skill of a name used to win in silence, its harmless declaration
  included. `discover()` refuses every folder of a root that shares a name. In `register_all` and
  `build_dispatcher` **the first skill of a name stays** and a later one is refused, in one list or between
  two calls, the stricter one included: list your own skills before anybody else's. The same folder read
  again still replaces itself, with one `event=skill_loosened` when it declares less than it did; a manifest
  built in code does not. `metadata["source_dir"]` is the resolved path, so one relative path read from two
  places is two folders and no longer one skill. Each refusal is one WARNING, `event=skill_name_repeated`
  (the name's digest and the count), and raises nothing: the application starts without that skill, or
  without both of one root. Capitals, spaces around the name and characters that do not show make no
  difference.
- **A flag that seems to be given is not a flag left out.** `destructve: true` (one slip of the
  keyboard), `name: x, destructive: true`, `destructive true`, `is_destructive: true`,
  `annotations: {destructiveHint: true}` (any key that holds the name, nested or not), or a
  `destructive: true` under a header closed too early, or any of these in a second block of fields under
  the first: the flag is `True`, with the `event=skill_field_invalid` an unreadable value has. All of
  them read as harmless before.
- **Of a header that says two things, the strict reading is used.** `destructive: false` beside
  `policy: destructive`, `mutating: false` beside `read_only: false` or `annotations: {readOnlyHint:
  false}`, or either over a second block of fields that says `true`, loaded as harmless with nothing in the
  log. The flag is `True` now, with one `event=skill_contradicted` that carries the count of the values
  against it. A title, a description, a tag and a sentence contradict nothing.
- How to list what an application's own skills would lose: `docs/HOST_INTEGRATION.md` § 3.

### Fixed

- **The grades of a course that changes while it is read** (`cogno_cortex.google`). A submission that Google gives
  again on the next page is counted once. An assignment deleted after they were listed is `google_unavailable`,
  for whoever asks to try again: it was `course_not_found`, and the course is there.
- **A short answer to «did you mean?» is read with the courtesy around it** (`cogno_cortex.documents.did_you_mean`).
  «A segunda, obrigado», «I think the 2nd» and «me manda a 2» picked nothing in `picked`, and a host asked a model.
  The words that greet, doubt, ask and thank are not counted now, in English, Portuguese and Spanish, and «section»
  and «part» are words for an option («the second section»). A thank-you alone still chooses nothing, and «it's the
  1» is not the 1 of «Plan 1,200».
- **A destructive skill is a skill that writes.** `SkillManifest` sets `mutating` with `destructive`,
  on every assignment, and holds both as a `bool` of which only `False` itself is `False`. A skill
  declared `destructive` and nothing else was classified as a read: its confirmed call was missing from
  the turn's commit record.
- **`discover()` reads `destructive` as it reads `mutating`.** `sim`, `on`, an empty value or a value
  with a comment after it used to be read as "needs no confirmation", with nothing in the log. Any
  value but `false` asks first now, and so does a key the parser does not read (indented, quoted,
  written with `=`) or a second line that contradicts the first.
- **`CortexDispatcher` reads the policy of the skill that RUNS too.** A skill registered in the bus and
  not in the registry ran with `side_effect=False` and no confirmation, whatever its manifest said.
- **Only `True` itself is a question.** `CortexDispatcher` took any truthy `needs_confirmation` for one,
  so a skill that wrote and answered with the text `"false"` was off the commit record. A value that is
  not a boolean is no promise now: the call is not a question, a skill that writes counts as having
  written, and one `event=skill_result_invalid` names the field.
- **One unreadable skill folder no longer stops the discovery, or hides what it declares.** A
  `SKILL.md` that is not UTF-8 raised out of `discover()`; one whose frontmatter opens and never closes
  loaded as a skill that declares nothing. Both are skipped now, with one `event=skill_load_failed`. A
  byte-order mark or blank lines before the first `---` no longer hide the fields. A list where one
  line of text goes (`name`, `description`, `version`, `provider`) is that field's default.
- `event=skill_import_failed` carries the exception's class. It carried its text, which may quote the
  file. A skill file that calls `sys.exit()` when imported is reported like any other that fails.
- **A skill that only asked reports no write.** `CortexDispatcher.execute` copied the manifest's
  `mutating` onto the result of every successful call, so a skill that returned
  `needs_confirmation=True` (it ran, and committed nothing) came back with `side_effect=True`. It is
  `False` now; `needs_confirmation`, the payload and `is_mutating` are what they were, and the
  confirmed call reports its write as before.
- **`discover()` reads an unclear `mutating` as a skill that writes.** Only the word `false` (any case)
  declares a read-only skill. `on`, an empty value, a word in another language or a value with a comment
  after it used to be read as `false`; so did `no` and `0`. A skill that gives `destructive` and
  no `mutating` line keeps the manifest's default, `False`.
- **An unreadable `priority` no longer stops the discovery.** It raised out of `discover()` and no skill
  of the folder was loaded. That skill gets the default, and the others load.
- A field that could not be read is logged as `event=skill_field_invalid`, with the field's name and
  never its value.

### Tests

- A grid of the ways a `SKILL.md` can declare a flag (the shape of the header, the spelling of the key,
  the type of the value) asserts what each one gives.
- `- destructive: true` in a header, and a call that failed with text in `needs_confirmation`, have
  their tests. The price of a question asked with the text `"true"` (it counts as the write, and the yes
  to it is refused as a repeat) is written in `docs/HOST_INTEGRATION.md` § 3 and held by a test.
- The Postgres leg opens only a database named in `tests/pg_guard.py`, by its exact name, read from the
  connection string with libpq's own parser (`tests/unit/test_pg_guard.py`, no connection). A refusal
  quotes nothing of the string. The `dev` extra asks for `cogno-engram[postgres]`, which brings that
  parser.
- CI runs the integration FOLDER with the database, and `tests/unit/test_ci_runs_every_test_file.py`
  holds it to that (`pyyaml` joins the `dev` extra). Every example is imported by a test.
- A release runs the unit suite and checks that the tag is the version before it builds anything.

### Added (off by default)

- **`DocumentsAccess.candidates` and `shown`** — `consult_documents` can choose the passages it
  shows by their POSITION in the two searches (reciprocal rank fusion) instead of by score alone,
  and how many it shows is now a number apart from how many the decision reads. Each search brings
  `candidates` passages; whether there is an answer is still decided over the first `limit` of
  each, so *nothing relevant* comes back in exactly the same cases; among the passages above the
  floor, the `shown` best placed enter the answer (default: `limit`). A passage fourth in both
  searches, never seen at `limit=3`, is shown with `candidates=10, shown=5`.
- **`DocumentsAccess.query_hint`** — a sentence of the HOST's own about how to write the search
  text, appended to the description of `query` in the tool's schema
  (`consult_documents_manifest(…, query_hint=…)`, passed on by `offer_consult_documents`). The
  library writes none of its own.

### Unchanged

With the options at their defaults every payload, record and schema is byte for byte what it was.

- Docs: `docs/CONSULT_DOCUMENTS.md`, `docs/HOST_INTEGRATION.md`.
- Tests: `tests/unit/test_consult_documents_rank_fusion.py`.

## 0.1.3 — a subject INSIDE one document: `within_document` instead of paging it in order (2026-12-18)

### Added (only with a whole-reading budget)

- **`within_document`** — an optional argument on `consult_documents`, in the schema only when the
  access has a whole-reading budget (`max_whole_chars`). It takes the id in a `[continues: …]`
  mark and searches the `query` in THAT document's passages only: the same fused search as a
  normal consult (both texts, one scale, the embedder's failure degrading to words), run at
  `MAX_LIMIT` and kept to the one document before the floor, scored by the same
  floor/heading/evidence decision (`_decide`, shared with the main path). It returns passages, so
  the model jumps to a subject deep in a long document instead of paging everything before it. The
  cut mark now names both ways to go on — the next page and the subject search.
- **The store applies the reader's profile on the search**, so a `within_document` the model
  forged (another profile's document, a draft, another owner's, a made-up id) matches no passage,
  and the answer never says which document it was.
- **When the named document holds nothing, the search falls back** to the normal cross-document
  search over all of this reader's documents (the same profile/owner reach) and returns that — so
  a subject that lives in ANOTHER document, or a title passed where the id goes, reaches its answer
  instead of the general negative over a single document. A forged id still surfaces nothing it
  could not read.
- **`ConsultRecord.subject_in_document`** — `True` on a within-document search that stayed inside
  the named document; the fallback records the normal consult instead.

### Unchanged

Without a whole-reading budget `within_document` is ignored like any other extra, and every other
record and payload is byte for byte what it was.

- Docs: `docs/CONSULT_DOCUMENTS.md`.
- Tests: `tests/unit/test_consult_documents_subject_in_document.py`.

### Docs — what 0.1.2 brought, re-checked against the code

No code or test changes in this docs batch.

- `docs/WEB_TOOLS.md`: the bounds the host's access puts on what the model fills (`max_results`
  clamped to `WebSearchAccess.max_results`; the query cut to 400 characters after the
  personal-data check; `max_chars` between 500 and the ceiling; a URL over 2000 characters or with
  whitespace is `invalid`, and a redirect that makes it longer is refused), the injectable
  `resolver`, and that an empty search IS cached while an empty page is not.
- `LOGGING.md`: "every module that logs" (not every module) takes a logger, and the list of
  modules that log nothing gains `cogno_cortex` and `cogno_cortex.skills`.
- This file: the docs sweep below 0.1.2 was still titled "Unreleased"; it is part of 0.1.2.

## 0.1.2 — `web_search` and `web_fetch`: two read-only web skills, behind guards (2026-10-19)

### Added

- **`cogno_cortex.skills.web_search`** — search the public web through a `SearchProvider` the
  host injects (`async search(query, n) -> list[SearchHit]`; `SearchHit` is title, URL, snippet).
  The model fills `query` and `max_results` (at most 5, and at most the host's ceiling). No extra:
  the provider, its key and its allowance are the host's. `FakeSearchProvider` is the test double.
  A provider raises `SearchQuotaExceeded` to refuse a call over the allowance; any other exception
  is a failed search, said as such. Nothing failed is cached.
- **`cogno_cortex.skills.web_fetch`** (extra `web`: `httpx`, `trafilatura`) — download ONE public
  page and return its main text, cut to `max_chars` (default 6000, ceiling 20000).
  - **SSRF guards**, before any byte and again on every redirect hop: `http`/`https` only, no
    credentials in the URL, ports 80/443 by default, every resolved address public (private,
    loopback, link-local and the metadata address, shared, reserved, multicast refused;
    IPv4-mapped IPv6 read as IPv4, and a NAT64 address — `64:ff9b::/96`, `64:ff9b:1::/48` — read as the
    IPv4 in its last 32 bits, because 3.10's `is_global` calls `64:ff9b::7f00:1` public), at most 3 redirects, status below 400, `text/html`,
    `text/plain` or `application/xhtml+xml` only, 2 MB read in a stream, 10 s.
  - **The connection goes to the address that was checked** (the URL is rewritten to it; the name
    travels in `Host` and as the TLS server name), so a second DNS answer cannot move it.
  - A fresh client per hop (no cookie travels), no authentication, no proxy or `.netrc` from the
    environment, its own `User-Agent`.
  - Extraction by `trafilatura` when installed, else `strip_tags` (standard library; drops
    `script`/`style` and the other non-text elements with their content).
- **Personal data never goes out** (both skills): the query, and the URL's path, query string and
  fragment (raw and percent-decoded), are read by `cogno_anima`'s default detector before the call;
  any finding refuses it (`status="error"`, evidence `web_search:pii_blocked` /
  `web_fetch:pii_blocked`, the CLASSES named, never the value).
- **`TTLCache`** — bounded, expiring, in process memory, keyed by the host's `scope` (one hour for a
  search, ten minutes for a page by default). Nothing persisted.
- **`WebRecord`** — one content-free record per execute in the list the host pre-placed: outcome,
  closed refusal reason or exception class, `query_sha`, host name, counts, `provider_calls`,
  `cached`, `redirects`, `pii_types`.
- Docs: `docs/WEB_TOOLS.md` (the contract), `docs/HOST_INTEGRATION.md` § 8 (the wiring),
  `LOGGING.md` (the eight new events), `README.md`.
- Tests: `tests/unit/test_web_search.py`, `tests/unit/test_web_fetch.py` (against a local HTTP
  server started as a subprocess on a disposable port and killed by PID, reached through an injected
  resolver; every refusal proven by the server's request count NOT moving, beside its control) and
  `tests/integration/test_web_fetch_local_server.py` (the system resolver on `localhost`).

### Changed

- CI installs `.[dev,documents,web]`; `dev` gains `httpx`.
- `import cogno_cortex` still imports no skill; `web_search` imports no extra (pinned by a test).

### Declared limits

- The detector's whole definition of personal data refuses: a query naming an IP address, a URL
  whose path holds a long number passing the card checksum.
- The 2 MB ceiling counts DECODED bytes; one compressed chunk may expand in memory before the cut.
- HTTPS through the pinned address is not exercised by the unit suite (the local server is plain
  HTTP); the TLS server name is set from the original host.
- No per-tenant list of allowed or blocked domains; no PDF; no browser.

## Part of 0.1.2 — docs sweep: every sentence checked against the code (docs only, 2026-10-14)

This section was titled "Unreleased" until 0.1.2 was cut on top of it; it is in 0.1.2.

No code or test changes.

- **False sentences corrected.** `README.md` said the pin is `cogno-anima>=0.1,<0.2` and
  «cannot express» the need for `scope_options`; `pyproject.toml` declares
  `cogno-anima>=0.1.1,<0.2`, the first release that carries the module. Its lint line left out
  `examples`, which CI checks. `LOGGING.md` called the `consult_documents` warnings «the two
  WARNINGs above»: there are four events, from six call sites.
- **`README.md` gains** the two things `consult_documents` learned and the README did not say —
  «did you mean…?» over a negative (`DocumentsAccess.suggest_sections`, off by default) and the
  documents an answer names (`ConsultRecord.shown_documents`, 0.1.1) — the index of every `.md`,
  and the one environment variable the repository reads (`CORTEX_TEST_PG_DSN`, the tests').

## 0.1.1 — the record names the documents an answer shows (`ConsultRecord.shown_documents`)

### Added

- **`ConsultRecord.shown_documents`** (`tuple[tuple[str, str], ...]`, `()` by default): one
  `(document id, title)` pair for each document whose excerpt ENTERED the text the call returned,
  in the order the excerpts appear, each document once. A host that tells a contact where an
  answer came from had the title only as prose, in the provenance header; the record carried
  passage ids and the ids of the documents read whole, and no title.
  - **One origin.** The pair is written by the one call that puts an excerpt block in an answer
    (`_put`), with the title that block's header carries (`_shown_title`, called once per block by
    the two header builders). The four places that wrote a header (`render_excerpts`, the whole
    reading's composer, the continuation, the section read by title) now go through it.
  - **Only what is in the text.** A document whose passages passed and did not fit the budget is
    not named. *Nothing relevant*, a failed search, an unreadable document, a continuation past
    the end and a section title nobody has name nothing.
  - **The title is the business's text**: one line, defanged, at most `MAX_TITLE_CHARS`, `""` for
    a document with no title. Never a passage, a section, a page or the question.
- Not named `shown`: that field already exists and is a COUNT (how many passed passages the
  answer covers), which the reference host reads as a number.
- Tests: `tests/unit/test_consult_documents_shown_documents.py` (the synchrony in every form of
  answer, each negative beside its control, the title as third-party text) and one case over
  the real Postgres adapter in `tests/integration/test_consult_documents_postgres.py`.

### Unchanged

- Every payload, every evidence line and every record field that existed: the `main` digests of
  `test_consult_documents_heading_evidence.py` (record + payload + evidence; the new field is
  left out of the digest, the payload it repeats is digested whole) and the payload digests of
  `test_consult_documents_whole_read.py` hold.
- `render_excerpts` still returns `(payload, shown)`.
- Nothing is persisted or logged by this library: the record goes to the list the host
  pre-placed, as before.

### Declared limits

- The pair says a document is IN the text, not that the executor used it.
- A document with no id is named by its pair; two such documents with the same title are one.
- No section and no page: a host that wants to cite the section still has only the header's
  prose for it.

## Unreleased — «did you mean…?» over a negative: the sections a *nothing relevant* cut (VQD-2(b))

### Added (OFF by default)

- **`DocumentsAccess.suggest_sections`** (default `False`). The behaviour: instead of «I did
  not find it», «did you mean A or B?» — with options taken only from what the system read.
  Measured on a reference host over the documents source: 5 negatives whose passages came back
  under the floor; in 4 the section that held the answer was among the first three, and in the
  fifth (a true negative, «is there parking?») the three were unrelated. A title is kept only
  when it shares a non-frame word with the question: 4/4 right section offered, 0 useless.
  - **`ConsultRecord.suggested_sections`** — on a *nothing relevant*, at most
    `MAX_SUGGESTED_SECTIONS` (3) distinct section titles of the passages the reading CUT (under
    the floor, or past it and cut by the evidence gate), best score first, each sharing a
    non-frame word with ONE text searched: `cogno_anima.stages.scope_options.has_evidence`,
    CALLED (the scope guard's own «did you mean» evidence rule), the outline's digits-only
    numbering left out. `suggested=N` on the evidence line. The payload is unchanged — a
    neighbouring section is a question for the contact, never an answer for the executor.
  - **`section`** — an optional argument, in the schema only with `suggest_sections`
    (`consult_documents_manifest(…, sections=True)`): reads the passages of THIS reader's
    documents whose section title is the one given (the general fold; the whole title), by one
    words-only search, no embedding, no floor. `ConsultRecord.section_requested`.

### Unchanged

With `suggest_sections` off: the schema, every payload, every evidence line and every record
field that existed — the heading tests' `main` digests hold (the digest leaves the two new
fields out, and the control asserts they are at their defaults). The *nothing relevant* payload
is the same bytes with the switch ON as well.

### Declared limits

- `section` reads the passages a words-only search returns for the title (at most 50); with a
  whole-reading budget the section is NOT expanded beyond them.
- The list is TEXT the business wrote (a heading from a file's content): the host filters it for
  personal data before showing it.
- The literal sentence «O que sabe sobre <X>?» is a READING of <X>'s sections with anima ≥ 0.1.1
  (#19: «sabe» is a frame word), so it offers nothing; under an anima without the verb it would be
  a negative offering them. Both worlds are pinned by patching the frame words
  (`test_the_literal_subject_sentence_is_read_or_offered_never_lost`).

## Unreleased — the question verbs are frame words: requires `cogno-anima>=0.1.1` (2026-10-06)

- `pyproject.toml` declares `cogno-anima>=0.1.1,<0.2`. `consult_documents` imports
  `cogno_anima.stages.scope_options` (since #17), and that module only exists from anima 0.1.1; the
  old floor (`>=0.1`) admitted an anima that fails on the import.
- anima #207 puts the question verbs (sabe, sabem, conhece, fala, falam, falar) in
  `GENERIC_SUBJECT_WORDS`, so the declared LIMIT of #17 is gone: «O que sabe sobre o *X*?» rescues
  by itself. `test_LIMIT_the_literal_sentence_with_sabe_is_not_rescued_by_itself` becomes
  `test_TWIN_the_literal_sentence_with_sabe_is_rescued_by_itself`. `docs/CONSULT_DOCUMENTS.md`
  says it, with the price: «conhecimento» cuts like «conhece».

## Unreleased — docs: the README and HOST_INTEGRATION catch up with #12–#17

### Documentation

- `README.md`, § *Generic skills*: the `consult_documents` row now says the skill can read a
  document whole (#13). A short list names what a host wires beyond the snippet: the whole read
  (#13), the sections in the description (#12, #14) and the heading evidence (#15, #17). It also
  says that since #17 the skill needs a cogno-anima with `stages.scope_options` (cogno-anima #200),
  which the `>=0.1,<0.2` pin cannot express.
- `docs/HOST_INTEGRATION.md` § 7: the optional wiring for the whole read (`max_whole_chars`,
  `whole_doc_chars`, `section_mode`, the store's `read_served`, #13) and for sections in the
  description (`describe_documents(sections=)` + `consult_documents_manifest(reading=)`, #12/#14).
  Before this, both were only in `docs/CONSULT_DOCUMENTS.md`.
- #16 (the whole-read digests cite a `main` SHA) landed without a changelog line on purpose. This
  entry records it: a comment-only test change, with no code change.

## Unreleased — the heading test, the INVERSE direction: the question's subject IN the heading

### Changed

- **A short question that names its subject now reads the sections that subject heads.**
  Measured on a reference host: the EGO's query was ONE word, the subject's name; the store
  returned three passages, all under the hybrid floor of 0.40 (`cut_by=floor`,
  `nothing_relevant`), from a document whose sections «9. *Subject* — Investment» and
  «10. *Subject* — Rental income» held the answer. The heading test needed EVERY content word of
  the heading in the question (and ≥ 2 of them), which a one-word question never meets. Now
  `_heading_matches` also accepts the other direction: EVERY subject word of ONE text searched is
  in the heading, and that text has at least one.
  - **subject word** = a content word (`cogno_engram.lexical.terms`, as before) that is not
    digits-only and not a business's frame word. The frame words are NOT a new list: they are
    `cogno_anima.stages.scope_options.GENERIC_SUBJECT_WORDS`, compared as there (cut to
    `EVIDENCE_PREFIX` = 6), imported — so a word added there is generic here the same day;
  - the record: `heading_match` counts the passages rescued, either direction (no new field —
    every record keeps its old shape);
  - one existing test changed its INPUT, not its claim:
    `test_the_words_must_be_in_ONE_text_not_spread_over_the_two` asked «Como foi a variação?»,
    whose one subject word IS in the heading «Variação das Diárias» — the inverse rescues it,
    rightly. It now asks «Como foi a variação no inverno?», so it still tests what it is named
    for (the heading's words split over the two texts).

### Declared limit

A frame VERB the shared list does not carry is a subject word: «O que sabe sobre o *X*?» keeps
«sabe» («saber» is listed; at 6 characters «sabe» ≠ «saber»), so the contact's sentence ALONE is
not rescued. The measured shape is — the model's query is the bare subject. The conjugations
belong in the anima's list (a follow-up there, not a second list here);
`test_LIMIT_the_literal_sentence_with_sabe_is_not_rescued_by_itself` fails the day they land.

### Unchanged

Everything the direct direction already did: only in hybrid mode, only into slots the floor left
empty, after everything that cleared it, still facing the evidence gate; a lexical result is
untouched. The four byte-identity digests against `main` (d42aa6c) still hold.

### On the production scale (`tests/integration/test_consult_documents_postgres.py`)

A PREDICTION, written before the Postgres leg ran it: `kb_chunks.tsv` carries no weights, so a
one-word query that occurs ONCE in a chunk (only in the heading line) scores `ts_rank_cd` 0.1 →
0.091 under normalisation 32, below the host's evidence floor of 0.13; twice → 0.167, over it. A
section whose body names its subject again is read; a TABLE named only in its heading is rescued
by the floor's exception and then cut by the evidence gate (`cut_by=lexical_evidence`,
`heading_match=1`) — the gate is deliberately unchanged. Both are pinned there.

### Tests (`tests/unit/test_consult_documents_heading_inverse.py`, invented data only)

- **twin:** a one-word question reads the two sections its subject heads (`heading_match=2`); on
  `main` the same store reads `nothing_relevant`, `cut_by=floor`, `below_floor=3`. Also: the
  contact's sentence + the model's bare-subject query; case, punctuation, digits; a two-word
  subject inside ONE heading.
- **controls:** a frame-word question («Escola?», «escolas», «Documentos?», «E a empresa?»)
  lifts none of three sections headed by it — with the frame words switched off the same
  question lifts all three (the presence); a question of stopwords only; the Wi-Fi password (3
  forms) reads nothing though the store returned passages; a word only in a body or the document
  title; one subject word missing from the heading; the slots the floor left.
- **rescued and then cut:** the record and the evidence line carry `heading_match=1` AND
  `cut_by=lexical_evidence` together, so a ruler tells «rescued, then cut by the gate» from
  «never rescued» (`cut_by=floor`, `heading_match=0`). Both fields were already set on every
  outcome of a search; this pins them in the one case that needs both.
- **mutations** (each with its anchor counted, 1 before and 0 after, and the result
  `ast.parse`d; the whole unit suite, 259 tests): without the ≥ 1 condition → 6 red (the four
  generic controls, the stopwords control, the twin's broken-world half); without the frame
  words → the 4 generic controls red; without the inverse → 13 red (the twins, the fold, the
  two-word subject, the slots, rescued-and-cut, and the generic controls' presence).

## Unreleased — C4: evidence by the section HEADING, the hybrid floor's one exception

### Added

- **A passage below the HYBRID floor passes when its section heading names the question.**
  Measured on a reference host: a section that IS a table (years and figures, little prose)
  came back FIRST with a fused score of 0.361 under a hybrid floor of 0.40 (vector 0.490,
  lexical 0.167), and the same 0.361 with the section's exact heading as the query; the record
  said `cut_by=floor`, `below_floor=3`, and the contact was told the documents did not say.
  - **names** = EVERY content word of the heading (the leaf of `heading_path`; the document title
    is never the section) is in ONE of the texts searched — the model's `query` or the contact's
    words, not spread over the two — and the heading has at least `MIN_HEADING_WORDS` (2) of
    them;
  - **the words** are `cogno_engram.lexical.terms` — the engram's one tokenizer and stopword list
    over `cogno_engram.textfold.fold`, the fold the in-memory index uses and the one this module
    already compared its two variants with. A digits-only token (the outline's `12.`, a table's
    years) is not a content word. The Postgres index's `portuguese` + `unaccent` fold lives in SQL
    and has no client-side twin, so the heading test is the engram's word rule, on both sides;
  - **why a floor of 2 words, not a list of generic headings**: one shared word is what the rule
    refuses everywhere else, so a one-word heading would be that same word under another name,
    and a list of generic words is per language and fails OPEN on the one it forgot. Measured,
    not argued: with the floor at 1 word an EXISTING test of the evidence gate goes red
    (`test_a_word_only_BELOW_the_floor_is_not_evidence`, where a passage headed «Parking» below
    the floor must not be evidence for «weekend parking») — a closed list would not list
    «Parking» and would break it the same way. The price: a SPECIFIC one-word heading does not
    get the exception either, and is judged by the floor as before.
- **`ConsultRecord.heading_match`** (int, `0` by default): how many passages passed by heading.
  `below_floor` still counts every passage that scored under the floor, so the floor cut
  `below_floor - heading_match`. The evidence line gains `heading_match=N` only when `N > 0`.
- **`MIN_HEADING_WORDS`** exported.

### Unchanged

- the floor for every other passage; a rescued passage only fills a slot the floor left empty
  (so it is always SHOWN) and sits after everything that cleared the floor — the score's order;
- it still faces the evidence gate (a heading's passage with too little lexical evidence is cut
  by `lexical_evidence`, with `heading_match` saying it got that far);
- a LEXICAL result: its floor already is a words test, and the exception was measured on the
  hybrid scale only;
- with nothing rescued, the record (every old field), the payload and the evidence are the old
  ones **byte for byte** — four worlds pinned by digest against `main` (d42aa6c), and `cut_by`
  is `floor` exactly when it was.

### Its price

A question that repeats a section's heading word for word lifts that section from under the
floor even when the section does not hold the answer; it is shown with its provenance.

### Tests (`tests/unit/test_consult_documents_heading_evidence.py`, invented data only)

- **the twin** — the FORM of the measured case: a table section («12. Variação das Diárias», an
  invented inn, invented years and figures), the right passage FIRST at 0.35 under a 0.40 floor,
  → passes with `heading_match=1`; either text alone names it; case, accents, spacing and the
  plural fold (3 spellings). **In the broken world** (`main`, the same file) the twin and those
  four fail on their FIRST assertion: `outcome == 'nothing_relevant'`, `cut_by='floor'`.
- **controls:** ONE word of a heading of several does not pass (2 questions); a one-word
  heading does not pass («Geral», «Outros», and the price, «Estacionamento»), each with its
  presence produced at a floor of 1 word; four worlds the exception does not touch reproduce
  `main` by digest (three clear the floor with a named heading below and no free slot; the
  heading's passage clears on its own; no heading named; nothing relevant by the floor), with a
  test that reads each world for the shape it claims; the rescued passage is APPENDED after what
  cleared the floor, against the same world with the exception off; a lexical result, the
  document title, the words spread over the two texts, the evidence gate, the slot cap.
- **SHAPES of the P9 ruler's controls — invented, not its data:** four negative shapes (one
  heading word shared; the document title's words; a heading split over the two texts; a
  generic word alone) stay *nothing relevant* by the floor; three positive shapes keep every
  passage that cleared the floor, in order, with the same scores.
- **Mutations, through the gate** (anchor count 1, `ast.parse`, red, `reset --hard`):
  - **ALL → ANY** heading word (the mandatory one) → both one-word controls, the two-texts test
    and 2 negative shapes (5 failed / 233 passed);
  - digits count as content words → the twin and every test that needs the heading to match (12
    failed);
  - a floor of 1 word → the three one-word controls, the constant, and the existing
    `test_a_word_only_BELOW_the_floor_is_not_evidence` (5 failed);
  - the exception on the lexical scale too → the lexical test (1 failed);
  - the union of the two texts → the two-texts test and its negative shape (2 failed);
  - no slot cap → the slot test (1 failed);
  - the document title counted as a section → the title test (1 failed).
- **The Postgres leg** (`tests/integration/test_consult_documents_postgres.py`, the CI job
  `integration-postgres`): the twin on the REAL scale (`ts_rank_cd` + `portuguese` + `unaccent`,
  pgvector), with the host's numbers — fused 0.242 under a 0.40 floor, lexical 0.231 over a 0.13
  evidence floor → passes with `heading_match=1`; on `main` the same test reads
  `nothing_relevant`, `cut_by=floor`. Its control on the same store (one heading word shared)
  stays `nothing_relevant` by the floor.
- **The P9 ruler** (24 labelled questions over a reference host's documents) was NOT run for
  this entry: it reads a live store and embeds with a local model. It is run before landing by
  whoever owns that instrument.

## Unreleased — P9.0-b: the sections grouped BY DOCUMENT — each title once, the ceiling on what is rendered

### Changed

- **`describe_documents(..., sections=…)` writes ONE line per document**: `"Title": "Section";
  "Other section"` — the title once, its sections beside it. The first form (P9.0, #12) wrote one
  line per SECTION, each repeating its title.
- **`MAX_SECTIONS_CHARS` (1200) now counts the section block AS RENDERED** — titles, quotes,
  separators and line breaks, i.e. what the executor is sent — instead of the headings' text. A
  section is written while its document's line, with it, still fits what is left; the first that
  does not fit ends that line (the guard's rule, in the rendered unit). `MAX_SECTION_CHARS` (60)
  and `MAX_SECTIONS_PER_DOCUMENT` (12) are unchanged. The rest are counted, as before.
- Every number is at most the reference guard's, so a host handing over the sections its guard
  rendered can only see FEWER here — never one the guard did not (executor ⊆ guard still holds;
  equality no longer does when the block is full).
- **With no section to write, today's bytes**: the digests pinned in #12 hold unchanged.
- **Measured** (o200k, invented shapes; the description with sections minus without; script in
  the PR):

  | shape | per section (#12) | per document | × |
  |---|---|---|---|
  | 20 docs × 12 short sections, ~120-char titles — the theoretical worst | +5 029 tokens | +409 | 12.3 |
  | same, with 120-char titles of one repeated letter | +16 093 | +634 | 25.4 |
  | 4 docs × 12 sections of ~29 chars | +859 | +392 | 2.2 |
  | 1 doc × 12 sections | +229 | +142 | 1.6 |

  **The price, measured on the same shapes:** where the rendered block fills, fewer sections fit
  — 4 docs × 12 leaves 14 of 48 out instead of 6. 1 × 12, 2 × 12 and 6 × 6 lose none.
- Tests (`tests/unit/test_consult_documents_sections.py`):
  - **each title ONCE**: 3 docs × 5 sections → 3 lines, each title once in the block; control:
    all 15 sections there;
  - **the ceiling counts the RENDERED block**: 3 docs × 12 sections of 60 chars → the block
    ≤ 1200 and the next section would cross it; control: the text of what was listed is below
    the block's length;
  - **the worst case is bounded**: 20 docs × 12 → the block ≤ 1200; control: the same sections
    one per line are more than 4× it;
  - the P9.0 tests rewritten to the grouped line (the twin, the defanging, the per-document
    ceiling, the title ceiling); the byte-identity digests unchanged;
  - **the price, asserted by the function**: 1 × 12, 2 × 12 and 6 × 6 leave 0 sections out (every
    one listed), and 4 × 12 leaves exactly 14 of 48 out and says so in `(and 14 more sections)`
    (on `main` the same shapes give 0/0/0/6). Mutation: the budget on the headings' text again
    → the 4 × 12 test red.
- **Mutations, by hand, through the gate** (anchor `grep -cxF` = 1, `ast.parse`, red, reverted):
  - the title repeated per section again (one line per section) →
    `test_TWIN_each_title_is_written_ONCE_its_sections_beside_it`, with the twin, the defanging,
    the ceilings and the worst case (6 failed / 38 passed);
  - the budget counting the heading TEXT again (`add = len(label)`) →
    `test_TWIN_the_total_ceiling_counts_the_RENDERED_block` and the worst case (2 failed / 42
    passed).

## Unreleased

### Added — P9: `consult_documents` reads a document WHOLE (needs cogno-engram with `read_served`, #76)

- **Why, measured** (a reference host, 20 labelled questions over the documents it serves): the
  best-3 passages carried the expected content completely in **16/20** («summarise the syllabus»
  got 1 of its 2 blocks, the curriculum grid missing); reading the documents of the shown
  passages whole, **20/20**; the documents served there are small (the largest ~2.1 k tokens).
  The behaviour: «quando a persona tiver documentos, o sistema consiga fazer a leitura
  completa dele».
- **`DocumentsAccess.max_whole_chars`** (default `0` = off), **`whole_doc_chars`** (default `0`)
  and **`section_mode`** (default `False`), validated at construction (a whole budget needs a
  store with `read_served`; `whole_doc_chars` ≤ the budget; a budget ≥ `MIN_ANSWER_CHARS`).
- **Document mode**: for the documents of the passages that PASSED, in the order of their best
  passage, a document with at most `whole_doc_chars` of text is shown as ONE excerpt — section
  headings in line, the chunks' overlap said once (`cogno_engram.chunking.join_passages`) — while
  it fits the budget; the others keep their passages; what fits nowhere is counted.
- **`whole: true`** (optional argument, «when the contact asks for the summary or the complete
  content of a document»): whole whatever the size, up to the budget; a document the budget cuts
  ends with `[continues: document=<id>, after=<ordinal>]`, and **`document` + `after`** read the
  next slice (no search, no embedding). The three arguments are in the schema only when the
  access has a budget (`consult_documents_manifest(..., reading=True)`, passed by
  `offer_consult_documents`).
- **Section mode** — OFF by default: the UNION of the level-2 blocks that hold a long document's
  passages. The block of the best passage alone measured **14/20**, below the passages; the union
  is here to be measured forced, and enters only if it does not lose to them.
- **Every whole read is the store's READER path** (`read_served`, the reader's profile, on every
  call), through ONE seam (`_served_slice`). A forged `document` — another profile's, a draft,
  another owner's, made up — reads nothing: `status="error"`, outcome `unreadable`, the same
  answer for all. `version_text`, the administrator's read, is never used.
- **A negative never expands**: *nothing relevant* returns before any whole read.
- **Off, or nothing expanded → today's payload, byte for byte** (pinned by digest against the
  bytes before this change). A whole read that raises keeps the passages and marks
  `whole_read_unavailable`.
- **`ConsultRecord`** gains `mode` (`passages` | `section` | `document`, closed: `VALID_MODES`),
  `whole_ids`, `continued`, `has_more`, `whole_requested`; outcomes `continued` and
  `unreadable` join `VALID_OUTCOMES`; `shown` counts the passed passages the answer COVERS.
  `hit_ids`, `cut_by` and the scores are as before.
- **Tests** — `tests/unit/test_consult_documents_whole_read.py` (37, invented data):
  - the twin: a small document of the shown passages read whole, every item once (48 + 16);
    control: reading off, the best-3 miss the grid, and chunk by chunk the overlap IS there;
  - byte identity, 3 settings × 5 digests computed before the change;
  - **a negative never expands** (floor cut and evidence cut): no whole read, the legacy
    payload; control: the positive question reads the non-hit section;
  - **another profile, never** — by `whole: true`, by a forged `document`, by a forged
    `profile`; the answer equals a made-up id's; control: the ADMIN reads it by the same call;
  - **a draft, never** — beside the served version and alone; control: `version_text` shows it;
  - a long document: whole on request, cut, continued to its end, every item once;
  - a long one keeps its passages when nobody asks;
  - section mode forced: both blocks, nothing between; control: off by default;
  - the budget: one whole, one in passages;
  - the schema only when reading; the access refusals; a failing read keeps the passages;
  - the arguments coerced, never a crash; without a budget they are ignored;
  - **injection through the WHOLE read** (the #13 review): a document whose text and headings
    carry a `<TOOL_CALL>` and forged `<excerpt …>`/`</excerpt>` fences (upper case and spaced
    too), read in document mode, with `whole: true` and by continuation — no call that parses,
    the fences neutralised, exactly ONE opening and ONE closing fence; control: the served text
    IS hostile. The injection tests before covered the passages only.

  Plus one Postgres test (`tests/integration/test_consult_documents_postgres.py`, CI job
  `integration-postgres`): the whole read and the forged id over the real reader path.
- **Mutations, by hand** (anchor `grep -cxF` = 1, `ast.parse`, red, reverted):
  - the reader seam swapped for the administrator's `version_text` →
    `test_TWIN_another_profiles_document_never_appears_not_even_by_a_forged_document_id`;
  - the evidence gate dropped (`passed = cleared[:limit]`) →
    `test_TWIN_a_nothing_relevant_reading_never_reads_a_document[…lexical_evidence]`;
  - the section union reduced to the first passage (`for hit in hits[:1]:`) →
    `test_section_mode_forced_reads_the_union_of_the_blocks_that_hold_the_passages`;
  - the overlap not removed (`_document_body(g, …)`) →
    `test_TWIN_a_small_document_of_the_shown_passages_is_read_whole_every_item_said_once`.
  - the whole path's text not sanitised (`text = _defang(…)` → the raw text) →
    `test_TWIN_a_hostile_document_read_WHOLE_can_neither_plant_a_call_nor_break_the_fence`
    (its three cases, nothing else);
  - The draft rule is the store's (`read_served`), and its mutation is in cogno-engram #76.

### Changed (docs)

- **Phase 2 docs sweep B — `consult_documents` after the evidence gate (#10).**
  `ConsultRecord`'s docstring said `variants` are "the texts searched"; the code stores their
  LABELS (`user` / `model`, `tests/unit/test_consult_documents.py`), never the texts. It now says
  so, and names what it did not: `below_floor`, the evidence gate among what makes a passage
  "pass", and the `limit` cap. `docs/HOST_INTEGRATION.md` §7 listed "the two floors" to wire —
  `lexical_evidence_floor` is required since #10 — and now names the three and `cut_by`.
  `docs/CONSULT_DOCUMENTS.md` § *What it spends* adds `below_floor` and `shown` and says the
  variants are labels. Docs and a docstring only; no behaviour changes.

### Added

- **`describe_documents(..., sections=None)`: the SECTIONS under each title in the
  `consult_documents` description (P9.0).** The executor chooses a tool by its description, and
  the description listed TITLES only. Measured on a reference host (n=3 per arm), a request about
  a subject that lived only in a SECTION of a document:
  - **titles only:** `consult_documents` was chosen **0/3**; the other tool was chosen 3/3;
  - **sections listed:** `consult_documents` was chosen **3/3**;
  - the control, a request that belonged to the other tool, went to that tool 3/3 in both arms.
  - `sections` maps a document's **id** to its headings (by id, not by title: two documents may
    share a title, and a caller's cleaned title need not equal the raw one). Anything but a
    mapping (a list, a string, a number) is no sections at all, never an error. Each heading goes
    through the SAME `_label` as a title (whitespace collapsed, `sanitize_untrusted`,
    excerpt-fence tags defanged) and is written under the titles as one `"Title › Section"` JSON
    literal per line.
  - Ceilings in a scope guard's UNIT (the reference host's facts block, the same numbers):
    - `MAX_SECTION_CHARS` = 60 per section;
    - `MAX_SECTIONS_PER_DOCUMENT` = 12;
    - `MAX_SECTIONS_CHARS` = 1200 characters of section TEXT in all (the headings, not the
      rendered lines), where the first section that does not fit ends its document's list.

    The rest are COUNTED (`(and N more sections)`), including the sections of a document past the
    title ceiling. A host that hands over the sections its guard rendered can never have them cut
    differently here, so the executor never sees a section the guard did not.
  - **No section to write → today's bytes**, pinned by SHA-256 against four inputs whose digests
    were computed on `main` b3ca3bb before this change, under nine "no section" shapes (five
    mappings with nothing usable, and a list, a pair list, a string and a number).
  - **Personal data is the caller's filter**: a heading comes from the file's CONTENT and was
    never checked, and this module cannot tell a name from a word. `offer_consult_documents`
    therefore passes **no** sections; a host hands over only the headings it filtered.
  - Tests: `tests/unit/test_consult_documents_sections.py` covers:
    - the twin: sections under their titles; control: without them, none;
    - byte identity (control: one real section moves the digest);
    - a planted call, an excerpt fence, a quote and a line break in a section, all defanged;
    - a long section cut to 60;
    - the per-document ceiling counted;
    - the character twin: 3 × 12 sections of 60 characters give exactly 1200 characters of text
      listed, 16 counted; control: the rendered lines are longer than 1200, so the unit is the
      text;
    - `offer_consult_documents` never putting the store's headings in the description (control:
      the store does return them).
  - **Mutations, by hand** (anchor `grep -cxF` = 1, `ast.parse`, red, reverted):
    - the sections never rendered (`if isinstance(sections, Mapping) else ([], 0)` →
      `if False else ([], 0)`) → `test_twin_the_description_lists_each_section_under_its_title`
      red, with the four other section tests and the control half of all 36 byte-identity cases
      (41 failed, 1 passed);
    - the character budget switched off (`if len(label) > budget:` → `if False:`) →
      `test_TWIN_the_total_ceiling_is_in_CHARACTERS_of_section_text_the_guards_unit` red.

- **`consult_documents`: a second gate in HYBRID mode, on lexical EVIDENCE.** Among the passages
  that clear the hybrid floor, at least one must share the question's words (its store-side
  `lexical_score` ≥ `DocumentsAccess.lexical_evidence_floor`), or the reading is *nothing
  relevant*. `lexical_evidence_floor` is **required** with no default, like the two floors (`0`
  switches the gate off). The gate reads the SET that cleared the floor, never only its first
  passage; it only decides — what is shown, and in which order, is unchanged; it does not apply
  to a lexical result; and the word test is the store's own, under the index's fold (*Sábado* =
  *sabado*). `ConsultRecord` gains `cut_by` (`floor` | `lexical_evidence`, closed:
  `VALID_CUTS`), `lexical_evidence` and `lexical_scores` (parallel to `scores`). **Breaking** for
  a caller that builds `DocumentsAccess`: the new field is required.
  **Risk, declared:** a passage that answers purely by paraphrase — no word in common with
  either text searched — is now *nothing relevant*; `test_PRICE_*` produce that loss on purpose
  (in memory and on Postgres). Why a gate and not a higher floor: a topic-only match can carry an
  unanswerable question over the fused floor, and on a reference host the zero-loss floor of one
  corpus cut real answers in another.

- **`cogno_cortex.skills.consult_documents`** — the first GENERIC skill shipped with the framework
  (extra `documents`, which pulls `cogno-engram`): searches a `cogno_engram.DocumentStore` on
  demand and returns passages with provenance (`id · document › section · page`), or says plainly
  that nothing in the documents is relevant. Business-free by construction: the store, the
  embedder, the owner key and the reader's profile arrive injected in ONE `DocumentsAccess`
  (metadata key `documents_access`); the model fills only `query`, and a `profile`/`owner_key` it
  invents is dropped. Two searches — the contact's own words and the model's query — fused by the
  MAXIMUM per passage; the floor is a parameter with TWO required values (hybrid / lexical), chosen
  by the store's `kb_embed_space_unavailable` mark or by a failed embedding, and the two searches
  are always on one scale. An embedder failure degrades to words and never fails the turn; a store
  failure is an error that says not to read it as an absence. `describe_documents` (pure) builds
  the tool description from the readable titles, sanitised; `offer_consult_documents` returns
  `None` when the reader has nothing readable. One content-free `ConsultRecord` per execute is
  appended to a list the host pre-placed — the channel for the query-embedding usage, because
  `CortexDispatcher` carries only the result text to `ToolResult`. See
  `docs/CONSULT_DOCUMENTS.md`.
- CI: the unit job installs `cogno-engram[postgres]` from git; a new `integration-postgres` job
  runs the skill against the real `PostgresDocumentStore` (pgvector service), so that leg runs in
  public instead of skipping.

### Fixed (docs)

- `docs/HOST_INTEGRATION.md` said `SkillResult.usage` could be fed to the meter; through
  `CortexDispatcher` it never reaches the host (`ToolResult` has no usage field). Now said, with
  the pre-placed-sink pattern as the way a skill hands usage back.

## 0.1.0 — 2026-07-25

First public release on PyPI.

The in-process skills framework for the Cogno stack — author skills as BaseTool + manifest, rank them against NER tags, execute via a provider bus, discover from disk, and bridge to cogno-anima's tool contract via CortexDispatcher. The framework, not the skills; infra-agnostic.
