"""«I did not find that. Did you mean: A / B?», asked with names the asker may read, and never with others.

A search of a company's documents that finds nothing is often one name away from the answer: a section was
read and cut, or the person called it something else. This module offers that name, and reads the
answer to the question. A name says that its document EXISTS, so it is kept as the document is:

* **Only what this asker reads is ever compared.** :func:`readable_names` asks the store as one reader, by the
  rule a turn reads with (:func:`~cogno_cortex.documents.turn.documents_for_turn`): the company, the persona,
  the role, the room. What the host's ``withheld`` keeps back is taken out there too. A name that is close and
  may not be told is a name nobody compared.
* **A rule that is absent or cannot be read names nothing.** No company, no reader, a room that is not one, a
  store, a ``seal`` or a ``withheld`` that raised: no name at all, never all of them.
* **Only what the tool opens is offered.** ``consult_documents`` reads one section by its heading. No argument
  of it opens a title, or a chapter whose text is all in its subsections: whoever picked one would be asked the
  same question again.
* **The asker cannot tell why nothing was offered.** An :class:`Offer` says which of four things happened, for
  the host. Three of them have no question, no state and no block: :data:`NOT_ALLOWED` reads like
  :data:`NOTHING_CLOSE` to whoever asked.

**Which names are close** is the caller's ``search_name``, called as ``search_name(query, [(id, label), …],
said="")`` and read by attribute (``.outcome``, ``.chosen``, ``.options``, each with ``.id`` and ``.score``).
Without one, only a name exactly equal to what was asked is close. :func:`shared_words` is one, to be passed
by name: the words two texts share, after one fold of accents and case. Names that fit alike are offered
together or not at all, at most :data:`MAX_OFFERED`: a query that fits more has named nothing.

**The question is written by the host's words** (:class:`DidYouMeanWording`), goes after the reply and never
in its place, and its names are copied, never written by a model. The next message is read in code
(:func:`picked`), for as long as :class:`OfferLife` says, only by the asker the question was made for and only
while they may still be told every name it had (:func:`pending_offer`).

Nothing here writes a reply, a state or a turn, but for :func:`stamp_pending_ask`: what is made is returned. A
log line carries the class of an error and nothing else.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, groupby, islice
from string import Formatter
from typing import Any, NamedTuple, Optional
from unicodedata import category

from cogno_anima import metakeys as mk
from cogno_anima.security.detector import default_detector
from cogno_anima.stages.scope_options import EVIDENCE_PREFIX, GENERIC_SUBJECT_WORDS, MAX_ASKED_CHARS
from cogno_engram.lexical import terms
from cogno_engram.textfold import fold

from cogno_cortex.documents.readers import ReaderRules, owner_key, sealed
from cogno_cortex.documents.turn import _is_name, _one_line, _reader
from cogno_cortex.skills.consult_documents import (CONSULT_DOCUMENTS, MAX_SUGGESTED_SECTIONS, OUTCOME_CONTINUED,
                                                   OUTCOME_HITS, OUTCOME_NOTHING_RELEVANT, _section_passages)

__all__ = ["ASK_MAX_CHARS", "COPY_REMOVED", "MAX_NAMES", "MAX_OFFERED", "MAX_PLACE_WORDS", "MAX_READ_CHARS",
           "MAX_TRIED", "MIN_ASKED_CHARS", "NOTHING_CLOSE", "NOT_ALLOWED", "OFFERED", "SENTENCE_REMOVED",
           "TOO_VAGUE", "VALID_OFFERS", "AnswerRules", "AnswerWording", "DidYouMeanWording", "NameOption",
           "NamesFound", "Offer", "OfferLife", "ReadableNames", "SearchName", "asker_key",
           "before_question", "carry_offer", "did_you_mean", "every_name_may_be_offered", "executor_block",
           "offer_for_turn", "offer_record", "offer_trace", "pending_ask", "pending_offer", "picked",
           "question_text", "readable_names", "shared_words", "stamp_pending_ask", "with_question"]

log = logging.getLogger(__name__)

#: How an offer ended, a closed set. Only :data:`OFFERED` has names.
OFFERED = "offered"
NOTHING_CLOSE = "nothing_close"    # no name this asker reads is close to what was asked
NOT_ALLOWED = "not_allowed"        # nobody could say what this asker reads, or they may be told of nothing
TOO_VAGUE = "too_vague"            # too short to name anything, or it fits too many names alike
VALID_OFFERS = frozenset({OFFERED, NOTHING_CLOSE, NOT_ALLOWED, TOO_VAGUE})

#: The most names one question has: the most a reading suggests.
MAX_OFFERED = MAX_SUGGESTED_SECTIONS
#: The most names of one asker that are compared. The ones after are not offered.
MAX_NAMES = 10_000
#: The most headings close to what was asked that are tried, one search of the store each, to know whether the
#: tool opens them.
MAX_TRIED = 4 * MAX_OFFERED
#: The letters and digits a query needs before it is compared with anything.
MIN_ASKED_CHARS = 3
#: How much of what a person wrote is compared with the names. The rest is not read.
MAX_READ_CHARS = 2_000
#: The most words of a message that may pick by a place in the list, but for the words of courtesy around it, a
#: yes, «I want», «I think» or a thank-you (:data:`_COURTESY`). What else it has to be is :data:`_PLACE`.
MAX_PLACE_WORDS = 3
#: The words for one option of a list, and the ones for what every option is.
_LISTED = "option|opcao|opcion|alternative|alternativa|item"
_SECTION = "section|secao|seccion|part|parte"
_OPTION = f"{_LISTED}|{_SECTION}"
#: The WHOLE of such a message, folded: a number or an ordinal, with nothing around it but a yes, an article, the
#: word for an option and a please. Anything else says that the number counts something: «2 kids», «2 pm ok», «às 2».
#: So do a number and then the option («1 option», «1 opção») and the «a second» of whoever asks to be waited for.
#: The words are the ones a person types, in English, Portuguese and Spanish: in another language only the number
#: or the ordinal by itself picks, and the executor reads the rest.
_PLACE = re.compile(
    r"(?:(?:yes|ok|sim|si) )?(?!a second\b)(?P<the>(?:the|a|o|la|el) )?"
    rf"(?:(?P<option>{_OPTION}) )?(?P<sign>(?:number|numero|n) )?"
    rf"(?:(?P<number>[0-9]+)|(?![0-9]+\b)(?P<ordinal>\w+)(?: (?:one|{_LISTED}|(?P<section>{_SECTION})))?)"
    r"(?: (?:please|por favor))?")
#: What is around a place and is not counted in its words, at both ends: a yes, a greeting and a doubt («hmm, I think
#: the 2nd»); the words of whoever chooses, before an article, a «number» or the word for an option («eu quero a
#: opção 2»); and a please, a thank-you and «of the list». «Quero 2» is two of something, «é segunda» is Monday, and
#: «só 2» is only two. What a group holds leaves a doubt about a number (:func:`_place`).
_COURTESY = re.compile(
    r"^(?:(?:yes|ok|sim|si"
    r"|(sure|well|hi|hello|ah|hum|hmm|maybe|i think|i guess"
    r"|claro|isso|entao|bom|bem|oi|ola|talvez|acho que|creio que|penso que"
    r"|entonces|bueno|hola|quizas?|creo que)) )*"
    r"(?:(?:(?:i want|i prefer|i choose|i meant|i ll take|i d like|give me|let s go with"
    r"|quero|queria|prefiro|escolho|seria|pode ser|vou de|fico com|me interessa|quiero|quisiera|prefiero|elijo|escojo"
    r"|me quedo con|me interesa"
    r"|(so|it s|its|i would like|tell me about|show me|could you send|let s see"
    r"|e|eu|gostaria(?: de ver)?|(?:me )?manda|me fala(?: sobre)?|me mostra|quero (?:ver|saber(?: sobre)?)|vou querer"
    r"|es|yo|quisiera ver|muestrame|hablame de|quiero saber(?: sobre)?)) )+"
    rf"(?=(?:the|a|o|la|el|number|numero|n|{_OPTION}) ))?"
    r"|(?: (?:please|por favor"
    r"|(thanks|thank you|then|on the list"
    r"|obrigad[oa]|obg|valeu|vlw|pfv?|mesmo|entao|da lista|que voce (?:falou|disse)"
    r"|gracias|entonces|de la lista)))+$")
#: The longest pending request the scope guard of ``cogno-anima`` renders. A longer one loses its end there.
ASK_MAX_CHARS = 160

#: What :func:`with_question` took out of a reply, a closed set.
COPY_REMOVED = "copy_removed"
SENTENCE_REMOVED = "sentence_removed"

SearchName = Callable[..., Any]

_BETWEEN = " / "
_SLOT, _WHAT = "\x00", "\x01"
_FRAME = terms(GENERIC_SUBJECT_WORDS, EVIDENCE_PREFIX)


# ── what the asker may be told exists ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ReadableNames:
    """The names ONE asker may be offered: the titles and the section headings of the documents they read.

    ``asker`` is :func:`asker_key`'s, and empty means that nobody could say who asks: then there is no name.
    ``opens`` are the headings close to what this person asked that the tool was seen to open: the only names
    :func:`did_you_mean` compares. A title is never in a question. :func:`readable_names` makes it."""

    asker: str = field(default="", repr=False)
    titles: "tuple[str, ...]" = field(default=(), repr=False)
    sections: "tuple[str, ...]" = field(default=(), repr=False)
    opens: "tuple[str, ...]" = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if not self.asker and (self.titles or self.sections or self.opens):
            raise ValueError("names without an asker are names for everybody")


def every_name_may_be_offered(document: Any) -> bool:
    """The ``withheld`` that keeps no document back. To be written by name where a ``withheld`` goes, because
    of what it opens: the name of every document the asker reads may be in a question."""
    return False


def _who(readers: ReaderRules, company_id: str, persona_id: str, role: Optional[str],
         room: Optional[str]) -> "Optional[tuple[str, str]]":
    """``(owner key, profile)`` of who asks, by the rule of the turn. ``None`` is nobody."""
    profile = _reader(readers, role, room)
    return None if profile is None else (owner_key(company_id, persona_id), profile)


def _key(owner: str, profile: str) -> str:
    return hashlib.sha256(f"{owner}\x00{profile}".encode("utf-8")).hexdigest()[:16]


def asker_key(readers: ReaderRules, *, company_id: str, persona_id: str, role: Optional[str],
              room: Optional[str]) -> str:
    """The 16 hexadecimal digits that name one reader of one persona of one company, the ``asker`` of
    :func:`readable_names` and of an offer, for :func:`pending_offer` to know them again. ``room`` as in
    :func:`readable_names`. Whoever cannot be placed is ``""``, which is nobody and never the same as somebody
    else.

    It names a READER and not a person: two people of one role, talking to one persona of one company, have one
    key, and may be told the same names. What keeps the question of one from the answer of the other is where the
    host keeps the record: with the conversation it was asked in."""
    try:
        who = _who(readers, company_id, persona_id, role, room)
    except Exception:  # noqa: BLE001 — a rule that cannot be read is nobody
        return ""
    return "" if who is None else _key(*who)


async def readable_names(store: Any, *, readers: ReaderRules, company_id: str, persona_id: str,
                         role: Optional[str], room: Optional[str], seal: "Callable[[Any], Any]",
                         withheld: "Callable[[Any], Any]", tool_names: "Iterable[str]" = (),
                         asked: str = "", search_name: Optional[SearchName] = None) -> ReadableNames:
    """What THIS asker may be offered, asked of the store now.

    * ``company_id``, ``persona_id``, ``role``, ``room`` and ``seal`` are those of
      :func:`~cogno_cortex.documents.turn.documents_for_turn`, with the same meaning, and none has a default.
      In a group chat the asker is the room, because everybody there reads the question.
    * ``withheld(document)``: is this a document whose NAME may not be offered? Only ``False`` says no. A host
      that has none passes :func:`every_name_may_be_offered`; ``None`` is a ``TypeError``.
    * ``tool_names`` are the tools of the turn, which no name may be made to call.
    * ``asked`` and ``search_name``, for a host that looks for a name with :func:`did_you_mean`, are the ones it
      gives there. The headings close to ``asked`` are tried as the tool reads a section, the closest first and
      at most :data:`MAX_TRIED`, and those that open are :attr:`ReadableNames.opens`. Blank, the default, tries
      none, and then no name is found by what the person wrote.

    A document of another owner is left out even when the store returns it, and so is a name of more than
    :data:`~cogno_cortex.skills.consult_documents.MAX_TITLE_CHARS` characters, one with a character that is not
    seen, or one in which personal data is found. Of two documents with one title the first is read, as in the
    outline of the turn. When anything here raises, the ``seal`` included, there is no name at all, and the log
    has the class of the error."""
    sealed(None, seal)                          # one that cannot be called is a mistake of the code, said at once
    if not callable(withheld):
        raise TypeError("withheld takes a document; every_name_may_be_offered says that none is")
    if store is None or not company_id or not persona_id:
        return ReadableNames()
    try:
        who = _who(readers, company_id, persona_id, role, room)
        if who is None:
            return ReadableNames()
        owner, profile = who
        store = sealed(store, seal)
        if store is None:
            return ReadableNames()
        documents = await store.readable_documents(owner, profile=profile)
        guarded = {*(str(n) for n in tool_names if n), CONSULT_DOCUMENTS}
        told = [doc for doc in documents if getattr(doc, "owner_key", None) == owner and withheld(doc) is False]
        titles, sections = _names_of(told, guarded)
        opens = await _opening(store, owner, profile, sections, asked, search_name, guarded,
                               {str(getattr(doc, "id", "")) for doc in told})
    except Exception as exc:  # noqa: BLE001 — what cannot be read names nothing, and the turn goes on
        log.warning("event=documents_names_unreadable error=%s", type(exc).__name__)
        return ReadableNames()
    return ReadableNames(_key(owner, profile), titles, sections, opens)


async def _opening(store: Any, owner: str, profile: str, sections: "tuple[str, ...]", asked: Any,
                   search_name: Optional[SearchName], guarded: "set[str]", told: "set[str]") -> "tuple[str, ...]":
    """The headings close to ``asked`` that the tool opens, in a document whose names may be told.

    Headings that fit alike are tried all, or until more of them opened than one question has: either way
    :func:`did_you_mean` decides over them as it would over the whole list. Alike and too many to try, they
    are none."""
    query = _asked(asked)
    if not query:
        return ()
    opens: "list[str]" = []
    tried = 0
    for _, alike in groupby(_search(query, sections, search_name, _line(asked))[1], key=lambda one: one[0]):
        found: "list[str]" = []
        for _, name in alike:
            if tried == MAX_TRIED:
                return tuple(opens)
            tried += 1
            passages, _ = await _section_passages(store, owner, profile, name, guarded)
            if any(str(getattr(passage, "document_id", "")) in told for passage in passages):
                found.append(name)
                if len(opens) + len(found) > MAX_OFFERED:
                    return (*opens, *found)
        opens += found
    return tuple(opens)


def _names_of(documents: "Iterable[Any]",
              guarded: "set[str]") -> "tuple[tuple[str, ...], tuple[str, ...]]":
    """``(titles, sections)``, each name once, at most :data:`MAX_NAMES` together."""
    detector = default_detector()
    by_title: "dict[str, Any]" = {}
    for doc in documents:
        by_title.setdefault(_one_line(getattr(doc, "title", ""), guarded), doc)
    by_title.pop("", None)
    raw = chain(((True, title) for title in by_title),
                ((False, _one_line(heading, guarded)) for doc in by_title.values()
                 for heading in getattr(doc, "sections", ()) or ()))
    kept: "dict[tuple[bool, str], None]" = {}
    for one in islice(raw, MAX_NAMES):
        if one not in kept and _is_name(one[1]) and not detector.detect(one[1]):
            kept[one] = None
    return tuple(n for title, n in kept if title), tuple(n for title, n in kept if not title)


def _line(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# ── which names are close ────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class NameOption:
    """One name that is close. ``score`` is how much of what was asked is in it, from 0 to 1."""

    id: str = field(repr=False)
    label: str = field(repr=False)
    score: float


@dataclass(frozen=True)
class NamesFound:
    """What :func:`shared_words` found: ``"sure"`` with the ``chosen`` one, ``"ask"``, or ``"none"``.
    ``options`` has every name that is close, the closest first."""

    outcome: str
    chosen: Optional[NameOption] = None
    options: "tuple[NameOption, ...]" = ()


def _subject(text: Any) -> "frozenset[str]":
    """The words that say WHAT a text is about: folded, without the function words, the words every business
    uses and the numbers of an outline."""
    return frozenset(w for w in terms(text if isinstance(text, str) else "", EVIDENCE_PREFIX) - _FRAME
                     if not w.isdigit())


def shared_words(query: str, entries: "Iterable[tuple[str, str]]", said: str = "") -> NamesFound:
    """A ``search_name`` by whole words, to be passed by name: a label is close when it shares a word that
    says what it is about with ``query`` or with ``said``, and the closest is the one that shares the most.

    It is the evidence :mod:`~cogno_cortex.skills.consult_documents` asks of a section it suggests: accents
    and case are folded, words are compared by how they begin, and a word like «school» or «document» is no
    evidence. No letter is ever forgiven: «Ropes» is not «Roles». ``"sure"`` when one label alone shares the
    most. Each text is read once, so twice as many names are twice the work."""
    asked = _subject(query) | _subject(said)
    options = [NameOption(id_, label, shared / len(asked)) for id_, label in entries
               if (shared := len(asked & _subject(label)))]
    options.sort(key=lambda option: -option.score)          # stable: names alike keep the caller's order
    if not options:
        return NamesFound("none")
    if len(options) == 1 or options[0].score > options[1].score:
        return NamesFound("sure", options[0], tuple(options))
    return NamesFound("ask", None, tuple(options))


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _search(query: str, names: "Sequence[str]", search_name: Optional[SearchName], said: str,
            label: "Callable[[str], str]" = str) -> "tuple[str, list[tuple[float, str]]]":
    """``(the one name that was chosen or "", [(score, name), …])``, the closest first, by the caller's rule.
    A name is its own id, so that nothing a person types is an id by accident, and ``label`` says how much of it
    is compared. What was not listed is no answer. With no rule, and with one that raised, the equal name
    alone."""
    query, said = query[:MAX_READ_CHARS], said[:MAX_READ_CHARS]
    if search_name is not None:
        try:
            entries = [(name, shown) for name in names if (shown := label(name))]
            answer = search_name(query, entries, said=said)
            return _read(answer, frozenset(names))
        except Exception as exc:  # noqa: BLE001 — the rule is the host's: a broken one finds nothing
            log.warning("event=documents_name_search_failed error=%s", type(exc).__name__)
    return (query, [(1.0, query)]) if query and query in names else ("", [])


def _read(answer: Any, listed: "frozenset[str]") -> "tuple[str, list[tuple[float, str]]]":
    outcome = getattr(answer, "outcome", None)
    if outcome not in ("sure", "ask"):
        return "", []
    best = getattr(getattr(answer, "chosen", None), "id", None) if outcome == "sure" else None
    chosen = best if isinstance(best, str) and best in listed else ""
    close: "dict[str, float]" = {chosen: math.inf} if chosen else {}
    for option in getattr(answer, "options", None) or ():
        name = getattr(option, "id", None)
        if isinstance(name, str) and name in listed:
            close.setdefault(name, _finite(getattr(option, "score", None)) or 0.0)
    return chosen, sorted(((score, name) for name, score in close.items()), key=lambda one: -one[0])


# ── the offer ────────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Offer:
    """What came of looking for a name. ``outcome`` is one of :data:`VALID_OFFERS` and is for the HOST, to
    count: it goes to no prompt and to nobody who asked. ``names`` are what the question may say."""

    outcome: str
    names: "tuple[str, ...]" = field(default=(), repr=False)
    asker: str = field(default="", repr=False)

    def __post_init__(self) -> None:
        if self.outcome not in VALID_OFFERS:
            raise ValueError("the outcome of an offer is one of VALID_OFFERS")
        made = self.outcome == OFFERED
        if made != bool(self.names) or made != bool(self.asker) or len(self.names) > MAX_OFFERED:
            raise ValueError("an offer that was made has an asker and one to MAX_OFFERED names; no other has")


def _asked(asked: Any) -> str:
    """What is compared of what a person wrote, or ``""`` when it is too short to name anything."""
    query = _line(asked)[:MAX_READ_CHARS]
    return query if sum(map(str.isalnum, query)) >= MIN_ASKED_CHARS else ""


def did_you_mean(asked: str, names: ReadableNames, *, search_name: Optional[SearchName] = None,
                 said: str = "") -> Offer:
    """The names of ``names.opens`` that are close to ``asked``, or which of the three reasons there is none.
    With no name that opens nothing is close, however close a title or a heading is.

    ``search_name`` and ``said``, what the person wrote, as in the module docstring. The closest names go
    first and names of one score go together: when the closest alone are more than :data:`MAX_OFFERED`, the
    query is :data:`TOO_VAGUE`, because three of ten that fit alike would be three picked by nobody. Before
    any of it, so is a query of fewer than :data:`MIN_ASKED_CHARS` letters and digits, whoever asks."""
    query = _asked(asked)
    if not query:
        return Offer(TOO_VAGUE)
    if not names.titles and not names.sections:
        return Offer(NOT_ALLOWED)
    opens = tuple(filter(_is_name, names.opens))
    ranked = _search(query, opens, search_name, _line(said))[1] if opens else []
    taken: "list[str]" = []
    for _, alike in groupby(ranked, key=lambda one: one[0]):
        tie = [name for _, name in alike]
        if len(taken) + len(tie) > MAX_OFFERED:
            break
        taken += tie
    if taken:
        return Offer(OFFERED, tuple(taken), names.asker)
    return Offer(TOO_VAGUE if ranked else NOTHING_CLOSE)


def offer_for_turn(ctx: Any, names: ReadableNames, *, records: Any, executions: Any, reply_taken: bool,
                   asked: str = "", search_name: Optional[SearchName] = None) -> Optional[Offer]:
    """The offer at the end of ONE turn, or ``None`` when the turn is no place for a question.

    One function for the two moments that need it, before the voice writes and after, so that a voice that was
    told a question follows is always followed by one.

    The turn has to be a search that found nothing, and only that: every one of ``executions``, the host's
    list of the turn's tool calls, is ``consult_documents``, and no record of ``records``
    (:attr:`~cogno_cortex.documents.turn.DocumentsTurn.records`) brought a passage. It asks nothing when a
    proposal waits for a yes, when an earlier attempt of the turn wrote something, or when the conversation is
    led by the persona (``JUDGE_CONVERSATIONAL``): a second question there takes the place of the first.
    ``reply_taken`` is the host's: was the reply already written by somebody else? Only ``False`` says no.
    Nor does it ask when a section was read by its title (``ConsultRecord.section_requested``): that reading
    came after a question, and a second one would be the same.

    First come the sections the reading itself cut (``ConsultRecord.suggested_sections``), in its order, those
    this asker may be told. Without one, and when every reading did say «nothing relevant»,
    :func:`did_you_mean` looks for ``asked``, the person's own words, among the names :func:`readable_names`
    found with them; blank, the default, looks for nothing."""
    meta = getattr(ctx, "metadata", None)
    if (reply_taken is not False or not isinstance(meta, Mapping) or meta.get(mk.PRIOR_ATTEMPT_COMMITTED)
            or meta.get(mk.JUDGE_CONVERSATIONAL)
            or getattr(getattr(ctx, "ego_result", None), "pending_confirmation", None)):
        return None
    if not isinstance(executions, (list, tuple)) or not isinstance(records, (list, tuple)) or not records:
        return None
    if any(getattr(run, "tool", None) != CONSULT_DOCUMENTS for run in executions):
        return None
    if any(getattr(record, "section_requested", False) is not False for record in records):
        return None
    ended = [getattr(record, "outcome", None) for record in records
             if getattr(record, "turn_cap_reached", False) is not True]
    if any(outcome in (OUTCOME_HITS, OUTCOME_CONTINUED) for outcome in ended):
        return None
    may_be_told = frozenset(names.sections)
    cut = [title for record in records for title in map(_line, _sequence(record, "suggested_sections"))
           if title in may_be_told and _is_name(title)]
    if cut:
        return Offer(OFFERED, tuple(dict.fromkeys(cut))[:MAX_OFFERED], names.asker)
    if _line(asked) and ended and all(outcome == OUTCOME_NOTHING_RELEVANT for outcome in ended):
        return did_you_mean(asked, names, search_name=search_name, said=asked)
    return Offer(NOTHING_CLOSE if names.titles or names.sections else NOT_ALLOWED)


def _sequence(record: Any, name: str) -> "Sequence[Any]":
    value = getattr(record, name, ())
    return value if isinstance(value, (list, tuple)) else ()


# ── the question, and the reply it goes after ────────────────────────────────────────────────────

def _check_texts(owner: Any, texts: "Mapping[str, tuple[str, ...]]") -> None:
    """Every text is written, and names its own values and no other. A blank one, a value left out and a value
    nobody fills are found when the table is built, and not in the middle of a conversation."""
    for name, wanted in texts.items():
        text = getattr(owner, name)
        try:
            parts = list(Formatter().parse(text)) if isinstance(text, str) and text.strip() else None
        except ValueError:
            parts = None
        if parts is None or {value for _, value, _, _ in parts if value is not None} != set(wanted) \
                or any(spec or how for _, _, spec, how in parts):
            raise ValueError(f"{type(owner).__name__}.{name} is a text that shows {sorted(wanted)} only")


@dataclass(frozen=True)
class DidYouMeanWording:
    """The question in one language: the host's own text, which a person reads. No default.

    ``question`` shows ``{what}`` and ``{options}``, for example ``"I found nothing on {what}. Did you mean:
    {options}?"``. ``unnamed`` is the ``{what}`` of a question that quotes nothing: ``"that"``."""

    question: str
    unnamed: str

    def __post_init__(self) -> None:
        _check_texts(self, {"question": ("what", "options"), "unnamed": ()})

    def _head(self, what: str) -> str:
        """The question up to its first option."""
        return self.question.format(what=what, options=_SLOT).partition(_SLOT)[0]


