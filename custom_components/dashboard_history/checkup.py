"""The dashboard check: which views undo cannot reliably name, and the fix.

Undo tells views apart by their `path` and falls back to the position, so
a view without one, or sharing one, is found here before it costs anybody
a change. Every decision of the check lives in this module because plain
pytest reaches it here.

Home-Assistant-free on purpose, and without imports from this package -
the test suite loads these modules flat.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

MISSING_PATH = "missing_path"
DUPLICATE_PATH = "duplicate_path"

# What Home Assistant's own view editor accepts.
_VALID_PATH = re.compile(r"[a-zA-Z0-9_-]+")
# An address Home Assistant occupies itself.
_RESERVED_PATH = "hass-unused-entities"
# Spelled out before accents are stripped, or "ä" would become a bare "a".
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

# Our own key for the default dashboard, and the url_path Home Assistant
# moves that dashboard to.
_DEFAULT_KEY = "_default"
_MIGRATED_KEY = "lovelace"


@dataclass(frozen=True)
class Hint:
    """One view the check has something to say about."""

    rule: str
    view: int  # position in `views`, from 0
    title: str
    path: str | None
    suggestion: str


@dataclass(frozen=True)
class Standing:
    """Where the hints stand after a check, and whether to speak up again."""

    counts: dict[str, int]  # per dashboard, hidden ones included
    visible: dict[str, int]
    raise_again: bool


def _views(config: dict) -> Iterator[tuple[int, dict]]:
    """Each view with its position; other entries are skipped but counted."""
    views = config.get("views")
    if not isinstance(views, list):
        return
    for index, view in enumerate(views):
        if isinstance(view, dict):
            yield index, view


def _path_of(view: dict) -> str | None:
    # Falsy means none, as in analyze/model.py.
    path = view.get("path")
    return str(path) if path else None


def find_hints(config: dict) -> list[Hint]:
    """Views without a path, and every later view of a shared one."""
    # All existing paths up front, so no suggestion collides with a later view.
    taken = {_path_of(view) for _, view in _views(config)} - {None}
    seen: set[str] = set()
    hints = []
    for index, view in _views(config):
        path = _path_of(view)
        if path is not None and path not in seen:
            seen.add(path)
            continue
        rule = MISSING_PATH if path is None else DUPLICATE_PATH
        title = str(view.get("title") or "")
        suggestion = suggest_path(title, index, taken)
        taken.add(suggestion)
        hints.append(Hint(rule, index, title, path, suggestion))
    return hints


def suggest_path(title, view: int, taken: set[str]) -> str:
    """A free, valid path made from the title, else from the position."""
    text = unicodedata.normalize("NFC", str(title or "")).lower()
    text = unicodedata.normalize("NFKD", text.translate(_UMLAUTS))
    text = "".join(c for c in text if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if not slug:
        slug = f"view-{view + 1}"
    elif slug.isdigit():
        # The frontend would read a bare number as a position.
        slug = f"view-{slug}"
    candidate, number = slug, 1
    while candidate in taken or candidate == _RESERVED_PATH:
        number += 1
        candidate = f"{slug}-{number}"
    return candidate


def path_error(path) -> str | None:
    """Why a path cannot be newly set, or None if it can."""
    if not isinstance(path, str) or not _VALID_PATH.fullmatch(path):
        return "A URL path may only hold letters, digits, '-' and '_'."
    if path.isdigit():
        return "A URL path must not be a number."
    if path == _RESERVED_PATH:
        return f"Home Assistant uses '{_RESERVED_PATH}' itself."
    return None


def apply_paths(config: dict, paths: dict[int, str]) -> dict:
    """A copy of the dashboard with the chosen paths set, and nothing else.

    Only reported views are accepted, so this is no general way to rename.
    """
    reported = {hint.view for hint in find_hints(config)}
    fixed = copy.deepcopy(config)
    for index, path in paths.items():
        if index not in reported:
            raise ValueError(f"The view at position {index} needs no new path.")
        error = path_error(path)
        if error:
            raise ValueError(error)
        fixed["views"][index]["path"] = path
    used = Counter(_path_of(view) for _, view in _views(fixed))
    for path in paths.values():
        if used[path] > 1:
            raise ValueError(f"The path '{path}' would be used by two views.")
    return fixed


def costs_undo(config: dict, paths: dict[int, str]) -> bool:
    """Whether these paths block undoing older changes that works today."""
    hints = find_hints(config)
    # A shared path already blocks every undo, so nothing is left to lose.
    if any(hint.rule == DUPLICATE_PATH for hint in hints):
        return False
    if not any(hint.view in paths for hint in hints):
        return False
    # The undo core counts every entry, views or not.
    return len(config["views"]) > 1


def stamp(config: dict, paths: dict[int, str]) -> str:
    """Ties a confirmation to the dashboard and paths the preview showed."""
    shown = json.dumps([config, paths], sort_keys=True)
    return hashlib.sha256(shown.encode()).hexdigest()


def edit_url(key: str, hint: Hint) -> str:
    """The view in Home Assistant's editor.

    Always by number: a reported view has either no path or a shared one.
    """
    dashboard = _MIGRATED_KEY if key == _DEFAULT_KEY else key
    return f"/{dashboard}/{hint.view}?edit=1"


def unrecorded(states: list[tuple[str, str, bool]]) -> dict[str, str]:
    """Which dashboards have no history, and why.

    A dashboard that failed to load is an error, not a reason, and is left
    out. So is `_default` once `lovelace` exists, where it stays empty for
    good, and while it has no configuration: Home Assistant builds that
    page itself, so there is nothing anybody could do about it.
    """
    migrated = any(key == _MIGRATED_KEY for key, _, _ in states)
    reasons = {}
    for key, status, safe in states:
        if key == _DEFAULT_KEY and (migrated or status == "never_saved"):
            continue
        if status == "yaml":
            reasons[key] = status
        elif status in ("ok", "never_saved") and not safe:
            reasons[key] = "unsafe_key"
        elif status == "never_saved":
            reasons[key] = status
    return reasons


def settle(
    before: dict[str, int], seen: dict[str, int | None], hidden: set[str]
) -> Standing:
    """Merge a check into the last one.

    `seen` holds every dashboard there is, with None for one that could not
    be read; it keeps its old count so that reading it again is not news.
    Hidden ones keep being counted so that showing them is not news either.
    """
    counts = {}
    for key, count in seen.items():
        if count is None:
            count = before.get(key)
        if count is not None:
            counts[key] = count
    visible = {k: n for k, n in counts.items() if n and k not in hidden}
    more = any(n > before.get(key, 0) for key, n in visible.items())
    return Standing(counts, visible, more)
