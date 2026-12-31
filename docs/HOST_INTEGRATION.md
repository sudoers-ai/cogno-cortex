# Host integration — cogno-cortex

cortex turns **skills** (in-process `BaseTool` + manifest) into a **tool dispatcher**
the EGO can use. This guide maps the seams.

## 1. The pieces

| Piece | Role |
|---|---|
| `BaseTool` / `BasePromptTool` | author a skill; its Pydantic fields are the tool args. |
| `SkillManifest` | declarative metadata: tags, parameters schema, `mutating`/`destructive`, instructions. |
| `SkillRegistry` | holds manifests; `rank(tags)` orders them by NER-tag overlap. |
| `SkillBus` + `SkillProvider` | executes a skill via a provider; `LocalProvider` runs in-process. |
| `discover` / `register_all` | load skills from disk (`SKILL.md` + a `BaseTool`). |
| `CortexDispatcher` | **the bridge**: implements cogno-anima's `ToolDispatcher` (+ policy). |

## 2. Per-turn flow

```python
# once, at startup:
registry, bus = SkillRegistry(), SkillBus()
bus.register_provider(LocalProvider())
register_all(discover(skills_dir), registry, bus)

# per turn, after NER:
tags = ctx.intent.domains + ctx.intent.mandatory_tags
chosen = registry.rank(tags, max_results=5)          # narrow to the relevant skills
dispatcher = CortexDispatcher(
    registry, bus,
    names=chosen,                # omit → expose all registered skills
    backend=llm_backend,         # injected into each skill's ToolContext
    metadata={"domain": tags},   # any context the skill should see
)
await pipe.run_turn(ctx, cfg, dispatcher=dispatcher)   # cogno-soma
```

Build the dispatcher per turn (cheap) so `names`/`metadata` reflect the current turn.

## 3. Skill → tool mapping (what the EGO sees)

- `tools_schema()` = the chosen manifests as OpenAI tool defs (a manifest with no
  `parameters` falls back to a `{query: string}` schema).
- `execute(name, args)`: runs the skill via the bus; `SkillResult.ok` →
  `ToolResult(ok=True, output=str(payload), side_effect=manifest.mutating)`; a skill that
  returns `needs_confirmation=True` ran and committed nothing, so its result carries that flag
  and `side_effect=False` whatever the manifest says; a skill
  returning `status="error"` → recoverable `ToolResult(ok=False)`; an unknown name →
  recoverable `ToolResult(ok=False, error="unknown tool: …")` so the EGO self-corrects.
- **only `True` itself is a question.** `SkillResult.needs_confirmation` is a promise that nothing
  was committed, so text or a number there (`"false"`, `"true"`, `1`, `None`) is never coerced. It
  is one `event=skill_result_invalid` in the log, and each reader gets the safe answer:

  | who reads | what it gets for a value that is not a `bool` |
  |---|---|
  | the commit record (`side_effect`) | the call counts as a write that happened, when the skill writes |
  | the confirmation hold (`needs_confirmation`) | not a question: the payload is an ordinary result |
  | an idempotency guard in front (`IdempotentDispatcher`) | the call is done: the same call again, the person's yes included, is answered "already done" and does not run |
  | a call that failed (`ok=False`) | still a failure: no write, no question |

  So a skill that really asked, and answered with the text `"true"`, has its question taken for a write
  and the yes to it refused as a repeat, with nothing written. A write that runs twice is the worse
  mistake, which is why the reading goes this way; look for the event and make the skill answer `True`.
  A provider that builds a `SkillResult` from JSON converts the field itself. Code that reads a
  `SkillResult` straight from the bus compares it with `is True`: the text `"false"` is truthy.
- a skill that **raises** propagates (a bug/infra fault is not silently swallowed).
- policy: `is_mutating` / `requires_confirmation` read the manifest flags, so the
  EGO read-only mask and confirmation gate apply to skills (an unknown name is
  treated conservatively: assumed mutating, no confirmation). Registry and bus are read
  together: registered apart, a skill writes, or must be confirmed, when either says so.
