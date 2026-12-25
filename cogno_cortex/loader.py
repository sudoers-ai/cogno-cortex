"""``SkillLoader`` — discover on-disk skills (``SKILL.md`` + a ``BaseTool``).

A skill directory contains a ``SKILL.md`` (YAML-ish frontmatter: name/description/
tags/... + operational instructions in the body) and one or more ``.py`` files with
a ``BaseTool`` subclass. ``discover`` scans a root for such directories and returns
``SkillManifest``s (with ``tool_class`` wired to the found ``BaseTool`` and
``skill_instructions`` set to the SKILL.md body). ``register_all`` loads them into a
registry + bus. The XDG/builtins hardcoded paths of the parent are dropped — the
host passes the directories it wants.

Frontmatter parsing mirrors cogno-persona's loader (simple ``key: value`` + ``- list``). It has no
comments after a value: what follows it on its line is part of the value.

A value that cannot be read costs its own skill that one field, never the others their discovery,
and never in the permissive direction: ``mutating`` and ``destructive`` are ``False`` for the word
``false`` alone, and any other value is a skill that writes, or one that must be confirmed first
(and therefore writes: :class:`~cogno_cortex.types.SkillManifest`); so is a line that seems to give
one of the two and is not read (``destructve: true``, ``name: x, destructive: true``, ``destructive
true``, ``annotations: {destructiveHint: true}``), and a flag given under the frontmatter instead of
in it, a second block of fields included. An unreadable ``priority`` is the manifest's default. Each
is said in a WARNING (``event=skill_field_invalid``) that names the field and never its value.

Of a file that says two things THE STRICT READING IS USED: ``mutating: false`` or ``destructive: false``
beside a field of another format that says otherwise (``policy: destructive``, ``read_only: false``,
``annotations: {readOnlyHint: false}``), or over a second block of fields that does (``destructive:
true``). The flag is ``True``, and one ``event=skill_contradicted`` has the count of the values against
it. A title, a description, a tag and a sentence contradict nothing.

A folder that cannot be read at all (an encoding that is not UTF-8, a frontmatter that opens and
never closes, that is not where the file starts, or that holds no field, a refused file) is not a
skill with every default: ``discover`` reports it (``event=skill_load_failed``) and loads the others.

A file that gives neither ``mutating`` nor ``destructive`` says nothing this loader knows about what
its tool does: no frontmatter, an empty one, a name and a description, or a word of another format
(``policy: destructive``, ``read_only: false``). Harmless is what an author states, with one of the
two; so that skill writes and must be confirmed first (``event=skill_undeclared``). Between the two, a
flag left out is ``False``.

A name speaks for ONE skill: the model, the policy question and a provider that runs a skill by its
name know nothing but the name, so the harmless declaration of one would answer for the other. Folders
of one root that share a name are all refused by ``discover``, for nothing says which is right. In
``register_all`` the order is the host's, and THE FIRST STAYS: a later skill never takes its name, nor
costs it its place. Each refusal is one ``event=skill_name_repeated``. The same folder read again is the
same skill, whatever path it is reached by (``metadata["source_dir"]`` is the resolved one), and replaces
itself; one that declares less than it did is one ``event=skill_loosened``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import logging
import re
import unicodedata
from pathlib import Path
from typing import Iterator, Optional, Type

from cogno_cortex.base import BaseTool
from cogno_cortex.bus import SkillBus
from cogno_cortex.registry import SkillRegistry
from cogno_cortex.types import SkillManifest

logger = logging.getLogger(__name__)

#: The first ``---`` and the blank lines after it, all of them (the lookahead leaves one way to match).
_OPENING = r"\A[\s\ufeff]*---\s*\n(?![^\S\n]*\n)"
_OPENING_RE = re.compile(r"\A[\s\ufeff]*---[^\S\n]*(?:\n|\Z)")
#: Only a line of ``---`` and nothing else closes it: ``---- notes ----`` is a line of the frontmatter,
#: and the fields after it count.
_FRONTMATTER_RE = re.compile(_OPENING + r"(.*?\n|)---[^\S\n]*(?:\n|\Z)(.*)\Z", re.DOTALL)
#: A field as a frontmatter writes one: the key first on its line, then ``:`` or ``=``.
_FIELD_RE = re.compile(r"\s*['\"]?(\w[\w-]*)['\"]?\s*[:=]")
_FLAGS = frozenset({"mutating", "destructive"})
_FIELDS = _FLAGS | {"name", "description", "tags", "version", "provider", "priority"}
_BOOL_TRUE = {"true", "yes", "1"}
#: A line that gives a field a value, however its key is written: indented, quoted, in capitals, with
#: ``=``, or with no value at all (``-`` before a lone word is an item of a list, not a field). A
#: line that starts with ``#`` gives nothing.
_DECLARES_RE = re.compile(r"(?:[^\w#]*(\w+)\W*?[:=](.*)|[^\w#-]*(\w+)\W*$)")
#: What separates one field from the next on a line, or opens a mapping, a list or a comment.
_SEPARATOR_RE = re.compile(r"[{\[(,;#]")
_PRIORITY_RE = re.compile(r"[+-]?[0-9]{1,9}")
#: The words that say yes and no to a field, where a sentence says neither.
_YES, _NO = _BOOL_TRUE | {"on", "always"}, frozenset({"false", "no", "off", "none", "never", "0"})
#: The fields that hold text: the name of a flag in one of them is a mention.
_TEXTS = frozenset({"name", "title", "description", "summary", "tag", "tags", "keywords", "version", "provider",
                    "priority"})
#: What another format calls a skill that does not write, as :func:`_letters` spells it.
_READ_ONLY = "readonly"
#: Where the rest of a line is a remark: a ``#`` inside a word is a character of it.
_COMMENT_RE = re.compile(r"(?:\A|\s)#")
#: What stands between two values of one line.
_BETWEEN_RE = re.compile(r"[{}\[\](),;]")
_PLAIN_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split ``---``-delimited frontmatter from the body. Returns ``(meta, body)``. A byte-order mark
    or blank lines before the first ``---`` hide nothing."""
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    raw, body = m.group(1), m.group(2)
    meta: dict = {}
    key: Optional[str] = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        list_item = re.match(r"\s*-\s+(.*)", line)
        if list_item and key is not None and isinstance(meta.get(key), list):
            meta[key].append(list_item.group(1).strip().strip("'\""))
            continue
        kv = re.match(r"([A-Za-z0-9_]+)\s*:\s*(.*)", line)
        if not kv:
            continue
        key, val = kv.group(1), kv.group(2).strip()
        if val == "":
            meta[key] = []          # a list follows on the next lines
        else:
            meta[key] = val.strip("'\"")
    return meta, body.strip()


