"""Checks of a written draft against what it was written from (`h`, `R`).

Two checks, shown before the draft is saved:

- links (no LLM): every external link in the draft must come from the
  original post or from the sources of the research; any other URL is
  reported, since a plausible-looking invented URL is a common LLM error;
- statements (a separate LLM call): factual statements none of the
  references support, statements against an approved fact-check decision,
  facts attributed to a source whose text does not contain them, and
  experiences of the author that neither the request nor the original
  states. Precise figures (statistics, percentages, studies, records…)
  need a reference other than the original, whose own figures may be
  invented; a plain new post, with only the request as reference, gets
  only the figure, vague-attribution, health and experience checks. Numbers of the draft found in no
  reference (a text match, no LLM) are pointed out to the checker.

The second check is itself an LLM and can miss things: it narrows what the
author has to reread, it does not replace that reading.

What the checks find is fixed before the author sees it (`check_and_fix`):
unknown links become their plain text, and a third LLM call rewrites each
problem passage from the references (correct it, make it less specific, or
drop it). Only what could not be fixed is left for the author.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from hugin import factcheck as fc
from hugin import prompts
from hugin import research as web
from hugin.drafting import LLM_ERRORS, MD_LINK, MD_TARGET, MIN_WRITER_TIMEOUT
from hugin.engines import engine_for
from hugin.llm import call_llm

ORIGINAL_CHARS = 30000
SOURCE_CHARS = web.PAGE_CHARS

KINDS = {
    "unsupported": "unsupported claim",
    "decision": "against a decision",
    "attribution": "wrong attribution",
    "figure": "unsourced figure",
    "personal": "invented experience",
    "vague": "vague attribution",
    "health": "health risk",
}


def _norm(url: str) -> str:
    """URL compared without fragment, trailing slash or http/https difference."""
    url = url.split("#", 1)[0].rstrip("/")
    return url.removeprefix("https://").removeprefix("http://").removeprefix("www.")


def external_links(body: str) -> dict[str, str]:
    """External link URL -> text of its first link (images left out)."""
    out: dict[str, str] = {}
    for bang, text, url in MD_TARGET.findall(body):
        if not bang and url.startswith(("http://", "https://")):
            out.setdefault(url, " ".join(text.split()))
    return out


def unknown_links(draft: str, allowed: set[str]) -> list[tuple[str, str]]:
    """External links of the draft that are in neither the original nor the sources."""
    known = {_norm(u) for u in allowed}
    return [
        ("unknown link", url + (f"  “{text}”" if text else ""))
        for url, text in external_links(draft).items()
        if _norm(url) not in known
    ]


def strip_links(draft: str, allowed: set[str]) -> str:
    """`draft` with every link outside `allowed` turned into its text."""
    known = {_norm(u) for u in allowed}
    return MD_LINK.sub(
        lambda m: m.group(0) if _norm(m.group(2)) in known
        or not m.group(2).startswith(("http://", "https://")) else m.group(1),
        draft,
    )


def allowed_links(original: str | None, research: web.Research | None,
                  check: fc.FactCheck | None) -> set[str]:
    urls = set(external_links(original or ""))
    for found in (research, check.research if check else None):
        if found is not None:
            urls |= {r.url for r in found.results}
    return urls


def linked_sources(draft: str, research: web.Research | None) -> list[tuple[int, str, str, str]]:
    """(n, title, url, text) of the sources the draft links: page text when read."""
    if research is None:
        return []
    linked = {_norm(u) for u in external_links(draft)}
    out = []
    for r in research.results:
        if _norm(r.url) not in linked:
            continue
        page = research.pages.get(r.url)
        text = page.text if page is not None and page.ok else f"(search snippet only) {r.snippet}"
        out.append((r.rank, r.title, r.url, text[:SOURCE_CHARS]))
    return out


# Links a refactor keeps from the original, read so the check can see what they say
MAX_KEPT_LINKS = 10
# Kept links are numbered after the research sources: 101, 102…
KEPT_LINK_BASE = 100
# Errors that mean the page is gone, not that it refused a robot (403, 429…)
_GONE = ("HTTP 404", "HTTP 410", "ConnectError")


async def read_links(urls: list[str]) -> list[web.PageRead]:
    """Read each page (at most MAX_KEPT_LINKS); a failed read is a PageRead with its error."""
    import asyncio

    import httpx

    async with httpx.AsyncClient() as client:
        return list(await asyncio.gather(
            *(web.fetch_page(client, url) for url in urls[:MAX_KEPT_LINKS])
        ))


async def kept_link_sources(
    draft: str, research: web.Research | None, check: fc.FactCheck | None,
) -> tuple[list[tuple[int, str, str, str]], list[tuple[str, str]]]:
    """Sources for the draft's links that no research found, and the dead ones.

    These links come from the original post. Their pages go to the check
    like research sources, so a fact credited to one of them is checked
    against what the page says. Returns (sources, [("dead link", detail)]).
    """
    found = {
        _norm(r.url)
        for res in (research, check.research if check else None) if res is not None
        for r in res.results
    }
    urls = [u for u in external_links(draft) if _norm(u) not in found]
    if not urls:
        return [], []
    sources, dead = [], []
    for i, page in enumerate(await read_links(urls), start=1):
        if page.ok:
            sources.append((KEPT_LINK_BASE + i, "linked from the original", page.url, page.text[:SOURCE_CHARS]))
        elif page.error and page.error.startswith(_GONE):
            dead.append(("dead link", f"{page.url}  ({page.error})"))
    return sources, dead


# A number as written: 30, 1.500, 2,5, 30%; the digits are what is compared
_NUMBER = re.compile(r"\d(?:[\d.,]*\d)?")
_NOT_PROSE = re.compile(
    r"```.*?```|`[^`\n]*`|!\[[^\]]*\]\([^)]*\)|\]\([^)]*\)|<[^>\n]+>|\{\{[<%].*?[%>]\}\}"
    r"|\[img\].*?\[/img\]|https?://\S+",
    re.S | re.I,
)
# Numbering of a list item or a heading: "3. ", "## 3) "
_NUMBERING = re.compile(r"^\s*(?:#+\s*)?\d+[.)]\s", re.M)
MAX_NUMBER_SENTENCES = 30


def _digits(text: str) -> set[str]:
    return {re.sub(r"\D", "", m.group()) for m in _NUMBER.finditer(text)}


def unsourced_numbers(draft: str, references: str) -> list[str]:
    """Sentences of `draft` with a number that `references` does not contain.

    A text match, no LLM: code, links, images, HTML, shortcodes, [img]
    placeholders and list or heading numbering are not prose and are skipped.
    Whether a listed number states a fact is for the checker to decide.
    """
    known = _digits(references)
    prose = _NUMBERING.sub(" ", _NOT_PROSE.sub(" ", draft))
    found = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", prose):
        sentence = " ".join(sentence.split())
        if any(d not in known for d in _digits(sentence)) and sentence not in found:
            found.append(sentence[:300])
    return found[:MAX_NUMBER_SENTENCES]


def _references(
    original: str | None = None, brief: str | None = None,
    decisions: str | None = None, sources: list[tuple[int, str, str, str]] | None = None,
    request: str | None = None,
) -> str:
    refs = []
    if request:
        refs.append(f"What the author asked the writer for:\n<request>\n{request.strip()}\n</request>")
    if original:
        refs.append(
            "The post this draft rewrites (a reference for its general facts, "
            "opinions and the author's experiences, not for precise figures):\n"
            f"<original>\n{original[:ORIGINAL_CHARS]}\n</original>"
        )
    if decisions:
        refs.append(
            prompts.text("verify.decisions").strip()
            + f"\n<decisions>\n{decisions}\n</decisions>"
        )
    if brief:
        refs.append(f"Research brief the author approved:\n<brief>\n{brief}\n</brief>")
    for n, title, url, text in sources or []:
        refs.append(f'<source n="{n}" url="{url}">\n# {title}\n\n{text}\n</source>')
    return "\n\n".join(refs)


def build_verify_prompt(
    draft: str, original: str | None = None, brief: str | None = None,
    decisions: str | None = None, sources: list[tuple[int, str, str, str]] | None = None,
    request: str | None = None, facts: bool = True,
) -> str:
    """With `facts` False (no references but the request) only figures, vague
    attributions, health risks and experiences are checked."""
    kinds = (["verify.fact_kinds"] if facts else []) + [
        "verify.figure_kind", "verify.vague_kind", "verify.health_kind", "verify.personal_kind",
    ]
    text = [prompts.text(k).strip() for k in kinds]
    # The original is left out: its own figures need another reference; so are
    # the claims a decision did not confirm, which repeat the original's figures
    confirmed = "\n".join(
        line for line in (decisions or "").splitlines()
        if not re.match(r"\s*\d+\.\s*(?:UNCONFIRMED|REMOVE):", line)
    )
    numbers = unsourced_numbers(draft, _references(None, brief, confirmed or None, sources, request))
    if numbers:
        text.append(prompts.render(
            "verify.numbers", sentences="\n".join(f"- {n}" for n in numbers),
        ).strip())
    return prompts.render(
        "verify.prompt",
        references=_references(original, brief, decisions, sources, request), draft=draft,
        kinds="\n".join(text),
    )


@dataclass
class Issue:
    kind: str  # a KINDS label
    quote: str
    note: str = ""

    def row(self) -> tuple[str, str]:
        return (self.kind, f"“{self.quote}”" + (f" — {self.note}" if self.note else ""))


def parse_statement_issues(text: str) -> list[Issue]:
    issues = []
    for item in fc._json_array(text):
        if not isinstance(item, dict):
            continue
        quote = " ".join(str(item.get("quote") or "").split())
        if not quote:
            continue
        kind = KINDS.get(str(item.get("kind") or "").lower(), "unsupported claim")
        issues.append(Issue(kind, quote, " ".join(str(item.get("note") or "").split())))
    return issues


def parse_issues(text: str) -> list[tuple[str, str]]:
    return [i.row() for i in parse_statement_issues(text)]


def _patient(engine):
    return replace(engine, timeout=max(engine.timeout, MIN_WRITER_TIMEOUT))


def _verifier(engine):
    """The engine that verifies (the [tasks] one, if any), with the writer's patience."""
    return _patient(engine_for("verify", engine))


