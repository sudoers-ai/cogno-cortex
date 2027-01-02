# `web_search` and `web_fetch` — the two web skills

Two read-only skills (`mutating=False`, `destructive=False`: no confirmation gate ever holds
them). Both are MECHANISM: they know no tenant, plan, key or price. Everything that is policy
arrives from the host in one access object per skill.

| | `web_search` | `web_fetch` |
|---|---|---|
| module | `cogno_cortex.skills.web_search` | `cogno_cortex.skills.web_fetch` |
| extra | none | `web` (`httpx`, `trafilatura`) |
| what the model fills | `query`, `max_results` (≤ 5) | `url`, `max_chars` (default 6000, ceiling 20000) |
| metadata key | `META_WEB_SEARCH_ACCESS` | `META_WEB_FETCH_ACCESS` |
| access | `WebSearchAccess` | `WebFetchAccess` |
| manifest | `WEB_SEARCH_MANIFEST` | `WEB_FETCH_MANIFEST` |

An argument the model invents is dropped by the argument model. An access that is missing is an
error the executor reads as "not available", never as "nothing found".

What the model fills is bounded by the host's access, never the other way round:

- `max_results` is clamped to `WebSearchAccess.max_results` (the host's ceiling, an int from 1 to
  `MAX_RESULTS` = 5, which is also its default); a value the model writes that is not a number reads
  as that default.
- the query is cut to `MAX_QUERY_CHARS` (400) AFTER the personal-data check, so the check reads
  everything the model wrote;
- `max_chars` is clamped between `MIN_CHARS` (500) and `WebFetchAccess.max_chars_ceiling`, and
  `WebFetchAccess.max_chars` (default 6000) is used when the model gives none;
- a URL that is empty, longer than `MAX_URL_CHARS` (2000) or contains whitespace is not fetched
  (`outcome=invalid`); a redirect `Location` that makes the URL longer than that is refused with
  `reason=redirects`.

## The provider (`web_search`)

`SearchProvider` is one async method, `search(query, n) -> list[SearchHit]`, where `SearchHit` is
`(title, url, snippet)`. The host builds it: the API client, its key, its timeout. The library
reads no environment variable. `FakeSearchProvider` answers from a table and records every
`(query, n)` it received — the test double, and how a test proves a refused query was never sent.

A provider (or the wrapper a host puts around one) raises `SearchQuotaExceeded` when the caller's
allowance refuses the call before anything is sent; the executor is told the daily limit was
reached. Any other exception is a FAILED search, said as such. Neither is cached. A hit whose URL
is not `http`/`https` is dropped.

`cogno_cortex.skills.web_search_provider` (extra `web`) is a ready provider, for a host that wants no
client of its own:

- `BraveSearchProvider(api_key)` — the Brave Search API, one attempt, 8 s for the whole request, the
  key in a header and in no log line (`httpx` itself logs the URL, query included, at INFO: put its
  logger at WARNING); `build_provider("brave", api_key)` is `None` without a key.
- `DailySearchQuota(max_per_day)` — calls per tenant and per UTC day, in memory.
  `PersistedSearchQuota(store, max_per_day)` keeps the same count in a store the host injects. A store
  that fails never refuses the search: the call is counted in memory, under the same ceiling, and told
  to `on_store_unavailable(tenant_id, exc)` (default: one WARNING).
- `QuotaSearchProvider(provider, quota, tenant_id)` — what the access takes: one unit of the allowance,
  then the provider, or `SearchQuotaExceeded`.
- `probe_brave_key(api_key)` — one minimal search. Only a statement about the key makes it invalid
  (401, 403, or Brave's own code on a 422); no network, a 429 or a 5xx is inconclusive and trusted.

## Personal data never goes out

Before a query is sent, and before a URL is requested (on every redirect hop too), the text is
read by the anima's deterministic detector (`cogno_anima.security.detector.default_detector`,
or the one the host injects as `detector`). For a URL that is the path, the query string and the
fragment, raw and percent-decoded. Any finding refuses the call:

