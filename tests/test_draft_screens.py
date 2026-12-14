import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from textual.app import App

from hugin import drafting
import hugin.tui.draft_screens as ed
from hugin.engines import Engine
from hugin.scanner import Post

ENGINE = Engine("t", "http://localhost/v1", "m", 30, None)


def _posts(tmp_path):
    out = []
    for i in range(7):
        path = tmp_path / f"p{i}.md"
        path.write_text("body")
        out.append(Post(path, {"title": f"P{i}"}, "body", False,
                        date=datetime.now() - timedelta(days=i + 1), mtime=path.stat().st_mtime))
    return out


def _run(screen_factory, keys_fn):
    result = {}

    async def go():
        app = App()
        async with app.run_test() as pilot:
            app.push_screen(screen_factory(), lambda r: result.setdefault("v", r))
            await pilot.pause()
            await keys_fn(app, pilot)
            await pilot.pause(0.3)

    asyncio.run(go())
    return result.get("v", "unset")


def test_prompt_screen_submits_text(monkeypatch):
    async def keys(app, pilot):
        await pilot.press(*"hello", "ctrl+s")

    # No posts, so the profile is the only source of voice
    def profile_only():
        return ed.DraftPromptScreen([], None, None, authors=["Ana"], profiles={"Ana": "Warm."})
    assert _run(profile_only, keys) == "hello"


def test_prompt_screen_rejects_empty_and_cancels():
    async def keys(app, pilot):
        await pilot.press("ctrl+s")
        assert isinstance(app.screen, ed.DraftPromptScreen)
        await pilot.press("escape")

    assert _run(ed.DraftPromptScreen, keys) is None


def test_wait_screen_creates_draft(tmp_path, monkeypatch):
    seen = {}

    async def fake_ask(engine, message, system=None, task=None):
        seen.update(message=message)
        return "Cat Title\n\nCat body."

    monkeypatch.setattr(drafting, "call_llm", fake_ask)

    async def keys(app, pilot):
        await pilot.pause(0.3)

    path = _run(lambda: ed.DraftWaitScreen("write cats", _posts(tmp_path), tmp_path, ENGINE), keys)
    assert path.name == "cat-title.md"
    assert "Cat body." in path.read_text()
    assert seen["message"].count("<post>") == 7
    assert seen["message"].endswith("write cats")


def test_wait_screen_error_returns_none(tmp_path, monkeypatch):
    async def down(engine, prompt, system=None, task=None):
        raise httpx.ConnectError("llm down")

    monkeypatch.setattr(drafting, "call_llm", down)

    async def keys(app, pilot):
        await pilot.pause(0.3)

    path = _run(lambda: ed.DraftWaitScreen("write about cats", _posts(tmp_path), tmp_path, ENGINE), keys)
    # The failure still leaves an empty draft that holds the prompt
    assert path.name == "write-about-cats.md"
    import frontmatter

    draft = frontmatter.load(str(path))
    assert draft.content == ""
    assert draft.metadata["prompt"] == "write about cats"
    assert draft.metadata["draft"] is True
    assert len(list(tmp_path.glob("*.md"))) == 8


def test_h_key_creates_draft_in_main_screen(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from textual.widgets import DataTable

    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    async def fake_ask(engine, message, system=None, task=None):
        return "From LLM\n\nText."

    monkeypatch.setattr(drafting, "call_llm", fake_ask)

    posts = _posts(tmp_path)
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []

    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()), site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("h")
            await pilot.pause()
            assert isinstance(app.screen, ed.DraftPromptScreen)
            await pilot.press(*"cats", "ctrl+s")
            await pilot.pause(0.5)
            assert isinstance(app.screen, HuginScreen)
            assert (tmp_path / "from-llm.md").exists()
            assert app.screen.query_one("#post-table", DataTable).row_count == 8

    asyncio.run(go())


def test_h_key_warns_without_enough_posts(tmp_path):
    from unittest.mock import MagicMock

    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    posts = _posts(tmp_path)[:6]
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    notes = []

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

        def notify(self, message, **kw):
            notes.append(message)

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("h")
            await pilot.pause()
            assert isinstance(app.screen, HuginScreen)

    asyncio.run(go())
    assert any("Not enough published posts" in n for n in notes)


