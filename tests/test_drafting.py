import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import frontmatter
import httpx
import pytest

import hugin.drafting as drafting
from hugin.drafting import (
    DraftError,
    build_message,
    create_draft,
    parse_category,
    pick_category,
    write_draft,
    has_enough_samples,
    select_samples,
    split_title,
)
from hugin.scanner import Post


def make_post(tmp_path: Path, name: str, days_ago: int, size: int = 10, draft: bool = False) -> Post:
    path = tmp_path / name
    body = "x" * size
    path.write_text(body)
    return Post(
        path=path,
        metadata={"title": name, "draft": draft},
        content=body,
        has_tags=False,
        date=datetime.now() - timedelta(days=days_ago),
    )


@pytest.fixture
def random_on(monkeypatch):
    """The 3 recent + 3 similar + 1 random mix (N_RANDOM defaults to 0)."""
    monkeypatch.setattr(drafting, "N_SIMILAR", 3)
    monkeypatch.setattr(drafting, "N_RANDOM", 1)
    monkeypatch.setattr(drafting, "MIN_SAMPLES", 7)


class TestSelectSamples:
    def _eight(self, tmp_path):
        return [make_post(tmp_path, f"{n}.md", d) for n, d in
                [("a", 1), ("b", 2), ("c", 3), ("d", 50), ("e", 60), ("f", 70), ("g", 80), ("h", 90)]]

    def _abs(self, tmp_path, *names):
        return [str((tmp_path / f"{n}.md").resolve()) for n in names]

    def test_recent_similar_and_random(self, tmp_path, random_on):
        posts = self._eight(tmp_path)
        picked = select_samples(posts, self._abs(tmp_path, "g", "f", "e"))
        names = [p.path.stem for p in picked]
        assert names[:3] == ["a", "b", "c"]
        assert len(names) == 7 and len(set(names)) == 7

    def test_default_mix_is_recent_plus_four_similar_no_random(self, tmp_path):
        posts = self._eight(tmp_path)
        ranked = self._abs(tmp_path, "a", "h", "g", "f", "e", "d")
        names = [p.path.stem for p in select_samples(posts, ranked, random_pick=posts[3])]
        # a is recent; the pinned random pick is ignored when N_RANDOM is 0
        assert names == ["a", "b", "c", "h", "g", "f", "e"]
        assert drafting.N_RANDOM == 0 and drafting.N_SIMILAR == 4 and drafting.MIN_SAMPLES == 7

    def test_no_ranking_fills_similar_slots_randomly(self, tmp_path):
        names = [p.path.stem for p in select_samples(self._eight(tmp_path))]
        assert len(names) == 7 and len(set(names)) == 7

    def test_similar_follow_ranking_and_skip_recent_and_random(self, tmp_path, random_on):
        posts = self._eight(tmp_path)
        rnd = posts[5]  # f
        ranked = self._abs(tmp_path, "a", "f", "g", "d", "e")
        names = [p.path.stem for p in select_samples(posts, ranked, random_pick=rnd)]
        # a is recent and f is the pinned random, so the 3 similar are g, d and e
        assert names == ["a", "b", "c", "g", "d", "e", "f"]

    def test_pinned_random_is_kept(self, tmp_path, random_on):
        posts = self._eight(tmp_path)
        assert select_samples(posts, None, random_pick=posts[4])[-1].path.stem == "e"

    def test_invalid_pinned_random_is_redrawn(self, tmp_path, random_on):
        posts = self._eight(tmp_path)
        recent = posts[0]  # already a recent sample, not a valid random pick
        picked = select_samples(posts, None, random_pick=recent)
        assert len({p.path for p in picked}) == 7

    def test_no_ranking_falls_back_to_random(self, tmp_path):
        picked = select_samples(self._eight(tmp_path))
        assert len({p.path for p in picked}) == 7

    def test_random_varies_with_rng(self, tmp_path, random_on):
        import random

        posts = self._eight(tmp_path)
        seen = {select_samples(posts, None, random.Random(i))[-1].path.stem for i in range(40)}
        assert len(seen) > 2

    def test_drafts_and_future_posts_excluded(self, tmp_path):
        posts = [
            make_post(tmp_path, "draft.md", 1, draft=True),
            make_post(tmp_path, "future.md", -5),
            make_post(tmp_path, "ok.md", 3),
        ]
        assert [p.filename for p in select_samples(posts)] == ["ok.md"]

    def test_has_enough_samples(self, tmp_path):
        posts = self._eight(tmp_path)
        assert has_enough_samples(posts)
        assert has_enough_samples(posts[:7])
        assert not has_enough_samples(posts[:6])
        posts[0].metadata["draft"] = True
        assert not has_enough_samples(posts[:7])