- **the two flags, one rule.** On a `SkillManifest`, `mutating` and `destructive` hold a `bool`
  and only `False` itself is `False` (`None`, `0` or a word is not). A destructive skill always
  has `mutating=True`: it is masked in read-only turns, and its confirmed call is on the turn's
  commit record, so a turn that fails afterwards is not one that "wrote nothing".
- `discover()` reads both the same way: `false` (any case) is the harmless answer, and so is leaving
  ONE of the two out; `no`, `off`, an empty value, a value with a comment after it, or a key written in a
  way the parser does not read (indented, quoted, with `=`) is not. An unreadable `priority`
  becomes the default. Each is one `event=skill_field_invalid` in the log, and the other skills
  load as usual.
- a flag that seems to be given is not a flag left out: a key one slip away (`destructve: true`), a
  second field on the line (`name: x, destructive: true`), a line that starts with the name and has no
  `:` (`destructive true`), a key that holds it (`is_destructive: true`, `is_destructive true`,
  `annotations: {destructiveHint: true}`), or a line of the BODY (`destructive: true` under a
  frontmatter closed too early). A second block of fields under the first, up to the next `---`, is read
  with all of these. The flag is `True`, whatever the value, with the same event. A comment (`# …`), a
  tag and a word in a sentence give nothing.
- **of a file that says two things, the strict reading is used.** A flag given as `false` does not stand
  against a value that says otherwise, in the header or in a second block of fields: the flag's name as the
  value of another field (`policy: destructive`, `policy: [read, destructive]`), a field called read-only
  that is not a yes (`read_only: false`, `annotations: {readOnlyHint: false}`), or the flag itself in the
  second block (`destructive: true`). `policy: destructive` makes a skill that is confirmed first;
  `read_only: false` makes one that writes, and is not confirmed for that alone. Each flag is one
  `event=skill_contradicted`, with the count of the values against it. `read_only: true` beside
  `mutating: true` is said too, and frees nothing. A title, a description, a tag, a keyword, a comment and
  a sentence contradict nothing, and neither does a line of the instructions outside a block of fields. A
  sample header inside the instructions, with its `---` lines, is a second block: write the sample without them.
- a folder whose `SKILL.md` cannot be read is skipped with one `event=skill_load_failed`, and the
  others load; `load_skill_dir` raises. That is a file that is not UTF-8, and a frontmatter that is
  there and cannot be read: a title or any text before it, its first `---` missing, one that never
  closes (only a line of `---` and nothing else closes it), one that is a list, a sentence or `{...}`
  instead of one field per line. A byte-order mark, blank lines before it, spaces after a `---` and
  CRLF line ends are fine.
- **harmless is stated, never assumed.** A `SKILL.md` that gives neither `mutating` nor `destructive`
  (no frontmatter, an empty one, a name and a description, or another format's words, such as
  `policy: destructive` or `read_only: true`) is LOADED, not refused, as the strictest skill: it writes
  and must be confirmed first, with one `event=skill_undeclared`. One of the two is enough to declare
  (`mutating: false` is a read-only skill). Another format's word never makes a skill harmless, and one that
  says it is not makes it strict: see the item above on a file that says two things.
- **a name speaks for one skill.** The policy question, and a provider that runs a skill by its name,
  know nothing but the name. Folders of one root that share a `name` are ALL refused by `discover()`:
  nothing says which is right. In `register_all` and `build_dispatcher` **the first one stays**, and a
  later one of that name is refused, in one list (two roots joined, manifests built in code) or between
  two calls, the stricter one included. So list your own skills FIRST and a third party's after them.
  The same folder read again replaces itself with what the file says now, and when it declares less than it
  did (it was `destructive`, and is not) one `event=skill_loosened` names the flags. A folder is its resolved
  path (`metadata["source_dir"]`): one relative path read from two working directories is two folders, and so
  is a link that now leads elsewhere. To replace a manifest built in code, register it in a new registry and
  bus. Capitals, spaces around a name and characters that do not show make no difference. Each refusal is one WARNING, `event=skill_name_repeated`, and raises nothing: the
  application starts without that skill, or without both of one root. `SkillRegistry.register` and
  `SkillBus.register_manifest` still replace.