def test_wait_screen_assigns_category_from_system_llm(tmp_path, monkeypatch):

    (tmp_path / ".pages.yml").write_text(
        "content:\n  - name: post\n    fields:\n      - name: categories\n"
        "        type: select\n        options:\n          values:\n            - label: Life Stuff\n              value: life\n"
    )

    async def fake_llm(engine, prompt, system=None, task=None):
        return "life" if "Pick the single best" in prompt else "Title\n\nBody"

    monkeypatch.setattr(drafting, "call_llm", fake_llm)

    async def keys(app, pilot):
        await pilot.pause(0.3)

    path = _run(lambda: ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, ENGINE), keys)
    text = path.read_text()
    assert "- life" in text and "TBD" not in text.split("description")[0].split("categories:")[1]


def test_wait_screen_uses_semantic_ranking(tmp_path, monkeypatch):
    seen = {}

    class FakeIndex:
        def rank_by_text(self, text):
            seen["query"] = text
            return [str((tmp_path / "p5.md").resolve())]

    async def fake_ask(engine, message, system=None, task=None):
        seen["message"] = message
        return "T\n\nB"

    monkeypatch.setattr(drafting, "call_llm", fake_ask)
    posts = _posts(tmp_path)  # p0..p5, p0 newest; p5 oldest and smallest tie

    async def keys(app, pilot):
        await pilot.pause(0.3)

    _run(lambda: ed.DraftWaitScreen("about cats", posts, tmp_path, ENGINE, FakeIndex()), keys)
    assert seen["query"] == "about cats"
    assert seen["message"].count("<post>") == 7


def test_wait_screen_survives_index_failure(tmp_path, monkeypatch):
    class BrokenIndex:
        def rank_by_text(self, text):
            raise RuntimeError("model missing")

    async def fake_ask(engine, message, system=None, task=None):
        return "T\n\nB"

    monkeypatch.setattr(drafting, "call_llm", fake_ask)

    async def keys(app, pilot):
        await pilot.pause(0.3)

    path = _run(lambda: ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, ENGINE, BrokenIndex()), keys)
    assert path is not None and path.name == "t.md"


def test_prompt_screen_lists_sample_titles_and_updates_similar(tmp_path, monkeypatch):
    monkeypatch.setattr(drafting, "N_SIMILAR", 3)
    monkeypatch.setattr(drafting, "N_RANDOM", 1)
    posts = _posts(tmp_path)  # P0 newest ... P5 oldest
    odd = Post(tmp_path / "odd.md", {"title": "Odd [markup] title"}, "x", False,
               date=datetime.now() - timedelta(days=99))
    odd.path.write_text("x")
    posts.append(odd)
    monkeypatch.setattr(ed, "draw_random", lambda rest: posts[5])  # P5 is the random pick
    monkeypatch.setattr(ed, "N_RANDOM", 1)

    class FakeIndex:
        def rank_by_text(self, text):
            return [str(p.path.resolve()) for p in (odd, posts[5], posts[4], posts[3])]

    class Fast(ed.DraftPromptScreen):
        DEBOUNCE_SECONDS = 0.05

    async def go():
        app = App()
        async with app.run_test() as pilot:
            screen = Fast(posts, FakeIndex())
            app.push_screen(screen)
            await pilot.pause()
            shown = str(screen.query_one("#draft-samples").render())
            assert shown.count("latest") == 3 and "P0" in shown
            assert "picked when you send" in shown
            assert shown.count("random") == 1 and "P5" in shown
            assert screen.random_pick is posts[5]
            await pilot.press(*"cats")
            await pilot.pause(0.4)
            shown = str(screen.query_one("#draft-samples").render())
            # odd + P4 + P3 (P5 is the pinned random, so it is skipped in the ranking)
            assert shown.count("similar") == 3
            assert "Odd [markup] title" in shown and "P4" in shown and "P3" in shown
            assert "picked when you send" not in shown

    asyncio.run(go())


