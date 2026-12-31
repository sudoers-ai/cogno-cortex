# A company's documents (`cogno_cortex.documents`)

`cogno-engram` stores and searches documents for an opaque owner and an opaque reader. The skill
[`consult_documents`](CONSULT_DOCUMENTS.md) searches them for whoever the host says is reading. This package
is what stands between the two: a company, the personas that use its documents, and the people and the group
chats that read them. It needs the extra `documents` and it opens no connection: the store is an argument.

## Who reads a document

One rule, in one place (`documents/readers.py`):

- A document belongs to a **company**. Its owner key is `<company>/kb/*`, so erasing the company's subtree
  erases it.
- It carries **labels**, `PROFILE@PERSONA`, one for each reader on each persona. The store returns a document
  only to a reader whose label it has. No label is no reader.
- A **person** reads with one profile, their role. A role nobody declared is the least privileged one. A role
  in `also_reads` reads its own documents and those of one other role, and no further.
- A **room** (a group chat) reads as the room, whatever the role of who wrote, because everybody there reads
  the answer. A document may be kept to some rooms; the plain room then does not read it.
- Whatever cannot be read (a malformed room, a blank company, a set of labels that is no product) is an error
  or nobody. It is never the next best reader.

`ReaderRules` holds the host's names. It has no default role, and building it refuses a set that would give
the least privileged role somebody else's documents.

## The pieces

| Module | What it is for |
| --- | --- |
| `readers` | `ReaderRules`, the owner keys, the labels, the room keys, the seal. |
| `view` | `PersonaDocumentView`: a `DocumentStore` that a caller asks as one persona. |
| `company` | `CompanyDocuments`: mark a document for personas, readers, rooms and targets, and say who reads it. |
| `turn` | `documents_for_turn`: the tool of one turn, its ceiling, its records. |
| `did_you_mean` | «Did you mean: A / B?» after a search that found nothing: `readable_names`, `offer_for_turn`. |
| `team` | Four tools to arrange the documents in a conversation. |
| `intake` | The declared type, the title, the check of the PDF reader, the pace of the indexing. |
| `shadow` | `KnowledgeShadow`, a second path for `knowledge_search`. |

### The view

`PersonaDocumentView(store, rules, max_documents=…)` answers a persona's key from the company's documents. A
document the persona is not marked on is a missing document to it, in every call. A store method that takes
an owner and is not translated is refused, so a newer store is never read under a key the view does not know.

### The company's rules

A panel and a conversation call the same `CompanyDocuments`. Each change is one relabel; nothing is uploaded
or indexed again. Three questions about a document are the host's and have to be answered, `None` included:

- `one_persona(title)`: does it stay with one persona? Only `False` says no.
- `never_read_by(title)`: which profiles may never read it? Asked for a new document, for new readers and for
  new targets.
- `is_target(side)`: is the persona side of a label a narrower place inside a persona, such as one course?

`company_rooms` returns `None` when the groups could not be read. Hand its keys over as `known_rooms`: over
`None`, no document can be kept to a room.

### One turn

`documents_for_turn` returns `None` when this reader has nothing to read, and the tool is then not offered.
`role` is the person's and `room` is the group chat's; a room's profile given as a role reads nothing. `room`
has no default: `room=None` says the conversation is private, and a call that leaves it out is a `TypeError`.
`seal` wraps the store to take out the documents no model may read, whoever asks: a contract still being
written, for example. What it returns lists, finds, reads and searches as if they were not there, and passes
every other call on. It has no default and `None` is refused. A host with nothing to keep back writes
`seal=model_reads_every_document` (it is in `readers`), whose name is what it opens.

Past `max_consults` the store is not touched and the model reads `turn_cap_message`. Each call leaves a
record: `consult_trace` turns them into numbers and closed labels, and `report_consult_usage` hands each
spent embedding to the host.

### «Did you mean: A / B?»

A search that found nothing is often one name away from the answer. `did_you_mean` offers that name, the
heading of a section, and reads the answer. The name of a document says that it exists, so:

- `readable_names` asks the store as ONE asker, with the arguments of `documents_for_turn`: the company, the
  persona, the role, the `room`, the `seal`. It is the only source of names. A rule that is absent or cannot
  be read gives none. A name with personal data in it, or with a character nobody sees (a joiner, a mark that
  turns the line round), is no name.
- `withheld(document)` is the host's: is this a document whose name may not be offered? Only `False` says no,
  and it has no default. A host that has none passes `every_name_may_be_offered`. Give the same rule to
  `documents_for_turn(withheld=…)`. With `suggest_sections=True` it is REQUIRED there too, and a call without
  it is a `TypeError`: a document that is kept back would take one of the three places of a reading that found
  nothing, and fewer sections offered would say that something is there. With it the offer is the same with that
  document and without it, and the same goes for a heading with personal data or a character nobody sees.
- One limit. When a document this asker reads was indexed by ANOTHER embedder than `embed_model`, the store
  searches by words alone. So a document that is kept back and was indexed by another embedder still changes
  which sections are offered. Its own are never among them. Index every document again when the embedder changes.
- `Offer.outcome` is `offered`, `nothing_close`, `not_allowed` or `too_vague`. It is for the host to count.
  The last three have the same empty question, no state and no block, so whoever asked cannot tell «you may
  not know» from «nothing is close».

`offer_for_turn` decides for one turn: the sections the reading itself cut come first, and then the headings
close to what the person wrote (`asked`, blank by default). A turn that read a section by its title asks
nothing: that reading was already the answer to a question.

