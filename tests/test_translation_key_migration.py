"""On a multilingual site, every post gets a translationKey, in a single local commit."""

import os
import subprocess
from pathlib import Path

import frontmatter
import pytest

from hugin.migrations import translation_key_for_posts
from hugin.scanner import load_posts
from hugin.translation import ensure_key
from hugin.writer import with_front_matter_line

GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.com",
}
LANGUAGES = '[en]\ncontentDir = "content/en"\n\n[pt]\ncontentDir = "content/pt"\n'


def _git(directory: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=directory, capture_output=True, text=True, check=True,
        env={**os.environ, **GIT_ENV},
    )
    return result.stdout


def _write(directory: Path, name: str, front: str) -> Path:
    path = directory / name
    path.write_text(f"---\n{front}---\n\nBody.\n", encoding="utf-8")
    return path


def _commit_all(site: Path) -> None:
    _git(site, "add", "-A")
    _git(site, "commit", "-qm", "posts")


@pytest.fixture
def site(tmp_path):
    """A split-config bilingual site under git; posts go in content/en/post."""
    root = tmp_path / "site"
    (root / "config" / "_default").mkdir(parents=True)
    (root / "config" / "_default" / "hugo.toml").write_text('baseURL = "https://x/"\n')
    (root / "config" / "_default" / "languages.toml").write_text(LANGUAGES)
    (root / "content" / "en" / "post").mkdir(parents=True)
    (root / "content" / "pt" / "post").mkdir(parents=True)
    _git(root, "init", "-q")
    return root


def _posts_dir(site: Path) -> Path:
    return site / "content" / "en" / "post"


def _key(path: Path):
    return frontmatter.load(path).metadata.get("translationKey")


def test_post_without_key_gets_its_slug_in_one_commit(site):
    posts = _posts_dir(site)
    born = _write(posts, "2026-12-03-email-is-worse.md", 'title: "Email"\nslug: email-is-worse\ndraft: false\n')
    keyed = _write(posts, "keyed.md", 'title: "Keyed"\ntranslationKey: keyed\n')
    _commit_all(site)

    message = translation_key_for_posts(posts, load_posts(posts, []))

    assert message == "translationKey set on 1 post(s), committed (not pushed)."
    assert _key(born) == "email-is-worse"
    assert _key(keyed) == "keyed"
    assert born.read_text().startswith('---\ntitle: "Email"\nslug: email-is-worse\ntranslationKey: email-is-worse\n')
    assert _git(site, "status", "--porcelain") == ""
    assert "Set translationKey on 1 post(s)" in _git(site, "log", "-1", "--format=%s")
    assert translation_key_for_posts(posts, load_posts(posts, [])) is None  # idempotent