def log_label(name: str) -> str:
    """A name as a log line may carry it: itself when it is a plain identifier, ``-`` otherwise, so
    that it can hold neither a sentence nor a second line."""
    return name if _PLAIN_NAME_RE.fullmatch(name) else "-"


def _find_tool_class(skill_dir: Path) -> Optional[Type[BaseTool]]:
    """Import the .py files in ``skill_dir`` and return the first ``BaseTool`` subclass."""
    for py in sorted(skill_dir.glob("*.py")):
        if py.name == "__init__.py":
            continue
        spec = importlib.util.spec_from_file_location(f"_cortex_skill_{py.stem}", py)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 — a broken file must not end discovery
            logger.warning("event=skill_import_failed file=%s error=%s", log_label(py.name),
                           type(exc).__name__)
            continue
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, BaseTool) and obj.__module__ == module.__name__:
                return obj
    return None


def _gives_a_field(line: str) -> bool:
    """A line of a frontmatter that gives one of the fields this loader reads."""
    field = _FIELD_RE.match(line)
    return field is not None and field.group(1).lower() in _FIELDS


def _gives_a_flag(line: str) -> bool:
    """A line that gives one of the two policy flags, an item of a list (``- destructive: true``)
    included."""
    flag = _DECLARES_RE.match(line)
    return flag is not None and (flag.group(1) or "").lower() in _FLAGS


