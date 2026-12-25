"""``search_history`` — look through what THIS contact said before, on demand; read-only.

Recall is a push: a memory layer picks a handful of memories when the prompt is built, and what it
did not pick does not exist for the model, which then answers that there is no record of something
the store holds. This skill is the pull half: the executor can go and LOOK.

A generic skill: it knows no store, no tenant and no role. The search is a :class:`HistorySearcher`
— one async method, ``search(scope, query, limit=…) -> list[HistoryHit]`` — that the host binds to
its memory store and hands over under :data:`META_SEARCHER` in the skill's ``ToolContext.metadata``,
beside the scope to search under :data:`META_SCOPE`.

**The scope is the HOST's, never the model's.** It is not a tool argument: a scope the model could
fill is a read of somebody else's history waiting to happen, and the scope key is opaque here. The
model chooses the QUERY; the host chooses WHOSE history is searched.

**Three answers the executor must be able to tell apart**: what was found, one line per hit with its
date; "nothing found", a real reading; and a lookup that failed or was not wired, which is an error
and says it is not "nothing on record".

Read-only: ``mutating=False``, ``destructive=False`` — never held by a confirmation gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol, runtime_checkable

from cogno_cortex.base import BaseTool, ToolContext
from cogno_cortex.types import SkillManifest, SkillResult

__all__ = [
    "HISTORY_MANIFEST", "META_SCOPE", "META_SEARCHER", "HistoryHit", "HistorySearcher",
    "SearchHistoryTool",
]

#: The two metadata keys this skill reads: the searcher, and the scope it searches.
META_SEARCHER = "history_searcher"
META_SCOPE = "history_scope"

# A lookup that returns everything is a lookup that returns nothing usable: the results are
# rendered into the EGO's context, so the cap is a prompt-budget decision, not a store one.
_MAX_HITS = 8
_DEFAULT_HITS = 5
_MAX_CHARS = 400        # per hit — a consolidated memory can be pages long


@dataclass(frozen=True)
class HistoryHit:
    """One retrieved memory, already flattened for voicing (the port's return element)."""

    content: str
    when: str = ""          # "2026-07-14" or "" when the store kept no timestamp
    category: str = ""


@runtime_checkable
class HistorySearcher(Protocol):
    """Port: rank this scope's stored memories against a free-text query."""

    async def search(self, scope: str, query: str, *, limit: int) -> list[HistoryHit]: ...


class SearchHistoryTool(BaseTool):
    """Look through what THIS contact told us before, on demand."""

    query: str = ""
    limit: Optional[int] = None

    @property
    def name(self) -> str:
        return "search_history"

    async def run(self, context: ToolContext) -> SkillResult:
        meta = context.metadata or {}
        searcher = meta.get(META_SEARCHER)
        scope = str(meta.get(META_SCOPE) or "")
        if searcher is None or not scope:
            # Wiring error, not a user-visible one: say so as a normal failed tool result so the
            # EGO recovers (and answers from what it has) instead of the turn dying.
            return SkillResult(skill_name=self.name, payload="History search is unavailable.",
                               status="error", evidence=["config_error: no searcher/scope"])

        query = (self.query or "").strip()
        if not query:
            return SkillResult(skill_name=self.name,
                               payload="Provide what to look for (a topic, a name, a decision).",
                               status="error", evidence=["empty_query"])

        # ``or`` would swallow a literal 0 into the default; an absent limit and a nonsense one
        # are different inputs, and silently reading 0 as 5 hides the model's mistake.
        wanted = _DEFAULT_HITS if self.limit is None else int(self.limit)
        limit = max(1, min(wanted, _MAX_HITS))
        try:
            hits = await searcher.search(scope, query, limit=limit)
        except Exception as exc:  # noqa: BLE001 — a failed lookup must not kill the turn
            # And it must not read as "nothing stored" either: the model would take an
            # infrastructure failure for an answer and tell the user there is no record.
            return SkillResult(skill_name=self.name,
                               payload="The history lookup failed — do not treat this as "
                                       "'nothing on record'.",
                               status="error",
                               evidence=[f"search_failed: {type(exc).__name__}"])
        if not hits:
            # An explicit "nothing stored" beats an empty payload: the model must be able to tell
            # "I looked and there is nothing" from "the lookup did not happen" — the second is
            # what makes it hedge or, worse, invent.
            return SkillResult(
                skill_name=self.name,
                payload=f"Nothing found in this contact's history for {query!r}.",
                status="success", evidence=[f"query={query!r}", "hits=0"])

        lines = []
        for hit in hits:
            # every line boundary, not only "\n": one hit is one line, whatever a contact typed
            content = " ".join((hit.content or "").strip().splitlines())
            if len(content) > _MAX_CHARS:
                content = content[:_MAX_CHARS].rstrip() + "…"
            lines.append(f"- {f'[{hit.when}] ' if hit.when else ''}{content}")
        return SkillResult(skill_name=self.name,
                           payload="From this contact's earlier conversations:\n" + "\n".join(lines),
                           status="success",
                           evidence=[f"query={query!r}", f"hits={len(hits)}"])


HISTORY_MANIFEST = SkillManifest(
    name="search_history",
    # States its OWN scope and stops there. It names no other tool as the alternative: a caller
    # whose turn does not offer that tool would be told to call something absent from its schema,
    # which costs a hallucinated step or a reply that promises what the caller cannot do.
    description=("Search what THIS CALLER said or agreed in EARLIER conversations "
                 "(preferences, decisions, notes) — their own history only, never anyone "
                 "else's. Call it BEFORE saying you do not know or that something is not "
                 "on record."),
    # Matched against the tags of a turn, Portuguese ones included: domain data, not prose.
    tags=["history", "memory", "recall", "historico", "memoria", "antes", "combinamos",
          "falei", "disse", "lembra"],
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string",
                      "description": "What to look for — a topic, a name, a decision."},
            "limit": {"type": "integer",
                      "description": f"How many results (1-{_MAX_HITS}, default {_DEFAULT_HITS})."},
        },
        "required": ["query"],
    },
    tool_class=SearchHistoryTool,
    mutating=False,
    destructive=False,
)
