"""A closed catalog of documents read from a folder, and the port that ranks them for a question.

NOT a skill: there is no tool here and no manifest. It is the piece under one (or under a prompt that
quotes a topic): a handful of curated markdown files that a business or a product ships with its
agent, found by name or by a question. For documents people upload, with owners, readers and
passages, use :mod:`cogno_cortex.skills.consult_documents`.

* :class:`KnowledgeCatalog` — one topic per ``*.md`` of the folder YOU give, or per text of a source of
  yours, when the topics change while the process runs. **Closed**: a topic is addressed by its name
  from a fixed set, there is no path in the interface, and so no name a model invents can reach a file
  outside the folder.
* :class:`KnowledgeIndex` — the port that ranks topics for a free text, and answers with their NAMES.
  :class:`LexicalIndex` is the one that ships: pure Python, deterministic, TF-IDF. An embedding one is
  an option, never an obligation (``cogno_engram.EngramIndex`` satisfies this port).
* :func:`format_topic_list` — the catalog as a list a model reads.

**What a word is, is yours to say.** :class:`LexicalIndex` takes the tokenizer, and
:func:`tokenizer` builds the usual one over the text FOLD you pass (how accents and case compare).
There is no default fold on purpose: the text a person types and the text of the files must be folded
by one function, usually one your application already has, and a second one here would disagree with
it in silence. ``cogno_engram.textfold.fold`` is a good one; ``str.casefold`` is enough for a
language with no accents.

**A document's text is somebody else's text.** It never reaches a log: the one line there is carries
the class of an error of your source and nothing else. The list that :func:`format_topic_list` renders
passes the library's guard (:func:`cogno_anima.security.prompt_guard.sanitize_untrusted`).
``DocEntry`` carries the text as it is in the file: whoever puts a title or a content in a prompt
passes it through that same guard.

Needs no extra.
"""

from __future__ import annotations

import logging
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Protocol, Sequence, Union, runtime_checkable

from cogno_anima.security.prompt_guard import sanitize_untrusted

__all__ = [
    "MAX_DOC_CHARS", "SUMMARY_CHARS", "TOPICS_HEADER", "DocEntry", "DocSource", "KnowledgeCatalog",
    "KnowledgeIndex", "LexicalIndex", "doc_key", "format_topic_list", "tokenizer",
]

log = logging.getLogger(__name__)

#: The most of one file that is kept. A curated topic is short, but a size is never trusted: the
#: content ends up in a prompt.
MAX_DOC_CHARS = 8_000
#: The most of a topic's summary that a listing shows.
SUMMARY_CHARS = 110
#: The line above the topics. It names no tool: the list may be rendered in a prompt that has none,
#: and an instruction to call a tool that does not exist is a hallucination handed out on purpose.
TOPICS_HEADER = "Available topics (ask for one of these by name):"

#: Answers the files there are NOW, each as ``(file name, text)``. The very same object as the last time
#: says that nothing changed.
DocSource = Callable[[], "Iterable[tuple[str, str]]"]

_WORD = re.compile(r"[a-z0-9]{2,}")


def doc_key(name: str) -> str:
    """The canonical name of a topic: lower case, hyphens folded to underscores.

    The loader and :meth:`KnowledgeCatalog.read` both go through this function. Two spellings of the
    rule would make every hyphenated topic one that the index finds and nobody can read."""
    return (name or "").strip().lower().replace("-", "_")


def tokenizer(fold: "Callable[[str], str]") -> "Callable[[str], list[str]]":
    """The usual word splitter over YOUR text fold: runs of two or more ASCII letters and digits.

    ``fold`` must bring a letter to its plain form (``ã`` to ``a``) if the language has accents: what
    it leaves outside ``a-z0-9`` separates words."""
    def tokens(text: str) -> "list[str]":
        return _WORD.findall(fold(text))
    return tokens


@dataclass(frozen=True)
class DocEntry:
    """One topic: addressed by ``name`` (the file's stem, canonical), summarised for a listing."""

    name: str
    title: str
    summary: str
    content: str