def test_build_message_wraps_posts_and_ends_with_request(tmp_path):
    p = make_post(tmp_path, "a.md", 1)
    msg = build_message([p], "  Write about cats  ")
    assert "<post>\n# a.md" in msg and "</post>" in msg
    assert msg.endswith("Write about cats")


class TestSplitTitle:
    def test_plain_first_line(self):
        assert split_title("My Title\n\nBody here", "fb") == ("My Title", "Body here")

    def test_stray_markup_is_stripped(self):
        assert split_title("# My Title\n\nBody", "fb")[0] == "My Title"
        assert split_title("**My Title**\nBody", "fb")[0] == "My Title"
        assert split_title('"My Title"\nBody', "fb")[0] == "My Title"

    def test_overlong_first_line_uses_fallback(self):
        text = "word " * 60 + "\n\nmore"
        title, body = split_title(text, "fb")
        assert title == "fb" and body == text.strip()


def test_build_message_puts_editorial_constraints_before_the_request(tmp_path):
    msg = build_message([make_post(tmp_path, "a.md", 1)], "Write about cats",
                        constraints="Avoid em-dashes.")
    assert "Guidelines:\n\nAvoid em-dashes." in msg
    assert msg.index("Avoid em-dashes.") < msg.index("Request:")
    assert msg.endswith("Write about cats")


def test_build_message_without_constraints_has_no_rules_block(tmp_path):
    msg = build_message([make_post(tmp_path, "a.md", 1)], "req", constraints="   ")
    assert "Guidelines" not in msg


def test_build_message_asks_for_title_on_first_line(tmp_path):
    msg = build_message([make_post(tmp_path, "a.md", 1)], "req")
    assert "title alone on the first line" in msg


def test_create_draft(tmp_path):
    path = create_draft(tmp_path, "Cats Rule\n\nMeow.", "about cats")
    assert path.name == "cats-rule.md"
    text = path.read_text()
    assert "draft: true" in text and "Meow." in text
    assert "title: Cats Rule" in text and "slug: cats-rule" in text
    again = create_draft(tmp_path, "Cats Rule\n\nMore.", "about cats")
    assert again.name == "cats-rule-1.md"


CATS = ["Technology", "Cats & Pets", "Life"]


class TestCategory:
    def test_parse_exact_and_case_insensitive(self):
        assert parse_category("technology", CATS) == "Technology"
        assert parse_category('"Cats & Pets".', CATS) == "Cats & Pets"

    def test_parse_inside_sentence(self):
        assert parse_category("The best category is Life", CATS) == "Life"

    def test_parse_no_match(self):
        assert parse_category("Cooking", CATS) is None
        assert parse_category("", CATS) is None

    def test_pick_uses_system_llm_answer(self, monkeypatch):

        seen = {}

        async def fake(engine, prompt, system=None, task=None):
            seen["prompt"] = prompt
            return "Cats & Pets"

        monkeypatch.setattr(drafting, "call_llm", fake)
        got = asyncio.run(pick_category(object(), "T", "body text", CATS))
        assert got == "Cats & Pets"
        assert "- Technology" in seen["prompt"] and "body text" in seen["prompt"]

    def test_pick_falls_back_to_first_on_unmatched_or_error(self, monkeypatch):

        async def nonsense(engine, prompt, system=None, task=None):
            return "no idea"

        async def boom(engine, prompt, system=None, task=None):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(drafting, "call_llm", nonsense)
        assert asyncio.run(pick_category(object(), "T", "b", CATS)) == "Technology"
        monkeypatch.setattr(drafting, "call_llm", boom)
        assert asyncio.run(pick_category(object(), "T", "b", CATS)) == "Technology"

    def test_pick_without_categories_is_none(self):
        assert asyncio.run(pick_category(object(), "T", "b", [])) is None

    def test_create_draft_writes_category(self, tmp_path):
        path = create_draft(tmp_path, "Title\n\nBody", "req", "Life")
        assert "- Life" in path.read_text()
        assert "TBD" not in path.read_text().split("categories:")[1].split("\n")[1]


