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
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from itertools import chain, groupby, islice
from string import Formatter
from typing import Any, Optional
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
#: The most words of a message that may pick by a place in the list. What else it has to be is :data:`_PLACE`.
MAX_PLACE_WORDS = 3
#: The WHOLE of such a message, folded: a number or an ordinal, with nothing around it but a yes, an article, the
#: word for an option and a please. Anything else says that the number counts something: «2 kids», «2 pm ok», «às 2».
#: So do a number and then the option («1 option», «1 opção») and the «a second» of whoever asks to be waited for.
#: The words are the ones a person types, in English, Portuguese and Spanish: in another language only the number
#: or the ordinal by itself picks, and the executor reads the rest.
_PLACE = re.compile(
    r"(?:(?:yes|ok|sim|si)\.? )?(?!a second\b)(?:(?:the|a|o|la|el) )?"
    r"(?:(?:option|opcao|opcion)\.? )?(?:(?:number|numero|n)\.? )?"
    r"(?:(?P<number>[0-9]+)|(?![0-9]+\b)(?P<ordinal>\w+)(?: (?:one|option|opcao|opcion)\.?)?)"
    r"(?: (?:please|por favor)\.?)?")
#: An ordinal written with a digit: «2nd», «2ª», «2º», «1er», «3ra», «2do». Its number is what the host lists.
_DIGIT_ORDINAL = re.compile(r"([0-9]+)(?:st|nd|rd|th|a|o|er|e?r[ao]|d[ao])")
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


def _search(query: str, names: "Sequence[str]", search_name: Optional[SearchName],
            said: str) -> "tuple[str, list[tuple[float, str]]]":
    """``(the one name that was chosen or "", [(score, name), …])``, the closest first, by the caller's rule.
    A name is its own id, so that nothing a person types is an id by accident. What was not listed is no
    answer. With no rule, and with one that raised, the equal name alone."""
    query, said = query[:MAX_READ_CHARS], said[:MAX_READ_CHARS]
    if search_name is not None:
        try:
            answer = search_name(query, [(name, name) for name in names], said=said)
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


# ── the next message ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AnswerRules:
    """How the host reads an answer.

    * ``affirms(text)``, ``denies(text)``: is this a yes, is this a no? A yes is the literal ``True``. A no is
      anything but the literal ``False``, one that raised included: nothing is picked for whoever may have
      refused.
    * ``ordinals``: the words for a place in the list, folded, and the place, from 0: ``{"first": 0}``.
    * ``search_name``: the rule that finds a name (module docstring). Without it a message picks a name only
      by being exactly that name."""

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

    A no picks nothing. Then the name the message has, when ``search_name`` is sure of one; then the place in
    the list, when that is all the message says («2», «option 2», «the 2nd», «a segunda»), in at most
    :data:`MAX_PLACE_WORDS` words; then a yes, when one name was offered."""
    said = text if isinstance(text, str) else ""
    if not all(map(_is_name, options)) or not options or not said.strip():
        return ""
    yes = _says_true(rules.affirms, said)
    if not yes and not _says_true(lambda one: rules.denies(one) is False, said):
        return ""
    chosen = _search(_line(said), options, rules.search_name, _line(said))[0]
    if chosen:
        return chosen
    place = _place(said, rules.ordinals)
    if place is not None and place < len(options):
        return options[place]
    return options[0] if yes and len(options) == 1 else ""


def _place(said: str, ordinals: "Mapping[str, int]") -> Optional[int]:
    """The place in the list a message says, from 0, or ``None`` when that is not all it says (:data:`_PLACE`).
    A sum, a price or a percentage («+1», «$2», «2%») is not a place, whatever is around it."""
    if len(said) > MAX_READ_CHARS or any(one in "%\u2030" or category(one) in ("Sc", "Sm") for one in said):
        return None
    words = re.findall(r"[\w.]+", fold(re.sub(r"\b([nN])\u00ba", r"\1", said)))   # «nº 2» folds to a «no 2»
    shape = _PLACE.fullmatch(" ".join(words)) if len(words) <= MAX_PLACE_WORDS else None
    if shape is None:
        return None
    word = shape["number"] or shape["ordinal"]
    digits = _DIGIT_ORDINAL.fullmatch(word)
    return ordinals.get(word, ordinals.get(digits[1]) if digits else None)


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
