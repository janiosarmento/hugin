"""Drafts written by the system LLM in the author's voice (no UI).

Writing samples go inline: each sample goes in a <post> tag in the user
message, followed by the actual request.
"""

import random
import re
from datetime import datetime
from pathlib import Path

import httpx

from hugin import placeholders, prompts
from hugin.authors import post_authors
from hugin.featured import COVER_FIELDS
from hugin.log import log_exception
from hugin.scanner import Post
from dataclasses import replace
from hugin.engines import engine_for
from hugin.llm import call_llm
from hugin.hugo import slugify
from hugin.linker import _is_affiliate_url
from hugin.writer import create_post

MIN_WRITER_TIMEOUT = 300  # long-form writing outlasts typical chat timeouts

N_RECENT = 3
N_SIMILAR = 4
N_RANDOM = 0  # set to 1 to add a random sample for stylistic variety
MIN_SAMPLES = N_RECENT + N_SIMILAR + N_RANDOM

# Target length for a new post, asked for in the form (words). The model won't
# hit it exactly, so this is a direction, not a limit.
DEFAULT_TARGET_WORDS = 800
MIN_TARGET_WORDS = 50
MAX_TARGET_WORDS = 5000

# Refactor mode (rewriting an existing post): the sample mix changes, and the
# original goes along as its own block, never as a sample.
R_N_RECENT = 2
R_N_SIMILAR = 2  # closest to the prompt
R_N_LIKE_ORIGINAL = 2  # closest to the post being rewritten
R_MIN_SAMPLES = R_N_RECENT + R_N_SIMILAR + R_N_LIKE_ORIGINAL


# What a failed LLM call can raise: network/HTTP problems, a repetition loop
# or malformed JSON (ValueError), and an unexpected response shape. Anything
# else is a bug and must not be swallowed.
LLM_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError)

# What the embedding index can raise when the model or its files are unusable
EMBEDDING_ERRORS = (OSError, RuntimeError, ValueError, ImportError)


class DraftError(Exception):
    """Raised when a draft cannot be written; message is user-facing."""


def is_published(post: Post) -> bool:
    if post.metadata.get("draft"):
        return False
    return post.date is None or post.date <= datetime.now(post.date.tzinfo)


def published_posts(posts: list[Post]) -> list[Post]:
    return [p for p in posts if is_published(p)]


def _candidates(
    posts: list[Post], original: Post | None = None, author: str | None = None
) -> list[Post]:
    """Published posts usable as samples: never `original`, only `author`'s when given."""
    return [
        p for p in published_posts(posts)
        if (original is None or p.path != original.path)
        and (author is None or author in post_authors(p))
    ]


def has_enough_samples(
    posts: list[Post], original: Post | None = None, author: str | None = None
) -> bool:
    candidates = _candidates(posts, original, author)
    return len(candidates) >= (MIN_SAMPLES if original is None else R_MIN_SAMPLES)


def original_query(original: Post) -> str:
    """Text used to find the posts closest to `original`."""
    return f"{original.metadata.get('title', '')}\n\n{original.content}"


# Frontmatter fields Hugo themes use for a post's cover image


def inherited_fields(original: Post) -> dict:
    """Fields a refactor takes from the post it replaces.

    Keys are create_draft keyword names. Placeholders ("TBD") and empty
    values count as missing (None). "cover" holds every cover-image field
    the original has, whatever its name.
    """
    def real(value) -> str | None:
        value = str(value).strip() if value else ""
        return value if value and value != "TBD" else None

    categories = original.metadata.get("categories")
    first = categories[0] if isinstance(categories, list) and categories else categories
    return {
        "category": real(first),
        "thumbnail": real(original.metadata.get("thumbnail")),
        "translation_key": real(original.metadata.get("translationKey")),
        "cover": {
            name: real(original.metadata.get(name))
            for name in COVER_FIELDS if real(original.metadata.get(name))
        } or None,
    }


def kept_address(original: Post) -> dict:
    """The original's slug, url and date, for a refactor that keeps its address.

    The slug falls back to the file name, which is what Hugo uses without one.
    """
    meta = original.metadata
    date = meta.get("date")
    if isinstance(date, str):
        try:
            date = datetime.fromisoformat(date)
        except ValueError:
            date = None
    return {
        "slug": str(meta.get("slug") or original.path.stem),
        "url": str(meta["url"]) if meta.get("url") else None,
        "date": date if isinstance(date, datetime) else None,
    }


def _select_parts(
    posts: list[Post], original: Post | None = None, author: str | None = None
) -> tuple[list[Post], list[Post]]:
    """(most recent, every other candidate), see _candidates."""
    published = _candidates(posts, original, author)
    recent = sorted(
        (p for p in published if p.date is not None),
        key=lambda p: p.date.replace(tzinfo=None),
        reverse=True,
    )[: N_RECENT if original is None else R_N_RECENT]
    taken = {p.path for p in recent}
    return recent, [p for p in published if p.path not in taken]


