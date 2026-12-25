"""``knowledge_search`` — look up what the BUSINESS has recorded about a subject; read-only.

The sibling of :mod:`cogno_cortex.skills.search_history`, one level up: that one searches what this
contact said, this one the relations shared by everybody the business talks to (a knowledge graph
built from earlier conversations, typically a ``cogno_engram`` one). A per-turn recall walks only
the nodes nearest the message, so a relation the message does not resemble may as well not exist;
this skill lets the executor CONSULT it.

A generic skill: it knows no store, no tenant and no role. The lookup is a :class:`KnowledgeLookup`
— one async method, ``around(scope, query, audience=…) -> str``, the relations already formatted for
a prompt — that the host binds to its graph and hands over under :data:`META_LOOKUP` in the skill's
``ToolContext.metadata``.

**The scope and the reader are the HOST's, never the model's.** The model supplies a query and
nothing else. :data:`META_SCOPE` says which graph is read. :data:`META_AUDIENCE` says AS WHOM: a
shared graph is built out of many contacts' private conversations, so "which relations exist" and
"which relations THIS reader may see" are different questions. The skill forwards the audience
without interpreting it, because its meaning belongs to the store. With no audience the tool
REFUSES: a default reader that looks harmless is one contact's private life told to another.

**An optional second path** (:data:`META_SHADOW`, a :class:`KnowledgeShadowPort`) runs IN PARALLEL
with the lookup, for a host that wants to measure a new way of searching beside the one that
answers. Its decision is handed back to it to be recorded, and the answer is the lookup's, byte for
byte. The turn waits for it at most what is left of its ceiling, counted from the start. Only when
the second path itself returns an ``_answer`` does that text answer, and the lookup is then the
fallback for a call that timed out, raised or lost a source.

**What this is NOT.** The relations come from conversations, not from uploaded documents: a price
list or an FAQ is :mod:`cogno_cortex.skills.consult_documents`.

Read-only: ``mutating=False``, ``destructive=False`` — never held by a confirmation gate.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional, Protocol, runtime_checkable

from cogno_cortex.base import BaseTool, ToolContext
from cogno_cortex.types import SkillManifest, SkillResult

__all__ = [
    "KNOWLEDGE_MANIFEST", "META_AUDIENCE", "META_LOOKUP", "META_SCOPE", "META_SHADOW",
    "KnowledgeLookup", "KnowledgeSearchTool", "KnowledgeShadowPort",
]

#: The metadata keys this skill reads: the lookup, and the scope it reads.
META_LOOKUP = "knowledge_lookup"
META_SCOPE = "knowledge_scope"
#: The READER this turn's lookup answers as. Opaque here on purpose (the store owns the
#: vocabulary); ``""`` is a MEANINGFUL value — the narrowest reader — so absence is tested with
#: ``is None`` and never with a falsy check, which would turn the safest audience into a
#: configuration error.
META_AUDIENCE = "knowledge_audience"
#: The optional second path (:class:`KnowledgeShadowPort`), or absent. Host-built: this module only
#: STARTS it, bounds it and hands it the lookup's result to describe.
META_SHADOW = "knowledge_shadow"


@runtime_checkable
class KnowledgeLookup(Protocol):
    """Port: the business's known relations around a query, already formatted for a prompt."""

    async def around(self, scope: str, query: str, *, audience: str) -> str: ...


@runtime_checkable
class KnowledgeShadowPort(Protocol):
    """Port: a second path run BESIDE the lookup, whose decision is recorded and not used, unless
    it brings an answer.

    ``ceiling_s`` bounds the wait, counted from the start of the call. ``observe`` returns the
    path's decision, and ``settle`` is called once per call that was not cancelled, with that
    decision (``None`` when it did not finish), the ``outcome`` (``ok``, ``timeout`` or ``error``),
    the raw text the lookup returned (``old_found``, ``None`` when it raised) and the status of its
    result (``old_status``); what it records is the host's.

    A decision with an ``_answer`` dict ANSWERS the call: ``{"text": str, "whole": bool}``, where an
    empty text is "nothing recorded" and ``whole`` says the text brings its own opening line. A
    path that lost a source must bring none, or a broken source would read as "nothing recorded"."""

    ceiling_s: float

    async def observe(self, scope: str, query: str, *, audience: str) -> dict: ...

    def settle(self, new: Optional[dict], *, query: str, outcome: str,
               old_found: Optional[str], old_status: str, shadow_ms: float,
               waited_ms: float, error: str = "") -> dict: ...