- to list the folders of an application that this refuses, or reads as undeclared, before it is
  deployed: run `register_all(manifests, SkillRegistry(), SkillBus())` over the list it registers (for
  skills on disk, `discover(root)` of every root, joined) with the `cogno_cortex` logger at WARNING,
  and look for `skill_load_failed`, `skill_undeclared`, `skill_contradicted` and `skill_name_repeated`.

## 4. Custom providers (shell / http / remote)

cortex ships only `LocalProvider`. Plug others via the `SkillProvider` Protocol —
they carry subprocess/network + security decisions that are host concerns:

```python
class HttpProvider:
    def supports(self, manifest): return manifest.provider_type == "http"
    async def invoke(self, manifest, context, tool_args=None) -> SkillResult: ...

bus.register_provider(HttpProvider())   # checked in registration order, first match wins
```

## 5. Composing with MCP / native tools

A persona's `allowed_modules` may mix sources. Each is a `ToolDispatcher`; merge:

```python
from cogno_anima.tools import CompositeDispatcher
dispatcher = CompositeDispatcher([cortex_dispatcher, mcp_dispatcher, native_dispatcher])
```

## 6. Feedback + metering

`SkillRegistry.apply_feedback(name, "good"|"bad"|"dangerous")` nudges a skill's
`performance_rating` (a ranking tie-breaker). cortex does not meter or price (manifest
`pricing_model`/`unit_cost` are metadata only).

`SkillResult.usage` carries token counts for LLM-driven skills — but only to a caller that
invokes the skill through the **bus** directly. Through `CortexDispatcher` it never reaches you:
`execute()` maps a `SkillResult` to cogno-anima's `ToolResult`, which carries the output text,
`ok`, `error`, `side_effect` and `needs_confirmation`, and has no usage field. A skill whose usage
must reach a ledger hands it back through a container **you pre-place** in its metadata (the
turn's metadata is copied shallowly on the way in, so a pre-placed object is the same object all
the way down) — `consult_documents` does exactly that with `DocumentsAccess.records`.

## 7. `consult_documents` (extra `documents`)

A generic skill over a `cogno_engram.DocumentStore` — see
[`CONSULT_DOCUMENTS.md`](CONSULT_DOCUMENTS.md). What you wire, per turn and per reader:

