# Logging in cogno-cortex

This library follows the Cogno house rule: **libraries emit, the host configures.**

- Every module that logs takes its logger from `logging.getLogger(__name__)` and emits lazy
  `key=value` messages. The library installs **no** handlers/formatters and never
  calls `basicConfig`.
- The host attaches its handler and sets the level per package, e.g.
  `logging.getLogger("cogno_cortex").setLevel(logging.INFO)`.

## Level policy
- **ERROR** — two lines only, from the check of a PDF reader before a host uses it:
  `event=documents_extractor_unverified error=<ExceptionType>` when its self-check failed and
  `event=documents_extractor_unsafe doors=<socket,raw_socket,open,memory,inherited>` when a door
  measured open. The package is there and the host is left without its PDF reader. Nothing else is an
  ERROR: the bus raises `SkillNotFoundError` / `RuntimeError` (no provider); `CortexDispatcher` maps an
  unknown tool to a recoverable `ToolResult(ok=False)`. The host decides how to surface failures.
- **WARNING** — recoverable issues only: `event=skill_import_failed file=<file|->
  error=<ExceptionType>` when a skill `.py` fails to import (the loader skips it and continues);
  `event=skill_load_failed skill=<folder|-> error=<ExceptionType>` when a skill's folder could not
  be read (it is skipped, the others load). Never the exception's text, which may quote the file;
  `event=skill_undeclared skill=<folder|-> used=destructive` when a `SKILL.md` gives neither
  `mutating` nor `destructive` (the skill loads as one that writes and must be confirmed first);
  `event=skill_contradicted skill=<folder|-> field=<mutating|destructive> used=true count=<n>` when a
  `SKILL.md` says two things of a flag, in another format's words or in a second block of fields (the
  strict reading is used; `n` values are against the flag as it was given);
  `event=skill_loosened skill=<folder|-> fields=<destructive,mutating>` when a folder read again by
  `register_all` no longer declares a flag that the skill it replaces had (it is replaced all the same);
  `event=skill_name_repeated name_sha=<16 hex> count=<n>` when `n` skills came with one name (folders
  of one root are all refused; in `register_all` the first stays and the later one is refused);
  `event=skill_field_invalid skill=<folder|-> field=<field> used=<true|5|default>` when a
  `SKILL.md` field (`mutating`, `destructive`, `priority`, `name`, `description`, `version`,
  `provider`) could not be read and what stands in its place was used (never the value; the
  folder's name only when it is a plain identifier);
  `event=skill_result_invalid skill=<name|-> field=needs_confirmation used=false` when a skill
  answered with something that is not a boolean there (never the value);
  `event=consult_documents_embed_unavailable error=<ExceptionType|width>` when the
  question could not be embedded (the search degrades to words);
  `event=consult_documents_search_failed error=<ExceptionType>` when the document
  store raised (the tool answers with an error; when it raised in the wider search for sections to suggest,
  the answer stays and no section is recorded);
  `event=consult_documents_whole_read_failed error=<ExceptionType>` when reading a document
  WHOLE raised (the answer keeps the passages the search found; the record carries
  `whole_read_unavailable`);
  `event=consult_documents_read_failed error=<ExceptionType>` when a continuation
  (`document` + `after`) raised (the tool answers with an error). Never an id, a title or text.
  `event=web_search_pii_blocked types=<count>` / `event=web_fetch_pii_blocked types=<count>` when
  a query or a URL carried personal data (nothing was sent; no digest is logged);
  `event=web_search_quota_exceeded query_sha=<16 hex>` when the host's allowance refused;
  `event=web_search_failed query_sha=<16 hex> error=<ExceptionType>` when the provider raised;
  `event=web_fetch_refused reason=<closed label> host=<host name|->` when a fetch guard refused;
  `event=web_fetch_failed error=<ExceptionType>` when the transport raised. Never a query, a URL,
  a path, a title, a snippet or page text.
  `event=doc_catalog_source_failed error=<ExceptionType>` when the host's source of topics raised, or gave a
  set that cannot be read (the last good topics stay).
  `event=documents_unreadable error=<ExceptionType>` when the store could not say what a reader may
  read (the turn goes on without `consult_documents`);
  `event=documents_names_unreadable error=<ExceptionType>` when nobody could say which names an asker may be
  offered (no «did you mean» offers one, or the reading records no section);
  `event=documents_name_search_failed error=<ExceptionType>` when the host's rule for names raised over the
  names of documents (only an equal name counts, for that one question);
  `event=documents_rooms_unreadable error=<ExceptionType>` when the groups of a company could not be
  listed (no document may be kept to a room meanwhile);
  `event=documents_extractor_absent` when the package that reads PDFs is not installed (the host has no
  PDF reader);
  `event=documents_rate_raised configured=<n> minimum=<n>` when a configured rate was too low for the
  work to end in time;
  `event=google_workspace_failed action=<action|-> error=<ExceptionType>` when a callable of the host
  raised in the middle of a reading (the tool answers that Google is unavailable);
  `event=google_name_search_failed error=<ExceptionType>` when the host's rule for names raised (only an
  equal name counts, for that one name);
  `event=google_drive_vault_unreadable error=<ExceptionType>` when the company's grant could not be read
  (the company counts as not connected);
  `event=google_drive_ledger_failed op=<drive_files|drive_import> error=<ExceptionType>` when the use of
  the Drive could not be written down (what was read stays read);
  `event=export_report_failed kind=<statement|agenda> error=<ExceptionType>` when a report could not be
  read, drawn or kept (the tool answers with an error).
