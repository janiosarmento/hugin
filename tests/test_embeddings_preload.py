"""The embedding model loads in the background when startup has nothing to encode."""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from hugin.embeddings import EmbeddingIndex


class FakeModel:
    def encode(self, texts, show_progress_bar=False):
        return np.ones((len(texts), 3))


@pytest.fixture
def index(tmp_path):
    idx = EmbeddingIndex(tmp_path)
    idx._cache_path = tmp_path / "cache.json"
    idx._keywords_path = tmp_path / "kw.json"
    return idx


def _post(tmp_path, name="post.md"):
    path = tmp_path / name
    path.write_text("---\ntitle: Café\n---\nBody")
    return SimpleNamespace(path=path, filename=name, metadata={"title": "Café"}, content="Body")


def _url(metadata, filename):
    return "/" + filename.removesuffix(".md") + "/"


def _counting_load(index, delay=0.0, fail=False):
    calls = []

    def load(print_fn=print):
        calls.append(threading.current_thread().name)
        time.sleep(delay)
        if fail:
            raise OSError("model files missing")
        index._model = FakeModel()

    index._load_model = load
    return calls


def test_build_with_a_fresh_cache_does_not_load_the_model(index, tmp_path):
    post = _post(tmp_path)
    calls = _counting_load(index)
    index.build([post], _url, print_fn=lambda *_: None)  # encodes the new post
    assert len(calls) == 1

    fresh = EmbeddingIndex(tmp_path)
    fresh._cache_path, fresh._keywords_path = index._cache_path, index._keywords_path
    fresh_calls = _counting_load(fresh)
    fresh.build([post], _url, print_fn=lambda *_: None)

    assert fresh_calls == []
    assert str(post.path.resolve()) in fresh._cache["posts"]


def test_without_a_load_started_the_model_is_unavailable(index):
    calls = _counting_load(index)
    assert index.model_available() is False
    assert calls == []


def test_preload_loads_in_a_background_thread(index):
    calls = _counting_load(index, delay=0.05)
    index.preload()
    index.preload()  # a second call starts nothing new

    assert index.model_available() is True
    assert calls == ["embedding-model"]


def test_update_post_waits_for_the_background_load(index, tmp_path):
    post = _post(tmp_path)
    _counting_load(index, delay=0.2)
    index._encode_single = lambda text: np.ones(3)

    index.preload()
    index.update_post(post, _url)  # used to be skipped silently while _model was None

    assert str(post.path.resolve()) in index._cache["posts"]


def test_failed_background_load_is_logged_and_retried_in_the_foreground(index):
    import hugin.log

    calls = _counting_load(index, fail=True)
    index.preload()

    with pytest.raises(OSError, match="model files missing"):
        index.model_available()

    assert calls == ["embedding-model", threading.current_thread().name]
    assert "background load failed" in hugin.log.LOG_PATH.read_text()


def test_background_load_leaves_fd2_alone(index, monkeypatch):
    """Textual draws the TUI through fd 2: redirecting it during the load blanked the screen."""
    import os

    redirected = []
    monkeypatch.setattr(os, "dup2", lambda *a: redirected.append(a))
    _counting_load(index, delay=0.05)

    index.preload()
    index.model_available()

    assert redirected == []
