# A company's Google account (`cogno_cortex.google`)

One company connects one Google account. This package reads it for the people of that company, each as far as
the company says, and for nobody else. It needs the extra `web`. It writes nothing to Google.

It connects no account, renews no token and knows no sentence: those are the host's, and they arrive as
arguments. What is fixed here is which way a doubt falls. A role nobody declared, a grant nobody could read, a
person nobody linked, an answer that is not what Google documents: each of them reads nothing.

## Who reads what

| Who | Classroom | Calendar | Drive |
| --- | --- | --- | --- |
| a role in `everything` | every active course | every calendar of the account | |
| a role in `own_only` | the courses they teach | the one calendar linked to them | |
| a role in `importers` | | | list, and import one file |
| anybody else | nothing | nothing | nothing |

A role is compared as it is written. The company's own guard on a panel or on a tool stays where it is.

**Who somebody is** in the account is written down by an administrator, and never taken from the person's
label, from the address they typed or from what they say (`google/people.py`):

- A teacher's key is a full name as Google shows it, a Classroom user id, or the addresses of their accounts.
  The comparison is exact and takes no search by name. Several addresses are one person, who reads the courses
  of all of them.
- A name that two teachers of the account have opens neither. So does a name found in a list that was cut,
  because the second may be in the rest. An id or an address settles it.
- A calendar's key is its id, and Google has to answer with that same id. `primary` is whatever account is
  connected today, so it opens nothing, and `calendar_key_refusal` says `key_is_alias` before it is stored.
- Naming a calendar that is not theirs is refused. It is never answered with their own.

The door that stores a key checks its shape with `teacher_key_entries`, `teacher_key_refusal` and
`calendar_key_refusal`, and the domain of an address against `connected_domain`, which asks Google.

## The pieces

| Module | What it is for |
| --- | --- |
| `workspace` | `GoogleWorkspaceTool`, its manifest, the dispatcher of a turn, the records of its use. |
| `access` | `WorkspaceAccess`, everything one turn may do; the roles; the limits. |
| `classroom` | Courses, students, grades and announcements; `connected_domain`. |
| `calendar` | Calendars and an agenda; `agenda_window`, `google_time`. |
| `people` | The keys of teachers and calendars, and the exact comparison. |
| `names` | A name that was asked for, with the caller's rule. |
| `drive` | `GoogleDrive`, for a panel that imports documents. |
| `report` | `ExportReportTool` and `ReportDesk`: a PDF that somebody asked for. |
| `api` | The requests, the scopes, the refusals, the ready connection. |
| `texts` | The two tables of texts. |

### One turn

The host builds a `WorkspaceAccess` for the person who is writing and calls `workspace_dispatcher(access)`.
Before a request is sent the tool asks, in this order: the action, the role, the grant, the scopes, the link
of an `own_only` person, the window of the agenda, the token. A failure in that list sends nothing.

- `token(company_id)` is called with the company of the access. Blank, or an exception, is «not connected».
- `zone` is where the company's days begin and end, and `clock` gives the present instant with its zone. The
  machine's zone is never read, and an hour that comes without one is said to be unknown.
- An event shows its title and its place only when Google says it is public or says nothing. Otherwise it is
  «busy», for every role. No event shows its description or its guests.
- Whatever Google returns goes on one line, through the prompt guard, and is cut at a limit: `max_name_chars`
  for a name or a title, `max_text_chars` for an announcement, `max_place_chars` for a place. The answer goes
  through the guard once more, whole, because two names may hold one half of a call each. So a text of the
  host's that spells a call of one of the turn's tools, as in `[tool(…)]`, does not arrive as it was written.
- An answer never has the key `"tool"`, which opens a call written as JSON: it arrives as `"tool "`. So the time
  that looking for calls in an answer takes grows with its length and no faster, whoever wrote the titles in it.
- An answer lists at most `max_rows` rows, and no more of them than have `max_answer_chars` characters in all.
  Among the grades of a course an assignment is a row too, and when there is no room for another one Google is
  asked for no more: `grades_more` counts then each assignment that was not read as one row, and `grades_head`
  the submissions that were. For the total of such a course see «The grades of a large course», below.

### Texts

What a model reads is the application's. `WORKSPACE_TEXTS` and `REPORT_TEXTS` list every text and the values
each may show, and `WorkspaceTexts` and `ReportTexts` take all of them or do not build. A text is used byte
for byte. A row whose name ends in `_more` may be blank: then the answer does not say that rows were left out, and
only the result does.

The Classroom API has no comments, neither those under a post nor the private ones on a student's work. Say it
in `tool` and in `announcements_end`, or a model asked for them will look for some.

