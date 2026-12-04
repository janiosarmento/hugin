"""translationKey: the front matter field Hugo pairs translations by.

On a multilingual site every post gets one, so a translation can be paired
with it later without editing the original by hand. A post born without one
(written outside Hugin, or left blank in the editor) gets its slug.
"""

import json
import re
from pathlib import Path

import frontmatter
import yaml

from hugin.fsutil import atomic_write_text
from hugin.hugo import find_site_root, site_languages, slug_from_filename, slugify
from hugin.writer import with_front_matter_line

FIELD = "translationKey"
PLACEHOLDER = "TBD"

_KEY_LINE = re.compile(r"^translationkey\s*:\s*(.*?)\s*$", re.I | re.M)


def is_multilingual(directory: Path) -> bool:
    return len(site_languages(directory)) >= 2


def current_key(metadata: dict) -> str | None:
    """The translationKey (field name in any case, as Hugo reads it), or None."""
    for name, value in metadata.items():
        if name.lower() == FIELD.lower():
            return str(value).strip() if value is not None else None
    return None


def needs_key(metadata: dict, filename: str) -> bool:
    """No key, an empty one, or the "TBD" placeholder on a post no longer a draft.

    A section's _index.md is a list page, not a post: left alone.
    """
    if filename.startswith("_"):
        return False
    key = current_key(metadata)
    if not key:
        return True
    return key == PLACEHOLDER and not metadata.get("draft")


def keys_in_site(directory: Path, skip: set[Path]) -> set[str]:
    """translationKeys of every content file of the site (all languages), except `skip`.

    A new key must not match one in another language by chance: Hugo would
    pair two unrelated posts as translations.
    """
    keys = set()
    for path in find_site_root(directory).glob("content*/**/*.md"):
        if path.resolve() in skip:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not text.startswith("---"):
            continue
        match = _KEY_LINE.search(text.split("\n---", 1)[0])
        if match:
            keys.add(match.group(1).strip("'\""))
    keys.discard(PLACEHOLDER)
    return keys


def new_key(metadata: dict, filename: str, used: set[str]) -> str:
    """The post's slug (or its filename without a date), with a suffix if `used` has it."""
    base = slugify(str(metadata.get("slug") or "")) or slugify(slug_from_filename(filename))
    key, n = base, 2
    while key in used:
        key, n = f"{base}-{n}", n + 1
    return key


def yaml_scalar(key: str) -> str:
    """`key` as a YAML value that reads back as this string (a bare 357 would be a number)."""
    try:
        if yaml.safe_load(key) == key:  # YAML 1.1: stricter than Hugo's 1.2 (yes/no too)
            return key
    except yaml.YAMLError:
        pass
    return json.dumps(key, ensure_ascii=False)


def write_key(path: Path, key: str) -> bool:
    """Set the key line in the file, leaving the rest byte for byte; False without front matter."""
    new_text = with_front_matter_line(
        path.read_text(encoding="utf-8"), FIELD, yaml_scalar(key), after=("slug", "title"),
    )
    if new_text is None:
        return False
    atomic_write_text(path, new_text)
    return True


def ensure_key(directory: Path, path: Path) -> str | None:
    """Give the post at `path` a translationKey if it needs one; returns the key written, or None.

    For a single post just edited (no commit: Hugin's 'g' action commits it).
    """
    if not is_multilingual(directory):
        return None
    try:
        metadata = frontmatter.loads(path.read_text(encoding="utf-8")).metadata
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError):
        return None
    if not needs_key(metadata, path.name):
        return None
    key = new_key(metadata, path.name, keys_in_site(directory, {path.resolve()}))
    try:
        return key if write_key(path, key) else None
    except OSError:
        return None