def question_text(offer: Optional[Offer], wording: DidYouMeanWording, *, asked: str = "",
                  guard: "Optional[Callable[[str], str]]" = None) -> str:
    """The question of ``offer``, or ``""`` for every offer that has no name, whatever the reason.

    ``asked``, what the person called it, is quoted only through ``guard``, the host's own check of a text
    that goes back to a person: what it returns is what is written. With no guard, when the guard raises, with
    more than :data:`~cogno_anima.stages.scope_options.MAX_ASKED_CHARS` characters or with personal data in
    it, the question says :attr:`DidYouMeanWording.unnamed` instead."""
    if offer is None or not offer.names:
        return ""
    quoted = _quotable(asked, guard)
    return wording.question.format(what=f'"{quoted}"' if quoted else wording.unnamed,
                                   options=_BETWEEN.join(offer.names))


def _quotable(asked: Any, guard: "Optional[Callable[[str], str]]") -> str:
    text = _line(asked)
    if guard is None or not text or len(text) > MAX_ASKED_CHARS:
        return ""
    try:
        safe = _line(guard(text))
        return "" if len(safe) > MAX_ASKED_CHARS or default_detector().detect(safe) else safe
    except Exception:  # noqa: BLE001 — not checked, not quoted
        return ""


def with_question(reply: Any, question: str, wordings: "Iterable[DidYouMeanWording]", *,
                  drop: "Optional[Callable[[str], Any]]" = None) -> "tuple[str, tuple[str, ...]]":
    """``(the reply with the question after it, what was taken out)``. With no ``question`` the reply is as it
    was, byte for byte.

    A paragraph of its own, never in place of the reply; a reply that is blank is the question alone, and one
    that has the question already is left alone. Two things are taken out first:

    * a sentence that OPENS as the question does, in any of ``wordings``: a voice that was told the question
      follows sometimes writes it, with no option in it (:data:`COPY_REMOVED`);
    * a sentence for which ``drop`` returns ``True``, for a host that knows what its voice should not say
      right above the options (:data:`SENTENCE_REMOVED`). ``None`` drops nothing, and so does a ``drop`` that
      raises.

    The rest stays byte for byte, but for the blank lines a cut leaves."""
    body = reply if isinstance(reply, str) else ""
    if not question or question in body:
        return body, ()
    removed: "list[str]" = []
    kept = _without_copies(body, wordings)
    if kept is not None:
        body = _tidy(kept)
        removed.append(COPY_REMOVED)
    kept = None if drop is None else _without_dropped(body, drop)
    if kept is not None:
        body = _tidy(kept)
        removed.append(SENTENCE_REMOVED)
    return (f"{body.rstrip()}\n\n{question}" if body.strip() else question), tuple(removed)


