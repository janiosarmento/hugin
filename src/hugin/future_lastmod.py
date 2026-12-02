"""Published posts whose last-modified date is in the future: they block a sync.

A lastmod a year ahead (a typo, a wrong date picked) tells readers and
search engines the post changed on a day that has not come, and nothing
on the site flags it. Hugo reads the date from `lastmod` or `modified`
(keys in any case); both are checked. Drafts are not published, so they
may hold any date.

YAML and TOML front matter are both read: the check covers every post
of the site, including those Hugin does not otherwise handle.

A date with a timezone is compared with the current instant; one without
is local time, as Hugo reads it with no timezone configured. A bare day
(2026-11-27) is midnight of that day, so today never counts as future.

A scheduled post is the exception: its lastmod may be in the future as
long as it is not after the publication date. The sync also moves a
lastmod older than the publication date up to it (`raise_to_publication`),
since a post cannot change before it exists.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import frontmatter

from hugin.writer import stamp_lastmod_file

LASTMOD_KEYS = ("lastmod", "modified")
# Hugo's default order for a post's publication date
PUBLISH_KEYS = ("publishdate", "pubdate", "published", "date")
_TOML = re.compile(r"\A\+\+\+[ \t]*\r?\n(.*?)^\+\+\+[ \t]*$", re.S | re.M)


@dataclass
class FuturePost:
    path: Path
    title: str
    lastmod: datetime


def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _metadata(text: str) -> dict:
    """The front matter of `text`, YAML or TOML; raises when it cannot be parsed."""
    if text.startswith("+++"):
        match = _TOML.match(text)
        return tomllib.loads(match.group(1)) if match else {}
    return frontmatter.loads(text).metadata


def _draft(metadata: dict) -> bool:
    draft = metadata.get("draft", False)
    if isinstance(draft, str):
        return draft.strip().lower() in ("true", "yes", "on", "1")
    return bool(draft)


def is_future(when: datetime, now: datetime | None = None) -> bool:
    """Whether `when` is after `now` (default: this instant); a naive `when` is local time."""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    if when.tzinfo is None:
        return when > now.replace(tzinfo=None)
    return when > now


def is_scheduled(metadata: dict, now: datetime | None = None) -> bool:
    """Whether a post is scheduled: not a draft, with a publication date after `now`."""
    if _draft(metadata):
        return False
    fields = {str(k).lower(): v for k, v in metadata.items()}
    published = _first_date(fields, PUBLISH_KEYS)
    return published is not None and is_future(published, now)


def _instant(when: datetime) -> datetime:
    """`when` with a timezone; a naive one is local time."""
    return when if when.tzinfo else when.astimezone()


def _first_date(fields: dict, keys: tuple[str, ...]) -> datetime | None:
    for key in keys:
        when = _as_datetime(fields.get(key))
        if when is not None:
            return when
    return None


def _published_fields(text: str) -> dict | None:
    """Lower-cased front matter keys of a published post; None for a draft or unparsable text."""
    try:
        metadata = _metadata(text)
    except Exception:  # unparsable: nothing to compare
        return None
    if _draft(metadata):
        return None
    return {str(k).lower(): v for k, v in metadata.items()}


def find(content_dir: Path, now: datetime | None = None) -> list[FuturePost]:
    """Posts under `content_dir` that are not drafts and have a lastmod after `now`.

    A lastmod not after the post's own publication date (a scheduled post) is left out.
    """
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    found = []
    for path in sorted(content_dir.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
            metadata = _metadata(text)
        except Exception:  # unreadable or unparsable: nothing to compare
            continue
        if _draft(metadata):
            continue
        fields = {str(k).lower(): v for k, v in metadata.items()}
        published = _first_date(fields, PUBLISH_KEYS)
        for key in LASTMOD_KEYS:
            when = _as_datetime(fields.get(key))
            if when is None or not is_future(when, now):
                continue
            if published is not None and _instant(when) <= _instant(published):
                continue
            found.append(FuturePost(path, str(metadata.get("title") or ""), when))
            break
    return found


def before_publication(content_dir: Path) -> dict[Path, datetime]:
    """Published posts under `content_dir` whose lastmod is older than their publication date.

    Maps each to that publication date. Only YAML front matter is listed:
    it is the one Hugin rewrites.
    """
    found = {}
    for path in sorted(content_dir.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if text.startswith("+++"):
            continue
        fields = _published_fields(text)
        if fields is None:
            continue
        published = _first_date(fields, PUBLISH_KEYS)
        lastmod = _first_date(fields, LASTMOD_KEYS)
        if published is None or lastmod is None:
            continue
        if _instant(lastmod) < _instant(published):
            found[path] = published
    return found


def raise_to_publication(content_dir: Path) -> list[Path]:
    """Set to its publication date the lastmod of every post that has it older; returns those posts."""
    raised = []
    for path, published in before_publication(content_dir).items():
        stamp_lastmod_file(path, published)
        raised.append(path)
    return raised