def draw_random(rest: list[Post], rng: random.Random | None = None) -> Post | None:
    """The random sample, or None when N_RANDOM is 0."""
    return (rng or random).choice(rest) if rest and N_RANDOM else None


def pick_similar(
    pool: list[Post],
    ranked_paths: list[str] | None,
    n: int | None = None,
) -> list[Post]:
    """Up to n (default N_SIMILAR) candidates, in the ranking's order."""
    n = N_SIMILAR if n is None else n
    by_abs = {str(p.path.resolve()): p for p in pool}
    out = []
    for path in ranked_paths or []:
        if path in by_abs:
            out.append(by_abs[path])
            if len(out) == n:
                break
    return out


def select_samples(
    posts: list[Post],
    ranked_paths: list[str] | None = None,
    rng: random.Random | None = None,
    random_pick: Post | None = None,
    author: str | None = None,
) -> list[Post]:
    """N_RECENT most recent + N_SIMILAR closest to the prompt + N_RANDOM random.

    `ranked_paths` is the semantic ranking (absolute paths, best first) of
    the user's prompt against the blog. `random_pick` pins the random sample
    (so a UI can show it before sending); it is drawn here when not given.
    Without a ranking (embeddings unavailable) random posts stand in for
    the missing similar ones. With fewer than MIN_SAMPLES published posts
    the result is shorter; callers should check has_enough_samples() first.
    `author` keeps only that author's posts.
    """
    rng = rng or random
    recent, rest = _select_parts(posts, author=author)
    if not N_RANDOM:
        random_pick = None
    elif random_pick is None or random_pick.path not in {p.path for p in rest}:
        random_pick = draw_random(rest, rng)
    pool = [p for p in rest if random_pick is None or p.path != random_pick.path]
    similar = pick_similar(pool, ranked_paths)
    if len(similar) < N_SIMILAR:
        left = [p for p in pool if p.path not in {s.path for s in similar}]
        similar += rng.sample(left, min(N_SIMILAR - len(similar), len(left)))
    return recent + similar + ([random_pick] if random_pick else [])


def select_refactor_similar(
    pool: list[Post],
    ranked_prompt: list[str] | None,
    ranked_original: list[str] | None,
    rng: random.Random | None = None,
) -> tuple[list[Post], list[Post]]:
    """(closest to the prompt, closest to the original), no overlap.

    Each list is topped up randomly when its ranking is unavailable.
    """
    rng = rng or random
    similar = pick_similar(pool, ranked_prompt, R_N_SIMILAR)
    left = [p for p in pool if p.path not in {s.path for s in similar}]
    if len(similar) < R_N_SIMILAR:
        similar += rng.sample(left, min(R_N_SIMILAR - len(similar), len(left)))
        left = [p for p in left if p.path not in {s.path for s in similar}]
    like_original = pick_similar(left, ranked_original, R_N_LIKE_ORIGINAL)
    if len(like_original) < R_N_LIKE_ORIGINAL:
        rest = [p for p in left if p.path not in {s.path for s in like_original}]
        like_original += rng.sample(rest, min(R_N_LIKE_ORIGINAL - len(like_original), len(rest)))
    return similar, like_original


def select_refactor_samples(
    posts: list[Post],
    original: Post,
    ranked_prompt: list[str] | None = None,
    ranked_original: list[str] | None = None,
    rng: random.Random | None = None,
    author: str | None = None,
) -> list[Post]:
    """2 most recent + 2 closest to the prompt + 2 closest to the original."""
    recent, rest = _select_parts(posts, original, author)
    similar, like_original = select_refactor_similar(rest, ranked_prompt, ranked_original, rng)
    return recent + similar + like_original


