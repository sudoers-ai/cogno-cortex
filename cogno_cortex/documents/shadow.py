"""A second way to answer ``knowledge_search``, run beside the first and recorded without being used.

A walk of a knowledge graph starts at the nodes nearest a question and formats every relation around them.
It has no floor, so it always answers something, and the executor cannot tell an answer from noise.
:class:`KnowledgeShadow` looks the same question up in the graph and in the reader's own memories, scores
each candidate by the share of the question's words it holds (``cogno_engram.lexical``), and says «nothing
relevant» when none passes. It is a :class:`~cogno_cortex.skills.knowledge_search.KnowledgeShadowPort`: the
skill starts it in parallel, waits at most what is left of its ceiling, and hands it the first answer to
describe.

**It reads only what the turn's own tools read.** The graph with the audience the call came with, never one
worked out here. The memories only when the tool that already reads them for this person is on the table.
Without a table, the graph alone.

**It leaves numbers**: ids, scores, counts, lengths and milliseconds. Not a word of the question, of a
candidate or of a name.

**It may answer** when the host says so (:attr:`KnowledgeShadow.answers`), and only then does its text leave.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Optional

from cogno_engram.lexical import (DECISION_ERROR, DECISION_PARTIAL, MAX_CANDIDATES, RELEVANCE_FLOOR,
                                  SOURCE_GRAPH, SOURCE_MATERIAL, SOURCE_MEMORY, SOURCES, Candidate, about,
                                  anchor, decide, graph_candidates, memory_candidates, rank, render,
                                  speaks_of_self, terms, variants)
from cogno_engram.textfold import fold

__all__ = ["PHASES", "PHASE_ANCHORS", "PHASE_EMBED", "PHASE_NONE", "PHASE_POOL", "PHASE_QUERY",
           "Gathered", "KnowledgeShadow", "PhasedPool", "SHADOW_CLOCK", "ShadowClock", "ShadowLimits", "anchor_walk",
           "answer_for", "capped_material", "describe_lookup", "gather", "is_question_echo",
           "material_candidates", "shadow_phase"]

#: How many ranked candidates a record names.
RECORD_TOP = 3


@dataclass(frozen=True)
class ShadowLimits:
    """Everything ONE call may cost, in one place. The numbers are the host's, measured on its own data.

    A ceiling on the wait is not a ceiling on the work: scoring is CPU on the event loop, and nothing can
    interrupt it. So the work is cut BEFORE it starts, and a call that met one of the cuts says ``capped``.

    * ``ceiling_s``: how long the turn may wait, counted from the start of the call.
    * ``nodes`` and ``memories``: fetched per spelling of the question. ``walk_depth``: how far each node is
      walked.
    * ``baseline_nodes``: how many of the first nodes are the ones the lookup itself walks, so the record can
      say what became of ITS relations.
    * ``anchors``: how many people and things the question is about are walked as well, one query each, to
      ``anchor_depth``.
    * ``material_bytes``: how much of a written material is read, cut at the end of a line.
    * ``candidates``: how many are scored, over all the sources in their fixed order."""

    ceiling_s: float
    nodes: int
    walk_depth: int
    baseline_nodes: int
    memories: int
    anchors: int
    anchor_depth: int
    material_bytes: int
    candidates: int = MAX_CANDIDATES

    def __post_init__(self) -> None:
        if (isinstance(self.ceiling_s, bool) or not isinstance(self.ceiling_s, (int, float))
                or not math.isfinite(self.ceiling_s) or self.ceiling_s < 0):
            raise ValueError("ceiling_s is a finite number of seconds")
        for name in ("nodes", "walk_depth", "baseline_nodes", "memories", "anchors", "anchor_depth",
                     "material_bytes", "candidates"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} is a whole number, not negative")


# ── the clock: where a call spends its time, and where it was cut ────────────────────────────────

PHASE_EMBED = "embed"        # turning the question into vectors
PHASE_POOL = "pool"          # waiting for a connection
PHASE_QUERY = "query"        # the walk of the question, and the memories
PHASE_ANCHORS = "anchors"    # the walks of who and what the question is about
PHASE_NONE = "none"          # not cut, or cut in the scoring, which is none of the four
#: What ``timed_out_in`` may say. A closed set: a phase nobody declared is recorded as ``none``.
PHASES = frozenset({PHASE_EMBED, PHASE_POOL, PHASE_QUERY, PHASE_ANCHORS, PHASE_NONE})


class ShadowClock:
    """One call's phase, and the time its anchors took."""

    __slots__ = ("phase", "anchor_ms", "anchor_t0")

    def __init__(self) -> None:
        self.phase = PHASE_NONE
        self.anchor_ms = 0.0
        self.anchor_t0: Optional[float] = None

    def enter(self, phase: str) -> str:
        """Mark ``phase`` and return the one it replaced."""
        before, self.phase = self.phase, phase
        return before

    def anchor_total_ms(self, now: Optional[float] = None) -> float:
        """The walks that ended, plus the one in flight."""
        total = self.anchor_ms
        if self.anchor_t0 is not None:
            total += ((time.monotonic() if now is None else now) - self.anchor_t0) * 1000.0
        return round(total, 1)

    def cut_in(self) -> str:
        return self.phase if self.phase in PHASES else PHASE_NONE


