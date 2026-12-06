"""Take this machine's paths out of text that is committed and published.

`output/update_cycle_report.json` and `output/pipeline_stats.json` are tracked
and served. A step's output and an exception's message name files by their full
path, and a full path under the home directory names the person who ran it.

A path is matched however it was written down: with either separator, and with
the separators doubled the way `repr()` and JSON print them. Callers scrub a
whole text before they shorten it: a path cut in two no longer matches.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
#: One separator as it can appear in text: a slash, or backslashes however often
#: they have been escaped.
_SEPARATOR = r"(?:\\+|/)"


#: A repository-relative path written with backslashes, as Windows tools print it.
_REPOSITORY_PATH = re.compile(
    r"(?<![A-Za-z0-9_])(?:\.github|css|data|data_expansion|data_pipeline|docs|js|output|scripts|tests)"
    r"(?:\\+[A-Za-z0-9_\.\-]+)+"
)


def _pattern(path: str, *, followed_by_separator: bool = False) -> re.Pattern[str] | None:
    parts = [part for part in re.split(r"[\\/]+", path) if part]
    # A bare root or drive names nobody and would match every path there is.
    if not parts or (len(parts) == 1 and parts[0].endswith(":")):
        return None
    body = _SEPARATOR.join(re.escape(part) for part in parts)
    if path[:1] in ("/", "\\"):
        body = _SEPARATOR + body
    # Never the front half of a longer name: "/home/ann" is not "/home/annabel".
    body += _SEPARATOR if followed_by_separator else r"(?![A-Za-z0-9_\-])"
    return re.compile(body, re.IGNORECASE if os.name == "nt" else 0)


def portable(text: str) -> str:
    """The same text with the interpreter as `python`, the checkout as `.` (and
    its files relative to it) and the home directory as `~`."""
    for found, written, followed in (
        (sys.executable, "python", False),
        (str(PROJECT_ROOT), "", True),
        (str(PROJECT_ROOT), ".", False),
        (str(Path.home()), "~", False),
    ):
        pattern = _pattern(found, followed_by_separator=followed)
        if pattern is not None:
            text = pattern.sub(lambda _match, replacement=written: replacement, text)
    return _REPOSITORY_PATH.sub(lambda match: re.sub(r"\\+", "/", match.group(0)), text)


def portable_values(value: Any) -> Any:
    """`value` with every string in it, at any depth, made portable."""
    if isinstance(value, str):
        return portable(value)
    if isinstance(value, dict):
        return {key: portable_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [portable_values(item) for item in value]
    return value