- **INFO** — `event=documents_view_refused op=<method> reason=<not_for_persona|shared_document>` when a
  persona asked for a document that is not its own, or to change the readers of one it shares;
  `event=documents_personas_expanded documents=<n> labels=<n>` per pass over the documents marked for
  every persona;
  `event=google_workspace_call action=<action|-> outcome=<outcome> count=<n>` per call of the tool, where
  `n` is how many rows there were;
  `event=google_drive_call op=<drive_files|drive_import> outcome=<outcome> count=<n>` per operation on the
  Drive, where `n` is how many requests were sent;
  `event=export_report_call kind=<statement|agenda> outcome=<outcome>` per report asked for. The outcomes
  are the closed sets `OUTCOMES` of `google.workspace` and of `google.report`, and for the Drive `ok`,
  `partial` and its `REFUSALS`.
- **DEBUG** — `event=skill_invoked name=… provider=… status=…` per bus dispatch;
  `event=web_search_done query_sha=<16 hex> results=<count> cached=<0|1>` and
  `event=web_fetch_done host=<host name> chars=<count> cached=<0|1>` per successful web call.

## What gets logged
- `cogno_cortex.bus` — DEBUG `event=skill_invoked`.
- `cogno_cortex.loader` — WARNING `event=skill_import_failed`, `event=skill_load_failed`,
  `event=skill_undeclared`, `event=skill_contradicted`, `event=skill_loosened`,
  `event=skill_name_repeated`, `event=skill_field_invalid`.
- `cogno_cortex.dispatcher` — WARNING `event=skill_result_invalid`.
- `cogno_cortex.skills.consult_documents` — the four `consult_documents_*` WARNINGs
  above (ten call sites): an exception TYPE or a width, never the question, a title or a
  passage.
- `cogno_cortex.skills.web_search` — WARNING `web_search_pii_blocked`, `web_search_quota_exceeded`,
  `web_search_failed`; DEBUG `web_search_done`.
- `cogno_cortex.skills.web_search_provider` — WARNING `event=web_search_provider_failed provider=…
  status=<HTTP status|-> error=<ExceptionType>`, `event=web_search_quota_exceeded tenant=… max=<n>`
  (the allowance's own line, beside the skill's), `event=web_quota_store_unavailable tenant=…
  error=<ExceptionType>` (unless the host passes its own notice), `event=web_search_provider_unknown
  known=…`, `event=byok_probe_error provider=… error=<ExceptionType>` and
  `event=byok_probe_inconclusive provider=… status=<HTTP status>`. Never a query or a key; `tenant` is
  the opaque id the host counts the calls against. **`httpx` logs too, and not under
  `cogno_cortex`**: one INFO line per request with the whole URL, which for a search carries the
  query. With the root logger at INFO, set `logging.getLogger("httpx").setLevel(logging.WARNING)`.
  The key is in a header and is not in that line.