#: The clock of the call that runs in THIS task, ``None`` anywhere else. The reads and the connection pool
#: are not this module's code and reach it here; the shadow has a task of its own, so it stays there.
SHADOW_CLOCK: "ContextVar[Optional[ShadowClock]]" = ContextVar("documents_shadow_clock", default=None)


def shadow_phase(phase: str) -> None:
    """Mark ``phase`` on the clock of the call that runs here, if there is one."""
    clock = SHADOW_CLOCK.get()
    if clock is not None:
        clock.enter(phase)


@contextmanager
def anchor_walk(acc: "dict[str, Any]") -> "Iterator[None]":
    """Time ONE anchor's walk, into ``acc["anchor_ms"]`` and into the clock.

    The phase goes back to what it was when the walk ends. When it is cut the phase STAYS, which is how the
    record knows where the call was."""
    clock = SHADOW_CLOCK.get()
    before = clock.enter(PHASE_ANCHORS) if clock is not None else PHASE_NONE
    started = time.monotonic()
    if clock is not None:
        clock.anchor_t0 = started
    ended = False
    try:
        yield
        ended = True
    finally:
        ms = (time.monotonic() - started) * 1000.0
        acc["anchor_ms"] = round(float(acc.get("anchor_ms") or 0.0) + ms, 1)
        if clock is not None:
            clock.anchor_ms += ms
            clock.anchor_t0 = None
            if ended:
                clock.enter(before)