def build_message(
    samples: list[Post], request: str, original: Post | None = None,
    constraints: str | None = None, words: int | None = None,
    profile: str | None = None, research: str | None = None,
    claims: str | None = None, merged: list[Post] | None = None,
) -> str:
    """The writer's message. `merged`: posts fused into `original` (a merge)."""
    blocks = []
    for post in samples:
        title = post.metadata.get("title", post.path.stem)
        blocks.append(f"<post>\n# {title}\n\n{post.content.strip()}\n</post>")
    intro = (
        [prompts.render("writer.samples", n=len(samples), posts="\n\n".join(blocks))]
        if samples else []
    )
    if profile and profile.strip():
        intro.append(prompts.render("writer.profile", profile=profile.strip()))
    if original is None:
        no_invented = prompts.render("writer.no_invented_experience", where="the request")
        task = [prompts.render("writer.new_task", no_invented_experience=no_invented)]
        if words:
            task.append(prompts.render("writer.target_length", words=words))
        extra = ""
    else:
        title = original.metadata.get("title", original.path.stem)
        extra = "\n\n" + prompts.render(
            "writer.original", title=title, content=unlink_internal(original.content).strip(),
        ).strip()
        words = len(original.content.split())
        no_invented = prompts.render(
            "writer.no_invented_experience", where="the original or the request",
        )
        if merged:
            for post in merged:
                extra += "\n\n" + prompts.render(
                    "writer.merge_other", title=post.metadata.get("title", post.path.stem),
                    content=unlink_internal(post.content).strip(),
                ).strip()
            counts = [len(p.content.split()) for p in [original, *merged]]
            task = [prompts.render(
                "writer.merge_task", count=len(counts), words=sum(counts),
                longest=max(counts), min_words=merge_min_words(original, merged),
                no_invented_experience=no_invented,
            )]
        else:
            task = [prompts.render(
                "writer.refactor_task", words=words, min_words=int(words * 0.9),
                no_invented_experience=no_invented,
            )]
    if research and research.strip():
        use = prompts.text(
            "writer.research_use_new" if original is None else "writer.research_use_refactor"
        ).strip()
        extra += "\n\n" + prompts.render("writer.research", research=research.strip(), use=use).strip()
    if claims and claims.strip():
        extra += "\n\n" + prompts.render("writer.fact_check", claims=claims.strip()).strip()
    task.append(prompts.text("writer.title_format"))
    task.append(prompts.text("writer.figures"))
    task.append(prompts.text("writer.structure"))
    task.append(prompts.text("writer.health"))
    task.append(prompts.text("writer.image_placeholders"))
    rules = (
        "\n\n" + prompts.render("writer.guidelines", constraints=constraints.strip()).strip()
        if constraints and constraints.strip() else ""
    )
    return (
        "\n\n".join(intro)
        + extra
        + "\n\n" + " ".join(t.strip() for t in task)
        + rules
        + "\n\n" + prompts.render("writer.request", request=request.strip()).strip()
    )


async def write_draft(message: str, engine) -> str:
    """Have the system LLM (the [tasks] writer, else the engine picked with `n`) write the post."""
    if engine is None:
        raise DraftError("No usable system LLM (check the selected engine and its key)")
    try:
        engine = engine_for("writer", engine)
    except ValueError as e:
        raise DraftError(str(e)) from e
    if not engine.available:
        raise DraftError("No usable system LLM (check the selected engine and its key)")

    patient = replace(engine, timeout=max(engine.timeout, MIN_WRITER_TIMEOUT))
    try:
        text = await call_llm(patient, message, system=prompts.text("writer.system"), task="writer")
    except LLM_ERRORS as e:
        raise DraftError(f"{engine.id} failed: {e}") from e
    if not text or not text.strip():
        raise DraftError(f"{engine.id} returned nothing")
    return text.strip()


# Markdown link or image: ![alt](url "title") / [text](url)
MD_TARGET = re.compile(r"(!?)\[([^\]]*)\]\(\s*<?([^)\s>]+)")
# Length is a guide, not a goal: only a refactor far below its original's
# words is reported, as a sign that content may have been lost
REFACTOR_MIN_WORDS = 0.6


def _targets(body: str) -> dict[str, tuple[bool, str]]:
    """url -> (is image, text of its first link), in order of appearance."""
    out: dict[str, tuple[bool, str]] = {}
    for bang, text, url in MD_TARGET.findall(body):
        out.setdefault(url, (bool(bang), " ".join(text.split())))
    return out


# A whole Markdown link (not an image): [text](url "title")
MD_LINK = re.compile(r'(?<!!)\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+"[^"]*")?\s*\)')


def _recreatable(url: str) -> bool:
    """A link the author adds back after a refactor: to an own post, or affiliate."""
    return url.startswith("/") or _is_affiliate_url(url)


def unlink_internal(body: str) -> str:
    """`body` with links to own posts and affiliate links turned into their text.

    A refactor keeps only links to external sources; the author recreates
    the others afterwards (`o`, `d`, `z`). Images are kept.
    """
    return MD_LINK.sub(lambda m: m.group(1) if _recreatable(m.group(2)) else m.group(0), body)


def recreatable_links(body: str) -> tuple[int, int]:
    """(links to own posts, affiliate links) in `body`."""
    urls = [m.group(2) for m in MD_LINK.finditer(body)]
    affiliate = sum(1 for u in urls if _is_affiliate_url(u))
    return sum(1 for u in urls if u.startswith("/") and not _is_affiliate_url(u)), affiliate


def merge_min_words(original: Post, merged: list[Post]) -> int:
    """Below this, a merge probably lost content: 60% of the longest post."""
    return int(max(len(p.content.split()) for p in [original, *merged]) * REFACTOR_MIN_WORDS)


