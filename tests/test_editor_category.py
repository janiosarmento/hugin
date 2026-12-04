"""The editor picks the post's category from the site's category list."""

import asyncio

import frontmatter
from textual.app import App
from textual.widgets import Select

from hugin.scanner import load_posts
from hugin.tui.editor import EditorScreen

CATEGORIES = ["News", "Reviews", "Guides"]


def _post(tmp_path, category_lines: str = ""):
    text = f'---\ntitle: "Cats"\nslug: cats\n{category_lines}date: 2024-01-02\n---\n\nBody.\n'
    (tmp_path / "cats.md").write_text(text, encoding="utf-8")
    return load_posts(tmp_path, [])[0]


def _run(post, categories=CATEGORIES, action=lambda screen: None, save=False):
    result = {}

    async def go():
        app = App()
        async with app.run_test(size=(120, 50)) as pilot:
            screen = EditorScreen(post, categories=categories)
            app.push_screen(screen)
            await pilot.pause()
            result["screen"] = screen
            result["dirty_before"] = screen._is_dirty()
            action(screen)
            await pilot.pause()
            result["dirty_after"] = screen._is_dirty()
            if save:
                screen.action_save()
                await pilot.pause()

    asyncio.run(go())
    return result


def _meta(post):
    return frontmatter.loads(post.path.read_text(encoding="utf-8")).metadata


def _pick(value):
    def action(screen):
        screen.query_one("#field-category", Select).value = value
    return action


def test_no_picker_without_a_category_list(tmp_path):
    result = _run(_post(tmp_path, "categories:\n- News\n"), categories=[])
    assert result["screen"]._category_select is None


def test_picker_shows_the_current_category(tmp_path):
    result = _run(_post(tmp_path, "categories:\n- Reviews\n"))
    assert result["screen"]._category_select.value == "Reviews"
    assert result["dirty_before"] is False


def test_unknown_category_stays_selectable(tmp_path):
    result = _run(_post(tmp_path, "categories:\n- TBD\n"))
    assert result["screen"]._category_select.value == "TBD"
    assert result["dirty_before"] is False


def test_picking_a_category_marks_dirty_and_saves_a_list(tmp_path):
    post = _post(tmp_path, "categories:\n- TBD\n")
    result = _run(post, action=_pick("Guides"), save=True)
    assert result["dirty_after"] is True
    assert _meta(post)["categories"] == ["Guides"]


def test_post_without_category_gets_one(tmp_path):
    post = _post(tmp_path)
    _run(post, action=_pick("News"), save=True)
    assert _meta(post)["categories"] == ["News"]


def test_singular_string_key_keeps_its_shape(tmp_path):
    post = _post(tmp_path, "category: News\n")
    _run(post, action=_pick("Reviews"), save=True)
    meta = _meta(post)
    assert meta["category"] == "Reviews" and "categories" not in meta


def test_untouched_multi_category_list_survives_a_save(tmp_path):
    post = _post(tmp_path, "categories:\n- News\n- Guides\n")
    _run(post, save=True)
    assert _meta(post)["categories"] == ["News", "Guides"]


def test_clearing_the_picker_removes_the_field(tmp_path):
    post = _post(tmp_path, "categories:\n- News\n")
    _run(post, action=_pick(Select.NULL), save=True)
    assert "categories" not in _meta(post)