class PhasedPool:
    """A connection pool whose WAIT is marked on the clock. ``connection()`` is the pool's own, and so is
    everything else. A wait that is cut leaves the phase at ``pool``."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    def __getattr__(self, name: str) -> Any:
        if name == "_pool":
            raise AttributeError(name)
        return getattr(self._pool, name)

    @asynccontextmanager
    async def connection(self, *args: Any, **kwargs: Any) -> "AsyncIterator[Any]":
        clock = SHADOW_CLOCK.get()
        before = clock.enter(PHASE_POOL) if clock is not None else PHASE_NONE
        async with self._pool.connection(*args, **kwargs) as conn:
            if clock is not None:
                clock.enter(before)
            yield conn


# ── a memory that only says that somebody asked ──────────────────────────────────────────────────

# In the two languages the memories are written in: language data, folded (no accents, no capitals).
_ASKING = re.compile(
    r"\W*(?:\w+\W+){0,5}?(?<!nao )(?<!not )(?:"
    r"(?:quer|queria|quis|deseja|gostaria de|precisa|pediu para) saber\b|perguntou\b|"
    r"(?:want(?:s|ed)?|would like|need(?:s|ed)?) to (?:know|find out)\b|"
    r"(?:asked|asks|is asking|inquired) (?:about|if|whether|wh\w+|how)\b)")
#: A clause that goes on with the question before it: «… and whether it hurts».
_STILL_ASKING = re.compile(r"\W*(?:about|whether|how (?:much|many)|sobre|qual|quais|quant[oa]s?)\b")
#: A run of stops, or a run of blanks. Read one run at a time (:func:`_clauses`).
_RUN = re.compile(r"[.!?;,]+|\s+")
_BLANKS = re.compile(r"\s+")
#: The word that joins two statements, read BEFORE the fold: folded, «é» would be one.
_JOINER = re.compile(r"(?:e|and|mas|but|por[ée]m|porque|because|pois)\s+", re.IGNORECASE)


def _clauses(text: str) -> "list[str]":
    """``text`` cut where one statement ends and the next may begin: at a stop followed by a blank, at a
    line break, at a joining word between blanks. Each run of blanks is looked at once, so the cost grows
    with the text and not with its square."""
    out: "list[str]" = []
    start = at = 0
    while (run := _RUN.search(text, at)) is not None:
        begin, at = run.span()
        if not text[begin].isspace():
            after = _BLANKS.match(text, at)
            if after is not None:
                out.append(text[start:begin])
                start = at = after.end()
            continue
        joiner = _JOINER.match(text, at)
        end = at
        while begin < end:
            if joiner is not None and text[begin] != "\n":
                out.append(text[start:begin])
                start = at = joiner.end()
                break
            line = text.find("\n", begin, end)
            if line < 0:
                break
            begin = line
            while begin < end and text[begin] == "\n":
                begin += 1
            out.append(text[start:line])
            start = begin
    out.append(text[start:])
    return out


def is_question_echo(content: str) -> bool:
    """Does a memory only say that somebody ASKED something, «the person wants to know X»?

    It matches a question about X by carrying its words and knows nothing about X. A clause of two or more
    words that is not the question keeps the whole memory: a repeated question costs less than a lost
    fact."""
    asked = False
    for clause in map(fold, _clauses(content or "")):
        if _ASKING.match(clause):
            asked = True
        elif len(clause.split()) > 1 and not (asked and _STILL_ASKING.match(clause)):
            return False
    return asked


# ── a written material, for a host that has one ──────────────────────────────────────────────────

_HEADING = re.compile(r"#{1,6}[ \t]+\S")


def material_candidates(topics: "Sequence[Any]", limit: Optional[int] = None) -> "list[Candidate]":
    """One candidate per SECTION of each topic (a ``title`` and a ``content``), the title in front of it.

    The id is two ordinals and never a title. ``limit`` stops the building, not only the answer."""
    out: "list[Candidate]" = []
    for ti, topic in enumerate(topics):
        lines = str(getattr(topic, "content", "") or "").splitlines()
        if lines and _HEADING.match(lines[0]):
            lines = lines[1:]                      # the topic's own heading is its title
        sections: "list[list[str]]" = [[]]
        for line in lines:
            if _HEADING.match(line):
                sections.append([])
            sections[-1].append(line)
        title = str(getattr(topic, "title", "") or "")
        for si, section in enumerate(s for s in sections if any(x.strip() for x in s)):
            if limit is not None and len(out) >= limit:
                return out
            body = "\n".join(section).strip()
            out.append(Candidate(id=f"mat:{ti}.{si}", source=SOURCE_MATERIAL, text=f"{title}\n{body}",
                                 prior=len(out)))
    return out


def capped_material(text: Optional[str], limit_bytes: int, *,
                    parse: "Callable[[str], Sequence[Any]]") -> "tuple[Sequence[Any], bool]":
    """``(topics, capped)``: at most ``limit_bytes`` of ``text`` handed to ``parse``, cut at the last line
    break that fits. The cut comes before the parse, which is CPU too."""
    body = text or ""
    capped = len(body) > limit_bytes or len(body.encode("utf-8")) > limit_bytes
    if capped:
        head = body[:limit_bytes + 1].encode("utf-8")[:limit_bytes].decode("utf-8", "ignore")
        line = head.rfind("\n")
        body = head[:line] if line > 0 else head
    return parse(body), capped


# ── what the two paths say ───────────────────────────────────────────────────────────────────────

def describe_lookup(found: Optional[str], asked: "Sequence[str]") -> "dict[str, Any]":
    """The lookup's own answer as three facts: its length, how many relations it lists, and whether it holds
    even one WHOLE word of the question."""
    if found is None:
        return {"chars": 0, "edges": 0, "has_query_word": False}
    body = [line for line in found.splitlines() if line.startswith("- ")]
    words = frozenset().union(*(terms(question, 0) for question in asked))
    return {"chars": len(found), "edges": len(body),
            "has_query_word": bool(words & terms("\n".join(body), 0))}


def answer_for(query: str, decision: str, picked: "Sequence[Any]", *,
               partial_sentence: Optional[str]) -> "Optional[dict[str, Any]]":
    """What the tool hands the executor, as ``{"text", "whole"}``, or ``None`` when the lookup's answer
    stands: after an error, and for a partial answer the host has no sentence for.

    An empty ``text`` is «nothing recorded». The tool puts its own opening line over the rest; a PARTIAL
    answer brings ``partial_sentence``, with ``{query}`` in it, because it has to say that it is one. The
    candidates' ids stay out: nothing reads them there, and a reply could repeat one."""
    if decision == DECISION_ERROR or (decision == DECISION_PARTIAL and not partial_sentence):
        return None
    lines = render(query, picked, decision=decision).splitlines()[1:] if picked else []
    text = "\n".join("- " + line.split("] ", 1)[-1] for line in lines)
    if decision == DECISION_PARTIAL and partial_sentence:
        return {"text": f"{partial_sentence.format(query=repr(query))}\n{text}", "whole": True}
    return {"text": text, "whole": False}


