"""The editor shows translationKey on multilingual sites, under any spelling of the name."""

import asyncio

import frontmatter
from textual.app import App

from hugin.scanner import load_posts
from hugin.tui.editor import EditorScreen


def _post(tmp_path, key_line: str = ""):
    text = f'---\ntitle: "Cats"\nslug: cats\n{key_line}date: 2024-01-02\n---\n\nBody.\n'
    (tmp_path / "cats.md").write_text(text, encoding="utf-8")
    return load_posts(tmp_path, [])[0]


def _run(post, translation_key, action=lambda screen: None):
    result = {}

    async def go():
        app = App()
        async with app.run_test(size=(120, 50)) as pilot:
            screen = EditorScreen(post, translation_key=translation_key)
            app.push_screen(screen)
            await pilot.pause()
            result["screen"] = screen
            result["dirty"] = screen._is_dirty()
            action(screen)
            await pilot.pause()

    asyncio.run(go())
    return result


def test_field_shows_on_a_multilingual_site(tmp_path):
    result = _run(_post(tmp_path, "translationKey: kitties\n"), translation_key=True)
    assert result["screen"]._field_inputs["translationKey"].value == "kitties"
    assert result["dirty"] is False


def test_field_is_hidden_on_a_single_language_site(tmp_path):
    post = _post(tmp_path, "translationKey: kitties\n")
    result = _run(post, translation_key=False, action=lambda s: s.action_save())
    assert "translationKey" not in result["screen"]._field_inputs
    assert frontmatter.load(post.path).metadata["translationKey"] == "kitties"  # kept on save


def test_other_spelling_is_shown_and_saved_under_the_field_name(tmp_path):
    post = _post(tmp_path, "TranslationKey: kitties\n")

    def edit(screen):
        screen._field_inputs["translationKey"].value = "cats-key"
        screen.action_save()

    result = _run(post, translation_key=True, action=edit)
    assert result["dirty"] is False
    metadata = frontmatter.load(post.path).metadata
    assert metadata["translationKey"] == "cats-key"
    assert "TranslationKey" not in metadata