async def check_statements(
    engine, draft: str, original: str | None = None, brief: str | None = None,
    decisions: str | None = None, sources=None, request: str | None = None,
) -> list[tuple[str, str]]:
    """The statement problems, or one "verification" row saying the check failed."""
    prompt = build_verify_prompt(draft, original, brief, decisions, sources, request)
    try:
        engine = _verifier(engine)
        return parse_issues(await call_llm(engine, prompt, system=prompts.text("verify.system"), task="verify"))
    except LLM_ERRORS as e:
        return [_not_done(engine, e)]


def _not_done(engine, e: Exception) -> tuple[str, str]:
    return ("verification", f"not done: {engine.id} failed ({e}); check the facts yourself")


# --- fixing -----------------------------------------------------------------

def build_fix_prompt(draft: str, issues: list[Issue], references: str) -> str:
    problems = "\n".join(
        f"{i}. {issue.kind}: “{issue.quote}”" + (f" — {issue.note}" if issue.note else "")
        for i, issue in enumerate(issues, 1)
    )
    return prompts.render("verify.fix", references=references, problems=problems, draft=draft)


def _drop(draft: str, find: str) -> str:
    """`draft` without `find`, and without the space or blank line it leaves."""
    for gap in (f"{find} ", f" {find}", find):
        if gap in draft:
            draft = draft.replace(gap, "", 1)
            break
    return re.sub(r"\n{3,}", "\n\n", draft)