def source_text(original: Post, merged: list[Post] | None = None) -> str:
    """The bodies a refactor or merge starts from, as one text for the checks."""
    return "\n\n".join(p.content for p in [original, *(merged or [])])


def refactor_losses(
    original: str, new: str, min_words: int | None = None,
) -> list[tuple[str, str]]:
    """What the original body has and the refactored one lost, as (kind, detail).

    Kinds: "image", "external link", "length". Links to own posts and
    affiliate links are left out on purpose (see unlink_internal). A pure
    text check: no LLM involved. `min_words` replaces the length floor
    (a merge, whose `original` is several posts with repetitions).
    """
    kept = _targets(new)
    losses = []
    for url, (image, text) in _targets(original).items():
        if url in kept or (not image and _recreatable(url)):
            continue
        kind = "image" if image else "external link"
        losses.append((kind, f"{url}" + (f"  “{text}”" if text and not image else "")))
    # Placeholder descriptions are not post text; they would hide a shorter post
    old_words, new_words = len(placeholders.remove(original).split()), len(placeholders.remove(new).split())
    if min_words is not None:
        if new_words < min_words:
            losses.append(("length", f"{new_words} words, under {min_words}: check that no content was lost"))
    elif old_words and new_words < old_words * REFACTOR_MIN_WORDS:
        losses.append(("length", f"{new_words} words; the original has {old_words}: check that no content was lost"))
    return losses


MAX_TITLE_CHARS = 120


def split_title(text: str, fallback: str) -> tuple[str, str]:
    """Take the first line of the answer as the title, the rest as the body.

    Tolerates stray markup on the title line (leading '#', '**', quotes). If
    the first line is too long to be a title, the whole text is the body and
    `fallback` is the title.
    """
    first, _, rest = text.strip().partition("\n")
    title = first.strip().lstrip("#").strip().strip("*_\"'“”").strip()
    if not title or len(title) > MAX_TITLE_CHARS:
        return fallback, text.strip()
    return title, rest.strip()


def parse_answer(text: str, request: str) -> tuple[str, str]:
    """Split the LLM answer into (title, body); title is quote-safe."""
    fallback = " ".join(request.split()[:8])
    title, body = split_title(text, fallback)
    return title.replace('"', "'"), body


CATEGORY_BODY_CHARS = 6000


def parse_category(response: str, categories: list[str]) -> str | None:
    """Match the LLM answer against the known categories (case-insensitive)."""
    answer = response.strip().splitlines()[0].strip().strip("-*\"'`. ") if response.strip() else ""
    by_lower = {c.lower(): c for c in categories}
    if answer.lower() in by_lower:
        return by_lower[answer.lower()]
    # Tolerate a short sentence around the name, e.g. "Category: Cats".
    for lower, original in by_lower.items():
        if lower in response.lower():
            return original
    return None


async def pick_category(engine, title: str, body: str, categories: list[str]) -> str | None:
    """Ask the system LLM for the post's category.

    Returns None when there are no categories or the answer matches none.
    Falls back to the first category on LLM failure, since a TBD category
    makes PagesCMS refuse to save the post.
    """
    if not categories:
        return None

    prompt = prompts.render(
        "writer.category",
        categories="\n".join(f"- {c}" for c in categories),
        title=title,
        body=body[:CATEGORY_BODY_CHARS],
    )
    try:
        answer = await call_llm(engine, prompt, task="category")
    except LLM_ERRORS:
        log_exception("pick category")
        return categories[0]
    return parse_category(answer, categories) or categories[0]


def create_draft(
    directory: Path,
    text: str,
    request: str,
    category: str | None = None,
    refactor_of: str | None = None,
    thumbnail: str | None = None,
    translation_key: str | None = None,
    author: str | None = None,
    author_field: str = "author",
    cover: dict[str, str] | None = None,
    featured_field: str = "thumbnail",
    merged_from: list[str] | None = None,
    keep: dict | None = None,
) -> Path:
    """Write the draft. `keep` holds an original's slug, date and url (see kept_address)."""
    keep = keep or {}

    title, body = parse_answer(text, request)
    base = keep.get("slug") or slugify(title) or "draft"
    slug, n = base, 1
    while (directory / f"{slug}.md").exists():
        slug = f"{base}-{n}"
        n += 1
    path = directory / f"{slug}.md"
    # The file name may need a suffix next to the original; the slug stays the original's
    slug = keep.get("slug") or slug
    create_post(path, title=title, slug=slug, category=category, body=body,
                prompt=request, refactor_of=refactor_of, thumbnail=thumbnail,
                translation_key=translation_key, author=author, author_field=author_field,
                cover=cover, featured_field=featured_field, merged_from=merged_from,
                date=keep.get("date"), url=keep.get("url"))
    return path
