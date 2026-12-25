"""``SkillLoader`` — discover on-disk skills (``SKILL.md`` + a ``BaseTool``).

A skill directory contains a ``SKILL.md`` (YAML-ish frontmatter: name/description/
tags/... + operational instructions in the body) and one or more ``.py`` files with
a ``BaseTool`` subclass. ``discover`` scans a root for such directories and returns
``SkillManifest``s (with ``tool_class`` wired to the found ``BaseTool`` and
``skill_instructions`` set to the SKILL.md body). ``register_all`` loads them into a
registry + bus. The XDG/builtins hardcoded paths of the parent are dropped — the
host passes the directories it wants.

Frontmatter parsing mirrors cogno-persona's loader (simple ``key: value`` + ``- list``). It has no
comments: what follows a value on its line is part of the value.

A value that cannot be read costs its own skill that one field, never the others their discovery,
and never in the permissive direction: ``mutating`` is ``False`` for the word ``false`` alone, and
any other value is a skill that writes; an unreadable ``priority`` is the manifest's default. Both
are said in a WARNING (``event=skill_field_invalid``) that names the field and never its value.
"""

from __future__ import annotations

import importlib.util
import inspect
import logging
import re
from pathlib import Path
from typing import Optional, Type

from cogno_cortex.base import BaseTool
from cogno_cortex.bus import SkillBus
from cogno_cortex.registry import SkillRegistry
from cogno_cortex.types import SkillManifest

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_BOOL_TRUE = {"true", "yes", "1"}
_PRIORITY_RE = re.compile(r"[+-]?[0-9]{1,9}")
_PLAIN_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")


def parse_frontmatter(text: str) -> tuple[dict, str]:
    """Split ``---``-delimited frontmatter from the body. Returns ``(meta, body)``."""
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
        except Exception as exc:  # noqa: BLE001 — a broken skill file must not crash discovery
            logger.warning("event=skill_import_failed file=%s error=%s", py.name, exc)
            continue
        for _, obj in inspect.getmembers(module, inspect.isclass):
            if issubclass(obj, BaseTool) and obj.__module__ == module.__name__:
                return obj
    return None


def _invalid_field(skill_dir: Path, name: str, used: str) -> None:
    """Say that a field of one skill was not used as written: which skill, which field, what
    stands in its place. The value is the file's text and stays out; the folder's name goes in only
    when it is a plain identifier, so it can hold neither a sentence nor a second line."""
    label = skill_dir.name if _PLAIN_NAME_RE.fullmatch(skill_dir.name) else "-"
    logger.warning("event=skill_field_invalid skill=%s field=%s used=%s", label, name, used)


def _declared_mutating(meta: dict, skill_dir: Path) -> bool:
    """Does the skill write? Absent → the manifest's default. ``False`` is the permissive answer (it
    keeps the tool on the table while writes are masked), so only the word ``false`` gives it."""
    if "mutating" not in meta:
        return SkillManifest.mutating
    value = str(meta["mutating"]).lower()
    if value == "false":
        return False
    if value not in _BOOL_TRUE:
        _invalid_field(skill_dir, "mutating", "true")
    return True


def _declared_priority(meta: dict, skill_dir: Path) -> int:
    """The ranking tie-breaker: a whole number in plain digits, or the manifest's default."""
    if "priority" not in meta:
        return SkillManifest.priority
    value = str(meta["priority"])
    if _PRIORITY_RE.fullmatch(value):
        return int(value)
    _invalid_field(skill_dir, "priority", str(SkillManifest.priority))
    return SkillManifest.priority


def load_skill_dir(skill_dir: Path) -> Optional[SkillManifest]:
    """Build a ``SkillManifest`` from one skill directory (needs a ``SKILL.md``)."""
    md = skill_dir / "SKILL.md"
    if not md.exists():
        return None
    meta, body = parse_frontmatter(md.read_text(encoding="utf-8"))
    name = meta.get("name") or skill_dir.name
    tool_class = _find_tool_class(skill_dir)
    raw_tags = meta.get("tags", [])
    if isinstance(raw_tags, list):
        tags: list[str] = [str(t) for t in raw_tags]
    else:
        tags = [t.strip() for t in str(raw_tags).split(",") if t.strip()]
    return SkillManifest(
        name=name,
        description=meta.get("description", ""),
        tags=tags,
        version=meta.get("version", "0.1.0"),
        provider_type=meta.get("provider", "local"),
        priority=_declared_priority(meta, skill_dir),
        mutating=_declared_mutating(meta, skill_dir),
        destructive=str(meta.get("destructive", "false")).lower() in _BOOL_TRUE,
        tool_class=tool_class,
        skill_instructions=body,
        metadata={"source_dir": str(skill_dir)},
    )


def discover(root: Path | str) -> list[SkillManifest]:
    """Discover all skills under ``root`` (each immediate subdir with a ``SKILL.md``)."""
    root = Path(root)
    manifests: list[SkillManifest] = []
    if not root.is_dir():
        return manifests
    for child in sorted(root.iterdir()):
        if child.is_dir():
            man = load_skill_dir(child)
            if man is not None:
                manifests.append(man)
    return manifests


def register_all(
    manifests: list[SkillManifest], registry: SkillRegistry, bus: SkillBus,
) -> None:
    """Register every manifest in both the registry (ranking) and the bus (dispatch)."""
    for man in manifests:
        registry.register(man)
        bus.register_manifest(man)
