# cogno-cortex

**The in-process skills framework for the Cogno stack.**

A *skill* is a richer thing than a tool: a `BaseTool` implementation **+** a
`SkillManifest` (tags, policy flags, instructions) for discovery and ranking.
cortex is the layer that authors, discovers, ranks and executes skills — and then
**bridges them to a plain tool** via `CortexDispatcher`, so the EGO / `cogno-soma`
see ordinary tools and never know what a "skill" is.

cortex ships the **framework, not the skills** (like `cogno-persona` ships the
store, not the personas). It is infra-agnostic: in-process execution only; shell /
http / remote providers are a host seam.

```
SKILL.md + BaseTool ─▶ SkillRegistry.rank(NER tags) ─▶ CortexDispatcher
                                                              │ (implements
                                                              ▼  cogno-anima's
                                              soma.run_turn(dispatcher=…) → EGO
                                                                 ToolDispatcher)
```

## Install

```bash
pip install cogno-cortex      # pulls cogno-anima + cogno-synapse + cogno-homeo + pydantic
```

> The sibling cogno libs (`cogno-anima`, `cogno-synapse`, `cogno-homeo`) are on PyPI,
> so `pip install` pulls them automatically; CI installs them from git to test against
> their `main` (see `.github/workflows/ci.yml`).

## Author a skill

```python
from cogno_cortex import BaseTool, SkillResult, ToolContext

class MathTool(BaseTool):
    a: float
    op: str          # the Pydantic fields ARE the tool arguments
    b: float

    @property
    def name(self): return "math"
    @property
    def description(self): return "Basic arithmetic."

    async def run(self, ctx: ToolContext) -> SkillResult:
        val = {"+": self.a + self.b, "*": self.a * self.b}[self.op]
        return SkillResult(skill_name=self.name, payload=val)
```

Pair it with a `SKILL.md` (frontmatter: `name`, `description`, `tags`, `priority`,
`mutating`, `destructive` + operational instructions in the body) in a directory,
and `discover()` loads it. The frontmatter starts the file: one that is out of its place, or that
cannot be read, refuses the folder, and a file that gives neither `mutating` nor `destructive` is a
skill that writes and is confirmed first: a skill that only reads says `mutating: false`. Any other
value is a skill that writes. `destructive` is read the same way: any value but `false` is a skill to
be confirmed first, and a destructive skill always writes. With one of the two given, the other is
`false`. A file that says two things (`destructive: false` and `policy: destructive`) gets the strict
reading. Two folders of one name are both refused; in `register_all` the first skill of a name stays.

## Wire it to the EGO

```python
from cogno_cortex import (SkillRegistry, SkillBus, LocalProvider,
                          CortexDispatcher, discover, register_all)

registry, bus = SkillRegistry(), SkillBus()
bus.register_provider(LocalProvider())
register_all(discover("./skills"), registry, bus)

chosen = registry.rank(ctx.intent.domains + ctx.intent.mandatory_tags)   # NER-driven
dispatcher = CortexDispatcher(registry, bus, names=chosen, backend=llm_backend)

# hand it straight to cogno-soma:
await pipe.run_turn(ctx, cfg, dispatcher=dispatcher)
```

`CortexDispatcher` implements cogno-anima's `ToolDispatcher` **and**
`ToolPolicyDispatcher`: `tools_schema()` renders the chosen manifests; `execute()`
runs the skill and maps `SkillResult → ToolResult`; `is_mutating` / `requires_confirmation`
read the manifest flags so the EGO's read-only mask + confirmation gate work for
skills too.

When you are not ranking — you already know which manifests this turn gets — the four
assembly statements are `build_dispatcher`:

```python
from cogno_cortex import build_dispatcher

dispatcher = build_dispatcher(manifests, backend=llm_backend, metadata={"scope": scope})
```

It builds a fresh registry + bus per call, wires a `LocalProvider` (pass `providers=` for
your own), registers every manifest on **both** halves, and returns the bare
`CortexDispatcher`. The two halves are the reason it exists: registering in one and
forgetting the other is silent in opposite directions — a skill that ranks and cannot run,
or one that runs and is never offered. It decides nothing; a caller that gates writes or
filters by tenant wraps the result.

## Skills + MCP + native tools together