class TestWriteDraft:
    def _engine(self, available=True):
        from hugin.engines import Engine

        return Engine("sys", "https://x/v1", "m", 30, "key" if available else None)

    def test_system_llm_writes_with_a_patient_timeout(self, monkeypatch):
        calls = {}

        async def fake_llm(engine, prompt, system=None, task=None):
            calls.update(engine=engine, prompt=prompt, system=system)
            return " the text "

        monkeypatch.setattr(drafting, "call_llm", fake_llm)
        assert asyncio.run(write_draft("the message", self._engine())) == "the text"
        assert calls["prompt"] == "the message"
        assert "writing samples and author profile you are given" in calls["system"]
        assert calls["engine"].timeout >= 300  # long-form writing outlasts chat timeouts

    def test_no_usable_system_llm(self):
        for engine in (None, self._engine(available=False)):
            with pytest.raises(DraftError, match="No usable system LLM"):
                asyncio.run(write_draft("m", engine))

    def test_llm_failure_and_empty_answer(self, monkeypatch):
        async def down(engine, prompt, system=None, task=None):
            raise httpx.ConnectError("llm down")

        async def empty(engine, prompt, system=None, task=None):
            return "  "

        monkeypatch.setattr(drafting, "call_llm", down)
        with pytest.raises(DraftError, match="sys failed: llm down"):
            asyncio.run(write_draft("m", self._engine()))
        monkeypatch.setattr(drafting, "call_llm", empty)
        with pytest.raises(DraftError, match="returned nothing"):
            asyncio.run(write_draft("m", self._engine()))


def test_create_draft_stores_prompt(tmp_path):
    import frontmatter

    path = create_draft(tmp_path, "Title\n\nBody", "write about\ncats")
    assert frontmatter.load(str(path)).metadata["prompt"] == "write about\ncats"


class TestRefactor:
    def _posts(self, tmp_path, n=9):
        return [make_post(tmp_path, f"{c}.md", d) for c, d in zip("abcdefghi", range(1, n + 1))]

    def _abs(self, tmp_path, *names):
        return [str((tmp_path / f"{n}.md").resolve()) for n in names]

    def test_mix_is_2_recent_2_prompt_2_original_without_overlap(self, tmp_path):
        posts = self._posts(tmp_path)
        original = posts[4]  # e
        got = drafting.select_refactor_samples(
            posts, original,
            ranked_prompt=self._abs(tmp_path, "h", "a", "g", "i"),
            ranked_original=self._abs(tmp_path, "e", "g", "f", "d", "c"),
        )
        # recent: a, b; prompt: h, g (a is already taken); original: f, d (e is the original, g taken)
        assert [p.filename for p in got] == ["a.md", "b.md", "h.md", "g.md", "f.md", "d.md"]

    def test_original_is_never_a_sample_and_rankings_are_optional(self, tmp_path):
        posts = self._posts(tmp_path)
        got = drafting.select_refactor_samples(posts, posts[0])
        assert len(got) == 6 and posts[0] not in got
        assert len({p.path for p in got}) == 6

    def test_has_enough_samples_excludes_original(self, tmp_path):
        posts = self._posts(tmp_path, 7)
        assert has_enough_samples(posts, posts[0])
        assert not has_enough_samples(posts[:6], posts[0])

    def test_message_carries_the_original_block(self, tmp_path):
        posts = self._posts(tmp_path, 3)
        msg = build_message(posts[1:], "tighter", original=posts[0])
        assert "<original>\n# a.md" in msg and "REFACTOR, not a new post and not a follow-up" in msg and "REPLACE the original" in msg
        assert msg.endswith("tighter")
        assert "about 1 words" in msg and "a reference, not a target" in msg  # length is a guide
        assert "<original>" not in build_message(posts, "x")

    def test_create_draft_links_back_to_original(self, tmp_path):
        path = create_draft(tmp_path, "Better\n\nBody.", "tighter", refactor_of="old.md")
        assert "refactor_of: old.md" in path.read_text()
        assert "refactor_of" not in create_draft(tmp_path, "Other\n\nBody.", "x").read_text()