- `cogno_cortex.skills.web_fetch` — WARNING `web_fetch_pii_blocked`, `web_fetch_refused`,
  `web_fetch_failed`; DEBUG `web_fetch_done`. The host NAME of the page (never its URL) is the one
  value of third-party origin a line carries: it is what an operator needs to see which site
  refused or failed.
- `cogno_cortex.skills.doc_catalog` — WARNING `doc_catalog_source_failed`: an exception TYPE, never a file's
  name, a title or text. A catalog of a folder logs nothing.
- `cogno_cortex.documents.turn` — WARNING `documents_unreadable`, `documents_names_unreadable`.
- `cogno_cortex.documents.did_you_mean` — WARNING `documents_names_unreadable`,
  `documents_name_search_failed`.
- `cogno_cortex.documents.view` — INFO `documents_view_refused`.
- `cogno_cortex.documents.company` — WARNING `documents_rooms_unreadable`; INFO
  `documents_personas_expanded`.
- `cogno_cortex.documents.intake` — ERROR `documents_extractor_unverified`, `documents_extractor_unsafe`;
  WARNING `documents_extractor_absent`, `documents_rate_raised`. Of the documents' lines none carries a
  company, a persona, a reader, an id, a title or a word of a document.
- `cogno_cortex.documents` and `cogno_cortex.documents.{readers,team,shadow}` — nothing.
- `cogno_cortex.google.workspace` — WARNING `google_workspace_failed`; INFO `google_workspace_call`.
- `cogno_cortex.google.names` — WARNING `google_name_search_failed`.
- `cogno_cortex.google.drive` — WARNING `google_drive_vault_unreadable`, `google_drive_ledger_failed`; INFO
  `google_drive_call`.
- `cogno_cortex.google.report` — WARNING `export_report_failed`; INFO `export_report_call`. Of these lines
  none carries a company, a person, a course, a file, an id, an address, a date or a token.
  **`httpx`'s own INFO line does**: it has the whole URL of each request, and there the ids of courses,
  files and calendars (a calendar's is often an e-mail address) and the name looked for in the Drive. With
  the root logger at INFO, set `logging.getLogger("httpx").setLevel(logging.WARNING)`. The token is in a
  header and is not in that line.
- `cogno_cortex.google` and `cogno_cortex.google.{access,api,calendar,classroom,people,texts}` — nothing.
- `cogno_cortex.public_profile` — nothing: what a read did is in the `ProfileRead` it returns, and a login is in
  no repr. **`httpx`'s own INFO line has it**, in the URL of each request: with the root logger at INFO, set
  `logging.getLogger("httpx").setLevel(logging.WARNING)`.
- `cogno_cortex`, `cogno_cortex.skills`, `cogno_cortex.skills._web`,
  `cogno_cortex.skills.search_history`, `cogno_cortex.skills.knowledge_search`,
  `cogno_cortex.skills.pdf_docs` and `cogno_cortex.{types,base,registry}` — nothing.

`pdf_docs` raises what `fpdf2` raises, and the message of its encoding error quotes a character of the
row it could not draw. A host that catches it logs the exception's type.

`query_sha` is 16 hex characters of SHA-256 over the normalised query: de-identification, not
secrecy — a reader who guesses a query can confirm the guess. That is why a query refused for
personal data is never digested. `name_sha` is the same digest over a skill's name as names are
compared: NFKC, characters that do not show dropped, trimmed, case-folded.

Skill arguments, payloads and prompt bodies are **never** logged (only the skill
name, provider label, and status). Token usage rides on `SkillResult.usage`, not in
logs (metering is `cogno-meter`'s job).