def test_without_slug_the_key_comes_from_the_filename_without_date(site):
    posts = _posts_dir(site)
    path = _write(posts, "2026-12-03-hello-there.md", 'title: "Hello"\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert _key(path) == "hello-there"


def test_placeholder_is_replaced_only_once_published(site):
    posts = _posts_dir(site)
    published = _write(posts, "published.md", 'title: "P"\ntranslationKey: TBD\ndraft: false\n')
    draft = _write(posts, "draft.md", 'title: "D"\ntranslationKey: TBD\ndraft: true\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert _key(published) == "published"
    assert _key(draft) == "TBD"
    assert published.read_text().count("translationKey") == 1


def test_key_used_in_another_language_is_not_reused(site):
    """Same slug in pt by chance: sharing the key would pair unrelated posts."""
    _write(site / "content" / "pt" / "post", "other.md", 'title: "Outro"\ntranslationKey: notes\n')
    posts = _posts_dir(site)
    path = _write(posts, "notes.md", 'title: "Notes"\nslug: notes\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert _key(path) == "notes-2"


def test_two_posts_with_the_same_slug_get_distinct_keys(site):
    posts = _posts_dir(site)
    first = _write(posts, "a.md", 'title: "A"\nslug: same\n')
    second = _write(posts, "b.md", 'title: "B"\nslug: same\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert {_key(first), _key(second)} == {"same", "same-2"}


def test_numeric_slug_is_quoted_so_it_stays_a_string(site):
    posts = _posts_dir(site)
    path = _write(posts, "2012.md", 'title: "2012"\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert _key(path) == "2012"


def test_single_language_site_is_left_alone(site):
    (site / "config" / "_default" / "languages.toml").write_text('[en]\ncontentDir = "content/en"\n')
    posts = _posts_dir(site)
    path = _write(posts, "a.md", 'title: "A"\n')
    _commit_all(site)

    assert translation_key_for_posts(posts, load_posts(posts, [])) is None
    assert _key(path) is None


def test_languages_in_the_main_config_count_too(tmp_path):
    root = tmp_path / "site"
    posts = root / "content" / "post"
    posts.mkdir(parents=True)
    (root / "hugo.toml").write_text(
        '[languages.pt]\ncontentDir = "content"\n[languages.en]\ncontentDir = "content-en"\n'
    )
    path = _write(posts, "a.md", 'title: "A"\n')
    _git(root, "init", "-q")
    _commit_all(root)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert _key(path) == "a"


def test_does_nothing_with_tracked_changes(site):
    posts = _posts_dir(site)
    path = _write(posts, "a.md", 'title: "A"\n')
    _commit_all(site)
    path.write_text(path.read_text() + "Edited.\n")

    message = translation_key_for_posts(posts, load_posts(posts, []))

    assert "uncommitted changes" in message
    assert _key(path) is None


def test_line_writer_replaces_any_case_and_keeps_the_rest():
    text = "---\ntitle: T\nTranslationkey: TBD\ntags:\n- a\n---\n\nBody.\n"
    assert with_front_matter_line(text, "translationKey", "k") == (
        "---\ntitle: T\ntranslationKey: k\ntags:\n- a\n---\n\nBody.\n"
    )


def test_line_writer_goes_after_a_multi_line_title():
    text = "---\ntitle: >-\n  Long\n  title\ndate: 2024-01-01\n---\n"
    assert with_front_matter_line(text, "translationKey", "k", after=("slug", "title")) == (
        "---\ntitle: >-\n  Long\n  title\ntranslationKey: k\ndate: 2024-01-01\n---\n"
    )


def test_slug_starting_with_a_digit_is_not_quoted(site):
    posts = _posts_dir(site)
    path = _write(posts, "10-reasons.md", 'title: "Ten"\n')
    _commit_all(site)

    translation_key_for_posts(posts, load_posts(posts, []))

    assert "translationKey: 10-reasons\n" in path.read_text()


def test_section_index_is_left_alone(site):
    posts = _posts_dir(site)
    index = _write(posts, "_index.md", 'title: "Posts"\n')
    _commit_all(site)

    assert translation_key_for_posts(posts, load_posts(posts, [])) is None
    assert _key(index) is None


def test_ensure_key_sets_one_post_without_committing(site):
    posts = _posts_dir(site)
    _write(site / "content" / "pt" / "post", "taken.md", 'title: "T"\ntranslationKey: email\n')
    path = _write(posts, "email.md", 'title: "Email"\nslug: email\n')
    _commit_all(site)

    assert ensure_key(posts, path) == "email-2"
    assert _key(path) == "email-2"
    assert _git(site, "status", "--porcelain").strip() == "M content/en/post/email.md"
    assert ensure_key(posts, path) is None  # has one now


def test_ensure_key_leaves_drafts_with_the_placeholder_and_single_language_sites(site, tmp_path):
    posts = _posts_dir(site)
    draft = _write(posts, "draft.md", 'title: "D"\ntranslationKey: TBD\ndraft: true\n')
    assert ensure_key(posts, draft) is None

    alone = tmp_path / "alone"
    alone.mkdir()
    path = _write(alone, "a.md", 'title: "A"\n')
    assert ensure_key(alone, path) is None
    assert _key(path) is None