- `status="error"`, evidence `web_search:pii_blocked` / `web_fetch:pii_blocked`;
- the payload names the CLASSES found (`EMAIL`, `PHONE`, `NATIONAL_ID`, …) and tells the executor
  to try again without them; it never repeats the value;
- the record's `pii_types` carries the classes and its `query_sha` stays empty.

The detector is the whole of anima's definition of personal data. Its costs, declared: a query
naming an IP address is refused, and so is a URL whose path carries a long number that passes the
card checksum. A refusal costs one rephrase.

## The fetch guards (SSRF and the rest)

Checked before any byte is requested, and again on every redirect hop:

| guard | refusal `reason` |
|---|---|
| scheme `http`/`https` only | `scheme` |
| no `user:password@` in the URL | `credentials` |
| port in `WebFetchAccess.ports` (default 80, 443) | `port` |
| the host name resolves | `host` |
| EVERY address it resolves to is public (`is_global`, not multicast; IPv4-mapped IPv6 and NAT64 — `64:ff9b::/96`, `64:ff9b:1::/48` — read as the IPv4 they embed) | `address` |
| at most 3 redirects, each with a `Location` | `redirects` |
| status below 400 | `status` |
| `Content-Type` is `text/html`, `text/plain` or `application/xhtml+xml`, sent plain or in gzip, which is what is asked for | `content_type` |
| at most 2 MB, counted as the page opens | `too_large` |
| the whole call within 10 s | `timeout` |

The connection goes to the address that was CHECKED: the URL is rewritten to that address, the
original name travels in the `Host` header and as the TLS server name, so the certificate is still
verified for the name and a second DNS answer cannot redirect the request (DNS rebinding). Each
hop is a fresh client: no cookie travels, no authentication is sent, and no proxy or `.netrc` is
read from the environment (`trust_env=False`). The request carries its own `User-Agent`.

`WebFetchAccess.allow_networks` is the one exception to the public-address rule, EMPTY by default:
a test server, or an intranet a host decides to open, named network by network. The other limits
(`timeout_s`, `max_bytes`, `max_redirects`, `max_chars_ceiling`) can only be tightened.
`WebFetchAccess.resolver` (`async (host, port) -> [address, …]`, default `system_resolver`) is the
name lookup the guards read; the unit tests inject one to reach their local server.

## Extraction

`text/plain` is returned as it is. HTML goes through `trafilatura` when it is installed and finds
text, and otherwise through `strip_tags`, a standard-library parser that drops `script`, `style`,
`noscript` and the other non-text elements WITH their content and keeps the `<title>`. The record
does not say which ran; the result's evidence does (`extractor=trafilatura|strip|plain`).

## What the executor reads

Third-party text, made inert for the turn's tool names (`sanitize_untrusted`) — a page or a snippet
that spells a tool call cannot trigger one — and cut: titles, URLs and snippets to one bounded
line each, a page to `max_chars` with a `[…page text truncated…]` mark. The anima fences tool
output again in every prompt it reaches. An empty result (no hit; a page with no text) is a real
reading and says so.

## The cache

`TTLCache` is in process memory, bounded (512 entries by default, oldest out first) and expires by
an injected clock: one hour for a search (`DEFAULT_CACHE_TTL_S` of `web_search`), ten minutes for a
page (that of `web_fetch`). The host keeps one per process and passes it on the access, with a
`scope`: the scope is part of every key, so a host that passes its tenant never serves one tenant
an entry another paid for. A failure or a refusal is never cached. A search that came back with no
hit IS cached, like any other answer; a page with no readable text is not. Nothing is persisted.

## The record