A persona may draw tools from several sources at once. Each source is a
`ToolDispatcher`; merge them with `cogno_anima.tools.CompositeDispatcher`:

```python
from cogno_anima.tools import CompositeDispatcher
dispatcher = CompositeDispatcher([cortex_dispatcher, mcp_dispatcher, native_dispatcher])
```

The `ToolDispatcher` contract is the unifier — skill / MCP / native are just
sources behind it. The persona declares modules **by name**; the host resolves each
to a source and composes.

## Generic skills (behind extras)

cortex ships the framework and, behind an extra each, the rare skill that is pure MECHANISM —
it knows no tenant, persona, plan or price, and takes everything that decides who may read what
as an injected parameter. Nothing under `cogno_cortex.skills` is imported by `import cogno_cortex`.

| Skill | Extra | What it does |
|---|---|---|
| `consult_documents` | `documents` (pulls `cogno-engram`) | searches a `cogno_engram.DocumentStore`: passages with provenance, or an honest "nothing relevant"; with a budget, reads a document WHOLE (#13) |
| `web_search` | none | searches the public web through a `SearchProvider` the host injects (title, URL, snippet per hit); refuses a query that carries personal data before the provider is called |
| `web_fetch` | `web` (`httpx`, `trafilatura`) | downloads ONE public page and returns its main text, behind SSRF guards (public addresses only, pinned connection, ≤3 redirects, 2 MB, 10 s, HTML/plain text only) and the same personal-data refusal |
| `search_history` | none | searches what THIS contact said before through a `HistorySearcher` the host injects: one dated line per hit, or an honest "nothing found" |
| `knowledge_search` | none | looks up the relations the business has recorded through a `KnowledgeLookup` the host injects, read AS the reader the host names; refuses to read when no reader is named |

```bash
pip install "cogno-cortex[documents]"
```

```python
from cogno_cortex import build_dispatcher
from cogno_cortex.skills.consult_documents import (
    META_DOCUMENTS_ACCESS, DocumentsAccess, offer_consult_documents)

records = []                                   # pre-placed: one ConsultRecord per call
access = DocumentsAccess(store=store, embedder=embedder, embed_model=label,
                         owner_key=owner, profile=reader_profile,
                         hybrid_floor=H, lexical_floor=L,        # required — calibrate them
                         lexical_evidence_floor=E,               # required too; 0 = off
                         user_text=raw_turn, records=records)
manifest = await offer_consult_documents(access)   # None → nothing readable → not offered
if manifest is not None:
    source = build_dispatcher([manifest], metadata={META_DOCUMENTS_ACCESS: access})
```

The full contract — floors, the two fused searches, the record, what the host owns — is in
[`docs/CONSULT_DOCUMENTS.md`](docs/CONSULT_DOCUMENTS.md). Three things a host wires beyond the
snippet above, each OFF until it asks (the wiring is in
[`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 7):

- **the whole-document read** (#13): `DocumentsAccess(max_whole_chars=…, whole_doc_chars=…)`
  reads the documents of the shown passages whole, up to a budget, and adds the optional
  `whole`/`document`/`after`/`within_document` arguments to the schema (the last searches the
  query inside one named document, so the model jumps to a subject deep in a long document
  instead of paging everything before it); it needs a store with `read_served`
  (cogno-engram #76) and is checked when the access is built;
- **the sections in the tool description** (#12, grouped by document since #14):
  `describe_documents(docs, sections={doc_id: headings})`. `offer_consult_documents` passes none,
  because a heading is document CONTENT and filtering personal data out of it is the host's job;
- **the section heading as evidence** (#15, both directions since #17) needs no wiring: a passage
  under the hybrid floor passes when its heading and the question name each other, and
  `ConsultRecord.heading_match` counts them;
- **«did you mean…?» over a negative** (off by default): `DocumentsAccess(suggest_sections=True)`
  makes a *nothing relevant* reading record the section titles it cut that share a content word with the
  question, and adds an optional `section` argument to the schema that reads the one chosen.
  With it off, the schema, every payload and every record field are byte for byte what they
  were. The question a contact reads is the host's to write;
- **the documents an answer names** (0.1.1) needs no wiring either:
  `ConsultRecord.shown_documents` carries one `(document id, title)` pair per document the
  answer's text shows, so a host that wants to cite a source reads the record and never parses
  the text.

Since #17 the skill imports `cogno_anima.stages.scope_options` (the shared frame-word list). That
module exists from cogno-anima 0.1.1 on, and `pyproject.toml` says so: `cogno-anima>=0.1.1,<0.2`.

`web_search` and `web_fetch` are read-only and take everything that is policy from the host: the
search provider and its key, the allowance (raise `SearchQuotaExceeded`), the cache and its scope,
the record list. A host that wants no engine client of its own takes the ready one
(`cogno_cortex.skills.web_search_provider`, extra `web`): Brave Search, a daily allowance in memory or
over a store, and a probe of the key. Wiring: [`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 8; contract:
[`docs/WEB_TOOLS.md`](docs/WEB_TOOLS.md).

`search_history` and `knowledge_search` are the pull half of a memory whose push half is the recall
a prompt is built with: the executor can go and look before it says there is no record. The model
fills a query; whose history, which graph and which reader come from the host. Wiring:
[`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 9.

### Pieces under a skill

Not skills: no tool, no manifest, nothing a model calls. They are what a skill, or a prompt, of yours
is built over.

| Module | Extra | What it does |
|---|---|---|
| `doc_catalog` | none | a closed catalog of curated markdown topics from a folder you give, a deterministic ranking over them (`LexicalIndex`, or any `KnowledgeIndex` of yours), and the list of topics a model reads |
| `pdf_docs` | `pdf` (`fpdf2`) | a statement of amounts and an agenda as PDF bytes: pure, the same data is the same bytes, and every word on the page is a parameter (`PdfLabels`) |
| `cogno_cortex.public_profile` | `web` (`httpx`) | what ONE public GitHub profile shows, with no key: whose it is, its bio, and whether it follows one account and starred one repository. A fact it could not read is `None`, never a "no" ([`docs/WEB_TOOLS.md`](docs/WEB_TOOLS.md)) |

```python
from cogno_engram.textfold import fold          # or yours: one fold for the whole application
from cogno_cortex.skills.doc_catalog import KnowledgeCatalog, LexicalIndex, tokenizer

catalog = KnowledgeCatalog("./topics")                       # one topic per *.md, read once
index = LexicalIndex(catalog, tokenizer(fold))
names = await index.search("when are you open?", k=2)        # names, best first
topic = catalog.read(names[0]) if names else None            # a key, never a path
```

Wiring: [`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 10 and § 11.

## A company's documents

`cogno_cortex.documents` (extra `documents`) decides who reads which document before `consult_documents`
searches: a company owns the document, personas use it, and roles or group chats read it. A role nobody
declared is the least privileged one, and a reader with nothing to read gets no tool at all.

```python
import asyncio
from cogno_engram.adapters.in_memory import InMemoryDocumentStore
from cogno_cortex.documents.company import CompanyDocuments
from cogno_cortex.documents.readers import ReaderRules, company_owner_key, owner_key
from cogno_cortex.documents.view import PersonaDocumentView

readers = ReaderRules(roles=("VISITOR", "STAFF", "OWNER"), least="VISITOR", room="ROOM")
rules = CompanyDocuments(readers=readers, one_persona=None, never_read_by=None, is_target=None)

async def main():
    store = InMemoryDocumentStore(embedding_dim=8)
    labels = rules.new_labels(["STAFF"], title="Belay manual", personas=["GUIDE"], registry={"GUIDE": object()})
    await store.create_document(company_owner_key("gym"), title="Belay manual", profiles=labels,
                                media_type="text/markdown")
    view = PersonaDocumentView(store, readers, max_documents=100)
    guide = await view.list_documents(owner_key("gym", "GUIDE"))
    other = await view.list_documents(owner_key("gym", "CASHIER"))
    print([(doc.title, doc.profiles) for doc in guide], other)

asyncio.run(main())   # [('Belay manual', ('STAFF',))] []
```

Two arguments of a turn have no default, because forgetting one would open a document: `room`, the group chat
the turn is in, where everybody reads the answer, and `seal`, which takes out what no model may read. The whole
contract is in [`docs/COMPANY_DOCUMENTS.md`](docs/COMPANY_DOCUMENTS.md), and the wiring in
[`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 12.

### «Did you mean: A / B?»

A search that found nothing is often one name away from the answer. `documents.did_you_mean` offers that name,
only out of the documents this asker reads, and reads the answer. The words are yours.

```python
import asyncio
from cogno_engram.adapters.in_memory import InMemoryDocumentStore
from cogno_engram.documents import KbChunk
from cogno_cortex.documents.did_you_mean import (DidYouMeanWording, did_you_mean, every_name_may_be_offered,
                                                 question_text, readable_names, shared_words)
from cogno_cortex.documents.readers import (ReaderRules, company_owner_key, model_reads_every_document,
                                            persona_label)
from cogno_cortex.documents.view import PersonaDocumentView

readers = ReaderRules(roles=("VISITOR", "STAFF", "OWNER"), least="VISITOR", room="ROOM")
words = DidYouMeanWording("I found nothing on {what}. Did you mean: {options}?", unnamed="that")
asked = "the BELAY guide"

async def main():
    store = InMemoryDocumentStore(embedding_dim=8)
    for title, role, sections in (("Staff manual", "STAFF", ("Belay checks", "Opening hours")),
                                  ("Owner's book", "OWNER", ("Belay accidents", "Accounts"))):
        owner = company_owner_key("gym")
        doc = await store.create_document(owner, title=title, media_type="text/markdown",
                                          profiles=[persona_label(role, "GUIDE")])
        new = await store.begin_version(owner, doc.id, sha256=title, embed_model="mine@8", size_bytes=1)
        await store.add_chunks(owner, doc.id, new.version, [
            KbChunk(i, f"{title} › {name}\n\nThe text.", (title, name), None, [1.0] * 8)
            for i, name in enumerate(sections)])
        await store.commit_version(owner, doc.id, new.version, pages=0)     # published: only now is it read
    view = PersonaDocumentView(store, readers, max_documents=100)
    for role in ("STAFF", "VISITOR"):
        names = await readable_names(view, readers=readers, company_id="gym", persona_id="GUIDE", role=role,
                                     room=None, seal=model_reads_every_document,
                                     withheld=every_name_may_be_offered, asked=asked, search_name=shared_words)
        offer = did_you_mean(asked, names, search_name=shared_words)
        print(role, offer.outcome, question_text(offer, words))

asyncio.run(main())
# STAFF offered I found nothing on that. Did you mean: Belay checks?
# VISITOR not_allowed
```

The staff member is offered the one section they read, and not the owner's, which is as close. Only what
`consult_documents` opens is offered: a section with a text of its own, never a title. The visitor
gets no question at all, as when nothing is close. `room`, `seal` and `withheld` have no default: each one
says who else reads the question, or which name may not be in it. The contract is in
[`docs/COMPANY_DOCUMENTS.md`](docs/COMPANY_DOCUMENTS.md).

## A company's Google account

`cogno_cortex.google` (extra `web`) reads one company's Google account for the people of that company, each as
far as the company says: a coordinator every course and calendar, a teacher the courses they teach and the one
calendar linked to them, anybody else nothing. It writes nothing to Google. The tool `google_workspace` covers
Classroom and Calendar, `GoogleDrive` brings a file to a panel, and `export_report` hands a PDF to whoever asked
for it, after they said yes. The connection, the token, the roles, the numbers and every sentence are yours.

```python
import asyncio
import httpx
from cogno_cortex.google.api import ScopeRules, google_http
from cogno_cortex.google.drive import GoogleDrive, nothing_is_metered

def google(request):                        # stands in for Google; leave `transport` out to ask the real one
    return httpx.Response(200, json={"files": [
        {"id": "1a2b3c4d5e", "name": "Glazes.pdf", "mimeType": "application/pdf", "size": "2048"}]})

async def granted(company_id):              # the scopes this company consented to, or None
    return {"pottery": frozenset({"drive.readonly"})}.get(company_id)

async def token(company_id):
    return f"the access token of {company_id}"

drive = GoogleDrive(
    granted=granted, token=token, scopes=ScopeRules(needs={"drive": ("drive.readonly",)}),
    http=google_http(transport=httpx.MockTransport(google)), importers=frozenset({"OWNER"}),
    on_usage=nothing_is_metered, max_bytes=10_000_000, timeout_s=15, download_timeout_s=120,
    page_size=50, max_query_chars=100)

async def main():
    page = await drive.list_files("pottery", role="OWNER")
    print([file.name for file in page.files], page.complete)

asyncio.run(main())   # ['Glazes.pdf'] True
```

The whole contract is in [`docs/GOOGLE_ACCOUNT.md`](docs/GOOGLE_ACCOUNT.md), and the wiring in
[`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) § 13.

## What stays at the host

The concrete skills (shell/browser/...), the web search key and its ceiling, shell/http/remote **providers**
(subprocess/network + security), persona selection, metering (`cogno-meter`), RBAC.
cortex is the framework; the host plugs providers via the `SkillProvider` Protocol.

## The Cogno ecosystem

`cogno-cortex` is one organ of **[Cogno](https://github.com/sudoers-ai)** — a family of
small, composable, Apache-2.0 libraries that together form a complete
conversational-agent platform. Each library owns a single concern and stays
infra-agnostic; a **host** assembles them into a running agent:

![The Cogno ecosystem](docs/assets/cogno-ecosystem.svg)

The open-source libraries are the organs; the **host is the body** that joins
them. Our reference host — `cogno-host`, with its `cogno-ui` dashboard — is the
private product layer, but it holds no special powers: everything it does rides
on the public seams documented in each library's `docs/HOST_INTEGRATION.md`, so
you can assemble a body of your own.

## Development

```bash
pip install -e ".[dev,documents,web]"   # dev pulls cogno-engram (the skill tests use its real
                                        # store), httpx (web_fetch runs against a local server)
                                        # and fpdf2 (pdf_docs renders for real)
pytest tests/unit -q            # fast, no network
pytest tests/integration -q     # real EGO over Ollama, auto-skips if absent; the Postgres
                                # leg needs CORTEX_TEST_PG_DSN opening the database named in
                                # tests/pg_guard.py (`cortex_test`), and drops its tables; the
                                # web_fetch leg starts its own local server (no network)
ruff check cogno_cortex tests examples && mypy cogno_cortex      # as CI runs them
python examples/host_min.py     # offline demo: discover → rank → bridge → execute
```

CI runs the unit suite under a coverage gate (`--cov=cogno_cortex --cov-fail-under=90`).

The library reads **no environment variable**. The one the repository reads is the tests':
`CORTEX_TEST_PG_DSN` (`tests/integration/test_consult_documents_postgres.py`).

## Documentation

Every `.md` of this repository.

- [`docs/HOST_INTEGRATION.md`](docs/HOST_INTEGRATION.md) — how a host wires cortex: the pieces,
  the per-turn flow, how a skill becomes a tool, custom providers, composing with MCP and native
  tools, feedback and metering, § 7, `consult_documents`, § 8, the web skills, § 9, the two
  memory skills, § 10, the catalog of topics, § 11, the PDF documents, § 12, a company's documents, and
  § 13, a company's Google account.
- [`docs/CONSULT_DOCUMENTS.md`](docs/CONSULT_DOCUMENTS.md) — the full contract of the documents
  skill: the two gates, the description, the two fused searches, the floors and their one
  exception, reading a document whole, «did you mean…?» over a negative, what the executor reads,
  what a call spends, the record, and what stays with the host.
- [`docs/COMPANY_DOCUMENTS.md`](docs/COMPANY_DOCUMENTS.md) — a company's documents: who reads one, the
  pieces of the package, the room and the seal of a turn, and the options that open something.
- [`docs/GOOGLE_ACCOUNT.md`](docs/GOOGLE_ACCOUNT.md) — a company's Google account: who reads what in it, the
  pieces of the package, when an answer is whole, and the options that loosen something.
- [`docs/WEB_TOOLS.md`](docs/WEB_TOOLS.md) — the two web skills: the provider, the personal-data
  refusal, the fetch guards (SSRF and the rest), extraction, the cache, the record; and the reader of a public
  profile.
- [`LOGGING.md`](LOGGING.md) — what the library logs, at which level, and what a line never
  carries.
- [`examples/skills/math/SKILL.md`](examples/skills/math/SKILL.md) — the manifest of the example
  skill that `examples/host_min.py` discovers.
- [`CHANGELOG.md`](CHANGELOG.md) — every change, newest first.

Apache-2.0.