Only what the tool opens is offered. No argument of `consult_documents` opens a title, or a chapter whose text
is all in its subsections, and whoever picked one would be asked the same again. So a host that uses `asked`
gives it, and the same `search_name`, to `readable_names` too: the headings close to it are tried the way the
tool reads a section, at most `MAX_TRIED` searches of the store, and the ones that open are the names compared.

Closeness is a `search_name(query, [(id, label), …], said="")` of the host. Without one, only an equal name
counts; `shared_words`, whole words after one fold of accents and case, is passed by name. At most `MAX_OFFERED`
names are offered, and names that fit alike go together or not at all: a query that fits more is `too_vague`.
Twice as many names, or a query twice as long, are twice the work.

The sentences are tables the host fills, `DidYouMeanWording` for the person and `AnswerWording` for the models.
`question_text` quotes what the person wrote only through a `guard`. `with_question` puts the question after the
reply. For the next message keep `offer_record` with the conversation; `pending_offer` gives it back to the same
asker, inside `OfferLife`, and only while every name in it is still one of the names `readable_names` gives them
now: a document closed, kept back or deleted since the question reaches no prompt. `picked` says in code which
name was chosen, if one was. A place in the list counts when it is all the message says, in at most
`MAX_PLACE_WORDS` words: a number or an ordinal, with a yes, an article, the word for an option or a please, in
English, Portuguese or Spanish («2», «option 2», «the 2nd», «a segunda», «la segunda»). A please is not
counted in the words, and neither is an «I want» before an article or an option («quero a 2, por favor»), so over
titles numbered «01/2023» and «02/2024» «sí, prefiero el 1» picks the first, as «sí, el 1» does. In «2 kids»,
«2 pm ok» or «às 2» the number counts something else, and nothing is chosen. The executor reads a chosen section
by its title, as this reader, and the store decides again.

A greeting, a doubt and a thank-you are not counted either («hmm, I think the 2nd», «a segunda, obrigado»), nor is
«tell me about» or «é» before an article, a «number» or an option; alone, none of them chooses. With one of them around it,
«the 1» is a title only when the title prints a whole 1, and not the 1 of «1,200» or «1st». «Section» and «part»
are words for an option («a segunda seção», «part 2»), but not when a title has that word, and «section 2» picks
nothing when another title prints a 2.

A number that a title prints is part of its name, and a code is read whole, whatever `search_name` says of
numbers. After a word of the titles a number is the title with both: over «Level 12» and «Level 2», «level 1»
is neither. Over «T4.17 - Knots», «T4.18» picks nothing, with a yes or without one, and «4.17» picks it. Such a
number is worth more than a place: over «Level 2 - Knots» and «Level 3 - Knots», «the 2» is the first and «the
second» is the second, while «2» alone and «option 2» are the place in what was shown. A title with a number is
picked by its name only when the numbers of the answer are true of it, but for those of something else: «2
kids», or «level 2, the exam is on day 5» once its own number was said. A word without a number picks it only
when no other title has that word: «knots» over «Knots-2» and «Knots for sailors» is neither. A number that
counts is not an ordinal: «2 years» is not the «2nd year». Two readings that disagree pick nothing: «2» over
«2. Prices» and «1. Opening hours», «the second» over «Second floor» and «Prices», «quero saber do primeiro»
over «Reservas» and «Primeiros nós».

A host that says nothing more gets the narrow side of each choice: no `asked`, so only the sections the reading
cut; no `search_name`, so only an equal name, or in an answer the number or the code of one; a record with no
asker, or of another, is dropped; an offer ends.
`withheld` is the one to write with care: `every_name_may_be_offered` is right only where no document has a name
that says too much. The asker of a record is a reader and not a person: two people of one role have one
`asker_key`, so keep the record with the conversation the question was asked in, never by role.

### The team's tools

The host puts a `TeamDocuments` in the tools' metadata, under `META_TEAM_DOCUMENTS`, on every turn. The tools
read the caller's role from it and from nowhere else. A write takes the title beside the id and does nothing
when they are not of the same document. The three that write are declared `mutating` and the deletion
`destructive`: the confirmation is the host's gate.

`TeamDocuments` asks for the `room` and for the `seal` by name, and neither has a default:

- In a group chat (`room` is its profile) the tools list, change and delete only documents that the room itself
  reads, because everybody there reads the answer. Any other id is not found, and the answer does not say that
  there are more. One that only the rooms of a target read is among those. `room=None` says the conversation is
  private.
- `seal` is the same as in a turn. A sealed document is not listed, is not deleted, and its readers do not
  change from here.

### The second path

`KnowledgeShadow` measures another way to answer `knowledge_search` without changing the answer. It reads the
graph with the audience of the call, and the person's memories only when the tool that reads them is on the
table. `answers=True` lets it answer. Its numbers (`ShadowLimits`) have no default, because they were never
measured on your data.

## Options that open something

| Option | What it accepts |
| --- | --- |
| `ReaderRules(fold_unicode_case=True)` | A role spelled with a letter that only becomes ASCII in capitals. |
| `ReaderRules(keyed_rooms=True)` | A room that presents its own key. Only for a store behind the view. |
| `PersonaDocumentView(pass_other_keys=True)` | A key of another shape, handed to the store as it came. |
| `withheld=every_name_may_be_offered` | A question may have the name of every document its asker reads. |
| `DocumentsAccess(suggest_sections=True)` with no `suggestible`, for a host that builds the access itself | A document kept back changes how many sections are offered. `documents_for_turn` never builds one. |
| `seal=model_reads_every_document` | Every document its reader may read reaches the model. |
| `KnowledgeShadow(answers=True)` | The text of the second path as the answer. |

What the package logs is in [`LOGGING.md`](../LOGGING.md).
