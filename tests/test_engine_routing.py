"""Tests for the [tasks] table that routes each task to its own engine."""

import asyncio
import os
from dataclasses import replace

import httpx
import pytest

import hugin.engines as engines_mod
from hugin import drafting, llm, verify
from hugin.engines import Engine, engine_for, routing_summary, task_map

ENGINES = (
    '[main]\nurl = "https://main.example/v1"\nmodel = "big"\n\n'
    '[fast]\nurl = "http://localhost:1/v1"\nmodel = "small"\ntimeout = 20\n\n'
    '[keyless]\nurl = "https://keyless.example/v1"\nmodel = "x"\n\n'
)
PICKED = Engine("main", "https://main.example/v1", "big", 30, "sk-main")


def _write(text: str) -> None:
    path = engines_mod.ENGINES_FILE
    path.write_text(text, encoding="utf-8")
    # A new mtime even when the test rewrites within the clock's resolution
    stamp = (path.stat().st_mtime_ns // 10**9 + len(text)) * 10**9
    os.utime(path, ns=(stamp, stamp))


def _tasks(body: str) -> None:
    _write(ENGINES + "[tasks]\n" + body)


class TestTaskMap:
    def test_no_table_routes_nothing(self):
        _write(ENGINES)
        assert task_map() == {}
        assert engine_for("tags", PICKED) is PICKED

    def test_table_is_not_an_engine(self):
        _tasks('tags = "fast"\n')
        assert [e.id for e in engines_mod.load_engines()] == ["main", "fast", "keyless"]

    def test_unknown_task_is_reported(self):
        _tasks('tag = "fast"\n')
        with pytest.raises(ValueError, match="Unknown task.*tag.*Known tasks: tags"):
            task_map()

    def test_empty_engine_name_is_reported(self):
        _tasks('tags = " "\n')
        with pytest.raises(ValueError, match="need an engine name: tags"):
            task_map()

    def test_edits_are_seen_without_restart(self):
        _tasks('tags = "fast"\n')
        assert task_map() == {"tags": "fast"}
        _tasks('summary = "fast"\n')
        assert task_map() == {"summary": "fast"}


class TestEngineFor:
    def test_no_task_keeps_the_engine(self):
        _tasks('tags = "fast"\n')
        assert engine_for(None, PICKED) is PICKED

    def test_routed_task_gets_its_engine(self):
        _tasks('tags = "fast"\n')
        routed = engine_for("tags", PICKED)
        assert (routed.id, routed.model, routed.timeout) == ("fast", "small", 20)

    def test_unrouted_task_keeps_the_picked_engine(self):
        _tasks('tags = "fast"\n')
        assert engine_for("writer", PICKED) is PICKED

    def test_resolving_twice_keeps_a_widened_timeout(self):
        _tasks('writer = "fast"\n')
        patient = replace(engine_for("writer", PICKED), timeout=300)
        assert engine_for("writer", patient) is patient

    def test_task_routed_to_the_picked_engine_keeps_its_model(self):
        _tasks('tags = "main"\n')
        picked = replace(PICKED, model="picked-with-n")
        assert engine_for("tags", picked).model == "picked-with-n"

    def test_missing_engine_is_an_llm_error(self):
        _tasks('tags = "nope"\n')
        with pytest.raises(ValueError, match="'tags' is routed to engine 'nope', which is not in"):
            engine_for("tags", PICKED)
        assert ValueError in drafting.LLM_ERRORS

    def test_engine_without_key_is_reported(self, monkeypatch):
        monkeypatch.setattr(engines_mod, "get_secret", lambda path: None)
        _tasks('tags = "keyless"\n')
        with pytest.raises(ValueError, match="routed to engine 'keyless': No API key"):
            engine_for("tags", PICKED)

    def test_key_set_later_is_picked_up(self, monkeypatch):
        _tasks('tags = "keyless"\n')
        monkeypatch.setattr(engines_mod, "get_secret", lambda path: None)
        with pytest.raises(ValueError):
            engine_for("tags", PICKED)
        monkeypatch.setattr(engines_mod, "get_secret", lambda path: "sk-new")
        assert engine_for("tags", PICKED).api_key == "sk-new"

    def test_vault_is_read_once_per_engine(self, monkeypatch):
        reads = []
        monkeypatch.setattr(engines_mod, "get_secret", lambda path: reads.append(path) or "sk")
        _tasks('tags = "keyless"\n')
        for _ in range(5):
            engine_for("tags", PICKED)
        assert reads.count("keyless.api_key") == 1

    def test_unknown_task_name_in_code_fails_loudly(self):
        _write(ENGINES)
        with pytest.raises(ValueError, match="Unknown task: tag"):
            engine_for("tag", PICKED)


class TestRoutingSummary:
    def test_groups_by_engine_in_task_order(self):
        _tasks('summary = "fast"\ntags = "fast"\nverdicts = "main"\n')
        assert routing_summary() == "tags, summary → fast; verdicts → main"

    def test_empty_without_routes(self):
        _write(ENGINES)
        assert routing_summary() == ""

    def test_broken_table_says_so(self):
        _tasks('tag = "fast"\n')
        assert routing_summary() == "invalid [tasks] in engines.toml"


class TestCallSites:
    def test_call_llm_sends_a_routed_task_to_its_engine(self, monkeypatch):
        _tasks('tags = "fast"\n')
        hosts = []

        async def fake_api(engine, prompt, system):
            hosts.append(engine.id)
            return '["cats"]'

        monkeypatch.setattr(llm, "_call_api", fake_api)
        asyncio.run(llm.suggest_tags(PICKED, {"title": "T"}, "body", ""))
        asyncio.run(llm.call_llm(PICKED, "p"))
        assert hosts == ["fast", "main"]

    def test_writer_uses_the_routed_engine_with_writer_patience(self, monkeypatch):
        _tasks('writer = "fast"\n')
        seen = {}

        async def fake_api(engine, prompt, system):
            seen.update(id=engine.id, timeout=engine.timeout)
            return "Title\n\nBody."

        monkeypatch.setattr(llm, "_call_api", fake_api)
        monkeypatch.setattr(drafting, "call_llm", llm.call_llm)
        asyncio.run(drafting.write_draft("m", PICKED))
        assert seen == {"id": "fast", "timeout": drafting.MIN_WRITER_TIMEOUT}

    def test_writer_failure_names_the_routed_engine(self, monkeypatch):
        _tasks('writer = "fast"\n')

        async def down(engine, prompt, system):
            raise httpx.ConnectError("down")

        monkeypatch.setattr(llm, "_call_api", down)
        monkeypatch.setattr(drafting, "call_llm", llm.call_llm)
        with pytest.raises(drafting.DraftError, match="^fast failed: down"):
            asyncio.run(drafting.write_draft("m", PICKED))

    def test_broken_writer_route_is_a_draft_error(self):
        _tasks('writer = "nope"\n')
        with pytest.raises(drafting.DraftError, match="routed to engine 'nope'"):
            asyncio.run(drafting.write_draft("m", PICKED))

    def test_verification_uses_the_routed_engine(self, monkeypatch):
        _tasks('verify = "fast"\n')
        seen = []

        async def fake_api(engine, prompt, system):
            seen.append((engine.id, engine.timeout))
            return "[]"

        monkeypatch.setattr(llm, "_call_api", fake_api)
        monkeypatch.setattr(verify, "call_llm", llm.call_llm)
        asyncio.run(verify.check_statements(PICKED, "A draft.", original="The original."))
        assert seen == [("fast", drafting.MIN_WRITER_TIMEOUT)]


class TestCacheControlFallback:
    def _serve(self, monkeypatch, refuse: bool):
        bodies = []

        def handler(request):
            import json
            body = json.loads(request.content)
            bodies.append(body)
            if refuse and isinstance(body["messages"][0]["content"], list):
                return httpx.Response(400, text="messages.0.system...cache_control: not allowed")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        real = httpx.AsyncClient
        monkeypatch.setattr(llm.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
        monkeypatch.setattr(llm, "_PLAIN_SYSTEM", set())
        monkeypatch.setattr(llm, "_DEFAULT_TEMPERATURE", set())
        return bodies

    def test_refused_cache_control_is_retried_as_plain_text_and_remembered(self, monkeypatch):
        bodies = self._serve(monkeypatch, refuse=True)
        assert asyncio.run(llm.call_llm(PICKED, "p", system="sys")) == "ok"
        assert asyncio.run(llm.call_llm(PICKED, "p", system="sys")) == "ok"
        systems = [b["messages"][0]["content"] for b in bodies]
        assert isinstance(systems[0], list) and systems[1:] == ["sys", "sys"]

    def test_accepting_provider_keeps_the_cached_block(self, monkeypatch):
        bodies = self._serve(monkeypatch, refuse=False)
        asyncio.run(llm.call_llm(PICKED, "p", system="sys"))
        assert len(bodies) == 1
        assert bodies[0]["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}

    def test_other_errors_are_not_retried(self, monkeypatch):
        calls = []

        def handler(request):
            calls.append(1)
            return httpx.Response(400, text="bad model")

        real = httpx.AsyncClient
        monkeypatch.setattr(llm.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(llm.call_llm(PICKED, "p", system="sys"))
        assert len(calls) == 1


class TestTemperatureFallback:
    def _serve(self, monkeypatch):
        bodies = []

        def handler(request):
            import json
            body = json.loads(request.content)
            bodies.append(body)
            if "temperature" in body:
                return httpx.Response(400, text="Unsupported value: 'temperature' does not support 0.3")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        real = httpx.AsyncClient
        monkeypatch.setattr(llm.httpx, "AsyncClient",
                            lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
        monkeypatch.setattr(llm, "_DEFAULT_TEMPERATURE", set())
        return bodies

    def test_refused_temperature_is_dropped_and_remembered_per_model(self, monkeypatch):
        bodies = self._serve(monkeypatch)
        assert asyncio.run(llm.call_llm(PICKED, "p")) == "ok"
        assert asyncio.run(llm.call_llm(PICKED, "p")) == "ok"
        assert ["temperature" in b for b in bodies] == [True, False, False]
        other = replace(PICKED, model="another")
        asyncio.run(llm.call_llm(other, "p"))
        assert "temperature" in bodies[3]  # another model still gets it first