def _read_header(text: str) -> Optional[str]:
    """The lines between the two ``---``; ``None`` when no line of the file gives a field.

    Raises ``ValueError`` for a frontmatter that is there and cannot be read: it never closes, it
    holds no field (a list, a sentence, ``{...}``), or it does not start the file (a title before it,
    its first ``---`` missing). Ignoring it would lose the line that says the skill deletes."""
    block = _FRONTMATTER_RE.match(text)
    if block is None and _OPENING_RE.match(text):
        raise ValueError("the frontmatter of SKILL.md opens and never closes")
    header, rest = block.groups() if block else ("", text)
    lines = [line for line in header.splitlines() if line.strip() and line.lstrip()[0] != "#"]
    if any(map(_gives_a_field, lines)):
        return header
    if lines and not any(map(_FIELD_RE.match, lines)):
        raise ValueError("the frontmatter of SKILL.md holds no field")
    if any(_gives_a_field(line) or _gives_a_flag(line) for line in rest.splitlines()):
        raise ValueError("the frontmatter of SKILL.md is not where the file starts")
    return None


def _invalid_field(skill_dir: Path, name: str, used: str) -> None:
    """Say that a field of one skill was not used as written: which skill, which field, what
    stands in its place. The value is the file's text and stays out."""
    logger.warning("event=skill_field_invalid skill=%s field=%s used=%s",
                   log_label(skill_dir.name), name, used)


def _one_slip(word: str, name: str) -> bool:
    """``word`` is ``name``, or ``name`` with one character missing, added or changed, or with two
    neighbours swapped."""
    same = 0
    while same < min(len(word), len(name)) and word[same] == name[same]:
        same += 1
    a, b = word[same:], name[same:]
    return a == b or a[1:] == b or a == b[1:] or a[1:] == b[1:] or (
        a[:2] == b[:2][::-1] and a[2:] == b[2:])


def _letters(text: str) -> str:
    """The letters and digits of ``text``, in lower case: every way to write one name is one name."""
    return re.sub(r"[\W_]+", "", text).lower()


def _keys(line: str) -> list[str]:
    """What the line writes before each ``:`` or ``=``, as letters and digits alone: from the start of
    the line or the last separator, or the last word when a value stands before it (``a tool  name:``).
    A line of two words and no mark is a key and its value (``is_destructive true``)."""
    keys, words = [], line.partition("#")[0].split()
    if len(words) == 2 and ":" not in line and "=" not in line:
        return [_letters(words[0])]
    for i, part in enumerate(re.split("[:=]", line)[:-1]):
        pieces = _SEPARATOR_RE.split(part)
        if len(pieces) == 1 and i > 0:
            pieces = part.split()
        keys.extend([key for key in map(_letters, pieces) if key][-1:])
    return keys


def _holds(key: str, name: str) -> bool:
    """``key`` has ``name`` in it, up to one slip of the keyboard."""
    return any(_one_slip(key[i:i + size], name) for i in range(len(key))
               for size in range(len(name) - 1, len(name) + 2))


def _seems_to_give(line: str, name: str) -> bool:
    """A line of the frontmatter that starts with the flag's name, or has a key that holds it, up to
    one slip of the keyboard: ``is_destructive``, ``destructiveHint``, ``"destructive-hint"``. A comment
    gives nothing, and an item of a list with no value of its own (``- destructive``, a tag) is a
    mention."""
    mark, sizes = line.lstrip()[:1], range(len(name) - 1, len(name) + 2)
    if mark != "#" and any(_holds(key, name) for key in _keys(line)):
        return True
    start = _letters(line)[:len(name) + 1]
    return mark != "#" and (mark != "-" or ":" in line or "=" in line) and any(
        _one_slip(start[:size], name) for size in sizes)