# ── gathering ────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Gathered:
    """What one call fetched, before anything is scored. ``read`` and ``failed`` are sources; ``capped`` says
    a limit left something unread; a failed anchor is counted apart and is not a failure of the graph."""

    variants: "list[str]"
    candidates: "list[Candidate]"
    read: "list[str]"
    failed: "list[str]"
    capped: bool
    anchor_walks: int
    anchor_walks_failed: int
    anchor_ms: float


async def gather(reader: Any, scope: str, query: str, original: str, *, audience: str,
                 memory_scope: Optional[str], limits: ShadowLimits, anchors: "Sequence[str]" = (),
                 material: Optional[str] = None,
                 parse_material: "Optional[Callable[[str], Sequence[Any]]]" = None) -> Gathered:
    """Fetch what it is told to and nothing else. Who may read what was decided before
    (:class:`KnowledgeShadow`): ``None`` for a source reads none of it.

    ``reader`` has ``knowledge_reads(scope, questions, *, audience, memory_scope[, anchors])`` and returns
    ``graph``, ``anchored``, ``memory``, ``read``, ``failed`` and the anchors' counts. ``anchors`` go in the
    SAME call, with the same audience, and only when there are any.

    Each kind of candidate is built up to one more than there is room for, so that a full table is noticed
    without building what would not be scored."""
    questions = variants(query, original)
    also = {"anchors": list(anchors)} if anchors else {}
    reads = await reader.knowledge_reads(scope, questions, audience=audience, memory_scope=memory_scope,
                                         **also)
    failed = list(reads.get("failed") or [])
    room = limits.candidates
    candidates = graph_candidates([*(reads.get("graph") or []), *(reads.get("anchored") or [])],
                                  limit=room + 1, baseline_nodes=limits.baseline_nodes)
    candidates += memory_candidates([m for m in reads.get("memory") or []
                                     if not is_question_echo(getattr(m, "content", ""))],
                                    limit=room + 1 - len(candidates))
    read = [source for source in (SOURCE_GRAPH, SOURCE_MEMORY) if source in (reads.get("read") or [])]
    capped = len(candidates) > room
    if material is not None and not capped:
        try:
            if parse_material is None:
                raise TypeError("a material needs its parser")
            topics, cut = capped_material(material, limits.material_bytes, parse=parse_material)
            candidates += material_candidates(topics, limit=room + 1 - len(candidates))
            capped = cut
            read.append(SOURCE_MATERIAL)
        except Exception:  # noqa: BLE001 — recorded, as a store that failed is
            failed.append(SOURCE_MATERIAL)
    return Gathered(questions, candidates[:room], read, failed, capped or len(candidates) > room,
                    anchor_walks=int(reads.get("anchor_walks") or 0),
                    anchor_walks_failed=int(reads.get("anchor_walks_failed") or 0),
                    anchor_ms=round(float(reads.get("anchor_ms") or 0.0), 1))