class TestInheritedFields:
    def _post(self, tmp_path, **meta):
        p = make_post(tmp_path, "o.md", 1)
        p.metadata.update(meta)
        return p

    def test_takes_category_thumbnail_and_translation_key(self, tmp_path):
        p = self._post(tmp_path, categories=["journaling"], thumbnail="/images/a.avif",
                       translationKey="my-first-pen")
        assert drafting.inherited_fields(p) == {
            "category": "journaling", "thumbnail": "/images/a.avif",
            "translation_key": "my-first-pen", "cover": {"thumbnail": "/images/a.avif"},
        }

    def test_placeholders_and_missing_are_none(self, tmp_path):
        none = {"category": None, "thumbnail": None, "translation_key": None, "cover": None}
        tbd = self._post(tmp_path, categories=["TBD"], thumbnail="TBD", translationKey="TBD")
        assert drafting.inherited_fields(tbd) == none
        assert drafting.inherited_fields(self._post(tmp_path)) == none

    def test_a_cover_in_another_field_replaces_the_thumbnail_placeholder(self, tmp_path):
        p = self._post(tmp_path, image="/wp-content/uploads/a.avif")
        inherited = drafting.inherited_fields(p)
        assert inherited["cover"] == {"image": "/wp-content/uploads/a.avif"}
        path = create_draft(tmp_path, "T\n\nB.", "r", cover=inherited["cover"])
        meta = list(frontmatter.load(str(path)).metadata)
        assert "thumbnail" not in meta
        assert meta.index("image") == meta.index("date") + 1

    def test_the_placeholder_goes_in_the_blogs_featured_field(self, tmp_path):
        path = create_draft(tmp_path, "T\n\nB.", "r", featured_field="image")
        meta = frontmatter.load(str(path)).metadata
        assert meta["image"] == "TBD" and "thumbnail" not in meta
        assert list(meta).index("image") == list(meta).index("date") + 1

    def test_featured_field_for_a_blog(self, tmp_path):
        from types import SimpleNamespace

        from hugin import featured
        from hugin.project import ImagesSettings, ProjectConfig, save_project

        posts = [SimpleNamespace(metadata={"image": "/a.avif", "thumbnail": "TBD"})]
        assert featured.field_for(tmp_path, posts) == "image"
        assert featured.field_for(tmp_path, []) == "thumbnail"
        config = ProjectConfig()
        config.images = ImagesSettings("static/images", "/images", "", featured="cover")
        save_project(tmp_path, config)
        assert featured.field_for(tmp_path, posts) == "cover"

    def test_create_draft_uses_thumbnail(self, tmp_path):
        path = create_draft(tmp_path, "T\n\nB.", "r", "journaling", thumbnail="/images/a.avif",
                            translation_key="my-first-pen")
        text = path.read_text()
        assert "thumbnail: /images/a.avif" in text and "translationKey: my-first-pen" in text and "- journaling" in text