def _later_blocks(body: str) -> list[str]:
    """The lines under a frontmatter that a line of ``---`` closes, as it would close a second one: the
    first such block, and any other with a line written like a field. The text after the last ``---`` is
    no block, unless that ``---`` is the one line that opens it."""
    blocks: list[list[str]] = [[]]
    for line in body.splitlines():
        if line.rstrip() == "---":
            blocks.append([])
        else:
            blocks[-1].append(line)
    closed = blocks if len(blocks) == 2 and not blocks[0] else blocks[:-1]
    held = [block for block in closed if any(map(str.strip, block))]
    return [line for block in held if block is held[0] or any(map(_FIELD_RE.match, block))
            for line in block]


def _declared_flag(frontmatter: str, body: str, name: str, skill_dir: Path) -> Optional[bool]:
    """``mutating`` or ``destructive`` as the file states it; ``None`` when it states nothing.

    ONE reader for both, because ``False`` is the permissive answer of both (the tool stays on the
    table while writes are masked; the tool runs without asking). Only the word ``false`` gives it,
    and only when every line that gives the field a value says so: a key the simple parser does not
    see, a misspelled one, or a second line that says otherwise, is not a field left out. Neither is
    a flag that only a line of the ``body`` gives, or a line of a second block seems to give: the
    frontmatter was closed too early."""
    values, unread = [], "?"
    for line in frontmatter.splitlines():
        given = _DECLARES_RE.match(line)
        if given and (given.group(1) or given.group(3)).lower() == name:
            values.append((given.group(2) or "").strip().strip("'\"").lower())
        elif _seems_to_give(line, name):
            values.append(unread)
    if not values:
        for lines, seems in ((body.splitlines(), False), (_later_blocks(body), True)):
            for line in lines:
                given = _DECLARES_RE.match(line)
                if given and (given.group(1) or "").lower() == name:
                    if given.group(2).strip().strip("'\"").lower() != "false":
                        values.append(unread)
                elif seems and _seems_to_give(line, name):
                    values.append(unread)
    if not values:
        return None
    if all(value == "false" for value in values):
        return False
    if not all(value in _BOOL_TRUE for value in values):
        _invalid_field(skill_dir, name, "true")
    return True


def _statements(lines: list[str]) -> Iterator[tuple[str, str, int]]:
    """``(key, value, keys)`` for every value the lines write: ``a: b``, ``{a: b}``, ``a: [b, c]`` and the
    items under ``a:``. The key is its letters, the value is as written, and ``keys`` is how many stand before
    it there: none for one that goes on from the key above. What follows a ``#`` is a comment."""
    key = ""
    for line in lines:
        line = _COMMENT_RE.split(line, maxsplit=1)[0]
        words = line.split()
        if len(words) == 2 and ":" not in line and "=" not in line and any(
                _holds(_letters(words[0]), name) for name in (*_FLAGS, _READ_ONLY)):
            line = ":".join(words)
        for piece in _BETWEEN_RE.split(line):
            *keys, value = re.split("[:=]", piece)
            if keys:
                key = _letters(keys[-1] if len(keys) == 1 else "".join(keys[-1].split()[-1:]))
            if keys or (key and value.strip()):
                yield key, value.strip(), len(keys)


def _reads_only(key: str, value: str, alone: bool) -> Optional[bool]:
    """What one value of another format says of a skill that does not write: ``read_only: true``,
    ``readOnlyHint: false``, ``policy: read-only``. ``None`` when it says nothing of it. A field that is
    called read-only and nothing else (``alone``) says it for the word yes only, like the two flags."""
    word = _letters(value)
    if not _holds(key, _READ_ONLY):
        return True if key not in _TEXTS and _one_slip(word, _READ_ONLY) else None
    if word in _YES:
        return True
    return False if word in _NO or (
        alone and _one_slip(key, _READ_ONLY) and len(value.split()) < 2) else None


