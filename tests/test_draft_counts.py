"""The post list shows how many posts are drafts and how many are published."""

import asyncio
from datetime import datetime, timedelta
from unittest.mock import MagicMock

from textual.app import App
from textual.widgets import Static

from hugin.config import EmbeddingsConfig, FrontmatterConfig, HuginConfig, LinksConfig
from hugin.engines import Engine
from hugin.scanner import Post
from hugin.tui.review import HuginScreen


def _host(tmp_path):
    posts = []
    for i in range(7):
        path = tmp_path / f"p{i}.md"
        path.write_text("body")
        posts.append(Post(
            path,
            {"title": f"Post {i}", "draft": i in (0, 2)},
            "body",
            False,
            date=datetime.now() - timedelta(days=i + 1),
            mtime=path.stat().st_mtime,
        ))
    site = MagicMock()
    site.post_url.return_value = "/x"
    site.warnings = []
    index = MagicMock()
    index.has_no_outgoing.return_value = False
    index.get_post_url.return_value = "/x"
    index.get_link_keywords.return_value = ""
    index.link_keywords_for_path.return_value = ""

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


def _counts(screen):
    return str(screen.query_one("#draft-counts", Static).render())


def test_draft_counts_show_totals(tmp_path):
    async def go():
        app = _host(tmp_path)
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            assert _counts(app.screen) == "Drafts: 2 · Published: 5"

    asyncio.run(go())


def test_draft_counts_stay_on_totals_during_search(tmp_path):
    async def go():
        app = _host(tmp_path)
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            screen = app.screen
            await pilot.press("slash", *"post 4")
            await pilot.pause()
            assert len(screen.posts) == 1
            assert _counts(screen) == "Drafts: 2 · Published: 5"

    asyncio.run(go())


def test_external_draft_toggle_updates_counts(tmp_path):
    async def go():
        app = _host(tmp_path)
        async with app.run_test(size=(140, 50)) as pilot:
            await pilot.pause()
            screen = app.screen
            # An editor outside the TUI flips post 0 from draft to published
            post = screen.posts[0]
            post.path.write_text("---\ntitle: Post 0\ndraft: false\n---\nbody")
            screen._reload_post(post, 0)
            assert _counts(screen) == "Drafts: 1 · Published: 6"

    asyncio.run(go())