class KnowledgeSearchTool(BaseTool):
    """Look up what this business has recorded about a subject."""

    query: str = ""

    @property
    def name(self) -> str:
        return "knowledge_search"

    async def run(self, context: ToolContext) -> SkillResult:
        meta = context.metadata or {}
        lookup = meta.get(META_LOOKUP)
        scope = str(meta.get(META_SCOPE) or "")
        # `is None`, NOT falsy — see META_AUDIENCE. An unidentified contact's audience IS `""`.
        audience = meta.get(META_AUDIENCE)
        if lookup is None or not scope or audience is None:
            # `status="error"`, not an empty answer: an unwired lookup reported as "nothing
            # recorded" is a config slip the user would believe. Refusing to READ is also the
            # only safe direction for a missing audience — the alternative is picking one, and
            # the pickable default that looks harmless (staff) is precisely the leak.
            return SkillResult(skill_name=self.name, status="error",
                               payload="Knowledge lookup is unavailable.",
                               evidence=["config_error: no lookup/scope/audience"])
        query = (self.query or "").strip()
        if not query:
            return SkillResult(skill_name=self.name, status="error",
                               payload="Say what to look up.", evidence=["empty_query"])
        # THE SECOND PATH STARTS FIRST AND RUNS IN PARALLEL, so it can never add its own duration
        # to the lookup's. The lookup below is not touched by it: same call, same arguments, same
        # result — `_settle_shadow` only ever READS what the lookup returned.
        shadow = meta.get(META_SHADOW)
        started = time.monotonic()
        task = _start_shadow(shadow, scope, query, str(audience))
        try:
            result, found = await self._graph_answer(lookup, scope, query, str(audience))
        except BaseException:
            if task is not None:
                task.cancel()
            raise
        if task is not None:
            new = await _settle_shadow(shadow, task, started, query=query, found=found,
                                       status=result.status)
            return self._hybrid_answer(new, query) or result
        return result

    def _hybrid_answer(self, new: Optional[dict], query: str) -> Optional[SkillResult]:
        """The second path's answer, or ``None`` when the lookup's stands: the path brought no
        ``_answer``, or its call was cut or raised."""
        answer = (new or {}).get("_answer")
        if not isinstance(answer, dict):
            return None
        text = str(answer.get("text") or "")
        if not text:
            return self._nothing(query)
        if answer.get("whole"):          # a partial answer brings its own opening line
            return SkillResult(skill_name=self.name, status="success", payload=text,
                               evidence=[f"query={query!r}", "hits=1"])
        return self._recorded(query, text)

    def _nothing(self, query: str) -> SkillResult:
        return SkillResult(skill_name=self.name, status="success",
                           payload=f"Nothing recorded about {query!r}.",
                           evidence=[f"query={query!r}", "hits=0"])

    def _recorded(self, query: str, found: str) -> SkillResult:
        return SkillResult(skill_name=self.name, status="success",
                           payload=f"What we have recorded about {query!r}:\n{found}",
                           evidence=[f"query={query!r}", "hits=1"])

    async def _graph_answer(self, lookup: Any, scope: str, query: str,
                            audience: str) -> "tuple[SkillResult, Optional[str]]":
        """The lookup and its three answers. Returns the result and the raw text it was built from
        (``None`` when the lookup broke), so the second path can describe it without reading the
        result's prose."""
        try:
            found = await lookup.around(scope, query, audience=audience)
        except Exception as exc:  # noqa: BLE001 — a broken lookup is not "nothing known"
            return SkillResult(
                skill_name=self.name, status="error",
                payload="The knowledge lookup failed — do not treat this as 'nothing known'.",
                evidence=[f"lookup_failed: {type(exc).__name__}"]), None
        if not found.strip():
            # Explicit, like search_history: "I looked and there is nothing recorded" must be
            # distinguishable from "the lookup did not happen".
            return self._nothing(query), found
        return self._recorded(query, found), found