# ── the shadow ───────────────────────────────────────────────────────────────────────────────────

@dataclass
class KnowledgeShadow:
    """The second path of ONE turn.

    * ``reader``: the one :func:`gather` calls. ``limits``: what a call may cost.
    * ``records``: where each call leaves its record. The host keeps the same list.
    * ``original``: what the person wrote, in their language; the tool's query is the model's.
    * ``memory_scope``: whose memories. Read only when ``memory_tool`` is ``offered``.
    * ``offered``: the turn's FINAL tools, after everything that takes one away. ``None``, nobody said,
      reads the graph and no more.
    * ``contact``: the label of who asks; blank for a visitor nobody knows. ``named``: what the message names
      (:meth:`name`). Both become ANCHORS: their relations are walked too, by the same reader for the same
      audience, and come back as a partial answer when nothing answers the question itself.
    * ``answers``: only ``True`` lets the text of a decision leave. ``partial_sentence``: how a partial answer
      opens (:func:`answer_for`); without it the lookup answers instead."""

    reader: Any
    limits: ShadowLimits
    records: "list[dict[str, Any]]" = field(default_factory=list)
    original: str = ""
    memory_scope: Optional[str] = None
    memory_tool: str = "search_history"
    offered: "Optional[frozenset[str]]" = None
    floor: float = RELEVANCE_FLOOR
    contact: str = ""
    named: "tuple[str, ...]" = ()
    answers: bool = False
    partial_sentence: Optional[str] = None
    _clock: Optional[ShadowClock] = field(default=None, init=False, repr=False, compare=False)

    @property
    def ceiling_s(self) -> float:
        """How long the skill may wait, counted from the start of the call."""
        return self.limits.ceiling_s

    def name(self, intent: Any) -> None:
        """Take what the message NAMES from an intent: its people, its objects and its place. Not its
        concepts: a concept is what is asked about a thing, and would make every relation of a common word
        be about the question. An intent nobody can read names nothing."""
        try:
            labels = [*(getattr(intent, "entities_people", None) or []),
                      *(getattr(intent, "entities_objects", None) or []),
                      getattr(intent, "location", None)]
            self.named = tuple(str(label).strip() for label in labels if str(label or "").strip())
        except Exception:  # noqa: BLE001 — a turn whose intent cannot be read has no names
            self.named = ()

    def _anchor_set(self, query: str) -> "tuple[list[str], bool]":
        asker = self.contact.strip()
        speaks = bool(asker) and (speaks_of_self(self.original) or speaks_of_self(query))
        first: "dict[tuple[str, ...], str]" = {}
        for label in ([asker] if speaks else []) + list(self.named):
            words = anchor(label)
            if words:
                first.setdefault(words, label)
        labels = list(first.values())[:self.limits.anchors]
        return labels, speaks and labels[:1] == [asker]

    def anchors(self, query: str) -> "list[str]":
        """Who and what this question is about, in the order they are walked: the asker, only when the
        question speaks of them, and then what the message names. Each once."""
        return self._anchor_set(query)[0]

    def may_read(self, source: str) -> bool:
        """May THIS reader's turn read ``source``? The graph is what the tool being called reads. Memories
        need their own tool on the table. Nothing else is read in a turn."""
        if source == SOURCE_GRAPH:
            return True
        return source == SOURCE_MEMORY and self.offered is not None and self.memory_tool in self.offered

    async def observe(self, scope: str, query: str, *, audience: str) -> "dict[str, Any]":
        """The decision for one call, without having seen the lookup's answer."""
        started = time.monotonic()
        memory_scope = self.memory_scope if self.memory_scope and self.may_read(SOURCE_MEMORY) else None
        anchors, asker = self._anchor_set(query)
        clock = self._clock = ShadowClock()
        token = SHADOW_CLOCK.set(clock)
        try:
            got = await gather(self.reader, scope, query, self.original, audience=audience,
                               memory_scope=memory_scope, limits=self.limits, anchors=anchors)
        finally:
            SHADOW_CLOCK.reset(token)
        ranked = rank(got.candidates, got.variants)
        decision, picked = decide(ranked, failed=got.failed, floor=self.floor, anchors=anchors)
        partial = decision == DECISION_PARTIAL

        def passes(score: float) -> bool:
            return bool(score >= self.floor and score > 0)

        new: "dict[str, Any]" = {
            "decision": decision,
            "floor": self.floor,
            "variants": len(got.variants),
            "read": got.read,
            "failed": got.failed,
            "capped": got.capped,
            "candidates": {s: sum(1 for c in got.candidates if c.source == s) for s in SOURCES},
            "top": [{"id": c.id, "source": c.source, "score": round(score, 3), "chars": len(c.text),
                     "kept": passes(score)} for score, c in ranked[:RECORD_TOP]],
            "kept": len(picked),
            "chars": len(render(query, picked, decision=decision)),
            # Who the question was about, as COUNTS, and what was handed over for it.
            "anchors": {"asker": int(asker), "named": len(anchors) - int(asker)},
            "anchor_walks": got.anchor_walks,
            "anchor_walks_failed": got.anchor_walks_failed,
            "anchor_ms": got.anchor_ms,
            "anchored": sum(1 for c in got.candidates if about(c, anchors)) if anchors else 0,
            "partial_ids": [c.id for _, c in picked] if partial else [],
            # What became of the relations the lookup itself walks: measured on every call.
            "old_candidates": sum(1 for _, c in ranked if c.old),
            "old_relevant": sum(1 for score, c in ranked if c.old and passes(score)),
            "old_relevant_kept": sum(1 for score, c in picked if c.old and passes(score)),
            "old_partial_kept": sum(1 for _, c in picked if c.old) if partial else 0,
            "elapsed_ms": round((time.monotonic() - started) * 1000.0, 1),
        }
        # The only text. It leaves through the tool's answer and `settle` keeps it out of the record.
        answer = (answer_for(query, decision, picked, partial_sentence=self.partial_sentence)
                  if self.answers is True else None)
        return new if answer is None else {**new, "_answer": answer}

    def settle(self, new: "Optional[dict[str, Any]]", *, query: str, outcome: str,
               old_found: Optional[str], old_status: str, shadow_ms: float, waited_ms: float,
               error: str = "") -> "dict[str, Any]":
        """Add the lookup's answer, described and not quoted, and keep the record. It is described when the
        shadow did not finish too: what the first path does must not depend on the second."""
        clock, self._clock = self._clock, None
        record: "dict[str, Any]" = {
            "n": len(self.records) + 1, "outcome": outcome,
            "shadow_ms": round(float(shadow_ms), 1), "waited_ms": round(float(waited_ms), 1),
            "timed_out_in": clock.cut_in() if outcome == "timeout" and clock else PHASE_NONE,
            "anchor_ms": clock.anchor_total_ms() if clock is not None else 0.0,
        }
        if error:
            record["error"] = error
        record.update({k: v for k, v in (new or {}).items() if not k.startswith("_")})
        if self.answers is True:
            record["served"] = "hybrid" if (new or {}).get("_answer") is not None else "walk"
        record["old"] = {"status": old_status,
                         **describe_lookup(old_found, variants(query, self.original))}
        self.records.append(record)
        return record