_SENTENCE_START = re.compile(r"(?:^|(?<=[.!?\n]))[ \t]*")
_QUESTION_END = re.compile(r"[?\n]")
_SENTENCE_END = re.compile(r"[.!?…]+|\n")


def _openings(wordings: "Iterable[DidYouMeanWording]") -> "tuple[str, ...]":
    """How each question opens the sentence that has the options, without its colon, in lower case."""
    heads = (re.split(r"(?<=[.!?])\s+", wording._head(wording.unnamed))[-1] for wording in wordings)
    cores = (head.strip().lstrip("¿¡").rstrip(":").strip().casefold() for head in heads)
    return tuple(dict.fromkeys(core for core in cores if core))


def _without_copies(body: str, wordings: "Iterable[DidYouMeanWording]") -> Optional[str]:
    """``body`` without the sentences that open as a question does; ``None`` when there is none."""
    openings = _openings(wordings)
    if not openings:
        return None
    longest = max(map(len, openings))
    out: "list[str]" = []
    pos = 0
    for found in _SENTENCE_START.finditer(body):
        start = first = found.end()
        if start < pos:
            continue
        while body[first:first + 1] in ("¿", "¡"):
            first += 1
        # Folded case never shortens a text, so this much of it is enough to compare.
        if not body[first:first + longest].casefold().startswith(openings):
            continue
        end = _QUESTION_END.search(body, start)
        out.append(body[pos:start])
        pos = len(body) if end is None else end.end() if end.group() == "?" else end.start()
        if out[-1][-1:] in (" ", "\t"):                      # one space between two sentences, not two
            pos = _after_blanks(body, pos)
    return "".join((*out, body[pos:])) if out else None


