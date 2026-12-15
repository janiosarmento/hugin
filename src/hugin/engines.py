"""Reading and managing the registry of AI engines."""

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from hugin.fsutil import atomic_write_text
from secrets_resolver import get_secret
from secrets_resolver.exceptions import SecretsResolverError
import json
from urllib.parse import urlparse

CONFIG_DIR = Path.home() / ".hugin"
ENGINES_FILE = CONFIG_DIR / "engines.toml"

DEFAULT_ENGINES = """\
[openai]
url = "https://api.openai.com/v1"
model = "gpt-4o"
timeout = 30

[deepseek]
url = "https://api.deepseek.com/v1"
model = "deepseek-chat"
timeout = 30

[groq]
url = "https://api.groq.com/openai/v1"
model = "llama-3.3-70b-versatile"
timeout = 30

[local]
url = "http://localhost:5555/v1"
model = "apple-ai"
timeout = 120
"""

DEFAULT_TIMEOUT = 30

# How an engine is reached: an OpenAI-style HTTP API (the default), or the
# local Antigravity CLI (see hugin.agy), which needs no url and no key
TRANSPORT_API = "api"
TRANSPORT_AGY = "agy"
# agy starts an agent per call and briefs take ~30 s, so it gets more time
DEFAULT_AGY_TIMEOUT = 300

# Section once written by Hugin for a retired writing service; stripped from
# existing files on load.
RETIRED_SECTION = "fulcrum_echo"

# A TOML table header line, e.g. `[name]` or `[[name]]  # comment`
TABLE_HEADER = re.compile(r'^\s*\[\[?([A-Za-z0-9_.\-" ]+)\]\]?\s*(?:#.*)?$')