@runtime_checkable
class KnowledgeIndex(Protocol):
    """Port: rank the topics of a catalog for a free text. Returns their NAMES, best first; an empty
    list is "nothing matched"."""

    async def search(self, query: str, k: int = 3) -> list[str]: ...


def _entries(texts: "Iterable[tuple[str, str]]", max_chars: int) -> "dict[str, DocEntry]":
    """The topics of a set of files, by key, in the order they came."""
    docs: "dict[str, DocEntry]" = {}
    for file, text in texts:
        stem = Path(file).stem
        content = text.strip()[:max_chars]
        title, summary = stem, ""
        for line in content.splitlines():
            line = line.strip()
            if not title or title == stem:
                if line.startswith("#"):
                    title = line.lstrip("# ").strip()
                    continue
            if line and not line.startswith("#"):
                summary = line
                break
        key = doc_key(stem)
        docs[key] = DocEntry(name=key, title=title, summary=summary, content=content)
    return docs


class KnowledgeCatalog:
    """The closed set of topics of one folder, read once, when it is built; or of a ``source``.

    The title of a topic is its first markdown heading (or the file's stem) and its summary the first
    line of prose. A folder that does not exist is an EMPTY catalog, not an error; check
    :meth:`topics` at start-up if yours must have some. Two files whose names differ only in ``-``
    and ``_`` are one topic, and the last one in file order stands.

    NO folder is a ``ValueError``: ``None``, an empty text (a setting nobody filled) or a path that is
    a file. To the file system an empty path is the folder the process was started in, and every
    markdown file there would become a topic. ``Path("")`` cannot be told from ``Path(".")``, so hand
    over the setting as it was read and not wrapped in a ``Path``.

    ``source`` (:data:`DocSource`) stands in the folder's place, for topics that change while the process
    runs. It is asked on every :meth:`topics` and :meth:`read`, so it has to be cheap: keep the set and
    answer the same object until a file changes, and nothing is parsed again. One that raises, or whose
    set cannot be read, keeps the last good set (an empty one, the first time), with a WARNING. Watching a
    folder, and how much of it is read, is yours. Whoever puts a list and a text in one prompt takes both
    from ONE :meth:`topics`: the next call may answer newer texts."""

    def __init__(self, docs_dir: "Union[str, os.PathLike[str], None]" = None, *,
                 source: "Optional[DocSource]" = None, max_chars: int = MAX_DOC_CHARS) -> None:
        self._source, self._max_chars = source, max_chars
        self._docs: "dict[str, DocEntry]" = {}
        self._made_of: object = object()        # the set the topics are of; no source answers this one
        if source is not None:
            if docs_dir is not None:
                raise ValueError("give docs_dir or a source, not both")
            if not callable(source):
                raise TypeError("source is a callable that answers the files")
            self._now()
            return
        if docs_dir is None or not os.fspath(docs_dir):
            raise ValueError("docs_dir is empty: give the folder of the topics")
        folder = Path(docs_dir)
        if folder.exists() and not folder.is_dir():
            raise ValueError("docs_dir is not a folder")
        if folder.exists():
            self._docs = _entries(((path.name, path.read_text(encoding="utf-8"))
                                   for path in sorted(folder.glob("*.md"))), max_chars)

    def _now(self) -> "dict[str, DocEntry]":
        if self._source is not None:
            try:
                texts = self._source()
                if texts is not self._made_of:
                    self._docs, self._made_of = _entries(texts, self._max_chars), texts
            except Exception as exc:  # noqa: BLE001 — the source is the host's: a broken one changes nothing
                log.warning("event=doc_catalog_source_failed error=%s", type(exc).__name__)
        return self._docs

    def topics(self) -> list[DocEntry]:
        """Every topic, in file order."""
        return list(self._now().values())

    def read(self, name: str) -> Optional[DocEntry]:
        """The topic with this name, or ``None``. A closed lookup: the name is a key and never a
        path. ``opening-hours`` and ``Opening_Hours`` are the same topic (:func:`doc_key`)."""
        return self._now().get(doc_key(name))