def _says_otherwise(header: str, body: str, name: str, value: bool) -> int:
    """How many values of the file say that the flag ``name`` is not ``value``, in other words or in another
    block than the one that gave it.

    That a skill does what the flag names: the flag's name where a value goes (``policy: destructive``), the
    flag itself in a second block, or, for ``mutating``, ``read_only: false``. That it does not:
    ``read_only: true``. In a second block, which may be a paragraph, a sentence says nothing."""
    count = 0
    for lines, first in ((header.splitlines(), True), (_later_blocks(body), False)):
        for key, text, keys in _statements(lines):
            word = _letters(text)
            reads = _reads_only(key, text, first and keys == 1) if name == "mutating" else None
            if value:
                count += reads is True and first
            elif key not in _TEXTS and _one_slip(word, name):
                count += 1
            elif not first and _holds(key, name):
                count += word in _YES or (
                    keys > 0 and _one_slip(key, name) and word not in _NO and len(text.split()) < 2)
            else:
                count += reads is False
    return count


def _strictest(header: str, body: str, name: str, value: bool, skill_dir: Path) -> bool:
    """``value``, or ``True`` when the file also says otherwise: of two readings of one file the strict one
    is used, and that there were two is said, with how many values are against the flag."""
    count = _says_otherwise(header, body, name, value)
    if count:
        logger.warning("event=skill_contradicted skill=%s field=%s used=true count=%d",
                       log_label(skill_dir.name), name, count)
    return value or count > 0


def _declared_priority(meta: dict, skill_dir: Path) -> int:
    """The ranking tie-breaker: a whole number in plain digits, or the manifest's default."""
    if "priority" not in meta:
        return SkillManifest.priority
    value = str(meta["priority"])
    if _PRIORITY_RE.fullmatch(value):
        return int(value)
    _invalid_field(skill_dir, "priority", str(SkillManifest.priority))
    return SkillManifest.priority


def _declared_text(meta: dict, key: str, default: str, skill_dir: Path) -> str:
    """A field that is one line of text: what the file wrote, or ``default`` for a blank or a list."""
    value = meta.get(key)
    if isinstance(value, str) and value:
        return value
    if value:
        _invalid_field(skill_dir, key, "default")
    return default


def load_skill_dir(skill_dir: Path) -> Optional[SkillManifest]:
    """Build a ``SkillManifest`` from one skill directory (needs a ``SKILL.md``).

    Raises what reading the file raises, and ``ValueError`` when it is not text or its frontmatter
    is there and cannot be read (:func:`_read_header`). :func:`discover` turns either into one
    skipped folder. A file that gives neither flag loads as a skill to be confirmed first."""
    md = skill_dir / "SKILL.md"
    if not md.exists():
        return None
    text = md.read_text(encoding="utf-8-sig")
    if "\0" in text:
        raise ValueError("SKILL.md is not UTF-8 text")
    header = _read_header(text)
    meta, body = parse_frontmatter(text)
    destructive = mutating = None
    if header is not None:
        destructive = _declared_flag(header, body, "destructive", skill_dir)
        mutating = _declared_flag(header, body, "mutating", skill_dir)
    if destructive is None and mutating is None:
        logger.warning("event=skill_undeclared skill=%s used=destructive",
                       log_label(skill_dir.name))
        destructive = mutating = True
    elif header is not None:
        destructive = _strictest(header, body, "destructive", bool(destructive), skill_dir)
        writes = _strictest(header, body, "mutating", destructive if mutating is None else mutating, skill_dir)
        if destructive and not writes:
            _invalid_field(skill_dir, "mutating", "true")     # the manifest's rule, said out loud
        mutating = writes or destructive
    tool_class = _find_tool_class(skill_dir)
    raw_tags = meta.get("tags", [])
    if isinstance(raw_tags, list):
        tags: list[str] = [str(t) for t in raw_tags]
    else:
        tags = [t.strip() for t in str(raw_tags).split(",") if t.strip()]
    return SkillManifest(
        name=_declared_text(meta, "name", skill_dir.name, skill_dir),
        description=_declared_text(meta, "description", SkillManifest.description,
                                   skill_dir),
        tags=tags,
        version=_declared_text(meta, "version", SkillManifest.version, skill_dir),
        provider_type=_declared_text(meta, "provider", SkillManifest.provider_type,
                                     skill_dir),
        priority=_declared_priority(meta, skill_dir),
        mutating=bool(mutating),
        destructive=bool(destructive),
        tool_class=tool_class,
        skill_instructions=body,
        metadata={"source_dir": str(skill_dir.resolve())},     # the folder, wherever it is read from
    )