### Names

`search_name(query, [(id, label), …], said="")` is the application's rule for how near two names are
(`google/names.py`). `None` finds an equal name and suggests nothing. `NameSearches` gives each kind of thing
its own. A name that only looks like the one asked for is never acted on: it is offered in the refusal. A name
that fits two courses, two calendars or two students is asked about.

### Whole, or partly

`metadata["outcome"]` is `ok` only when the answer holds everything that was asked for. A page that was not
read, a row left out, a row without an id or a text that was cut make it `partial`, and `metadata["complete"]`
is then `False`. A refusal over a list that was cut says so too.

### The grades of a large course

`grades_head` counts submissions: each one that Google has for what was asked for, with a grade or without one. The
reading stops when the answer is full. So for a large course the number is of what was read, and the assignments
after the cut have no name in the answer. With `max_rows=300`, a course of sixty students and forty assignments is
answered with five assignments and 300 submissions, and it has 2,400.

With `every_assignment_read=True` (`WorkspaceAccess`) Google is asked for the grades of every assignment, and what
stops is only the listing:

- Every assignment is named, and none is a row. `max_rows` is of grades alone; the ones listed are the first, in
  the same order.
- `grades_head` has the total, and `grades_more` how many submissions are not listed.
- The titles of the assignments have their room in `max_answer_chars` first, and the grades have the rest. When
  the titles alone are longer than that, the first of them are listed and no grade is, and `grades_more` counts
  each missing title as a row too.
- An answer that is whole without the option is the same with it, byte for byte and request for request.
- Who reads which course does not change.

It costs requests: one list for each assignment, one after another. With pages of 100 rows and `max_rows=300`, for
somebody who reads every course:

| Students × assignments | Submissions | Requests without it | Requests with it |
| --- | --- | --- | --- |
| 30 × 10 | 300 | 13 | 13 |
| 60 × 40 | 2,400 | 8 | 43 |
| 120 × 60 | 7,200 | 10 | 124 |

For somebody who reads only their own courses there is one more for each course of the account. The requests of a
call take at most `max_requests` times `timeout_s`: choose the two with the option in mind. When the requests end
before the assignments do, or a list has more pages than `max_pages`, the numbers are of what was read and the
answer ends in `incomplete`, as without the option. A request that fails ends the call in a refusal, though the
answer was full by then.

### The Drive

`GoogleDrive` is for a panel, not for a model. `list_files` gives one page of the files that can be imported
(a Google document, a PDF, Markdown) and `fetch` one of them, whole, or a `GoogleError` with a code. The company
and the role are arguments of each call. `max_bytes` is held against the size Google declares and then against
the bytes as they come. The title of the document is the administrator's to write.

### A report

`export_report` keeps a file and gives it out, so it is declared `destructive`: the gate of the turn holds the
call, the person is asked, and it runs after the yes. Nothing is made before that: no clock is read and no file
drawn. The source is asked with the company, the person and their role, so that
someone who reads only their own rows gets those. An address is the only success.

`max_days` is the longest period there is a report of: a longer one is `range_too_long`, and not a row is read. The
page is drawn in a thread, so a long one keeps nobody else waiting.

## What a host counts

Each call that sent a request leaves a `GoogleRecord` in `access.records`; `report_google_usage` hands them to
`on_usage`, which is required. `GoogleDrive` calls its own `on_usage`, required as well: `nothing_is_metered`
says that nobody counts.

## Options that loosen something

Each is armed by `True` and by nothing else.

- `every_matching_student=True` (`WorkspaceAccess`): UNSAFE. A name that fits two students reads the grades of
  both, instead of asking which one.
- `announcement_days_in_utc=True` (`WorkspaceAccess`): the day of an announcement is Google's UTC day, which
  near midnight is not the company's.
- `settings_from_environment=True` (`google_http`): UNSAFE on a machine whose environment is not the
  application's alone. `httpx` then takes from there the proxy (`HTTPS_PROXY` and its like) and the
  certificates it trusts (`SSL_CERT_FILE`, `SSL_CERT_DIR`). Whoever sets both can read the token.
- `every_assignment_read=True` (`WorkspaceAccess`): the grades of every assignment are read, whatever an answer has
  room for («The grades of a large course», above). It opens nothing to anybody. A call may make more requests, up
  to `max_requests`.

## What is not decided here

- Whether a person may use the tool at all: a plan, a persona, a switch of the company.
- The consent, the vault of tokens and their renewal. `granted` is what the vault says of today's grant.
- Who may confirm a report, and for how long its address opens.