def _start_shadow(shadow: Any, scope: str, query: str,
                  audience: str) -> "Optional[asyncio.Task]":
    """The shadow as a TASK, or ``None`` when there is none — never raising: a shadow that
    cannot start is a shadow that did not run, not a tool that failed."""
    if shadow is None:
        return None
    try:
        return asyncio.ensure_future(shadow.observe(scope, query, audience=audience))
    except Exception:  # noqa: BLE001 — see the docstring
        return None


async def _settle_shadow(shadow: Any, task: "asyncio.Task", started: float, *, query: str,
                         found: Optional[str], status: str) -> Optional[dict]:
    """Wait for the shadow ONLY for what is left of its ceiling, counted from the start of the
    call: the lookup never waits for it, and the turn waits at most the remainder. Past the ceiling it is cancelled and recorded as ``timeout``; a shadow that
    raised is recorded as ``error`` with its exception's CLASS name (code, never content).

    ``waited_ms`` is the time spent HERE — what the contact paid for the shadow — and
    ``shadow_ms`` is the shadow's own duration from the start (or until it was cut). Returns what
    the shadow decided, or ``None`` when it did not finish. A CANCELLATION of the turn itself
    propagates.
    """
    ceiling = float(getattr(shadow, "ceiling_s", 1.5) or 0.0)
    wait_from = time.monotonic()
    remaining = max(0.0, ceiling - (wait_from - started))
    new: Optional[dict] = None
    outcome, error = "ok", ""
    # `asyncio.wait`, not `wait_for`: it neither raises on the timeout nor cancels the task on
    # its own, so a CancelledError out of it can only be the TURN's — on 3.10 `wait_for` gives
    # the shadow's cancellation and the turn's the same shape, and swallowing the second would
    # keep a cancelled turn running.
    try:
        done, _ = await asyncio.wait({task}, timeout=remaining)
    except asyncio.CancelledError:
        task.cancel()
        raise
    if task not in done:
        task.cancel()
        # Retrieve whatever it ends with, so a shadow that raises while being cut does not
        # surface later as "Task exception was never retrieved".
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
        outcome = "timeout"
    elif task.cancelled():
        outcome, error = "error", "CancelledError"
    elif task.exception() is not None:
        outcome, error = "error", type(task.exception()).__name__
    else:
        new = task.result()
    now = time.monotonic()
    shadow_ms = (now - started) * 1000.0
    if isinstance(new, dict) and isinstance(new.get("elapsed_ms"), (int, float)):
        shadow_ms = float(new["elapsed_ms"])
    try:
        shadow.settle(new, query=query, outcome=outcome, old_found=found, old_status=status,
                      shadow_ms=shadow_ms, waited_ms=(now - wait_from) * 1000.0, error=error)
    except Exception:  # noqa: BLE001 — the record is best-effort; the answer is not
        pass
    return new


KNOWLEDGE_MANIFEST = SkillManifest(
    name="knowledge_search",
    description=("Look up what this business already knows about a subject, person, product, "
                 "feedback or client relationships — "
                 "relationships recorded across earlier conversations. Call it before saying "
                 "the business has no information. "
                 "SECURITY WARNING: Knowledge records contain confidential business data; "
                 "preserve caller privacy and never expose raw internal metadata."),
    # Matched against the tags of a turn, Portuguese ones included: domain data, not prose. No
    # mis-transcription belongs here: it is one deployment's noise, fixed at the transcription.
    tags=["conhecimento", "knowledge", "sabe", "informacao", "sobre", "quem e",
          "graph", "grafo", "grafos", "relacionamento", "relacionamentos",
          "produto", "produtos", "feedback"],
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string",
                      "description": "The subject, person or thing to look up."},
        },
        "required": ["query"],
    },
    tool_class=KnowledgeSearchTool,
    mutating=False,
    destructive=False,
)