One `WebRecord` per execute, appended to the list the host pre-placed (`records=`), content-free:
`tool`, `outcome` (`results | empty | pii_blocked | quota_exceeded | refused | failed | invalid`),
`reason` (the refusal's closed label, or the exception's CLASS name), `query_sha` (16 hex of
SHA-256 over the normalised query; empty when refused for personal data), `host` (the page's host
name), `results`, `chars`, `provider_calls` (`1` when the paid provider was asked, whether it
answered or raised; `0` on a cache hit, a refusal, a quota refusal), `cached`, `redirects`,
`pii_types`. A host bills from `provider_calls` and counts from `outcome`; this library prices
nothing.

## One public profile (`cogno_cortex.public_profile`)

Not a skill: no tool, no manifest, and nothing registers it. It reads what ONE public GitHub profile shows, with no
key: whose page it is, what its bio says, and whether it follows one account and starred one repository. The
application decides what each fact is worth. Extra `web`, for `httpx`.

```python
from cogno_cortex.public_profile import PublicProfileReader

reader = PublicProfileReader(                       # ONE for the process: it holds the counts of the hour
    "example-org", "example-org/sundial", user_agent="example-app/1.0 (+https://example.com)",
    transport=guarded_transport, all_per_hour=40, person_per_hour=4, max_bio=600)
got = await reader.read(login, who=digest_of(contact))
```

**What it answers.** A `ProfileRead`: `person`, `profile`, `bio`, `follows`, `starred`. A fact is `None` until it
is measured, and `None` is never a "no": say "I could not read it", not "you do not follow us". A failure keeps
the facts already read. `person` is `False` for an account that does not exist (then `profile` stays `None`) and
for an organization's. `profile` is the number of the account, which stays when its owner changes the login.
`star_beyond` says that the star is not among the 200 most recent ones and that there are older ones nobody read.
`profile_only=True` asks ONE question: whose page it is.

**It never raises** (a cancelled read is cancelled). `reason` is `-` when everything that was asked for was
measured, else one closed word, or the class of an exception:

| `reason` | |
|---|---|
| `login` | the text has not the form of a login; nothing was asked nor counted |
| `person_limit` | this `who` has no read left in the hour |
| `limit` | the questions of the hour are over, here or at the site, which then is not asked until the hour it gives |
| `redirect`, `refused` | a redirect, which is never followed; any other status |
| `encoded`, `too_big` | the answer is compressed, and is not opened; it has more than 1,000,000 bytes |
| `malformed` | it is not the answer of that question, or the bio is longer than `max_bio` |
| `timeout` | 4 s for a question, 12 s for the whole read |

**What the host gives, and none of it has a default:**

- `account` and `repository`, refused with a `ValueError` without the form of a login and of `owner/name`.
- `transport`: a FACTORY, called once per read, of a NEW transport of `httpx`, which the reader closes. The reader
  asks one fixed host, and the address behind that name is the transport's part: hand the one that looks at the
  address it connects to, when it connects, and goes to public ones only, as `web_fetch` does. A factory that
  returns `None` is an error, and never `httpx`'s own connection.
- `all_per_hour` and `person_per_hour`. The site answers 60 questions an hour to an address with no key, for
  everything that runs behind that address: stay below. An ordinary read asks 3, and 6 at most; it does not start
  without 3 left for it, with those that other reads under way still have to ask set apart. Choose the two together:
  one person may take six times `person_per_hour` of `all_per_hour`.
- `who`: a digest of the person, never the person, in every call. `""` counts none, for a read that your staff
  asks for.
- `max_bio`. **The `bio` is text of a stranger, as they wrote it**: look in it for what you asked for, and hand it to
  no model, no page and no log line.

The counts are in memory. Two processes have two, and the site's own limit is what holds them.

**What it does not do.** It does not say that the profile belongs to whoever sent it. Ask for something only the
owner can write, a code in the bio, and compare it. The reader keeps nothing and writes no log line; `httpx` writes
the address, with the login in it, at INFO (`LOGGING.md`).

## What stays with the host

The provider's key, the daily ceiling and the store that keeps its count, the price per call
and the ledger row, who may hold the tools (plan, persona, role), the cache's lifetime in the
process, and any per-tenant list of allowed or blocked domains (not implemented here).