def test_wait_screen_notifies_who_wrote_the_draft(tmp_path, monkeypatch):
    async def fake_llm(engine, prompt, system=None, task=None):
        return "Direct Title\n\nDirect body" if "Pick the single best" not in prompt else "x"

    monkeypatch.setattr(drafting, "call_llm", fake_llm)
    notes = []
    engine = Engine("sys", "https://x/v1", "big-model", 30, "key")
    result = {}

    async def go():
        class Host(App):
            def notify(self, message, **kw):
                notes.append(message)

        app = Host()
        async with app.run_test() as pilot:
            app.push_screen(
                ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, engine),
                lambda r: result.setdefault("v", r),
            )
            await pilot.pause(0.5)

    asyncio.run(go())
    assert result["v"].name == "direct-title.md"
    assert "Written by sys / big-model" in notes


def test_wait_screen_without_engine_fails_cleanly(tmp_path):
    async def keys(app, pilot):
        await pilot.pause(0.3)

    path = _run(lambda: ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, None), keys)
    assert path.read_text().count("prompt: q") == 1  # failure kept the prompt in an empty draft


def test_prompt_screen_without_random_sample(tmp_path):
    posts = _posts(tmp_path)

    async def go():
        app = App()
        async with app.run_test() as pilot:
            screen = ed.DraftPromptScreen(posts, None)
            app.push_screen(screen)
            await pilot.pause()
            shown = str(screen.query_one("#draft-samples").render())
            assert "random" not in shown and screen.random_pick is None
            assert "4 closest to your prompt" in shown
            hint = str(screen.query_one("#draft-hint").render())
            assert "3 latest, 4 similar to your prompt)" in hint

    asyncio.run(go())


def test_R_key_refactors_post_and_goto_original(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from textual.widgets import Button, DataTable

    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    seen = {}

    async def fake_ask(engine, message, system=None, task=None):
        seen["message"] = message
        return "Rewritten\n\nNew text."

    monkeypatch.setattr(drafting, "call_llm", fake_ask)

    posts = _posts(tmp_path)
    posts[0].metadata.update(categories=["journaling"], thumbnail="/images/cover.avif", translationKey="p0-key")
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()), site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            screen = app.screen
            goto = screen.query_one("#btn-goto-original", Button)
            assert goto.has_class("hidden")  # p0 is not a refactor
            await pilot.press("R")
            await pilot.pause()
            assert isinstance(app.screen, ed.DraftPromptScreen)
            await pilot.press(*"tighter", "ctrl+s")
            await pilot.pause(0.5)
            assert isinstance(app.screen, HuginScreen)
            draft = (tmp_path / "rewritten.md").read_text()
            assert "refactor_of: p0.md" in draft and "prompt: tighter" in draft
            assert "thumbnail: /images/cover.avif" in draft and "- journaling" in draft
            assert "translationKey: p0-key" in draft
            assert seen["message"].count("<post>") == 6 and "<original>" in seen["message"]
            assert screen.query_one("#post-table", DataTable).row_count == 8
            assert screen.current_index == 0
            assert not goto.has_class("hidden")
            screen.action_goto_original()
            await pilot.pause()
            assert screen.posts[screen.current_index].filename == "p0.md"
            assert goto.has_class("hidden")

    asyncio.run(go())


def test_R_key_warns_without_enough_posts(tmp_path):
    from hugin.drafting import has_enough_samples

    posts = _posts(tmp_path)[:6]
    assert not has_enough_samples(posts, posts[0])


def test_copy_body_button_copies_markdown_without_frontmatter(tmp_path):
    from unittest.mock import MagicMock

    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    posts = _posts(tmp_path)
    posts[0].path.write_text("---\ntitle: P0\n---\n\nHello **body**.\n")
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    copied = []

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

        def copy_to_clipboard(self, text):
            copied.append(text)

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.click("#btn-copy-body")
            await pilot.pause()

    asyncio.run(go())
    assert copied == ["Hello **body**."]