def _without_dropped(body: str, drop: "Callable[[str], Any]") -> Optional[str]:
    """``body`` without the sentences ``drop`` names; ``None`` when there is none. A sentence ends at a mark
    with a blank after it, so the dots of an address or of an amount end nothing, or at a line break."""
    out: "list[str]" = []
    pos = start = 0
    for end, following in chain(((m.start() if m.group() == "\n" else m.end(), m.end())
                                 for m in _SENTENCE_END.finditer(body)
                                 if m.group() == "\n" or not body[m.end():m.end() + 1].strip()),
                                ((len(body), len(body)),)):
        said = body[start:end]
        first, start = start + len(said) - len(said.lstrip()), following
        if not said.strip() or not _says_true(drop, said.strip()):
            continue
        out.append(body[pos:first])
        pos = _after_blanks(body, first + len(said.strip()))
        if body[first - 1:first] in ("", "\n") and body[pos:pos + 1] == "\n":
            pos += 1                                         # a sentence that was its line takes the line
    return "".join((*out, body[pos:])) if out else None


def _says_true(ask: "Callable[[str], Any]", text: str) -> bool:
    try:
        return ask(text) is True
    except Exception:  # noqa: BLE001 — a sentence nobody could judge stays
        return False


def _after_blanks(body: str, pos: int) -> int:
    while body[pos:pos + 1] in (" ", "\t"):
        pos += 1
    return pos