def apply_fixes(
    draft: str, issues: list[Issue], answer: str,
) -> tuple[str, list[tuple[str, str]], list[Issue]]:
    """(fixed draft, rows on what changed, issues still open).

    A fix whose "find" is not in the draft (as the engine copied it) is not
    applied, and the problems it was for stay open.
    """
    fixed: set[int] = set()
    rows = []
    for item in fc._json_array(answer):
        if not isinstance(item, dict):
            continue
        find = str(item.get("find") or "").strip()
        new = str(item.get("replace") or "").strip()
        ns = item.get("n")
        ns = [ns] if isinstance(ns, int) else [n for n in ns or [] if isinstance(n, int)]
        ns = [n for n in ns if 1 <= n <= len(issues) and n not in fixed]
        if not find or not ns or find == new or find not in draft:
            continue
        draft = draft.replace(find, new, 1) if new else _drop(draft, find)
        fixed.update(ns)
        note = " ".join(str(item.get("note") or "").split())
        short = " ".join(find.split())
        if new:
            rows.append(("fixed", f"“{short}” → “{' '.join(new.split())}”" + (f" — {note}" if note else "")))
        else:
            rows.append(("removed", f"“{short}”" + (f" — {note}" if note else "")))
    return draft, rows, [issue for i, issue in enumerate(issues, 1) if i not in fixed]


async def check_and_fix(
    engine, draft: str, original: str | None = None, brief: str | None = None,
    decisions: str | None = None, sources=None, status=None,
    request: str | None = None, facts: bool = True,
) -> tuple[str, list[tuple[str, str]], list[tuple[str, str]]]:
    """Check the statements of `draft` and fix what is found.

    Returns (draft, rows on what was fixed, rows still open). `status(text)`
    is told when the fixing starts. A failed check leaves one "verification"
    row; a failed fix leaves every problem open.
    """
    references = _references(original, brief, decisions, sources, request)
    try:
        engine = patient = _verifier(engine)
        issues = parse_statement_issues(await call_llm(
            patient, build_verify_prompt(draft, original, brief, decisions, sources, request, facts),
            system=prompts.text("verify.system"), task="verify",
        ))
    except LLM_ERRORS as e:
        return draft, [], [_not_done(engine, e)]
    if not issues:
        return draft, [], []
    if status:
        status(f"{engine.id} is fixing {len(issues)} problem(s)…")
    try:
        answer = await call_llm(
            patient, build_fix_prompt(draft, issues, references), system=prompts.text("verify.fix_system"),
            task="verify",
        )
        draft, rows, still = apply_fixes(draft, issues, answer)
    except LLM_ERRORS:
        return draft, [], [i.row() for i in issues]
    return draft, rows, [i.row() for i in still]