class LexicalIndex:
    """A deterministic ranking with no dependency: TF-IDF over the topics' titles and contents.

    Good enough while the catalog is small and curated; put a semantic :class:`KnowledgeIndex` in its
    place when questions start to miss. A word of the title counts three times, so a question finds
    the topic it names even when another one repeats the word in its body.

    ``tokenize`` is what this index thinks a WORD is (see :func:`tokenizer`). It is a parameter
    because the choice moves the ranking: folding plurals into singulars, say, helps some questions
    and hurts others, and which ones is a measurement over your own topics. If you apply a floor over
    the results, count its words with the SAME callable, :attr:`tokenize`.

    The words are counted when the index is built, and again only when the catalog answers other topics.
    """

    def __init__(self, catalog: KnowledgeCatalog,
                 tokenize: "Callable[[str], list[str]]") -> None:
        #: Public, so that a caller can prove its own floor and this ranking share one definition.
        self.tokenize = tokenize
        self._catalog = catalog
        self._counted: "tuple[list[DocEntry], list[dict[str, int]], dict[str, int]]" = ([], [], {})
        self._count()

    def _count(self) -> "tuple[list[DocEntry], list[dict[str, int]], dict[str, int]]":
        """The topics, the words of each and how many topics have a word: whole, whatever another thread counts."""
        topics, counted = self._catalog.topics(), self._counted
        if topics == counted[0]:                # the same entries, when nothing changed
            return counted
        doc_tokens: list[dict[str, int]] = []
        df: dict[str, int] = {}
        for entry in topics:
            counts: dict[str, int] = {}
            for tok in self.tokenize(entry.title) * 3 + self.tokenize(entry.content):
                counts[tok] = counts.get(tok, 0) + 1
            doc_tokens.append(counts)
            for tok in counts:
                df[tok] = df.get(tok, 0) + 1
        self._counted = topics, doc_tokens, df
        return topics, doc_tokens, df

    async def search(self, query: str, k: int = 3) -> list[str]:
        """The ``k`` best topics that share a word with ``query``; ties in name order."""
        topics, doc_tokens, df = self._count()
        q = self.tokenize(query)
        if not q or not topics:
            return []
        n_docs = len(topics)
        scores: list[tuple[float, str]] = []
        for entry, counts in zip(topics, doc_tokens):
            score = 0.0
            for tok in q:
                tf = counts.get(tok, 0)
                if tf:
                    idf = math.log(1.0 + n_docs / df[tok])
                    score += (1.0 + math.log(tf)) * idf
            if score > 0:
                scores.append((score, entry.name))
        scores.sort(key=lambda pair: (-pair[0], pair[1]))
        return [name for _, name in scores[:k]]


def format_topic_list(topics: "Sequence[DocEntry]", *, tool_names: "Iterable[str]",
                      header: str = TOPICS_HEADER) -> str:
    """The catalog as a model reads it: ``header``, then one line per topic, name first.

    ``tool_names`` is the turn's exposed tool set, for the guard the topic lines pass
    (:func:`~cogno_anima.security.prompt_guard.sanitize_untrusted`): a title or a summary comes from a
    file, and it cannot call a tool, open a fence, forge a header of the prompt or take another topic
    out of the list. ``()`` says that the prompt has no tools. ``header`` is yours and is written as
    it is."""
    names = tuple(tool_names)
    # Each line by ITSELF first, after the cut. The guard drops a call block whole, from its opening
    # mark to its closing one: with a mark in one topic and the other three topics below, the honest
    # topics between them would leave the list.
    lines = [sanitize_untrusted(f"- {_one_line(t.name)}: {_one_line(t.title)} — "
                                f"{_one_line(t.summary)[:SUMMARY_CHARS]}", names) for t in topics]
    if not lines:
        return header
    # Then the lines TOGETHER: a call can be split over two topics, and what the guard promises, it
    # promises about the text it returns.
    return header + "\n" + sanitize_untrusted("\n".join(lines), names)


def _one_line(text: str) -> str:
    """A topic is one line of the list, also when an entry was built by hand with a break in it."""
    return " ".join(text.splitlines())