def _tidy(text: str) -> str:
    *lines, last = text.split("\n")
    joined = "\n".join((*(line.rstrip(" \t") for line in lines), last))
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def before_question(reply: Any, wordings: "Iterable[DidYouMeanWording]") -> str:
    """A reply without the question :func:`with_question` put after it: for whoever measures what the voice
    wrote, because the names in the question are the documents' and not the voice's."""
    body = reply if isinstance(reply, str) else ""
    at = -1
    for wording in wordings:
        # What the question quotes is whatever the person wrote, on one line and between quotation marks.
        what = f'(?:{re.escape(wording.unnamed)}|"[^\n]{{1,{MAX_ASKED_CHARS}}}")'
        head = re.escape(wording._head(_WHAT)).replace(re.escape(_WHAT), what)
        at = max([at, *(found.start() for found in re.finditer(head, body) if found.group().strip())])
    return body if at < 0 else body[:at]


# ── the state between the question and the answer ────────────────────────────────────────────────

@dataclass(frozen=True)
class OfferLife:
    """How long the names of a question may be answered, in the ``turns`` that may read them and in
    ``seconds``. Neither has a default and neither is without an end: a «yes, the first» of next week is not an
    answer to a question of today."""

    turns: int
    seconds: float

    def __post_init__(self) -> None:
        if type(self.turns) is not int or self.turns < 1:
            raise ValueError("turns is a whole number, at least 1")
        if (_finite(self.seconds) or 0) <= 0:
            raise ValueError("seconds is a finite number above zero")


def offer_record(offer: Optional[Offer], *, now: float) -> "Optional[dict[str, Any]]":
    """What the host keeps for the next message, or ``None`` when nothing was offered. It has names of
    documents in it, so it is kept where the conversation is and not where a trace is."""
    if offer is None or not offer.names:
        return None
    return {"options": list(offer.names), "asker": offer.asker, "at": float(now), "turns": 0}


def pending_offer(stored: Any, *, names: ReadableNames, now: float,
                  life: OfferLife) -> "Optional[dict[str, Any]]":
    """:func:`offer_record`'s record as it may be read now, or ``None``.

    ``names`` is what :func:`readable_names` answers NOW, for whoever wrote the message being read: a question
    may outlive a document. A name whose document was closed to this asker, kept back or deleted since is a name
    they may no longer be told, and it reaches no prompt.

    The record comes from a store, so nothing in it is taken for granted. It is all there or it is nothing:
    with one of two names lost, a «yes» would pick the other. It is not read by another asker (another company,
    another room, a person whose role changed), after ``life``, or with a time that is not a time."""
    if not isinstance(stored, Mapping) or stored.get("asker") != names.asker:
        return None
    options, turns = stored.get("options"), stored.get("turns")
    at, clock = _finite(stored.get("at")), _finite(now)
    if not isinstance(options, (list, tuple)) or not 0 < len(options) <= MAX_OFFERED:
        return None
    if any(one != _line(one) or not _is_name(one) for one in options) or len(set(options)) != len(options):
        return None
    if not set(options) <= set(names.sections):
        return None
    if type(turns) is not int or not 0 <= turns < life.turns:
        return None
    if at is None or clock is None or not 0 <= clock - at <= life.seconds:
        return None
    return {"options": list(options), "asker": names.asker, "at": at, "turns": turns}


def carry_offer(pending: "Optional[Mapping[str, Any]]", *, life: OfferLife,
                consumed: bool) -> "Optional[dict[str, Any]]":
    """:func:`pending_offer`'s record for the turn after this one, or ``None``, which forgets it. ``consumed``
    says whether this turn's executor ran and so read the names. Only ``False`` keeps them, for one turn more:
    a message the scope guard refused was not an answer yet."""
    if not pending or consumed is not False:
        return None
    turns = pending["turns"] + 1
    return None if turns >= life.turns else {**pending, "turns": turns}