def test_write_draft_strips_reasoning(monkeypatch):
    import asyncio

    import hugin.llm as llm
    from hugin.engines import Engine

    async def fake_call_llm(engine, prompt, system=None, task=None):
        return llm.strip_reasoning("<|channel>thought\nnotes\n<channel|>Real Title\nBody")

    monkeypatch.setattr(drafting, "call_llm", fake_call_llm)
    engine = Engine("t", "http://x/v1", "m", 5, "key")
    text = asyncio.run(drafting.write_draft("msg", engine))
    assert text == "Real Title\nBody"
    assert drafting.parse_answer(text, "req") == ("Real Title", "Body")


def test_build_message_gives_the_length_as_a_guide_for_new_posts(tmp_path):
    p = make_post(tmp_path, "a.md", 1)
    message = build_message([p], "req", words=800)
    assert "Length: about 800 words, as a guide only." in message
    assert "stop when it is covered" in message
    assert "as a guide only" not in build_message([p], "req")


def test_a_refactor_has_no_minimum_length(tmp_path):
    p = make_post(tmp_path, "a.md", 1)
    message = build_message([], "req", p)
    assert "Length is not a goal" in message and "must have at least" not in message


class TestAuthorFilter:
    def _by_author(self, tmp_path):
        posts = []
        for i in range(8):
            post = make_post(tmp_path, f"a{i}.md", i + 1)
            post.metadata["author"] = "Ana Lima"
            posts.append(post)
        for i in range(8):
            post = make_post(tmp_path, f"b{i}.md", i + 1)
            post.metadata["author"] = "Prof. Silva"
            posts.append(post)
        return posts

    def test_samples_come_only_from_the_author(self, tmp_path):
        posts = self._by_author(tmp_path)
        picked = select_samples(posts, None, author="Ana Lima")
        assert picked and all(p.filename.startswith("a") for p in picked)

    def test_enough_samples_counts_only_the_author(self, tmp_path):
        posts = self._by_author(tmp_path)
        assert has_enough_samples(posts, author="Ana Lima")
        assert not has_enough_samples(posts[:8] + posts[8:12], author="Prof. Silva")

    def test_post_without_author_is_not_a_sample_of_any_author(self, tmp_path):
        posts = self._by_author(tmp_path)
        posts.append(make_post(tmp_path, "orphan.md", 1))
        assert all(p.filename != "orphan.md" for p in select_samples(posts, None, author="Ana Lima"))

    def test_no_author_keeps_every_post(self, tmp_path):
        posts = self._by_author(tmp_path)
        assert {p.filename[0] for p in select_samples(posts, None)} == {"a", "b"}

    def test_refactor_samples_follow_the_chosen_author(self, tmp_path):
        posts = self._by_author(tmp_path)
        original = posts[0]  # by Ana
        picked = drafting.select_refactor_samples(posts, original, author="Prof. Silva")
        assert picked and all(p.filename.startswith("b") for p in picked)

    def test_create_draft_records_the_author(self, tmp_path):
        import frontmatter

        path = create_draft(tmp_path, "Title\n\nBody", "req", author="Ana Lima")
        assert frontmatter.load(str(path)).metadata["author"] == "Ana Lima"


def test_profile_is_sent_and_works_without_samples():
    message = build_message([], "Write about cats", profile="Warm and informal.")
    assert "Here are" not in message
    assert "Author profile" in message and "Warm and informal." in message
    assert "Write about cats" in message


def test_profile_is_sent_after_samples(tmp_path):
    p = make_post(tmp_path, "a.md", 1)
    message = build_message([p], "req", profile="Formal.")
    assert message.index("Here are 1 of my blog posts") < message.index("Formal.")


def test_samples_match_a_post_listed_under_authors(tmp_path):
    posts = []
    for i in range(8):
        post = make_post(tmp_path, f"m{i}.md", i + 1)
        post.metadata["authors"] = ["mariana"]
        posts.append(post)
    assert has_enough_samples(posts, author="mariana")
    assert select_samples(posts, None, author="mariana")
    assert select_samples(posts, None, author="fabior") == []