class MaskedKey(str):
    """API key that behaves as a plain str but never prints in full.

    repr()/pretty-printers (tracebacks, logs) show only a short prefix.
    """

    def __repr__(self) -> str:
        shown = min(8, len(self) // 2)
        return f"'{self[:shown]}…({len(self)} chars)'"


@dataclass
class Engine:
    id: str
    url: str
    model: str
    timeout: int
    api_key: str | None
    transport: str = TRANSPORT_API

    @property
    def is_local(self) -> bool:
        host = urlparse(self.url).hostname or ""
        if host in ("localhost", "127.0.0.1"):
            return True
        # Redes privadas (RFC 1918)
        if host.startswith(("192.168.", "10.", "172.16.", "172.17.",
                            "172.18.", "172.19.", "172.2", "172.30.",
                            "172.31.")):
            return True
        return False

    @property
    def available(self) -> bool:
        if self.transport == TRANSPORT_AGY:
            from hugin import agy
            return agy.installed()
        return self.is_local or bool(self.api_key)

    @property
    def missing(self) -> str:
        """What to do so the engine becomes available (user-facing)."""
        if self.transport == TRANSPORT_AGY:
            return "The Antigravity CLI (agy) is not installed or not on PATH."
        return f"No API key. Run: set-secret {self.id}.api_key"


def strip_section(text: str, name: str) -> str:
    """`text` without the [name] table (header to the next table or EOF)."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        header = TABLE_HEADER.match(line)
        if header:
            skipping = header.group(1).strip() == name
        if not skipping:
            out.append(line)
    return "".join(out).rstrip("\n") + "\n"


def _ensure_engines_file() -> Path:
    if not ENGINES_FILE.exists():
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write_text(ENGINES_FILE, DEFAULT_ENGINES)
    else:
        text = ENGINES_FILE.read_text(encoding="utf-8")
        if f"[{RETIRED_SECTION}]" in text:
            atomic_write_text(ENGINES_FILE, strip_section(text, RETIRED_SECTION))
    return ENGINES_FILE


def _get_api_key(engine_id: str, secret: str | None = None) -> str | None:
    """Retrieve API key from the secrets vault.

    Looks up `secret` path (default: "{engine_id}.api_key") via secrets-resolver.
    Returns None if the secret doesn't exist or the vault is not configured.
    """

    path = secret or f"{engine_id}.api_key"
    try:
        value = get_secret(path)
        return MaskedKey(value) if value else value
    except SecretsResolverError:
        return None


def load_engines() -> list[Engine]:
    path = _ensure_engines_file()
    with open(path, "rb") as f:
        data = tomllib.load(f)

    engines = []
    for engine_id, config in data.items():
        if not isinstance(config, dict):
            continue
        transport = config.get("transport", TRANSPORT_API)
        if transport == TRANSPORT_AGY:
            engines.append(Engine(
                id=engine_id, url="", model=config["model"],
                timeout=config.get("timeout", DEFAULT_AGY_TIMEOUT), api_key=None,
                transport=TRANSPORT_AGY,
            ))
            continue
        # Other sections without a url (or with an unknown transport) are not engines.
        if "url" not in config or transport != TRANSPORT_API:
            continue
        engines.append(Engine(
            id=engine_id,
            url=config["url"],
            model=config["model"],
            timeout=config.get("timeout", DEFAULT_TIMEOUT),
            api_key=_get_api_key(engine_id, config.get("secret")),
        ))
    return engines


LAST_ENGINE_FILE = CONFIG_DIR / "last_engine.json"


def save_last_engine(engine: Engine) -> None:
    atomic_write_text(LAST_ENGINE_FILE, json.dumps({
        "engine": engine.id,
        "model": engine.model,
    }))


def _load_last_engine() -> tuple[str, str] | None:
    if not LAST_ENGINE_FILE.exists():
        return None
    try:
        data = json.loads(LAST_ENGINE_FILE.read_text(encoding="utf-8"))
        return data["engine"], data["model"]
    except (json.JSONDecodeError, KeyError):
        return None


def get_engine(engine_id: str | None = None) -> Engine:
    engines = load_engines()
    if not engines:
        raise SystemExit("No engine configured in ~/.hugin/engines.toml")

    if engine_id is None:
        # Try last used engine
        last = _load_last_engine()
        if last:
            last_id, last_model = last
            for engine in engines:
                if engine.id == last_id:
                    engine.model = last_model
                    return engine
        return engines[0]

    for engine in engines:
        if engine.id == engine_id:
            return engine

    available = ", ".join(e.id for e in engines)
    raise SystemExit(f"Engine '{engine_id}' not found. Available: {available}")


# --- per-task engines ---------------------------------------------------------
#
# A [tasks] table in engines.toml sends a task to its own engine:
#
#   [tasks]
#   tags = "groq"
#   writer = "gemini-sub"
#
# A task left out uses the engine picked with `n` (or --engine).

TASKS_SECTION = "tasks"

TASKS = {
    "tags": "tag suggestions",
    "summary": "post summary",
    "profile": "link profile (keywords)",
    "rerank": "link candidate rerank",
    "anchors": "link anchors",
    "suggest": "post ideas from a post",
    "news": "news ideas",
    "category": "category of a new draft",
    "research": "research query, brief and follow-up",
    "writer": "draft writer",
    "claims": "fact-check claims",
    "verdicts": "fact-check verdicts",
    "verify": "draft verification and fixes",
}

# Engines read for routing, kept while engines.toml is unchanged so a batch
# does not ask the vault for every key on every call
_routing_cache: dict = {"mtime": None, "tasks": {}, "engines": {}}


def _routing_state() -> dict:
    path = _ensure_engines_file()
    mtime = path.stat().st_mtime_ns
    if _routing_cache["mtime"] != mtime:
        with open(path, "rb") as f:
            table = tomllib.load(f).get(TASKS_SECTION, {})
        _routing_cache.update(mtime=mtime, tasks=table, engines={})
    return _routing_cache


def task_map() -> dict[str, str]:
    """{task: engine id} from the [tasks] table; ValueError when it is malformed."""
    table = _routing_state()["tasks"]
    if not isinstance(table, dict):
        raise ValueError(f"[{TASKS_SECTION}] in {ENGINES_FILE} must be a table")
    unknown = sorted(set(table) - set(TASKS))
    if unknown:
        raise ValueError(
            f"Unknown task(s) in [{TASKS_SECTION}]: {', '.join(unknown)}. "
            f"Known tasks: {', '.join(TASKS)}"
        )
    bad = sorted(t for t, e in table.items() if not isinstance(e, str) or not e.strip())
    if bad:
        raise ValueError(f"Task(s) in [{TASKS_SECTION}] need an engine name: {', '.join(bad)}")
    return {t: e.strip() for t, e in table.items()}


def engine_for(task: str | None, engine: Engine) -> Engine:
    """The engine that does `task`: the one [tasks] names, else `engine`.

    Idempotent: when `engine` already is the routed one it comes back as is,
    so a caller can widen its timeout and resolve again. ValueError (one of
    drafting.LLM_ERRORS) when the routed engine is missing or unusable.
    """
    if task is None:
        return engine
    if task not in TASKS:
        raise ValueError(f"Unknown task: {task}")
    target = task_map().get(task)
    if not target or target == engine.id:
        return engine
    state = _routing_state()
    routed = state["engines"].get(target)
    if routed is None or not routed.available:
        # (Re)read: the key may have been set since, or the engine added
        routed = next((e for e in load_engines() if e.id == target), None)
        if routed is None:
            raise ValueError(
                f"Task '{task}' is routed to engine '{target}', "
                f"which is not in {ENGINES_FILE}"
            )
        if not routed.available:
            raise ValueError(f"Task '{task}' is routed to engine '{target}': {routed.missing}")
        state["engines"][target] = routed
    return routed


def routing_summary() -> str:
    """Short text of the routed tasks, e.g. "tags, summary → groq"; "" when none."""
    try:
        mapping = task_map()
    except ValueError:
        return f"invalid [{TASKS_SECTION}] in engines.toml"
    by_engine: dict[str, list[str]] = {}
    for task in TASKS:  # TASKS order, not file order
        if task in mapping:
            by_engine.setdefault(mapping[task], []).append(task)
    return "; ".join(f"{', '.join(tasks)} → {eid}" for eid, tasks in by_engine.items())


def raw_task_map() -> tuple[dict[str, str], list[str]]:
    """({known task: engine id}, [entries left out]) from [tasks], never raising.

    For the TUI, which shows and rewrites the table even when it is malformed.
    """
    table = _routing_state()["tasks"]
    if not isinstance(table, dict):
        return {}, [TASKS_SECTION]
    known = {t: e.strip() for t, e in table.items()
             if t in TASKS and isinstance(e, str) and e.strip()}
    return known, sorted(set(table) - set(known))


def save_task_map(mapping: dict[str, str]) -> None:
    """Write `mapping` as the [tasks] table, leaving the rest of engines.toml as it is.

    The table is replaced in place (or appended); comments right before the
    next table stay with it. An empty mapping removes the table.
    """
    path = _ensure_engines_file()
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines)
                  if (m := TABLE_HEADER.match(line)) and m.group(1).strip() == TASKS_SECTION), None)
    body = [f"{task} = {json.dumps(mapping[task])}" for task in TASKS if task in mapping]
    table = [f"[{TASKS_SECTION}]", *body] if body else []
    if start is None:
        while lines and not lines[-1].strip():
            lines.pop()
        out = lines + ([""] + table if table else [])
    else:
        end = next((i for i in range(start + 1, len(lines)) if TABLE_HEADER.match(lines[i])), len(lines))
        keep_from = end
        if end < len(lines):  # comments and blanks that lead into the next table
            while keep_from > start + 1 and (not lines[keep_from - 1].strip()
                                             or lines[keep_from - 1].lstrip().startswith("#")):
                keep_from -= 1
            tail = lines[keep_from:]
            if table and (not tail or tail[0].strip()):
                tail = [""] + tail
        else:
            tail = []
        head = lines[:start]
        if not table:
            # The comment right above the header goes with the table
            while head and head[-1].lstrip().startswith("#"):
                head.pop()
            while head and not head[-1].strip():
                head.pop()
        out = head + table + tail
    atomic_write_text(path, "\n".join(out).rstrip("\n") + "\n")