# ── the numbers of a name ────────────────────────────────────────────────────────────────────────

#: What a fold loses or makes a letter of. The sign of an ordinal is kept as «th», because «2ª» is the second
#: and «2A» may be a class; the sign of a number («nº 2») is the word «n».
_ORDINAL_SIGN = re.compile(r"(?<=[0-9])\.?[\u00aa\u00ba\u00b0]")
_NUMBER_SIGN = re.compile(r"\b[nN][\u00ba\u00b0]\.?|\u2116")
#: What parts a number from its one letter: «T 4.17» is «T4.17», and «2-B» is «2B».
_APART = re.compile(r"(?<=\b[b-df-mp-xz]) (?=[0-9])|(?<=[0-9])[-\u2010-\u2015](?=[a-z]\b)")
#: A word with the digits written against it, where a dot is only between two digits; or a sign.
_PIECE = re.compile(r"[^\W_]+(?:(?<=[0-9])\.(?=[0-9])[^\W_]+)*|\n|[^\w\s]")
_WRITTEN = re.compile(r"([^\W\d_]*)([0-9]+(?:\.[0-9]+)*)([^\W\d_]*)")
#: Where two numbers are one: «1,200», «01/2023».
_JOINED = re.compile(r"[0-9][,/][0-9]")
#: A number, or a code, with the letters written against it, and a sign: «COVID-19» without them is «COVID».
_NUMBER_OR_SIGN = re.compile(r"[^\W_]*[0-9][^\W_]*(?:\.[^\W_]+)*|[^\w\s'\u2019]|_")
_PAUSES = frozenset(",;!?\n")
#: What makes an ordinal of a number, as it is typed. «2a» is not here: it is «2ª», or the class «2A».
_ORDINAL_ENDS = frozenset("th st nd rd o er ra ro era ero da do".split())
#: The words between a name and its number: «level no. 2», «level of 1999».
_SIGN_WORDS = frozenset("n no number numero".split())
_OF_WORDS = frozenset("of de do da dos das del".split())
#: The words of an answer that say nothing of WHICH. These tables too are in English, Portuguese and Spanish.
_ANSWER_WORDS = terms("yes ok please thanks want prefer have need one number quero queria prefiro escolho "
                      "preciso favor obrigado numero si quiero prefiero tengo necesito gracias el los las",
                      EVIDENCE_PREFIX)
_OPTION_WORDS = terms(_LISTED.replace("|", " "), EVIDENCE_PREFIX)


@dataclass(eq=False)
class _Number:
    """A number as a text writes it, and the words it is written beside."""

    letters: str                # against its front, when they are no word: the «t» of «T4.17»
    value: "tuple[str, ...]"    # («4», «17»), without a zero in front
    after: str                  # the letter against its end, or "th" for an ordinal
    of: str = ""                # the word before it: «level» in «level 2», «level no. 2», «level of 1999»
    to: str = ""                # the word after it: «knots» in «2. Knots»
    counts: bool = False        # with a blank and nothing else before that word: «2 kids»
    first: bool = False         # no word of the text is before it
    joined: bool = False        # a part of a longer one: the «1» of «1,200» and of «01/2023»
    rest: "set[str]" = field(default_factory=set)       # the words after it, up to a pause

    @property
    def is_code(self) -> bool:
        return bool(self.letters) or len(self.value) > 1 or self.after not in ("", "th")


class _Parts(NamedTuple):
    """A title or an answer: its words, but for the function words, and its numbers. ``spoken`` are the words as
    they are written, for the ones that say a place; what follows an «of» says none: «a de segunda» is
    Monday's, and «a do segundo» is of THE second."""

    words: "frozenset[str]"
    numbers: "list[_Number]"
    spoken: "frozenset[str]"

    def numbers_of(self, word: str) -> "list[_Number]":
        """The numbers ``word`` can have here: its own, and any of them when it has none."""
        return [one for one in self.numbers if one.of == word] or self.numbers


class _Claim(NamedTuple):
    """What ONE number of an answer says: the options it can be true of, and whether it names one. ``strange`` is
    a number of something that was not offered: a yes beside it is not a yes to the one option. ``aside`` is a
    number that no title has, of a word that none has («day 5»): it does not undo a name with its number."""

    fits: "set[int]"
    names: bool = False
    strange: bool = False
    aside: bool = False


def _term(word: str) -> str:
    return min(terms(word, EVIDENCE_PREFIX), default="")


def _having(titles: "Sequence[_Parts]", word: str) -> "set[int]":
    return {i for i, title in enumerate(titles) if word in title.words}


def _printing(titles: "Sequence[_Parts]", test: "Callable[[_Number], Any]") -> "set[int]":
    return {i for i, title in enumerate(titles) if any(map(test, title.numbers))}


def _unnumbered(name: str) -> str:
    """A title without its numbers: «Knots», which is what somebody calls «T4.17 - Knots»."""
    return " ".join(_NUMBER_OR_SIGN.sub(" ", name).split())


def _pieces(text: str) -> "Iterator[Any]":
    """The words, the numbers and the signs of a text, in order. A word written against a number is a word
    («level2»), and what mixes them otherwise is a code, read whole («10h30»)."""
    line = _APART.sub("", fold(_ORDINAL_SIGN.sub("th", _NUMBER_SIGN.sub("n ", text))))
    for found in _PIECE.finditer(line):
        run = _WRITTEN.fullmatch(found[0])
        if run is None:
            yield _Number(found[0], ("",), "") if any(map(str.isdigit, found[0])) else found[0]
            continue
        letters, digits, after = run.groups()
        if _term(letters) or letters in _SIGN_WORDS:
            yield letters
            letters = ""
        after = "th" if after in _ORDINAL_ENDS else after
        unit = after if len(after) > 1 and after != "th" else ""
        start, end = found.span()
        yield _Number(letters, tuple(one.lstrip("0") or "0" for one in digits.split(".")), "" if unit else after,
                      joined=any(map(_JOINED.fullmatch, (line[max(start - 2, 0):start + 1], line[end - 1:end + 2]))))
        if unit:
            yield unit


def _parts(text: str) -> _Parts:
    words: "set[str]" = set()
    spoken: "set[str]" = set()
    numbers: "list[_Number]" = []
    of = ""                             # the word a number would be of
    before: Any = ""                    # the piece before this one
    waits: Optional[_Number] = None     # the number whose next word was not read yet
    start = 0                           # the first number after the last pause
    for piece in _pieces(text):
        if isinstance(piece, _Number):
            piece.of, piece.first = of, not words and not spoken
            numbers.append(piece)
            of, waits = "", piece
        elif piece in _PAUSES or piece == ".":
            start = len(numbers)
            if piece != ".":            # «no. 2» and «2. Knots» go on after it
                of, waits = "", None
        elif piece[0].isalnum() and piece not in _SIGN_WORDS:
            term = _term(piece)
            if waits is not None:
                waits.to, waits.counts, waits = term, before is waits, None
            if term:
                words.add(term)
                for number in numbers[start:]:
                    number.rest.add(term)
            if before not in ("of", "de"):  # «a de segunda» is Monday's, and «a do segundo» the second's
                spoken.add(piece)
            if piece not in _OF_WORDS:
                of = term
        before = piece
    return _Parts(frozenset(words), numbers, frozenset(spoken))


