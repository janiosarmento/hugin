"""Tests for saving the [tasks] table and the TUI screen that edits it."""

import asyncio
import os
import tomllib

from textual.app import App

import hugin.engines as engines_mod
from hugin.engines import Engine, raw_task_map, save_task_map, task_map
from hugin.tui.engine_picker import EnginePickerScreen
from hugin.tui.task_engines import TaskEnginesScreen

ENGINES = (
    '# my engines\n[main]\nurl = "https://main.example/v1"\nmodel = "big"\n\n'
    '[fast]\nurl = "http://localhost:1/v1"\nmodel = "small"\n'
)
MAIN = Engine("main", "https://main.example/v1", "big", 30, "sk")
FAST = Engine("fast", "http://localhost:1/v1", "small", 30, None)
KEYLESS = Engine("keyless", "https://keyless.example/v1", "x", 30, None)


def _write(text: str) -> None:
    path = engines_mod.ENGINES_FILE
    path.write_text(text, encoding="utf-8")
    stamp = (path.stat().st_mtime_ns // 10**9 + len(text) + 7) * 10**9
    os.utime(path, ns=(stamp, stamp))


def _text() -> str:
    return engines_mod.ENGINES_FILE.read_text(encoding="utf-8")


class TestSaveTaskMap:
    def test_appends_a_table_in_task_order(self):
        _write(ENGINES)
        save_task_map({"summary": "fast", "tags": "fast"})
        assert _text() == ENGINES + '\n[tasks]\ntags = "fast"\nsummary = "fast"\n'
        assert task_map() == {"tags": "fast", "summary": "fast"}

    def test_replaces_the_table_in_place_and_keeps_the_next_tables_comment(self):
        _write(ENGINES + '\n[tasks]\ntags = "fast"\n\n# the old one\n[old]\nurl = "http://o/v1"\nmodel = "o"\n')
        save_task_map({"writer": "main"})
        assert _text() == (ENGINES + '\n[tasks]\nwriter = "main"\n\n# the old one\n'
                           '[old]\nurl = "http://o/v1"\nmodel = "o"\n')

    def test_empty_mapping_removes_the_table_and_its_comment(self):
        _write(ENGINES + '\n# routed tasks\n[tasks]\ntags = "fast"\n')
        save_task_map({})
        assert _text() == ENGINES
        assert task_map() == {}

    def test_engine_names_are_quoted_safely(self):
        _write(ENGINES)
        save_task_map({"tags": 'odd"name'})
        with open(engines_mod.ENGINES_FILE, "rb") as f:
            assert tomllib.load(f)["tasks"] == {"tags": 'odd"name'}

    def test_raw_map_keeps_the_valid_entries_of_a_broken_table(self):
        _write(ENGINES + '\n[tasks]\ntags = "fast"\ntag = "fast"\nsummary = ""\n')
        assert raw_task_map() == ({"tags": "fast"}, ["summary", "tag"])


def _run(screen_factory, keys_fn):
    result = {}

    async def go():
        app = App()
        async with app.run_test(size=(140, 50)) as pilot:
            app.push_screen(screen_factory(), lambda r: result.setdefault("v", r))
            await pilot.pause()
            await keys_fn(app, pilot)
            await pilot.pause(0.2)

    asyncio.run(go())
    return result.get("v", "unset")


def _screen():
    return TaskEnginesScreen([MAIN, FAST, KEYLESS], "main")


class TestTaskEnginesScreen:
    def test_pick_an_engine_for_a_task_and_save(self):
        _write(ENGINES)

        async def keys(app, pilot):
            # tags is the first task; "fast" is the third row (after "picked" and main)
            await pilot.press("enter", "down", "down", "enter", "s")

        assert _run(_screen, keys) is True
        assert task_map() == {"tags": "fast"}

    def test_back_to_the_n_engine(self):
        _write(ENGINES + '\n[tasks]\ntags = "fast"\nsummary = "fast"\n')

        async def keys(app, pilot):
            await pilot.press("delete", "down", "enter", "enter", "s")  # Del on tags, pick "n" for summary

        assert _run(_screen, keys) is True
        assert task_map() == {}

    def test_engine_without_key_is_refused(self):
        _write(ENGINES)

        async def keys(app, pilot):
            await pilot.press("enter", "down", "down", "down", "enter")
            assert app.screen._choosing == "tags"  # still choosing
            await pilot.press("escape", "s")

        assert _run(_screen, keys) is True
        assert task_map() == {}

    def test_escape_with_changes_asks_twice(self):
        _write(ENGINES)

        async def keys(app, pilot):
            await pilot.press("enter", "down", "down", "enter", "escape")
            assert isinstance(app.screen, TaskEnginesScreen)
            await pilot.press("escape")

        assert _run(_screen, keys) is False
        assert task_map() == {}

    def test_opened_from_the_engine_picker_with_t(self):
        _write(ENGINES)

        async def keys(app, pilot):
            await pilot.press("t")
            await pilot.pause()
            assert isinstance(app.screen, TaskEnginesScreen)
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, EnginePickerScreen)
            await pilot.press("escape")

        assert _run(lambda: EnginePickerScreen([MAIN, FAST], "main", "big"), keys) is None
