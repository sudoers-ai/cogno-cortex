"""A closed catalog of documents read from a folder, and the port that ranks them for a question.

NOT a skill: there is no tool here and no manifest. It is the piece under one (or under a prompt that
quotes a topic): a handful of curated markdown files that a business or a product ships with its
agent, found by name or by a question. For documents people upload, with owners, readers and
passages, use :mod:`cogno_cortex.skills.consult_documents`.

* :class:`KnowledgeCatalog` — one topic per ``*.md`` of the folder YOU give. **Closed**: a topic is
  addressed by its name from a fixed set, there is no path in the interface, and so no name a model
  invents can reach a file outside the folder.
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

**A document's text is somebody else's text.** Nothing here logs, in any case. The list that
:func:`format_topic_list` renders passes the library's guard
(:func:`cogno_anima.security.prompt_guard.sanitize_untrusted`). ``DocEntry`` carries the text as it
is in the file: whoever puts a title or a content in a prompt passes it through that same guard.

Needs no extra.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional, Protocol, Sequence, Union, runtime_checkable

from cogno_anima.security.prompt_guard import sanitize_untrusted

__all__ = [
    "MAX_DOC_CHARS", "SUMMARY_CHARS", "TOPICS_HEADER", "DocEntry", "KnowledgeCatalog",
    "KnowledgeIndex", "LexicalIndex", "doc_key", "format_topic_list", "tokenizer",
]

#: The most of one file that is kept. A curated topic is short, but a size is never trusted: the
#: content ends up in a prompt.
MAX_DOC_CHARS = 8_000
#: The most of a topic's summary that a listing shows.
SUMMARY_CHARS = 110
#: The line above the topics. It names no tool: the list may be rendered in a prompt that has none,
#: and an instruction to call a tool that does not exist is a hallucination handed out on purpose.
TOPICS_HEADER = "Available topics (ask for one of these by name):"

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


class KnowledgeCatalog:
    """The closed set of topics of one folder, read once, when it is built.

    The title of a topic is its first markdown heading (or the file's stem) and its summary the first
    line of prose. A folder that does not exist is an EMPTY catalog, not an error; check
    :meth:`topics` at start-up if yours must have some. Two files whose names differ only in ``-``
    and ``_`` are one topic, and the last one in file order stands.

    NO folder is a ``ValueError``: ``None``, an empty text (a setting nobody filled) or a path that is
    a file. To the file system an empty path is the folder the process was started in, and every
    markdown file there would become a topic. ``Path("")`` cannot be told from ``Path(".")``, so hand
    over the setting as it was read and not wrapped in a ``Path``."""

    def __init__(self, docs_dir: "Union[str, os.PathLike[str]]", *,
                 max_chars: int = MAX_DOC_CHARS) -> None:
        if docs_dir is None or not os.fspath(docs_dir):
            raise ValueError("docs_dir is empty: give the folder of the topics")
        self._dir = Path(docs_dir)
        if self._dir.exists() and not self._dir.is_dir():
            raise ValueError("docs_dir is not a folder")
        self._max_chars = max_chars
        self._docs: dict[str, DocEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self._dir.exists():
            return
        for path in sorted(self._dir.glob("*.md")):
            content = path.read_text(encoding="utf-8").strip()[:self._max_chars]
            title, summary = path.stem, ""
            for line in content.splitlines():
                line = line.strip()
                if not title or title == path.stem:
                    if line.startswith("#"):
                        title = line.lstrip("# ").strip()
                        continue
                if line and not line.startswith("#"):
                    summary = line
                    break
            key = doc_key(path.stem)
            self._docs[key] = DocEntry(name=key, title=title, summary=summary, content=content)

    def topics(self) -> list[DocEntry]:
        """Every topic, in file order."""
        return list(self._docs.values())

    def read(self, name: str) -> Optional[DocEntry]:
        """The topic with this name, or ``None``. A closed lookup: the name is a key and never a
        path. ``opening-hours`` and ``Opening_Hours`` are the same topic (:func:`doc_key`)."""
        return self._docs.get(doc_key(name))


class LexicalIndex:
    """A deterministic ranking with no dependency: TF-IDF over the topics' titles and contents.

    Good enough while the catalog is small and curated; put a semantic :class:`KnowledgeIndex` in its
    place when questions start to miss. A word of the title counts three times, so a question finds
    the topic it names even when another one repeats the word in its body.

    ``tokenize`` is what this index thinks a WORD is (see :func:`tokenizer`). It is a parameter
    because the choice moves the ranking: folding plurals into singulars, say, helps some questions
    and hurts others, and which ones is a measurement over your own topics. If you apply a floor over
    the results, count its words with the SAME callable, :attr:`tokenize`.
    """

    def __init__(self, catalog: KnowledgeCatalog,
                 tokenize: "Callable[[str], list[str]]") -> None:
        #: Public, so that a caller can prove its own floor and this ranking share one definition.
        self.tokenize = tokenize
        self._names: list[str] = []
        self._doc_tokens: list[dict[str, int]] = []
        self._df: dict[str, int] = {}
        for entry in catalog.topics():
            counts: dict[str, int] = {}
            for tok in self.tokenize(entry.title) * 3 + self.tokenize(entry.content):
                counts[tok] = counts.get(tok, 0) + 1
            self._names.append(entry.name)
            self._doc_tokens.append(counts)
            for tok in counts:
                self._df[tok] = self._df.get(tok, 0) + 1

    async def search(self, query: str, k: int = 3) -> list[str]:
        """The ``k`` best topics that share a word with ``query``; ties in name order."""
        q = self.tokenize(query)
        if not q or not self._names:
            return []
        n_docs = len(self._names)
        scores: list[tuple[float, str]] = []
        for name, counts in zip(self._names, self._doc_tokens):
            score = 0.0
            for tok in q:
                tf = counts.get(tok, 0)
                if tf:
                    idf = math.log(1.0 + n_docs / self._df[tok])
                    score += (1.0 + math.log(tf)) * idf
            if score > 0:
                scores.append((score, name))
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