def _same(said: _Number, its: _Number) -> bool:
    """Is the number somebody said the one a title prints? «2» is «2º», and «2a» is how «2ª» is typed. The
    letters of «T4.17» count when both have them, and those of «A2» always: without them it is a plain
    number."""
    return (said.value == its.value
            and (said.after == its.after or (said.after, its.after) in (("", "th"), ("th", ""), ("a", "th")))
            and (said.letters == its.letters or len(its.value) > 1 and not (said.letters and its.letters)))


def _claims(answer: _Parts, titles: "Sequence[_Parts]", ordinals: "Mapping[str, int]") -> "Iterator[_Claim]":
    """What each number of an answer says, by what it is written beside:

    * after a word of a title it is part of a name: the title that has both, and the words that follow;
    * a code, when a title has one: the titles that carry it;
    * after the word for an option it is a place;
    * before the word that a title prints after the same number («2. Knots»), that title; but «2 years» count,
      and are not the «2nd year»;
    * before any other word it counts something («2 kids») and says nothing;
    * anywhere else, the titles that print it. When none does, a title without a number may still be the one that
      was named («Knots, at 10»), and so may one whose number was said («level 2, the exam is on day 5»)."""
    known: "frozenset[str]" = frozenset().union(*(title.words for title in titles))
    coded = bool(_printing(titles, lambda its: its.is_code))
    for one in answer.numbers:
        same = [[its for its in title.numbers if _same(one, its)] for title in titles]
        fits = {i for i, found in enumerate(same) if found}
        follow = one.rest - _FRAME - _ANSWER_WORDS
        whole = {i for i, title in enumerate(titles) if follow <= title.words}
        alone = not one.of or one.of in _ANSWER_WORDS
        plain = not one.to or one.to in known or one.to in _ANSWER_WORDS
        leads = {i for i in fits if alone and one.to and any(      # «2 years» are no «2nd year»
            its.to == one.to and not its.of and (one.after or not its.after) for its in same[i])}
        if one.of in known:
            # A word with a number of its own has that one: «level 3» is not «Level 2 - Lesson 3».
            yield _Claim({i for i in whole & _having(titles, one.of)
                          if any(its in same[i] for its in titles[i].numbers_of(one.of))}, names=True)
        elif coded and one.is_code:
            yield _Claim(fits, names=True)
        elif one.of in _OPTION_WORDS:
            yield _Claim({ordinals.get(one.value[0], -1)})
        elif leads:
            yield _Claim(leads & whole, names=True)
        elif not (alone and one.counts and not plain and not one.letters and not one.after):
            yield _Claim(fits or {i for i, title in enumerate(titles) if not title.numbers},
                         strange=not (fits and alone and plain), aside=not (fits or alone))


# ── the next message ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AnswerRules:
    """How the host reads an answer.

    * ``affirms(text)``, ``denies(text)``: is this a yes, is this a no? A yes is the literal ``True``. A no is
      anything but the literal ``False``, one that raised included: nothing is picked for whoever may have
      refused.
    * ``ordinals``: the words for a place in the list, folded, and the place, from 0: ``{"first": 0}``.
    * ``search_name``: the rule that finds a name (module docstring). Without it a message picks a name only
      by being exactly that name, or by a number or a code printed in it (:func:`picked`)."""

    affirms: "Callable[[str], Any]"
    denies: "Callable[[str], Any]"
    ordinals: "Mapping[str, int]" = field(hash=False)
    search_name: Optional[SearchName] = None

    def __post_init__(self) -> None:
        if any(re.fullmatch(r"\w+", word) is None or fold(word) != word or type(place) is not int or place < 0
               for word, place in self.ordinals.items()):
            raise ValueError("ordinals goes from one folded word to a place in the list, from 0")


def picked(text: Any, options: "Sequence[str]", rules: AnswerRules) -> str:
    """The ONE of ``options`` this message picks, or ``""``: nobody can say which, and nothing is guessed.

    A no picks nothing. Then the place in the list, when that is all the message says («2», «option 2», «the
    2nd», «a segunda»), in at most :data:`MAX_PLACE_WORDS` words; then the name the message has, when
    ``search_name`` is sure of one; then a yes, when one name was offered and the message names nothing else.

    **A number that a title prints is part of its name, and so is a code.** The name ``search_name`` found has to
    have them, and they say which one it is when it is sure of none:

    * After a word of the titles a number is part of a name, whatever the word: «level 1» is the title with
      «level» AND 1, so over «Level 12» and «Level 2» it is neither. «02» is «2», and a number of something else
      does not undo it: «level 2, the exam is on day 5».
    * A code is read whole: over «T4.17 - Knots», «T4.18» picks nothing, with a yes or without one. «4.17» is
      «T4.17», because the letters count when both have them.
    * A number is worth more than a place: over «Level 2 - Knots» and «Level 3 - Knots», «the 2» is the first and
      «the second» is the second. «2» alone, and «option 2», are the place in what was shown.
    * Two readings that disagree pick nothing: a place and another name; «2», when «2. Ropes» was shown first;
      «the second», when that is a word of another title.
    * A title is its words too: «knots» is «T4.17 - Knots» when no other title has that word. ``search_name`` is
      asked once more for that, with each title without its numbers."""
    said = text if isinstance(text, str) else ""
    if not all(map(_is_name, options)) or not options or not said.strip():
        return ""
    yes = _says_true(rules.affirms, said)
    if not yes and not _says_true(lambda one: rules.denies(one) is False, said):
        return ""
    titles = [_parts(one) for one in options]
    numbered = any(title.numbers for title in titles)
    line = _line(said)
    if len(said) > MAX_READ_CHARS:
        if numbered:
            return ""                       # the number that says which may be past what is read
        said = ""
    answer = _parts(said)
    chosen = _search(line, options, rules.search_name, line)[0]
    at = _place(said, answer, titles, rules.ordinals)
    if at is not None:
        return options[at] if at >= 0 and chosen in ("", options[at]) else ""
    if not chosen and numbered and not answer.numbers:
        chosen = _search(line, options, rules.search_name, line, _unnumbered)[0]
        its = titles[options.index(chosen)].words if chosen else frozenset()
        if chosen and sum((answer.words & its or its) <= title.words for title in titles) > 1:
            return ""                       # «knots», and another title that has the word too
    at = _named(answer, titles, options.index(chosen) if chosen else None, yes, rules.ordinals)
    return options[at] if at >= 0 else ""