1. build a `DocumentsAccess` with YOUR store, embedder (and its `embed_model_label`), the
   owner key you composed, the reader's profile, the two floors AND the lexical evidence floor
   (`lexical_evidence_floor`, required since #10; `0` switches the gate off), the contact's raw
   turn, the turn's exposed tool names and a fresh list for the records;
2. `manifest = await offer_consult_documents(access)` — `None` means this reader has nothing
   readable: do not offer the tool (and do not list it in a scope guard's tool table);
3. `build_dispatcher([manifest], metadata={META_DOCUMENTS_ACCESS: access})` and merge it like any
   other source;
4. after the turn, each `ConsultRecord` in the list is one call: bill `embedding_tokens`
   (`usage_reported=False` means the count is UNKNOWN, not zero). The same record says which
   documents the answer's text names (`shown_documents`, `(document id, title)` pairs): read
   the source of an answer there, never out of the result's prose.

Two optional pieces, both OFF unless you set them:

- **Reading a document whole** (#13). Give the `DocumentsAccess` a budget, `max_whole_chars`
  (at least `MIN_ANSWER_CHARS`), and optionally `whole_doc_chars` (a document at most that long is
  read whole without being asked; at most the budget) and `section_mode` (`False` by default). The
  store must have `read_served` (cogno-engram #76). `__post_init__` raises on a budget without it,
  and on `whole_doc_chars`/`section_mode` without a budget. With a budget, `offer_consult_documents`
  adds the `whole`/`document`/`after` arguments to the schema; without one, the schema is
  unchanged.
- **Which passages are shown, and how `query` is written** (both off by default).
  `DocumentsAccess(candidates=…, shown=…)` chooses the passages shown by their position in the
  searches, without moving the decision that there is an answer; raise `max_answer_chars` with
  `shown`. `query_hint` is your own sentence, appended to the description of `query`. A host that
  builds the manifest itself passes it on: `consult_documents_manifest(…,
  query_hint=access.query_hint)`.
- **Sections in the description** (#12; one line per document since #14). `offer_consult_documents`
  lists titles only. To list sections, build the manifest yourself:
  `consult_documents_manifest(describe_documents(docs, tool_names=…, sections={doc.id: headings}),
  reading=access.max_whole_chars > 0)`. `sections` is keyed by document **id**, and the headings
  are document CONTENT. Hand over only headings you have already filtered for personal data, ideally
  the same ones your scope guard renders. The ceilings (`MAX_SECTION_CHARS`,
  `MAX_SECTIONS_PER_DOCUMENT`, `MAX_SECTIONS_CHARS`) are at most a guard's, so the executor never
  sees a section the guard did not.

The profile is applied by the store on every search, so the tool never reads more than the
executing access may — but choosing the profile, the owner key and the three floors is yours.
Each record says which gate produced a *nothing relevant* (`cut_by`: `floor` |
`lexical_evidence`) — see `CONSULT_DOCUMENTS.md` § *The evidence gate* — and how many passages
passed the hybrid floor by their section heading (`heading_match`, `0` when none did — either
direction, the heading in the question or the question's subject in the heading; § *The
floor's one exception*). A trace that copies the record's counts field by field needs the new
one added to see it.

**«Did you mean…?» (VQD-2(b), opt-in).** `DocumentsAccess(suggest_sections=True)` makes a
*nothing relevant* record `suggested_sections` — at most 3 section titles of the passages the
reading cut that share a non-frame word with the question (`has_evidence`, the scope guard's own
rule) — and adds `section` to the schema (pass the same flag as `consult_documents_manifest(…,
sections=True)` if you build the manifest yourself). The payload the executor reads does not
change: asking the contact, filtering the titles for personal data before showing them, and
carrying the choice to the next turn (`section="<the title>"`) are yours. Off (the default):
schema, payloads and records byte for byte. See `CONSULT_DOCUMENTS.md` § *«Did you mean…?» over
a negative*.

## 8. `web_search` and `web_fetch` (extra `web` for the fetch)

```python
from cogno_cortex import build_dispatcher
from cogno_cortex.skills.web_search import (META_WEB_SEARCH_ACCESS, WEB_SEARCH_MANIFEST,
                                            TTLCache, WebSearchAccess)
from cogno_cortex.skills.web_fetch import (META_WEB_FETCH_ACCESS, WEB_FETCH_MANIFEST,
                                           WebFetchAccess)

SEARCH_CACHE, PAGE_CACHE = TTLCache(3600), TTLCache(600)     # once per process

records = []                                                  # pre-placed, per turn
search = WebSearchAccess(provider=my_provider, scope=tenant_id, cache=SEARCH_CACHE,
                         records=records, tool_names=turn_tool_names)
fetch = WebFetchAccess(scope=tenant_id, cache=PAGE_CACHE, records=records,
                       tool_names=turn_tool_names)
source = build_dispatcher([WEB_SEARCH_MANIFEST, WEB_FETCH_MANIFEST],
                          metadata={META_WEB_SEARCH_ACCESS: search, META_WEB_FETCH_ACCESS: fetch})
```

`my_provider` is yours: anything with `async search(query, n) -> list[SearchHit]`. Enforce your
allowance in it (or in a wrapper) and raise `SearchQuotaExceeded` to refuse; bill from the records'
`provider_calls`. A ready one, over Brave Search (extra `web`):

```python
from cogno_cortex.skills.web_search_provider import (PersistedSearchQuota, QuotaSearchProvider,
                                                     build_provider)

quota = PersistedSearchQuota(my_quota_store, 200,                       # once per process
                             on_store_unavailable=my_notice)
engine = build_provider("brave", brave_key)                             # None without a key
my_provider = QuotaSearchProvider(engine, quota, tenant_id) if engine else None
```

`my_quota_store` has one method, `async take(tenant_id, utc_day, max_per_day) -> bool`, and it must be
atomic. While it does not answer the calls are counted in memory, under the same ceiling, and
`my_notice(tenant_id, exc)` hears of each one. `DailySearchQuota(200)` is the same allowance with no
store.

The skills refuse personal data in a query or a URL BEFORE your provider or any
site is reached, and the fetch refuses private addresses, odd ports, large or non-text responses
and long redirect chains. The full contract is in [`WEB_TOOLS.md`](WEB_TOOLS.md).

## 9. `search_history` and `knowledge_search`

```python
from cogno_cortex import build_dispatcher
from cogno_cortex.skills import knowledge_search, search_history

history = build_dispatcher(
    [search_history.HISTORY_MANIFEST],
    metadata={search_history.META_SEARCHER: my_searcher,          # .search(scope, query, limit=…)
              search_history.META_SCOPE: contact_scope})          # THIS contact's memories
knowledge = build_dispatcher(
    [knowledge_search.KNOWLEDGE_MANIFEST],
    metadata={knowledge_search.META_LOOKUP: my_lookup,            # .around(scope, query, audience=…)
              knowledge_search.META_SCOPE: business_scope,        # the graph everybody shares
              knowledge_search.META_AUDIENCE: reader})            # AS WHOM it is read
```

Both are read-only and neither knows a store: `my_searcher` returns `HistoryHit`s and `my_lookup` a
text already formatted for a prompt. The scope and the reader are never tool arguments, so the model
cannot pick whose data is read.

**Name the reader.** A graph shared by the whole business is built out of many contacts' private
conversations. With no `META_AUDIENCE` the tool refuses to read; `""` is a valid reader, the
narrowest one. What an audience means is the store's.

**A second path beside the lookup** (`META_SHADOW`, a `KnowledgeShadowPort`) is optional. It starts
in parallel, the turn waits for it at most until its `ceiling_s` counted from the start, and
`settle` tells it what the lookup returned, so a new way of searching is measured on real questions
while the old one answers. When its decision carries an `_answer`
(`{"text": …, "whole": bool}`) that text is the answer, and the lookup is the fallback.

## 10. A catalog of curated topics

`cogno_cortex.skills.doc_catalog` serves a handful of markdown files that ship with your agent: how
the product works, the opening hours, the return policy. It is not a skill. What a host does with it
is its own: quote the best topic in a prompt, answer a help page, put a tool of its own in front.

```python
from cogno_cortex.skills.doc_catalog import (KnowledgeCatalog, LexicalIndex, format_topic_list,
                                             tokenizer)

catalog = KnowledgeCatalog(my_folder)                 # once per process: the files are read here
index = LexicalIndex(catalog, tokenizer(my_fold))     # or any object with `async search(query, k)`

chosen = [catalog.read(name) for name in await index.search(question, k=2)]
listing = format_topic_list(catalog.topics(), tool_names=turn_tool_names)
```

- **The folder is yours, and it is read once.** A folder that does not exist is an empty catalog, with
  no line in the log: check `catalog.topics()` at start-up. An empty setting, `None` or a file is a
  `ValueError`. An edited file is seen at the next start.
- **Topics that change while the process runs** come from a `source` in the folder's place:
  `KnowledgeCatalog(source=my_source)`, a callable that answers the files there are now as
  `(file name, text)`. It is asked on every `topics()` and `read()`: answer the very same object until a file
  changes, and nothing is parsed or counted again. While it raises, the last good set stays, with a WARNING at
  each call. Watching the folder, and how much of it is read, is yours. `read` answers `None` for a topic that
  left after the index found it.
- **One fold.** `my_fold` is the function your application already compares text with. The same
  callable folds the files and the question.
- **`format_topic_list` passes the prompt guard; a `DocEntry` does not.** Whoever writes a `title` or a
  `content` in a prompt runs it through `cogno_anima.security.prompt_guard.sanitize_untrusted` with
  the turn's tool names, as `consult_documents`, `web_search` and `web_fetch` do with what they
  read. Curated text is still text from a file.
- **For documents people upload**, with an owner, readers and passages, this is the wrong tool:
  see § 7.

## 11. Two documents as PDF (extra `pdf`)

`cogno_cortex.skills.pdf_docs` draws a statement of amounts and an agenda. It is the last step of a
report tool of yours, never the tool: who may ask, which rows they may see, the confirmation, the
file's name and the link are decided before and after it.

```python
from functools import partial
from cogno_cortex.skills.pdf_docs import (PdfLabels, Statement, StatementRow, format_cents,
                                          render_statement)

GERMAN = PdfLabels(statement="Kontoauszug", period="Zeitraum", total="Summe",
                   statement_columns=("Tag", "Text", "Kunde", "Betrag"),
                   generated=lambda at: f"Erstellt am {at:%d.%m.%Y}",
                   day=lambda day: f"{day:%d.%m.%Y}",
                   money=partial(format_cents, symbol="EUR ", thousands=".", decimal=","))

pdf = render_statement(Statement(name, "März 2026", tuple(rows)), generated_at=now, labels=GERMAN)
```

- **`generated_at` is required and is the only date.** Pass the instant of the request, with its time
  zone (`datetime.now(timezone.utc)`; a date without one is a `ValueError`): the same rows and the
  same instant give the same bytes on any machine, so a second run can be compared with the first.
- **Amounts are integer cents**, signed, all the way.
- **Only Latin-1 is drawn.** On any other character `fpdf2` raises, and the message quotes it. The euro
  sign is one of them, in a `symbol` too: write `EUR`. Replace what the font lacks (an emoji in a
  contact's name) before you call, and log the exception's type.
- **Rendering is synchronous work.** For a long statement call it off the event loop
  (`asyncio.to_thread`).

## 12. A company's documents (extra `documents`)

§ 7 searches documents for an owner and a reader that you name. `cogno_cortex.documents` is what names them
when a company has several personas, several roles and group chats. The contract is in
[`COMPANY_DOCUMENTS.md`](COMPANY_DOCUMENTS.md).

```python
from cogno_cortex.documents.team import META_TEAM_DOCUMENTS, TeamDocuments
from cogno_cortex.documents.turn import documents_for_turn
from cogno_cortex.documents.view import PersonaDocumentView

# once (READERS, RULES, SETTINGS and WORDING are your ReaderRules, CompanyDocuments, TurnSettings and TeamWording):
store = PersonaDocumentView(my_store, READERS, max_documents=200)

# per turn, before the tools are composed:
room = READERS.room_profile(company_id, group) if in_a_group else None      # None: a private conversation
turn = await documents_for_turn(
    store, settings=SETTINGS, embedder=embedder, company_id=company_id, persona_id=persona_id,
    role=role, room=room, seal=my_seal, user_text=raw_turn, tool_names=names)
sources = [] if turn is None else [turn.source]                             # None: nothing to read, no tool

team = {META_TEAM_DOCUMENTS: TeamDocuments(                                 # metadata of the four team tools
    store=store, company_id=company_id, role=role, room=room, seal=my_seal, arrangers=frozenset({"OWNER"}),
    rules=RULES, wording=WORDING, registry=personas, caller_id=user_id)}
```

1. Build one `ReaderRules` with your roles, the least privileged one and the name of a group chat's profile.
   Every other piece takes it.
2. Wrap the store ONCE, where you build it. Callers keep asking by `owner_key(company, persona)` and a bare
   profile. The team's tools write, so theirs cannot be a read-only handle.
3. `role` is the role you resolved for the person; `room` is the group chat's profile, or `None` in a private
   conversation. In a group the room is the reader, whatever the role of who wrote, and the team's tools show,
   change and delete only what the room reads.
4. `seal` takes a store and returns one that answers as if the documents no model may read were not in it,
   and passes everything else on, the writes included. When there are none, write `model_reads_every_document`
   (`cogno_cortex.documents.readers`): `None` is refused.
5. Keep `turn.records`: after the turn, `consult_trace` turns them into numbers and `report_consult_usage`
   hands you what each call spent.
6. The three team tools that write are declared `mutating`, and the deletion `destructive`. Your confirmation
   gate holds them.
7. A panel calls the same `CompanyDocuments` the tools call. Turn its `reason` codes into your own words.

**«Did you mean: A / B?»** (`cogno_cortex.documents.did_you_mean`) goes after the turn. For the sections a
reading cuts it needs `TurnSettings(suggest_sections=True)` and, in the call above,
`documents_for_turn(…, withheld=my_withheld)`:

```python
# after the executor, when the turn had documents (`turn` is the DocumentsTurn above, or None):
who = dict(company_id=company_id, persona_id=persona_id, role=role, room=room)         # as in the turn, exactly
names = await readable_names(store, readers=READERS, seal=my_seal, withheld=my_withheld, tool_names=names_of_tools,
                             asked=raw_turn, search_name=shared_words, **who)
offer = offer_for_turn(ctx, names, records=turn.records if turn else [], executions=ctx.turn_executions,
                       reply_taken=somebody_else_wrote_the_reply, asked=raw_turn, search_name=shared_words)
question = question_text(offer, WORDS[language], asked=raw_turn, guard=my_guard)       # "" when there is none
reply, removed = with_question(reply, question, WORDS.values())
state["offer"] = offer_record(offer, now=time.time())                                  # None forgets the last one

# the next message, before the scope guard:
pending = None
if state.get("offer"):
    now_read = await readable_names(store, readers=READERS, seal=my_seal, withheld=my_withheld,
                                    tool_names=names_of_tools, **who)
    pending = pending_offer(state["offer"], names=now_read, now=time.time(), life=LIFE)
if pending:
    pick = picked(raw_turn, pending["options"], ANSWER_RULES)
    stamp_pending_ask(pending_ask(pending["options"], ANSWERS, tool_names=names_of_tools), ctx.metadata)
    context = executor_block(pending["options"], pick, ANSWERS, tool_names=names_of_tools) + "\n" + context
```

1. `who` is the asker of THIS turn, resolved by you, and in a group chat the room. The names of one asker are
   never kept for another: its key goes into the record, and a record with another key, or with a name this asker
   may not be told any more, is nothing. The key is of a reader and not of a person, so two people of one role have
   one: keep `state` with the conversation.
2. `my_withheld(document)` answers `False` for a document whose name may be in a question, and anything else keeps
   it back. Write `every_name_may_be_offered` only when no document of yours is of that kind. Give the same rule to
   `documents_for_turn`, which requires it with `suggest_sections`. A document kept back that was indexed by another
   embedder still changes which sections are offered.
3. Leave `asked` out, in both calls, for the sections the reading cut and nothing else. With it, the headings are
   compared with what the person wrote, by your `search_name`, and the close ones are tried as the tool opens
   them, at most `MAX_TRIED` searches of the store. Without a `search_name` only an equal name counts.
4. Call `offer_for_turn` with the same arguments before the voice writes, if you tell the voice that a question
   follows. The decision is then one, and no voice announces a question that does not come. Never show it
   `offer.outcome`: that is for your numbers, and says to whoever reads it that a name was kept back.
5. `my_guard` is your check of a text that goes back to a person. Without one the question says «that».
6. `state` has names of documents in it. Keep it with the conversation, and put `offer_trace(offer)` in a trace:
   it has numbers only.
7. When the scope guard refused the message, the executor did not run and nobody read the names: keep
   `carry_offer(pending, life=LIFE, consumed=False)`.
8. A pick opens nothing. The executor asks `consult_documents` for the section, as this reader, and the store
   decides again.
9. Titles with numbers («Level 2 - Knots», «T4.17 - Ropes») ask nothing more of you. `picked` reads the numbers
   and the codes itself: the name your `search_name` is sure of is refused when the answer gives it another
   number. When your rule is sure of none and the answer has no number, it is called once more, with the same
   ids and each title without its numbers: «ropes» is «T4.17 - Ropes», when no other title has that word.

## 13. A company's Google account (extra `web`)

`cogno_cortex.google` reads the account one company connected, for one person of it at a time. The contract is in
[`GOOGLE_ACCOUNT.md`](GOOGLE_ACCOUNT.md).

1. Write the texts once: a `WorkspaceTexts` with every row of `WORKSPACE_TEXTS`. It does not build with one
   missing, so build it when the program starts.
2. On each turn, build a `WorkspaceAccess` for the person who is writing and put its dispatcher beside the
   others. The role is the one your host resolved. `teacher_key` and `calendar_key` come from the field only an
   administrator writes, never from something the person can change. Check a key with `teacher_key_entries`,
   `teacher_key_refusal` and `calendar_key_refusal` where it is typed, and say their codes in your own words:
   `primary` is refused there (`key_is_alias`), because no reading opens it.

   ```python
   access = WorkspaceAccess(
       company_id=company_id, role=role, roles=roles, granted=granted, scopes=scopes, token=token_of,
       http=google_http(), clock=clock, zone=zone, limits=limits, texts=texts, other_tools=other_tools,
       teacher_key=teacher_key, calendar_key=calendar_key, fold=fold, search_name=search_name, said=text)
   sources.append(workspace_dispatcher(access))
   ```

   Each number of `WorkspaceLimits` is yours and none has a default. `max_rows` and `max_answer_chars` are how
   long an answer may be, whatever the account holds: they bound what the model reads and what it costs. The
   grades of a course are read up to where the answer ends, and so is their total. If a person may ask how many
   there are in a large one, pass `every_assignment_read=True`: every assignment is named and every submission
   counted, inside the same two numbers, for one list of requests for each assignment.
3. `granted` is the set of scopes of the company's grant, `None` when there is none. Keep the tool on the table
   in that case: it says that Google is not connected, which an absent tool cannot.
4. After the turn, `report_google_usage(access.records, on_usage)` tells you each call that reached Google.
5. For a panel, build one `GoogleDrive` and pass the role on every call. Turn its codes into your own words, and
   hand the bytes of `fetch` to the door an upload goes through.
6. For `export_report`, put a `ReportDesk` in the metadata under `META_REPORT_DESK`. Its manifest is
   `destructive`, so the confirmation gate of the turn holds the call until the person says yes; do not lower it.
   `max_days` is the longest period you make a report of. The `render` of a form runs in a thread. The payload is
   the address of the file: attach it, and do not have it recited.
7. `httpx` logs the whole address of each request at INFO, ids of calendars included. Set
   `logging.getLogger("httpx").setLevel(logging.WARNING)`.

## 14. What stays yours

Concrete skills (the product), shell/http/remote providers, persona selection
(`cogno-persona`), RBAC, metering, MCP transport. cortex is the framework; you bring
the skills and the policy.