def _spoken(name: str) -> str:
    """A name as a model or a person tells it from another one: capitals, the spaces around it and
    characters that do not show make no difference."""
    shown = "".join(c for c in unicodedata.normalize("NFKC", name) if c.isprintable())
    return shown.strip().casefold()


def _name_repeated(name: str, count: int) -> None:
    """Say that ``count`` skills came with one name: its digest, never the name."""
    logger.warning("event=skill_name_repeated name_sha=%s count=%d",
                   hashlib.sha256(_spoken(name).encode("utf-8")).hexdigest()[:16], count)


def _one_per_name(manifests: list[SkillManifest]) -> list[SkillManifest]:
    """The manifests whose name is theirs alone, in the order they came. Those that share
    a name are ALL refused: keeping the first, or the last, would let the order of the folders choose
    which declaration is believed."""
    by_name: dict[str, list[SkillManifest]] = {}
    for man in manifests:
        by_name.setdefault(_spoken(man.name), []).append(man)
    for group in by_name.values():
        if len(group) > 1:
            _name_repeated(group[0].name, len(group))
    return [group[0] for group in by_name.values() if len(group) == 1]


def _same_skill(new: SkillManifest, held: SkillManifest) -> bool:
    """Is ``new`` the registered skill again: the same object, or the same folder read again? Under
    another spelling of the name it would not replace ``held``, it would stand beside it."""
    source = new.metadata.get("source_dir")
    return new is held or (new.name == held.name and bool(source)
                           and source == held.metadata.get("source_dir"))


def _say_what_it_lost(new: SkillManifest, held: list[SkillManifest]) -> None:
    """Say that a folder read again declares less than the skill it is about to replace: which flags."""
    lost = [flag for flag in ("destructive", "mutating")
            if not getattr(new, flag) and any(getattr(old, flag) for old in held)]
    if lost:
        logger.warning("event=skill_loosened skill=%s fields=%s",
                       log_label(Path(str(new.metadata.get("source_dir") or "")).name), ",".join(lost))


def discover(root: Path | str) -> list[SkillManifest]:
    """Discover all skills under ``root`` (each immediate subdir with a ``SKILL.md``).

    A folder that cannot be read costs itself alone: one WARNING with the kind of failure (never
    its text, which may quote the file), and the others load. Folders that give one name between
    them are all left out, with one WARNING for the name."""
    root = Path(root)
    manifests: list[SkillManifest] = []
    if not root.is_dir():
        return manifests
    for child in sorted(root.iterdir()):
        try:
            man = load_skill_dir(child) if child.is_dir() else None
        except Exception as exc:  # noqa: BLE001 — one unreadable folder is not the end of the others
            logger.warning("event=skill_load_failed skill=%s error=%s", log_label(child.name),
                           type(exc).__name__)
            continue
        if man is not None:
            manifests.append(man)
    return _one_per_name(manifests)


def register_all(
    manifests: list[SkillManifest], registry: SkillRegistry, bus: SkillBus,
) -> None:
    """Register every manifest in both the registry (ranking) and the bus (dispatch).

    The first skill of a name stays, in one list or between two calls: a later one of that name is
    refused, the stricter of the two included, with one ``event=skill_name_repeated``. So a host lists
    its own skills before anybody else's. The same folder read again is the same skill, and replaces
    itself with what the file says now; when that is less than before (it asked first, and does not now),
    one ``event=skill_loosened`` names the flags."""
    for man in manifests:
        there = [held for held in (*registry.manifests, bus.get_manifest(man.name))
                 if held is not None and _spoken(held.name) == _spoken(man.name)]
        if not all(_same_skill(man, held) for held in there):
            _name_repeated(man.name, 2)
            continue
        _say_what_it_lost(man, there)
        registry.register(man)
        bus.register_manifest(man)