def _place(said: str, answer: _Parts, titles: "Sequence[_Parts]",
           ordinals: "Mapping[str, int]") -> Optional[int]:
    """The place in the list a message says, from 0, or ``None`` when that is not all it says (:data:`_PLACE`).
    It is ``-1`` when no option is there, and when another title has that number, or that word, as its own. A
    sum, a price or a percentage («+1», «$2», «2%») is not a place, whatever is around it.

    Two words are read with more care than an option and an «I want». A section may have a name of its own: «the
    second part» is no place when a title has a part, and «section 2» is none when another title prints a 2. And
    with a thank-you or a doubt around it, «the 1» is a title only when that title prints a whole 1: over «Plan
    2,500» and «Plan 1,200», «it's the 1» is not the 1 of «1,200»."""
    if any(one in "%\u2030" or category(one) in ("Sc", "Sm") for one in said):
        return None
    words = [word.rstrip(".") for word in re.findall(r"[\w.]+", fold(_NUMBER_SIGN.sub("n ", said)))]
    line = " ".join(words) if len(words) <= 3 * MAX_PLACE_WORDS else ""
    doubt = any(any(around.groups()) for around in _COURTESY.finditer(line))
    line = _COURTESY.sub("", line)
    shape = _PLACE.fullmatch(line) if len(line.split()) <= MAX_PLACE_WORDS else None
    if shape is None or any(_having(titles, _term(one)) for one in (shape["option"], shape["section"]) if one):
        return None                         # «option 2» is the name of «Option 2 - Nights»
    listed = shape["option"] in _LISTED.split("|")
    word = shape["number"] or shape["ordinal"]
    one = answer.numbers[0] if answer.numbers else None
    at = ordinals.get(word, ordinals.get(one.value[0]) if one else None)
    if one is None:
        if at is None:
            return None
        nth = (str(at + 1),)
        its_own = _printing(titles, lambda its: its.after == "th" and its.value == nth)
        return at if at < len(titles) and its_own | _having(titles, _term(word)) <= {at} else -1
    if shape["ordinal"] and (one.after not in ("a", "th") or not word[0].isdigit()
                             or one.after == "a" and _printing(titles, lambda its: its.after not in ("", "th"))):
        return None                         # a code: «T4», or «2A» when the titles have classes
    same = _printing(titles, lambda its: _same(one, its))
    if shape["number"] and (listed or not shape["the"] and not shape["sign"] and not shape["option"]):
        its_own = _printing(titles, lambda its: its.first and its.value == one.value)
    elif shape["number"] and same and not shape["option"]:
        whole = _printing(titles, lambda its: _same(one, its) and not its.after and not its.joined)
        if doubt and not whole and same != {at}:
            return None                     # the «1» of «1,200» and of «1st term» is no 1
        return same.pop() if len(same) == 1 else -1
    else:
        its_own = _printing(titles, lambda its: its.value == one.value)
    if at is not None and at < len(titles):
        return at if its_own <= {at} else -1
    if shape["option"] or one.value[0] in map(str, range(1, len(titles) + 1)):
        return -1
    return same.pop() if len(same) == 1 else -1


def _named(answer: _Parts, titles: "Sequence[_Parts]", sure: Optional[int], yes: bool,
           ordinals: "Mapping[str, int]") -> int:
    """The option a message names, or ``-1``. ``sure`` is the one ``search_name`` chose, or ``None``: the numbers
    of the message have to be true of it. When there is none, a number that is part of a name says which option,
    with the other words the titles have; and a yes is the one option, when no number is of something else."""
    claims = list(_claims(answer, titles, ordinals))
    names = any(claim.names for claim in claims)
    left = set(range(len(titles))).intersection(*(one.fits for one in claims if not (names and one.aside)))
    says = answer.words - _FRAME - _ANSWER_WORDS
    order = {_term(word): ordinals[word] for word in answer.spoken & ordinals.keys()}
    if sure is not None and not names:
        if says & titles[sure].words <= order.keys() and any(place != sure for place in order.values()):
            return -1                       # «I want the second»: is it «Second floor», or the second one?
        return sure if sure in left else -1
    for word, place in order.items():
        left &= {place, *_having(titles, word)}
    if sure is not None:
        return sure if sure in left else -1
    if names:
        for word in says:
            left &= _having(titles, word) or left
        return left.pop() if len(left) == 1 else -1
    return 0 if yes and len(titles) == 1 and left and not any(claim.strange for claim in claims) else -1


@dataclass(frozen=True)
class AnswerWording:
    """What the MODELS read on the turn of the answer: the host's own text, with no default.

    ``pending`` shows ``{options}`` to the scope guard, in one line: what a «yes, the first» answers.
    ``offered`` shows ``{options}`` to the executor. ``picked`` follows it when the message picked one, and
    shows it as ``{pick}``; ``open`` follows it when it did not."""

    pending: str
    offered: str
    picked: str
    open: str

    def __post_init__(self) -> None:
        _check_texts(self, {"pending": ("options",), "offered": ("options",), "picked": ("pick",),
                            "open": ()})


def _quoted(options: "Iterable[str]") -> str:
    return "; ".join(f"«{one}»" for one in options)


def _guarded(options: "Iterable[Any]", tool_names: "Iterable[str]") -> "list[str]":
    names = {*(str(n) for n in tool_names if n), CONSULT_DOCUMENTS}
    return [name for name in (_one_line(one, names) for one in options) if _is_name(name)]


def pending_ask(options: "Sequence[str]", wording: AnswerWording, *, tool_names: "Iterable[str]" = ()) -> str:
    """The request the scope guard is told is open, in at most :data:`ASK_MAX_CHARS` characters; ``""`` when
    nothing was offered. It names what was offered, because the guard refuses a «yes» with no object."""
    names = _guarded(options, tool_names)
    if not names:
        return ""
    line = wording.pending.format(options=_quoted(names))
    return line if len(line) <= ASK_MAX_CHARS else line[:ASK_MAX_CHARS - 1].rstrip() + "…"


def stamp_pending_ask(ask: str, metadata: "MutableMapping[str, Any]") -> None:
    """Add ``ask`` to the turn's ``SCOPE_PENDING_REQUEST``, once. A pending request OPENS the scope guard, so
    a blank one leaves the metadata as it was, with the key absent if it was absent."""
    if not ask:
        return
    before = metadata.get(mk.SCOPE_PENDING_REQUEST)
    asks = list(before) if isinstance(before, (list, tuple)) else [before] if before else []
    if ask not in asks:
        metadata[mk.SCOPE_PENDING_REQUEST] = [*asks, ask]


def executor_block(options: "Sequence[str]", pick: str, wording: AnswerWording, *,
                   tool_names: "Iterable[str]" = (), fits: "Optional[Callable[[str], Any]]" = None) -> str:
    """What the executor is told about the question that was asked; ``""`` when nothing was offered.

    The executor passes a name to the tool as it is written here, so a name is never shortened. ``fits`` is
    for a host that writes its context in a form not every name has: a name for which it does not return
    ``True`` is not listed, and a pick for which it does not is not ordered. A ``pick`` that was not offered
    is none."""
    names = [name for name in _guarded(options, tool_names) if fits is None or _says_true(fits, name)]
    if not names:
        return ""
    chosen = "".join(_guarded([pick] if pick in options else (), tool_names))
    then = wording.picked.format(pick=chosen) if chosen in names else wording.open
    return f"{wording.offered.format(options=_quoted(names))}\n{then}"


def offer_trace(rendered: Optional[Offer] = None, *, answered: "Optional[Sequence[str]]" = None,
                pick: str = "") -> "Optional[dict[str, Any]]":
    """What a trace may keep of a turn: how many names its question had (``rendered``), and, on the turn of
    the answer, how many were ``offered`` and whether one was ``chosen``. Never a name. ``None`` when neither
    happened."""
    entry: "dict[str, Any]" = {}
    if rendered is not None and rendered.names:
        entry["rendered"] = len(rendered.names)
    if answered:
        entry.update(offered=len(answered), chosen=bool(pick))
    return entry or None