def test_u_key_sends_similar_post_titles_to_the_llm(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import hugin.tui.review as review
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    prompts = []

    async def fake_llm(engine, prompt, **kw):
        prompts.append(prompt)
        return '["A brand new angle"]'

    monkeypatch.setattr(review, "call_llm", fake_llm)

    posts = _posts(tmp_path)
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index.find_similar.return_value = [{"title": "Litter box guide"}, {"title": "Cat food"}]
    index._cache = {}

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("u")
            await pilot.pause(0.5)

    asyncio.run(go())
    assert index.find_similar.call_args.kwargs["n"] == 5
    assert "- Litter box guide\n- Cat food" in prompts[0]


class TestFindAnchors:
    """The LLM picks anchors in the body, from each target's link keywords."""

    BODY = (
        "I bought a litter box last week. My cat loves the automatic "
        "feeder and the water fountain too.\n"
    )

    def _run(self, monkeypatch, candidates, llm, keywords):
        from types import SimpleNamespace

        import hugin.tui.review as review
        from hugin.config import LinksConfig
        from hugin.scanner import Post

        monkeypatch.setattr(review, "call_llm", llm)
        index = SimpleNamespace(link_keywords_for_path=lambda path: keywords.get(path, ""))
        fake = SimpleNamespace(
            engine=None, config=SimpleNamespace(links=LinksConfig()),
            index=index, _anchor_stats={},
        )
        post = Post(Path("x.md"), {"title": "X"}, self.BODY, False)
        result = asyncio.run(review.HuginScreen._find_anchors(fake, post, candidates, set()))
        return result, fake

    LITTER = {"title": "Litter", "url": "/litter-box/", "path": "/blog/litter.md"}
    FEEDER = {"title": "Feeder", "url": "/feeder/", "path": "/blog/feeder.md"}
    KEYWORDS = {"/blog/litter.md": "litter, cat toilets", "/blog/feeder.md": "automatic feeders, pets"}

    def test_llm_gets_the_keywords_not_the_title(self, monkeypatch):
        prompts = []

        async def llm(engine, prompt, **kw):
            prompts.append(prompt)
            return '[{"target_url": "/litter-box/", "anchor_text": "litter box"}]'

        result, fake = self._run(monkeypatch, [self.LITTER], llm, self.KEYWORDS)

        assert result == [{"anchor_text": "litter box", "target_url": "/litter-box/"}]
        assert "cat toilets" in prompts[0]
        assert "Litter" not in prompts[0]
        assert fake._anchor_stats["llm_asked"] == 1

    def test_candidate_without_keywords_is_not_sent(self, monkeypatch):
        prompts = []

        async def llm(engine, prompt, **kw):
            prompts.append(prompt)
            return '[{"target_url": "/feeder/", "anchor_text": "automatic feeder"}]'

        result, fake = self._run(
            monkeypatch, [self.LITTER, self.FEEDER], llm,
            {"/blog/feeder.md": "automatic feeders, pets"},
        )

        assert [r["target_url"] for r in result] == ["/feeder/"]
        assert '"/litter-box/"' not in prompts[0]
        assert fake._anchor_stats["no_keywords"] == 1

    def test_no_keywords_at_all_makes_no_llm_call(self, monkeypatch):
        calls = []

        async def llm(engine, prompt, **kw):
            calls.append(prompt)
            return "[]"

        result, fake = self._run(monkeypatch, [self.LITTER], llm, {})

        assert result == []
        assert calls == []

    def test_near_miss_anchor_is_repaired_without_another_llm_call(self, monkeypatch):
        calls = []

        async def llm(engine, prompt, **kw):
            calls.append(prompt)
            return '[{"target_url": "/feeder/", "anchor_text": "Automatic Feeders"}]'

        result, fake = self._run(monkeypatch, [self.FEEDER], llm, self.KEYWORDS)

        assert result == [{"anchor_text": "automatic feeder", "target_url": "/feeder/"}]
        assert len(calls) == 1
        assert fake._anchor_stats["repaired"] == 1
        assert fake._anchor_stats["retries"] == 0

    def test_phrase_not_in_body_is_asked_again_with_the_keywords(self, monkeypatch):
        prompts = []

        async def llm(engine, prompt, **kw):
            prompts.append(prompt)
            if "does not appear verbatim" in prompt:
                return "water fountain"
            return '[{"target_url": "/feeder/", "anchor_text": "smart dispenser"}]'

        result, fake = self._run(monkeypatch, [self.FEEDER], llm, self.KEYWORDS)

        assert result == [{"anchor_text": "water fountain", "target_url": "/feeder/"}]
        assert "automatic feeders" in prompts[1]
        assert fake._anchor_stats["retries"] == 1

    def test_one_anchor_per_candidate(self, monkeypatch):
        async def llm(engine, prompt, **kw):
            return (
                '[{"target_url": "/feeder/", "anchor_text": "automatic feeder"},'
                ' {"target_url": "/feeder/", "anchor_text": "water fountain"}]'
            )

        result, _ = self._run(monkeypatch, [self.FEEDER], llm, self.KEYWORDS)

        assert result == [{"anchor_text": "automatic feeder", "target_url": "/feeder/"}]


def test_o_key_runs_the_outgoing_pipeline_and_logs_timings(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import hugin.log as log
    import hugin.tui.review as review
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    prompts = []

    async def fake_llm(engine, prompt, **kw):
        prompts.append(prompt)
        return "[]"

    monkeypatch.setattr(review, "call_llm", fake_llm)

    posts = _posts(tmp_path)
    posts[0].content = "word " * 700  # budget: 2 links
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index.find_similar.return_value = [
        {"title": f"T{i}", "url": f"/t{i}/", "path": f"/blog/t{i}.md", "score": 0.8 - i / 100} for i in range(6)
    ]
    index.find_by_shared_tags.return_value = []
    index._cache = {}

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("o")
            await pilot.pause(1.0)

    asyncio.run(go())
    # profile + anchors only: 6 candidates are few enough to skip the rerank
    assert len(prompts) == 2
    # budget 2 -> only 4 candidates reach the anchor step
    assert prompts[1].count('{"target_url": "/t') == 4
    text = log.LOG_PATH.read_text()
    assert "INFO outgoing p0.md" in text and "anchors" in text
    assert "NameError" not in text


def _count_outgoing_llm_calls(tmp_path, monkeypatch, rerank_min_posts):
    """LLM calls made by `o` for 7 posts and 14 candidates."""
    from unittest.mock import MagicMock

    import hugin.tui.review as review
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    prompts = []

    async def fake_llm(engine, prompt, **kw):
        prompts.append(prompt)
        return "[]"

    monkeypatch.setattr(review, "call_llm", fake_llm)

    posts = _posts(tmp_path)
    posts[0].content = "word " * 700
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index.find_similar.return_value = [
        {"title": f"T{i}", "url": f"/t{i}/", "path": f"/blog/t{i}.md", "score": 0.9 - i / 100} for i in range(14)
    ]
    index.find_by_shared_tags.return_value = []
    index._cache = {}

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(
                    LinksConfig(rerank_min_posts=rerank_min_posts),
                    EmbeddingsConfig(), FrontmatterConfig(),
                ),
                site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("o")
            await pilot.pause(1.0)

    asyncio.run(go())
    return prompts


def test_small_blog_skips_the_llm_rerank(tmp_path, monkeypatch):
    prompts = _count_outgoing_llm_calls(tmp_path, monkeypatch, rerank_min_posts=50)
    assert len(prompts) == 2  # profile + anchors


def test_big_blog_still_reranks(tmp_path, monkeypatch):
    prompts = _count_outgoing_llm_calls(tmp_path, monkeypatch, rerank_min_posts=5)
    assert len(prompts) == 3  # profile + rerank + anchors
    # the rerank judges candidates by their link keywords, not their titles
    assert '"keywords": "alpha, beta"' in prompts[1]
    assert '"title"' not in prompts[1]


def test_app_logs_error_notifications(tmp_path):
    from unittest.mock import MagicMock

    import hugin.log as log
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.app import HuginApp

    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index._cache = {}
    posts = _posts(tmp_path)
    app = HuginApp(
        posts=posts, all_posts=list(posts),
        engine=Engine("t", "http://localhost/v1", "m", 30, None),
        pool={}, state={}, directory=tmp_path,
        config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
        site=site, index=index,
    )

    async def go():
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            app.notify("Error: boom", severity="error")
            app.notify("just info")
            await pilot.pause()

    asyncio.run(go())
    text = log.LOG_PATH.read_text()
    assert "NOTIFICATION ERROR\nError: boom" in text
    assert "just info" not in text


def test_esc_cancels_a_running_outgoing_flow(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import hugin.tui.review as review
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import STATE_BROWSING, HuginScreen, LoadingScreen

    started = []
    finished = []

    async def slow_llm(engine, prompt, **kw):
        started.append(prompt)
        await asyncio.sleep(30)
        finished.append(prompt)
        return "x"

    monkeypatch.setattr(review, "call_llm", slow_llm)

    posts = _posts(tmp_path)
    posts[0].content = "word " * 700
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index._cache = {}
    seen = {}

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

    async def go():
        app = Host()
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("o")
            await pilot.pause(0.3)
            seen["during"] = isinstance(app.screen, LoadingScreen)
            await pilot.press("escape")
            await pilot.pause(0.3)
            seen["after"] = type(app.screen).__name__
            seen["state"] = app.screen._state

    asyncio.run(go())
    assert seen["during"] is True
    assert seen["after"] == "HuginScreen"
    assert seen["state"] == STATE_BROWSING
    assert len(started) == 1 and finished == []


def _review_session(tmp_path, monkeypatch):
    """A HuginScreen host whose `o` ends in the REVIEWING state."""
    from unittest.mock import MagicMock

    import hugin.tui.review as review
    from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
    from hugin.engines import Engine
    from hugin.tui.review import HuginScreen

    async def fake_llm(engine, prompt, **kw):
        if "Candidate posts" in prompt:
            return '[{"target_url": "/litter-box/", "anchor_text": "litter box"}]'
        return "[]"

    monkeypatch.setattr(review, "call_llm", fake_llm)

    posts = _posts(tmp_path)
    for p in posts:
        p.content = "I love my litter box. " + "word " * 700
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = "alpha, beta"
    index.find_similar.return_value = [{"title": "Litter", "url": "/litter-box/", "path": "/blog/litter.md", "score": 0.9}]
    index.find_by_shared_tags.return_value = []
    index._cache = {}

    class Host(App):
        def on_mount(self):
            self.push_screen(HuginScreen(
                posts=posts, all_posts=list(posts),
                engine=Engine("t", "http://localhost/v1", "m", 30, None),
                pool={}, state={}, directory=tmp_path,
                config=HuginConfig(LinksConfig(), EmbeddingsConfig(), FrontmatterConfig()),
                site=site, index=index,
            ))

    return Host()


def _current_after(tmp_path, monkeypatch, keys):
    from hugin.tui.review import STATE_REVIEWING

    out = {}

    async def go():
        app = _review_session(tmp_path, monkeypatch)
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            await pilot.press("o")
            await pilot.pause(0.8)
            out["reviewing"] = app.screen._state == STATE_REVIEWING
            await pilot.press(*keys)
            await pilot.pause(0.3)
            out["index"] = app.screen.current_index
            out["state"] = app.screen._state

    asyncio.run(go())
    return out


def test_navigating_away_from_open_suggestions_follows_the_cursor(tmp_path, monkeypatch):
    out = _current_after(tmp_path, monkeypatch, ["down", "down"])
    assert out["reviewing"] is True
    assert out["index"] == 2 and out["state"] == "browsing"


def test_esc_after_navigating_acts_on_the_post_under_the_cursor(tmp_path, monkeypatch):
    out = _current_after(tmp_path, monkeypatch, ["down", "escape"])
    assert out["index"] == 1 and out["state"] == "browsing"


def test_wait_screen_shows_the_cancel_hint_and_esc_cancels(tmp_path, monkeypatch):
    finished = []

    async def slow_ask(engine, message, system=None, task=None):
        await asyncio.sleep(30)
        finished.append(True)
        return "T\n\nB"

    monkeypatch.setattr(drafting, "call_llm", slow_ask)
    hints = []

    async def keys(app, pilot):
        await pilot.pause(0.3)
        hints.append(str(app.screen.query_one("#draft-wait-hint").render()))
        await pilot.press("escape")

    result = _run(lambda: ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, ENGINE), keys)
    assert result is None
    assert hints == ["Esc to cancel"]
    assert finished == []
    assert len(list(tmp_path.glob("*.md"))) == 7  # no draft was written


def test_wait_screen_cancel_hint_is_visible_inside_the_modal(tmp_path, monkeypatch):
    async def slow_ask(engine, message, system=None, task=None):
        await asyncio.sleep(30)
        return "T\n\nB"

    monkeypatch.setattr(drafting, "call_llm", slow_ask)
    geometry = []

    async def keys(app, pilot):
        await pilot.pause(0.3)
        modal = app.screen.query_one("#draft-wait-modal").region
        hint = app.screen.query_one("#draft-wait-hint").region
        geometry.append((modal, hint))
        await pilot.press("escape")

    _run(lambda: ed.DraftWaitScreen("q", _posts(tmp_path), tmp_path, ENGINE), keys)
    modal, hint = geometry[0]
    assert hint.height > 0
    assert modal.contains_region(hint)


def test_length_field_defaults_to_800_for_new_posts_and_is_clamped(tmp_path):
    from textual.widgets import Input

    async def go():
        app = App()
        results = {}
        async with app.run_test(size=(120, 60)) as pilot:
            screen = ed.DraftPromptScreen([], None, None)
            app.push_screen(screen)
            await pilot.pause()
            field = screen.query_one("#draft-words", Input)
            results["default"] = field.value
            field.value = "99999"
            results["clamped"] = screen._read_target_words()
            field.value = "soon"
            results["fallback"] = screen._read_target_words()
        return results

    results = asyncio.run(go())
    assert results == {"default": "800", "clamped": 5000, "fallback": 800}


def test_refactor_form_has_no_length_field(tmp_path):
    from textual.widgets import Input

    posts = _posts(tmp_path)

    async def go():
        app = App()
        async with app.run_test(size=(120, 60)) as pilot:
            app.push_screen(ed.DraftPromptScreen(posts, None, None, posts[0]))
            await pilot.pause()
            assert not app.screen.query("#draft-words")
            assert app.screen.query(Input) is not None

    asyncio.run(go())


def _authored(tmp_path, author, count):
    posts = []
    for i in range(count):
        path = tmp_path / f"{author[:2]}{i}.md"
        path.write_text("body")
        posts.append(Post(path, {"title": f"{author} {i}", "author": author}, "body", False,
                          date=datetime.now() - timedelta(days=i + 1), mtime=path.stat().st_mtime))
    return posts


def test_prompt_screen_blocks_send_without_samples_or_profile(tmp_path):
    posts = _authored(tmp_path, "Ana", 3)

    async def keys(app, pilot):
        await pilot.press(*"hello", "ctrl+s")
        assert isinstance(app.screen, ed.DraftPromptScreen)
        await pilot.press("escape")

    def factory():
        return ed.DraftPromptScreen(posts, None, None, authors=["Ana"], profiles={})
    assert _run(factory, keys) is None


def test_prompt_screen_sends_profile_when_samples_are_short(tmp_path):
    posts = _authored(tmp_path, "Ana", 3)

    async def keys(app, pilot):
        await pilot.press(*"hello", "ctrl+s")

    def factory():
        return ed.DraftPromptScreen(
        posts, None, None, authors=["Ana"], profiles={"Ana": "Warm."}
    )
    screen_holder = {}

    def make():
        screen_holder["screen"] = factory()
        return screen_holder["screen"]

    assert _run(make, keys) == "hello"
    assert screen_holder["screen"].profile == "Warm."


def test_prompt_screen_blocks_send_when_profile_is_unchecked(tmp_path):
    from textual.widgets import Checkbox

    posts = _authored(tmp_path, "Ana", 3)

    async def keys(app, pilot):
        app.screen.query_one("#draft-profile", Checkbox).value = False
        await pilot.press(*"hello", "ctrl+s")
        assert isinstance(app.screen, ed.DraftPromptScreen)
        await pilot.press("escape")

    def factory():
        return ed.DraftPromptScreen(
        posts, None, None, authors=["Ana"], profiles={"Ana": "Warm."}
    )
    assert _run(factory, keys) is None


def test_new_draft_box_shows_the_closest_existing_posts(tmp_path):
    posts = _posts(tmp_path)
    posts[2].metadata["draft"] = True

    class FakeIndex:
        def rank_by_text(self, text):
            return [str(p.path.resolve()) for p in (posts[2], posts[5], posts[4], posts[3])]

    class Fast(ed.DraftPromptScreen):
        DEBOUNCE_SECONDS = 0.05

    async def go():
        app = App()
        async with app.run_test() as pilot:
            screen = Fast(posts, FakeIndex())
            app.push_screen(screen)
            await pilot.pause()
            assert "as you type" in str(screen.query_one("#draft-existing").render())
            await pilot.press(*"cats")
            await pilot.pause(0.4)
            shown = str(screen.query_one("#draft-existing").render())
            # Drafts count: the topic may be on its way already
            assert "P2 (draft)" in shown and "P5" in shown and "P4" in shown
            assert "P3" not in shown

    asyncio.run(go())
