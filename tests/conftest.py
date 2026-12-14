"""Shared fixtures for tests."""

import shutil
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir():
    return FIXTURES_DIR


@pytest.fixture
def tmp_posts(tmp_path):
    """Creates a temporary directory with copies of the fixtures."""
    for f in FIXTURES_DIR.glob("*.md"):
        shutil.copy(f, tmp_path / f.name)
    return tmp_path


@pytest.fixture(autouse=True)
def isolated_log(tmp_path_factory, monkeypatch):
    """Tests never write to the real ~/.hugin/hugin.log."""
    import hugin.log

    monkeypatch.setattr(hugin.log, "LOG_PATH", tmp_path_factory.mktemp("log") / "hugin.log")


@pytest.fixture(autouse=True)
def no_search_key(monkeypatch):
    """Tests never read the real Brave Search key from the vault."""
    import hugin.research

    monkeypatch.setattr(hugin.research, "search_api_key", lambda: None)


@pytest.fixture(autouse=True)
def quiet_verification(monkeypatch):
    """The draft check's LLM pass finds nothing unless a test says otherwise."""
    import hugin.verify

    async def nothing(engine, prompt, system=None, task=None):
        return "[]"

    monkeypatch.setattr(hugin.verify, "call_llm", nothing)


@pytest.fixture(autouse=True)
def isolated_search_cache(tmp_path_factory, monkeypatch):
    """Tests never read or fill the real Brave cache in ~/.hugin."""
    import hugin.research

    monkeypatch.setattr(hugin.research, "SEARCH_CACHE_DIR", tmp_path_factory.mktemp("brave"))


@pytest.fixture(autouse=True)
def default_prompts():
    """Each test starts with Hugin's built-in prompts (loading a site activates its overrides)."""
    import hugin.prompts
    import hugin.research

    hugin.prompts.activate({})
    hugin.research.activate_sources([], [])
    yield
    hugin.prompts.activate({})
    hugin.research.activate_sources([], [])


@pytest.fixture(autouse=True)
def no_link_reads(monkeypatch):
    """The draft check never opens real pages; a test that needs pages patches in its own."""
    import hugin.verify

    async def none(urls):
        return []

    monkeypatch.setattr(hugin.verify, "read_links", none)


@pytest.fixture(autouse=True)
def isolated_engines(tmp_path_factory, monkeypatch):
    """Tests never read the real ~/.hugin/engines.toml (its [tasks] would reroute calls)."""
    import hugin.engines

    folder = tmp_path_factory.mktemp("engines")
    monkeypatch.setattr(hugin.engines, "CONFIG_DIR", folder)
    monkeypatch.setattr(hugin.engines, "ENGINES_FILE", folder / "engines.toml")
    monkeypatch.setattr(hugin.engines, "LAST_ENGINE_FILE", folder / "last_engine.json")
    monkeypatch.setattr(hugin.engines, "_routing_cache", {"mtime": None, "tasks": {}, "engines": {}})
    monkeypatch.setattr(hugin.engines, "get_secret", lambda path: None)  # never the real vault
