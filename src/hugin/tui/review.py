"""Unified Hugin screen — tags, summaries, links, and editing."""

import asyncio
import json
import math
import os
import shlex
import subprocess
import time
from datetime import datetime
from pathlib import Path

import yaml
from textual import events, work
from textual.app import ComposeResult, ScreenError, ScreenStackError
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Input,
    Label,
    Select,
    Static,
)
from hugin.tui.form import titled
from hugin.tui.widgets import TextArea
from hugin.affiliates import load_affiliates
from hugin.authors import pick_author
from hugin.config import HuginConfig
from hugin.embeddings import EmbeddingIndex
from hugin.tui.post_picker import PostPickerScreen
from hugin.tui.affiliates_screen import AffiliatesScreen
from hugin.tui.broken_links import BrokenLinksScreen
from hugin import research as web
from hugin.version import current as current_version
from hugin.tui.draft_screens import (
    BriefReviewScreen, ClaimsReviewScreen, DraftPromptScreen, DraftWaitScreen,
    FactCheckScreen, ResearchScreen,
)
from hugin.tui.editor import EditorScreen
from hugin.tui.engine_picker import EnginePickerScreen
from hugin.tui.news_ideas import NewsIdeasScreen
from hugin.tui.project_settings import ProjectSettingsScreen, save_and_sync
from hugin.tui.images_screen import ImageConventionScreen
from hugin.tui.placeholders_screen import PlaceholdersScreen
from hugin import drafts_only, featured, future_lastmod, image_check, images, optimize, placeholders, resize, translation
from hugin.drafts_only import merged_names
from hugin.hugo import find_site_root, load_categories
from hugin.project import ImagesSettings
from hugin.tui.redirects_screen import ConfirmDeleteScreen, RedirectSuggestScreen, RedirectsScreen
from hugin.tui.tag_manager import TagManagerScreen
from hugin.engines import Engine, load_engines, routing_summary, save_last_engine
from hugin.hugo import HugoSite
from hugin.linker import (
    _find_whole_word,
    _is_affiliate_url,
    apply_links,
    check_anchor_viable,
    extract_existing_links,
    repair_anchor,
    find_protected_zones,
    is_in_protected_zone,
    list_links,
    remove_specific_links,
    write_post_with_links,
)
from hugin.llm import (
    MAX_SUMMARY_CHARS,
    SUGGEST_N_SIMILAR,
    build_suggest_prompt,
    call_llm,
    parse_anchor_response,
    parse_rerank_response,
    parse_suggestions,
    suggest_summary,
    suggest_tags,
)
from hugin.normalizer import (
    MAX_TAG_WORDS, detect_language, is_valid_tag, normalize_tag, normalize_tags, strip_accents,
)
from hugin.scanner import Post, format_pool_for_prompt, parse_date
from hugin import prompts
from hugin.project import load_project
from hugin.log import log_exception, log_info
from hugin.state import mark_processed, save_state, get_last_post, set_last_post
from hugin.writer import stamp_lastmod_file, write_keywords_block, write_summary, write_tags
from hugin.migrations import parse_profile
from rich.text import Text
from rich.table import Table
from rich.style import Style
import numpy as np
from hugin.authors import ordered_authors
from hugin.authors import post_author
from hugin.drafting import has_enough_samples, is_published, source_text
from dataclasses import replace
from hugin.redirects import find_redirects_file
import httpx
from hugin.git import pending_changes, repo_root
from hugin.git import git_sync
from hugin.hugo import slugify
from hugin.writer import create_post
import frontmatter as fm
from hugin.trash import move_to_trash, trash_location
from hugin.redirects import append_redirect
from rich.markup import escape

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

STATE_BROWSING = "browsing"
STATE_LOADING = "loading"
STATE_REVIEWING = "reviewing"

# Post list orders, cycled with O: key name -> label shown when picked
SORT_MODES = {
    "default": "drafts first, then published date",
    "date": "published date",
    "lastmod": "last modified",
}


def _same_url(a: str, b: str) -> bool:
    return a.strip().rstrip("/") == b.strip().rstrip("/")


def _read_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _day(value) -> str:
    """A frontmatter date as YYYY-MM-DD, or blank when missing or unparseable."""
    dt = parse_date(value)
    return dt.strftime("%Y-%m-%d") if dt else ""



def _context_markup(before: str, anchor: str, after: str) -> str:
    """A link's surrounding text with the anchor highlighted; the post's text is
    data, not markup (a draft's [img]…[/img] prompt would break the parser)."""
    return f"[dim]{escape(before)}[/dim][bold reverse]{escape(anchor)}[/bold reverse][dim]{escape(after)}[/dim]"

class PostTable(DataTable):
    """Post list that treats a click during search as one gesture.

    Textual moves focus on mouse-down, so leaving the search bar restores the
    full list between press and click: the click would land on whatever post
    now sits under the pointer. The press picks from the filtered rows instead,
    and the click that follows is dropped.
    """

    searching = False
    _drop_click = False

    def _on_mouse_down(self, event: events.MouseDown) -> None:
        self._drop_click = self.searching
        row = event.style.meta.get("row")
        if self.searching and row is not None and row >= 0:
            self.move_cursor(row=row)

    def _on_click(self, event: events.Click) -> None:
        if self._drop_click:
            self._drop_click = False
            event.prevent_default()


class ClickableLink(Static, can_focus=True):
    """A focusable, clickable text that triggers navigation."""

    BINDINGS = [("enter", "activate", "Go")]

    DEFAULT_CSS = """
    ClickableLink {
        height: auto;
    }
    ClickableLink:focus {
        text-style: bold reverse;
    }
    """

    def __init__(self, text: str, post_index: int) -> None:
        super().__init__(f"[underline]{text}[/underline]")
        self.post_index = post_index

    def on_click(self) -> None:
        self._go()

    def action_activate(self) -> None:
        self._go()

    def _go(self) -> None:
        screen = self.screen
        if hasattr(screen, "_navigate_to_post"):
            screen._navigate_to_post(self.post_index)


class ConfirmClearScreen(ModalScreen[bool]):
    """Confirm cache clear and restart."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    ConfirmClearScreen {
        align: center middle;
    }

    #confirm-modal {
        width: 50;
        height: auto;
        border: solid $warning;
        background: $surface;
        padding: 1 2;
    }

    #confirm-modal Label {
        text-style: bold;
        margin-bottom: 1;
    }

    #confirm-buttons {
        height: auto;
        margin-top: 1;
    }

    #confirm-buttons Button {
        margin: 0 1;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-modal"):
            yield Label("Clear all caches and restart?")
            yield Static("Embedding cache will be rebuilt on restart.")
            with Horizontal(id="confirm-buttons"):
                yield Button("Clear & Restart", id="btn-confirm", variant="warning")
                yield Button("Cancel", id="btn-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "btn-confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)


def _convention(settings: ImagesSettings) -> "images.Convention":
    return images.Convention(settings.dir, settings.url, settings.date_folders)


class ConfirmGitSyncScreen(ModalScreen[bool]):
    """Confirm git sync (pull + push)."""

    BINDINGS = [
        ("y", "yes", "Yes"),
        ("n", "no", "No"),
        ("escape", "no", "No"),
    ]

    DEFAULT_CSS = """
    ConfirmGitSyncScreen {
        align: center middle;
    }

    #gitsync-modal {
        width: 72;
        height: auto;
        max-height: 90%;
        border: solid $accent;
        background: $surface;
        padding: 1 2;
    }

    #gitsync-modal Label {
        text-style: bold;
        margin-bottom: 1;
    }

    #gitsync-buttons {
        height: auto;
        margin-top: 1;
    }

    #gitsync-buttons Button {
        margin: 0 1;
    }
    """

    MAX_LISTED = 12

    def __init__(self, changes: list[str] | None = None) -> None:
        super().__init__()
        self._changes = changes or []

    def compose(self) -> ComposeResult:
        with Vertical(id="gitsync-modal"):
            yield Label("Sync repository with GitHub?")
            yield Static("Will commit local changes, pull --rebase, then push.")
            if self._changes:

                shown = self._changes[: self.MAX_LISTED]
                lines = "\n".join(escape(line) for line in shown)
                more = len(self._changes) - len(shown)
                if more > 0:
                    lines += f"\n…and {more} more"
                yield Static(f"\nTo be committed:\n{lines}", id="gitsync-changes")
            with Horizontal(id="gitsync-buttons"):
                yield Button("Yes", id="btn-yes", variant="primary")
                yield Button("No", id="btn-no")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "btn-yes")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class GitSyncResultScreen(ModalScreen):
    """Shows the result of a git sync operation."""

    BINDINGS = [("escape", "close", "Close"), ("enter", "close", "Close")]

    DEFAULT_CSS = """
    GitSyncResultScreen {
        align: center middle;
    }

    #gitresult-modal {
        width: 70;
        height: auto;
        max-height: 80%;
        border: solid $accent;
        background: $surface;
        padding: 1 2;
    }

    #gitresult-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #gitresult-output {
        margin-bottom: 1;
        color: $text-muted;
    }

    #gitresult-close {
        margin-top: 1;
    }
    """

    def __init__(self, success: bool, output: str, needs_reload: bool = False) -> None:
        super().__init__()
        self._success = success
        self._output = output
        self._needs_reload = needs_reload

    def compose(self) -> ComposeResult:
        title = "Sync complete" if self._success else "Sync failed"
        with Vertical(id="gitresult-modal"):
            yield Label(title, id="gitresult-title")
            yield Static(self._output or "(no output)", id="gitresult-output")
            if self._needs_reload:
                yield Static("App will reload to pick up new posts.")
            yield Button("Close", id="btn-close", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(self._needs_reload)

    def action_close(self) -> None:
        self.dismiss(self._needs_reload)


class NewPostScreen(ModalScreen[tuple[str, str | None] | None]):
    """Ask for a filename and the post's author, then create a new blank post.

    Dismisses with (filename, author); author is None on a blog without authors.
    """

    BINDINGS = [
        ("escape", "cancel", "Cancel"),
        ("enter", "confirm", "Create"),
    ]

    DEFAULT_CSS = """
    NewPostScreen {
        align: center middle;
    }

    #newpost-modal {
        width: 60;
        height: auto;
        border: solid $accent;
        background: $surface;
        padding: 1 2;
    }

    #newpost-buttons {
        height: auto;
        margin-top: 1;
    }

    #newpost-buttons Button {
        margin: 0 1;
    }
    """

    def __init__(self, authors: list[str] | None = None, default_author: str | None = None) -> None:
        super().__init__()
        self._authors = authors or []
        self._author = pick_author(default_author, self._authors)

    def compose(self) -> ComposeResult:
        with Vertical(id="newpost-modal"):
            yield titled("New post filename", Input(placeholder="my-new-post.md", id="newpost-input"))
            if self._authors:
                yield titled("Author", Select(
                    [(a, a) for a in self._authors], value=self._author,
                    allow_blank=False, id="newpost-author",
                ))
            with Horizontal(id="newpost-buttons"):
                yield Button("Create", id="btn-create", variant="primary")
                yield Button("Cancel", id="btn-cancel-new")

    def on_mount(self) -> None:
        self.query_one("#newpost-input", Input).focus()

    def _get_filename(self) -> str:
        name = self.query_one("#newpost-input", Input).value.strip()
        if name and not name.endswith(".md"):
            name += ".md"
        return name

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-create":
            self.action_confirm()
        else:
            self.dismiss(None)

    def action_confirm(self) -> None:
        name = self._get_filename()
        if name:
            author = self.query_one("#newpost-author", Select).value if self._authors else None
            self.dismiss((name, author))

    def action_cancel(self) -> None:
        self.dismiss(None)


class LoadingScreen(ModalScreen):
    """Modal with animated spinner and status message; Esc cancels the work."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    LoadingScreen {
        align: center middle;
    }

    #loading-box {
        width: 60;
        height: 7;
        border: round $accent;
        background: $surface;
        padding: 1 2;
        content-align: center middle;
    }

    #loading-label {
        width: 100%;
        content-align: center middle;
        text-style: bold;
    }

    #loading-hint {
        width: 100%;
        content-align: center middle;
        color: $text-muted;
    }
    """

    def __init__(self, message: str = "Processing...", on_cancel=None) -> None:
        super().__init__()
        self._message = message
        self._on_cancel = on_cancel
        self._frame = 0

    def action_cancel(self) -> None:
        if self._on_cancel is not None:
            self._on_cancel()

    def compose(self) -> ComposeResult:
        with Vertical(id="loading-box"):
            yield Static(
                f"{SPINNER_FRAMES[0]}  {self._message}",
                id="loading-label",
            )
            if self._on_cancel is not None:
                yield Static("Esc to cancel", id="loading-hint")

    def on_mount(self) -> None:
        self._timer = self.set_interval(0.08, self._tick)

    def set_message(self, message: str) -> None:
        self._message = message

    def _tick(self) -> None:
        self._frame += 1
        char = SPINNER_FRAMES[self._frame % len(SPINNER_FRAMES)]
        try:
            self.query_one("#loading-label", Static).update(
                f"{char}  {self._message}"
            )
        except NoMatches:
            pass  # the overlay is closing


_KEY_DISPLAY = {
    "question_mark": "?",
    "comma": ",",
    "escape": "Esc",
}


def _display_key(key: str) -> str:
    """Key label for the help modal; z and Shift+Z must stay distinguishable."""
    if key in _KEY_DISPLAY:
        return _KEY_DISPLAY[key]
    if len(key) == 1 and key.isalpha() and key.isupper():
        return f"Shift+{key}"
    return key


class HelpScreen(ModalScreen):
    """Lists every keybinding of the screen that opened it, hidden or not."""

    BINDINGS = [("escape", "close", "Close"), ("question_mark", "close", "Close")]

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
    }

    #help-modal {
        width: 64;
        height: auto;
        max-height: 90%;
        border: solid $accent;
        background: $surface;
        padding: 1 2;
    }

    #help-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #help-list {
        height: auto;
    }

    .help-row {
        height: auto;
    }

    .help-key {
        width: 8;
        color: $accent;
        text-style: bold;
    }

    .help-desc {
        width: 1fr;
    }

    HelpScreen #btn-close {
        margin-top: 1;
    }
    """

    def __init__(self, bindings: list[Binding]) -> None:
        super().__init__()
        # Not `_bindings`: that is Textual's internal BindingsMap.
        self._help_bindings = bindings

    def compose(self) -> ComposeResult:
        with Vertical(id="help-modal"):
            yield Label("Keybindings", id="help-title")
            with VerticalScroll(id="help-list"):
                for binding in self._help_bindings:
                    text = binding.tooltip or binding.description
                    if not text:
                        continue
                    with Horizontal(classes="help-row"):
                        yield Label(_display_key(binding.key), classes="help-key")
                        yield Static(text, classes="help-desc")
            yield Button("Close", id="btn-close", variant="primary")

    def on_mount(self) -> None:
        self._fit_list()

    def on_resize(self) -> None:
        self._fit_list()

    def _fit_list(self) -> None:
        # Modal is capped at 90% of the screen; subtract its chrome (border 2,
        # padding 2, title 2, button 3 + 1 gap) so the list takes all the remaining
        # room and only scrolls when the content really doesn't fit.
        room = int(self.size.height * 0.9) - 10
        self.query_one("#help-list").styles.max_height = max(room, 3)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss()

    def action_close(self) -> None:
        self.dismiss()


class HuginScreen(Screen):
    """Unified screen: tags, summaries, links, editor."""

    BINDINGS = [
        Binding("q", "quit", "Quit", show=False, tooltip="Quit Hugin"),
        Binding("escape", "back", "Back", show=False, tooltip="Go back / cancel an in-progress LLM call"),
        Binding("question_mark", "help", "Help", tooltip="Show all keybindings, including the hidden ones"),
        Binding("t", "tags", "Tags", tooltip="Generate tags with LLM"),
        Binding("k", "keywords", "Kwds", tooltip="Copy the link profile into keywords (hidden taxonomy for related posts, no LLM)"),
        Binding("s", "summary", "Summ", tooltip="Generate summary with LLM"),
        Binding("i", "incoming", "In", tooltip="Find incoming link candidates (embedding only)"),
        Binding("o", "outgoing", "Out", tooltip="Generate outgoing link suggestions (embedding + LLM)"),
        Binding("e", "editor", "Edit", tooltip="Open built-in editor"),
        Binding("E", "external_editor", "Ext", show=False, tooltip="Open post in $HUGIN_EDITOR or $EDITOR"),
        Binding("I", "image_placeholders", "Imgs", show=False, tooltip="List the post's \\[img] placeholders and copy their descriptions"),
        Binding("p", "new_post", "Post", tooltip="Create a new post"),
        Binding("g", "git_sync", "Git", tooltip="Sync repository with GitHub (commit + pull --rebase + push)"),
        Binding("m", "manage_tags", "Mngr", show=False, tooltip="Open tag manager"),
        Binding("d", "direct_links", "Direct", show=False, tooltip="Pick a post directly and insert a link"),
        Binding("z", "amazon", "Amzn", show=False, tooltip="Insert Amazon affiliate link"),
        Binding("Z", "affiliates", "Affil", show=False, tooltip="Edit the affiliate links dictionary"),
        Binding("l", "list_links", "List", show=False, tooltip="List existing links (select to remove)"),
        Binding("b", "broken_links", "Broken", show=False, tooltip="Check for broken links"),
        Binding("u", "suggest", "Sugg", show=False, tooltip="Suggest new post topics with LLM"),
        Binding("w", "news_ideas", "News", show=False, tooltip="News → post ideas (search Google News, generate drafts)"),
        Binding("h", "new_draft", "New draft", show=False, tooltip="Have the LLM write a new draft post in your voice"),
        Binding("R", "refactor_post", "Refactor", show=False, tooltip="Rewrite the current post as a new draft with the LLM"),
        Binding("n", "pick_engine", "Engine", show=False, tooltip="Select LLM engine and model (t there: engine per task)"),
        Binding("c", "clear_caches", "Clr", show=False, tooltip="Clear embedding cache and restart"),
        Binding("r", "redirects", "Redirs", show=False, tooltip="Manage URL redirects (_redirects file)"),
        Binding("X", "delete_post", "Delete", show=False, tooltip="Delete the current post (with confirmation)"),
        Binding("comma", "project_settings", "Sett", show=False, tooltip="Project settings"),
        Binding("O", "cycle_sort", "Sort", show=False, tooltip="Sort posts: default → published date → last modified"),
    ]

    DEFAULT_CSS = """
    #banner {
        height: auto;
        content-align: left middle;
        text-style: bold;
        color: $accent;
        padding: 0 1;
        margin-bottom: 1;
    }

    #review-container {
        height: 1fr;
    }

    #post-list-panel {
        width: 3fr;
        border-right: solid $accent;
    }

    #post-table {
        height: 1fr;
    }

    #detail-panel {
        width: 2fr;
        padding: 1;
        overflow-y: auto;
    }

    #detail-panel > * {
        height: auto;
    }

    #suggested-tags-container {
        height: auto;
    }

    #suggested-tags-container Checkbox {
        height: auto;
    }

    .outgoing-context {
        margin-left: 4;
        height: auto;
    }

    .outgoing-url {
        color: $text-muted;
        margin-left: 4;
        margin-bottom: 1;
    }

    .incoming-link {
        height: auto;
    }

    .section-label {
        margin-top: 1;
        text-style: bold;
    }

    #engine-label {
        color: $text-muted;
        margin-bottom: 1;
    }

    #review-container Field.manual-tags {
        margin-top: 1;
    }

    #post-buttons {
        height: auto;
        margin-top: 1;
        margin-bottom: 1;
    }

    #btn-copy-body, #btn-goto-original {
        margin-left: 1;
    }

    #review-buttons {
        height: auto;
        margin-top: 1;
    }

    .hidden {
        display: none;
    }

    #search-bar {
        height: 3;
        border: tall transparent;
        background: $panel;
    }

    #draft-counts {
        height: 1;
        color: $text-muted;
        padding: 0 1;
        margin-top: 1;
    }

    #search-bar:focus {
        border: tall $accent;
    }

    """

    BANNER = """\
  _  _           _
 | || |_  _ __ _(_)_ _
 | __ | || / _` | | ' \\
 |_||_|\\_,_\\__, |_|_||_|
           |___/"""

    def __init__(
        self,
        posts: list[Post],
        all_posts: list[Post],
        engine: Engine,
        pool: dict[str, int],
        state: dict,
        directory: Path,
        config: HuginConfig,
        site: HugoSite,
        index: EmbeddingIndex,
    ) -> None:
        super().__init__()
        self.posts = posts
        self.all_posts = all_posts
        self.engine = engine
        self.pool = pool
        self.state = state
        self.directory = directory
        self.config = config
        self.site = site
        self.index = index
        self.current_index = 0
        self.suggested_tags: list[str] = []
        self._existing_checkboxes: list[Checkbox] = []
        self._suggested_checkboxes: list[Checkbox] = []
        self._outgoing_checkboxes: list[Checkbox] = []
        self._listed_links: list[dict] = []
        self._row_keys: list[str] = []
        self._spinning_row: int | None = None
        self._done_rows: set[int] = set()
        self._state = STATE_BROWSING
        self._mode = ""
        self._suggested_summary = ""
        self._suggested_topics: list[str] = []
        self._incoming_index: dict[str, int] = {}
        self._session_outgoing: dict[str, list[dict]] = {}
        self._loading_screen: LoadingScreen | None = None
        self._project = load_project(directory)
        # Inbox images moved this session -> their links (a translation may paste the same one)
        self._adopted_images: dict[Path, str] = {}
        self._search_mode: bool = False
        self._search_base: list = []  # full self.posts saved during search
        self._sort_mode = "default"

    @property
    def _words_per_link(self) -> int:
        """Effective words-per-link: project override or global default."""
        wpl = self._project.links.words_per_link
        return wpl if wpl > 0 else self.config.links.words_per_link

    def compose(self) -> ComposeResult:
        yield Static(
            f"{self.BANNER}   [dim]{escape(current_version().short())}[/dim]", id="banner"
        )

        with Horizontal(id="review-container"):
            with Vertical(id="post-list-panel"):
                yield Input(placeholder="/ to search", id="search-bar")
                yield Static("", id="draft-counts")
                table = PostTable(id="post-table", cursor_type="row", zebra_stripes=True)
                yield table

            with Vertical(id="detail-panel"):
                yield Static("", id="engine-label")
                yield Label(id="progress-label")
                yield Static("", id="post-meta")
                with Horizontal(id="post-buttons"):
                    yield Button("Copy .md to clipboard", id="btn-copy-post")
                    yield Button("Copy body", id="btn-copy-body")
                    yield Button("Go to original", id="btn-goto-original", classes="hidden")
                yield Label("", classes="section-label", id="section-header")
                yield Vertical(id="suggested-tags-container")
                # The Field is what gets hidden, or its empty border would stay on screen
                yield titled("Manual tags", Input(
                    placeholder="comma-separated",
                    id="manual-tags-input",
                ), classes="manual-tags hidden")
                with Horizontal(id="review-buttons", classes="hidden"):
                    yield Button("Apply", id="btn-apply", variant="primary")
                    yield Button("Skip", id="btn-skip")

        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#post-table", DataTable)
        table.add_column("Published", key="date", width=10)
        table.add_column("Modified", key="lastmod", width=10)
        table.add_column("", key="status", width=1)
        table.add_column("Post", key="title")

        for i, post in enumerate(self.posts):
            table.add_row(*self._row_cells(post), key=f"post-{i}")
            self._row_keys.append(f"post-{i}")

        self._build_incoming_index()
        self._update_engine_label()
        self._update_draft_counts()

        # Restore last selected post
        last = get_last_post(self.state)
        if last:
            for i, post in enumerate(self.posts):
                if post.filename == last:
                    self.current_index = i
                    table.move_cursor(row=i)
                    break

        self._update_detail_panel()
        table.focus()

    # --- Incoming index ---

    def _build_incoming_index(self) -> None:
        counts: dict[str, int] = {}
        for post in self.all_posts:
            for url in extract_existing_links(post.content):
                counts[url] = counts.get(url, 0) + 1
        self._incoming_index = counts

    # --- Loading overlay ---

    def _start_spinner(self, index: int, message: str = "Processing...") -> None:
        self._spinning_row = index
        self._loading_screen = LoadingScreen(message, on_cancel=self.action_back)
        self.app.push_screen(self._loading_screen)

    def _stop_spinner(self, done: bool = False) -> None:
        if self._spinning_row is not None and done:
            table = self.query_one("#post-table", DataTable)
            table.update_cell(self._row_keys[self._spinning_row], "status", "✓")
            self._done_rows.add(self._spinning_row)
        self._spinning_row = None
        if self._loading_screen is not None:
            try:
                self._loading_screen.dismiss()
            except (ScreenError, ScreenStackError):
                pass  # already closed (e.g. cancelled with Esc)
            self._loading_screen = None

    def _set_spinner_message(self, message: str) -> None:
        if self._loading_screen is not None:
            self._loading_screen.set_message(message)

    def _mark_table_row(self, index: int, symbol: str) -> None:
        table = self.query_one("#post-table", DataTable)
        table.update_cell(self._row_keys[index], "status", symbol)

    # --- Engine ---

    def _update_engine_label(self) -> None:
        label = self.query_one("#engine-label", Static)
        text = f"Engine: {self.engine.id} ({self.engine.model})"
        routes = routing_summary()
        if routes:
            text += f" · {routes}"
        label.update(escape(text))

    def action_pick_engine(self) -> None:
        if self._state != STATE_BROWSING:
            return
        engines = load_engines()

        def on_pick(engine: Engine | None) -> None:
            if engine is not None:
                self.engine = engine
                save_last_engine(engine)
                self.notify(f"Engine: {engine.id} ({engine.model})")
            self._update_engine_label()  # also after the engine per task changed

        self.app.push_screen(EnginePickerScreen(engines, self.engine.id, self.engine.model), on_pick)

    # --- Navigation ---

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        # While an LLM call runs the table is covered by the loading modal.
        # Anywhere else, moving the cursor means "work on that post": leaving
        # a review open would keep acting on the previous one.
        if self._state == STATE_LOADING:
            return
        if event.cursor_row is not None and event.cursor_row != self.current_index:
            self._state = STATE_BROWSING
            self.current_index = event.cursor_row
            self._sync_from_disk(self.current_index)
            self._update_detail_panel()

    def _leave_review(self) -> None:
        """Drop the open suggestions and act on the post under the cursor."""
        self._stop_spinner()
        self._state = STATE_BROWSING
        cursor = self.query_one("#post-table", DataTable).cursor_row
        if cursor is not None and 0 <= cursor < len(self.posts):
            self.current_index = cursor
        self._update_detail_panel()

    def _navigate_to_post(self, index: int) -> None:
        if 0 <= index < len(self.posts):
            self.current_index = index
            self._state = STATE_BROWSING
            table = self.query_one("#post-table", DataTable)
            table.move_cursor(row=index)
            self._update_detail_panel()

    def _find_post_index(self, abs_path: str) -> int | None:
        for i, post in enumerate(self.posts):
            if str(post.path.resolve()) == abs_path:
                return i
        return None

    # --- Detail panel ---

    def _update_detail_panel(self) -> None:

        post = self.posts[self.current_index]
        total = len(self.posts)

        self.query_one("#progress-label", Label).update(
            f"{self.current_index + 1}/{total} — {post.filename}"
        )

        meta = post.metadata
        css_vars = self.app.get_css_variables()
        accent = self.app.current_theme.accent if hasattr(self.app, "current_theme") else "cyan"
        stripe_bg = css_vars.get("surface-darken-1", "#2d2d2d")

        table = Table(
            show_header=False, box=None, padding=(0, 1, 0, 0),
            row_styles=["", f"on {stripe_bg}"],
        )
        table.add_column("Field", style=f"bold {accent}", no_wrap=True)
        table.add_column("Value")
        table.add_column("")

        skip_last = ("description", "tags")
        for key, value in meta.items():
            if key in skip_last:
                continue
            row = self._format_meta_value(value)
            if row is not None:
                self._add_field_row(table, key, row)

        desc = meta.get("description", "")
        if desc:
            self._add_field_row(
                table, "description", f"{desc} ({len(str(desc))} chars)", "description"
            )
        tags = meta.get("tags")
        if tags:
            self._add_field_row(table, "tags", ", ".join(str(t) for t in tags), "tags")
        elif tags is not None:
            table.add_row("tags", "(none)")

        # Link counts
        existing_links = extract_existing_links(post.content)
        outgoing_count = len(existing_links)
        affiliate_count = sum(1 for url in existing_links if _is_affiliate_url(url))
        word_count = len(post.content.split())
        budget = min(
            self.config.links.max_per_post,
            math.floor(word_count / self._words_per_link),
        )
        post_url = self.index.get_post_url(post)
        incoming_count = self._incoming_index.get(post_url, 0) if post_url else 0

        affiliate_label = f" ({affiliate_count} aff)" if affiliate_count else ""
        table.add_row("links out", f"{outgoing_count}/{budget}{affiliate_label}")
        table.add_row("links in", str(incoming_count))

        if budget == 0:
            table.add_row("outgoing", "[bold red]too short[/bold red]")
        elif self.index.has_no_outgoing(post):
            table.add_row("outgoing", "[dim]no opportunities[/dim]")

        link_keywords = self.index.get_link_keywords(post)
        if link_keywords:
            table.add_row("link profile", Text(link_keywords))

        self.query_one("#post-meta", Static).update(table)
        self.query_one("#btn-goto-original", Button).set_class(
            not meta.get("refactor_of"), "hidden"
        )
        # Actions change title and lastmod in memory; keep the row in step
        self._refresh_row(self.current_index)
        self._clear_action_area()

    def _row_cells(self, post: Post) -> tuple:
        """Cells of a post-list row: published, modified, status, title."""
        title = post.metadata.get("title", post.filename)
        if post.metadata.get("draft"):
            cell = Text(f"[DRAFT] {title}", style="dim")
        elif future_lastmod.is_scheduled(post.metadata):
            cell = Text(title, style="cyan")
        else:
            cell = Text(title)
        status = "—" if self.index.has_no_outgoing(post) else " "
        return _day(post.metadata.get("date")), _day(post.metadata.get("lastmod")), status, cell

    def _refresh_row(self, index: int) -> None:
        if not 0 <= index < len(self._row_keys):
            return
        table = self.query_one("#post-table", DataTable)
        published, modified, _, title = self._row_cells(self.posts[index])
        key = self._row_keys[index]
        table.update_cell(key, "title", title)
        table.update_cell(key, "date", published)
        table.update_cell(key, "lastmod", modified)

    def _update_draft_counts(self) -> None:
        """Show how many of the listed posts are drafts and how many are published.

        Counts cover the full list; during a search the table holds the filtered
        subset, so the totals come from the base saved when the search opened.
        """
        posts = self._search_base if self._search_mode else self.posts
        drafts = sum(1 for p in posts if p.metadata.get("draft"))
        self.query_one("#draft-counts", Static).update(
            f"Drafts: {drafts} · Published: {len(posts) - drafts}"
        )

    # --- Sorting ---

    def _sort_key(self, post: Post):
        published = parse_date(post.metadata.get("date")) or datetime.min
        if self._sort_mode == "lastmod":
            return parse_date(post.metadata.get("lastmod")) or datetime.min
        if self._sort_mode == "date":
            return published
        return (bool(post.metadata.get("draft", False)), published)

    def action_cycle_sort(self) -> None:
        """Reorder the post list, newest first: default → published → modified."""
        if self._state != STATE_BROWSING or self._search_mode or not self.posts:
            return
        modes = list(SORT_MODES)
        self._sort_mode = modes[(modes.index(self._sort_mode) + 1) % len(modes)]
        selected = self.posts[self.current_index]
        self.posts.sort(key=self._sort_key, reverse=True)
        self._rebuild_post_table()
        index = next(i for i, p in enumerate(self.posts) if p.path == selected.path)
        self._navigate_to_post(index)
        self.notify(f"Sorted by {SORT_MODES[self._sort_mode]}")

    @staticmethod
    def _add_field_row(table, key: str, display: str, field: str | None = None) -> None:
        """Add a frontmatter row with a click-to-copy icon.

        Single place that gives every frontmatter field its copy button.
        """

        field = field or key
        # Values are data, not markup: a draft's prompt may hold [img]…[/img]
        icon = Text(
            "⧉", style=Style(dim=True, meta={"@click": f"screen.copy_field({field!r})"})
        )
        table.add_row(key, Text(display), icon)

    def action_copy_field(self, key: str) -> None:
        """Copy the raw value of a frontmatter field to the clipboard."""
        value = self._format_meta_value(self.posts[self.current_index].metadata.get(key))
        if value is None:
            return
        self._copy_to_clipboard(value)
        self.notify(f"Copied {key}")

    @staticmethod
    def _format_meta_value(value) -> str | None:
        if value is None or value == "":
            return None
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        return str(value)

    def _clear_action_area(self) -> None:
        self.suggested_tags = []
        self._suggested_summary = ""
        self._existing_checkboxes = []
        self._suggested_checkboxes = []
        self._outgoing_checkboxes = []
        self._listed_links = []
        self._suggested_topics = []
        self._mode = ""

        container = self.query_one("#suggested-tags-container")
        container.remove_children()
        self.query_one("#section-header", Label).update("")
        manual_input = self.query_one("#manual-tags-input", Input)
        manual_input.value = ""
        manual_input.parent.add_class("hidden")
        self.query_one("#review-buttons").add_class("hidden")
        self.query_one("#btn-apply", Button).variant = "primary"

    # --- Context extraction (for link display) ---

    @staticmethod
    def _extract_context(content: str, anchor: str, chars: int = 80) -> tuple[str, str]:
        pos = _find_whole_word(content, anchor)
        if pos == -1:
            pos = content.find(anchor)
        if pos == -1:
            return ("", "")

        start = max(0, pos - chars)
        end = min(len(content), pos + len(anchor) + chars)

        before = content[start:pos]
        after = content[pos + len(anchor):end]

        if start > 0:
            space = before.find(" ")
            if space != -1:
                before = before[space + 1:]
            before = "…" + before

        if end < len(content):
            space = after.rfind(" ")
            if space != -1:
                after = after[:space]
            after = after + "…"

        before = before.replace("\n", " ")
        after = after.replace("\n", " ")
        return (before, after)

    # === TAGS ===

    def action_tags(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()
        self._state = STATE_LOADING
        post = self.posts[self.current_index]
        self._clear_action_area()
        self._mode = "tags"
        self._start_spinner(self.current_index, "Generating tags...")
        self._call_llm_tags(post)

    @work(exclusive=True)
    async def _call_llm_tags(self, post: Post) -> None:
        pool_str = format_pool_for_prompt(self.pool)
        try:
            raw_tags = await suggest_tags(
                self.engine, post.metadata, post.content, pool_str,
            )
            rejected: list[str] = []
            normalized = normalize_tags(raw_tags, post.tags, self.pool, rejected)
            self._display_tags(normalized)
            if rejected:
                self.notify(
                    f"Refused (more than {MAX_TAG_WORDS} words): " + ", ".join(rejected),
                    severity="warning", timeout=10,
                )
        except Exception as e:  # UI boundary: show it, keep the traceback in the log
            log_exception("llm request")
            self._display_error(self._format_error(e))

    def _display_tags(self, tags: list[str]) -> None:
        self._state = STATE_REVIEWING
        self._stop_spinner()
        self.suggested_tags = tags
        self._existing_checkboxes = []
        self._suggested_checkboxes = []

        container = self.query_one("#suggested-tags-container")
        container.remove_children()

        post = self.posts[self.current_index]

        if post.tags:
            container.mount(Label("Existing:", classes="section-label"))
            for tag in post.tags:
                cb = Checkbox(escape(tag), value=True)
                self._existing_checkboxes.append(cb)
                container.mount(cb)

        if tags:
            container.mount(Label("Suggested:", classes="section-label"))
            existing_lower = {t.lower() for t in self.pool}
            for tag in tags:
                is_new = tag.lower() not in existing_lower
                label = f"✨ {tag}" if is_new else tag
                cb = Checkbox(escape(label), value=True)
                self._suggested_checkboxes.append(cb)
                container.mount(cb)

        self.query_one("#section-header", Label).update("")
        manual_input = self.query_one("#manual-tags-input", Input)
        manual_input.placeholder = "comma-separated"
        manual_input.parent.remove_class("hidden")
        self.query_one("#review-buttons").remove_class("hidden")
        self.query_one("#btn-apply", Button).label = "Apply"
        self.query_one("#btn-apply", Button).focus()

    def _apply_tags(self) -> None:
        post = self.posts[self.current_index]

        kept = [cb.label.plain for cb in self._existing_checkboxes if cb.value]
        added = [
            cb.label.plain.removeprefix("✨ ")
            for cb in self._suggested_checkboxes if cb.value
        ]
        removed = [cb.label.plain for cb in self._existing_checkboxes if not cb.value]

        manual_raw = self.query_one("#manual-tags-input", Input).value
        manual = [
            normalize_tag(t, strip_articles=False)
            for t in manual_raw.split(",")
            if t.strip()
        ]
        manual = [t for t in manual if t]
        too_long = [t for t in manual if not is_valid_tag(t)]
        if too_long:
            self.notify(
                f"Tags can have at most {MAX_TAG_WORDS} words: " + ", ".join(too_long),
                severity="warning", timeout=10,
            )
            return

        final_tags = kept + added + manual

        write_tags(post.path, final_tags)
        mark_processed(self.state, post.filename)
        save_state(self.directory, self.state)

        for tag in removed:
            if tag in self.pool:
                self.pool[tag] = max(0, self.pool[tag] - 1)
        for tag in added + manual:
            self.pool[tag] = self.pool.get(tag, 0) + 1

        post.tags = final_tags
        post.metadata["tags"] = final_tags
        self._stop_spinner(done=True)

        parts = []
        if added:
            parts.append(f"+{len(added)}")
        if manual:
            parts.append(f"+{len(manual)} manual")
        if removed:
            parts.append(f"-{len(removed)}")
        msg = ", ".join(parts) if parts else "no changes"
        self.notify(f"{post.filename}: {msg}")

        self._state = STATE_BROWSING
        self._update_detail_panel()
        self.query_one("#post-table", DataTable).focus()

    # === KEYWORDS (hidden taxonomy for related-posts) ===

    def action_keywords(self) -> None:
        """Copy the post's link profile into its keywords field. No LLM call."""
        if self._state != STATE_BROWSING or not self.posts:
            return
        self._sync_current_post()
        post = self.posts[self.current_index]
        terms = parse_profile(self.index.get_link_keywords(post))
        if not terms:
            self.notify("No link profile for this post yet. Press o to build one.", severity="warning")
            return
        self._write_keywords(post, terms)
        mark_processed(self.state, post.filename)
        save_state(self.directory, self.state)
        self.notify(f"{post.filename}: {len(terms)} keywords from the link profile")
        self._update_detail_panel()

    def _write_keywords(self, post: Post, terms: list[str]) -> None:
        """Write `terms` as the post's keywords, keeping the in-memory copy in step."""
        write_keywords_block(post.path, terms)
        post.metadata["keywords"] = terms
        post.mtime = post.path.stat().st_mtime  # our own write: no reload needed

    # === SUMMARY ===

    def action_summary(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()
        self._state = STATE_LOADING
        post = self.posts[self.current_index]
        self._clear_action_area()
        self._mode = "summary"
        self._start_spinner(self.current_index, "Generating summary...")
        self._call_llm_summary(post)

    @work(exclusive=True)
    async def _call_llm_summary(self, post: Post) -> None:
        try:
            summary = await suggest_summary(
                self.engine, post.metadata, post.content,
                words=self._project.summary.words,
                style=self._project.summary.style,
            )
            self._display_summary(summary)
        except Exception as e:  # UI boundary: show it, keep the traceback in the log
            log_exception("llm request")
            self._display_error(self._format_error(e))

    def _display_summary(self, summary: str) -> None:
        self._state = STATE_REVIEWING
        self._stop_spinner()
        self._suggested_summary = summary

        container = self.query_one("#suggested-tags-container")
        container.remove_children()

        post = self.posts[self.current_index]
        current_desc = post.metadata.get("description", "")

        if current_desc:
            container.mount(Label("[dim]Current:[/dim]", classes="section-label"))
            container.mount(Static(""))
            container.mount(Static(f"[dim]{escape(str(current_desc))} ({len(str(current_desc))} chars)[/dim]"))

        ta = TextArea(summary, id="summary-editor")
        ta.styles.height = "auto"
        ta.styles.min_height = 1
        ta.styles.max_height = 4
        container.mount(titled("Edit summary", ta))
        container.mount(Static(f"({len(summary)} chars)", id="summary-char-count", classes="meta-desc"))

        self.query_one("#section-header", Label).update("")
        self.query_one("#review-buttons").remove_class("hidden")
        self.query_one("#btn-apply", Button).label = "Apply"
        ta.focus()
        self.query_one("#btn-apply", Button).focus()

    def _apply_summary(self) -> None:
        post = self.posts[self.current_index]

        try:
            ta = self.query_one("#summary-editor", TextArea)
            final_summary = ta.text.strip()
        except NoMatches:
            final_summary = self._suggested_summary

        if not final_summary:
            self.notify("Summary is empty.", severity="warning")
            return

        write_summary(post.path, final_summary)
        post.metadata["description"] = final_summary
        self._stop_spinner(done=True)
        self.notify(f"{post.filename}: summary updated")

        self._state = STATE_BROWSING
        self._update_detail_panel()
        self.query_one("#post-table", DataTable).focus()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == "summary-editor":
            try:
                counter = self.query_one("#summary-char-count", Static)
                chars = len(event.text_area.text.strip())
                if chars > MAX_SUMMARY_CHARS:
                    counter.update(f"[bold red]({chars} chars — over {MAX_SUMMARY_CHARS})[/bold red]")
                else:
                    counter.update(f"({chars} chars)")
            except NoMatches:
                pass

    # === INCOMING LINKS ===

    def action_incoming(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        self._clear_action_area()
        post = self.posts[self.current_index]
        existing_urls = set(extract_existing_links(post.content)) | self._replaced_urls()
        results = self.index.find_similar(
            post,
            n=self.config.links.candidates,
            exclude_urls=existing_urls,
        )
        self._show_incoming(results)
        self.notify(f"{len(results)} potential incoming links found")

    def _show_incoming(self, results: list[dict]) -> None:
        container = self.query_one("#suggested-tags-container")
        container.remove_children()
        header = self.query_one("#section-header", Label)

        if not results:
            header.update("")
            return

        header.update("Possible incoming links:")
        for item in results:
            post_index = self._find_post_index(item["path"])
            if post_index is not None:
                link = ClickableLink(item["title"], post_index)
                link.add_class("incoming-link")
                container.mount(link)
            else:
                container.mount(Static(item["title"]))

    # === OUTGOING LINKS ===

    def action_outgoing(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        self._clear_action_area()
        post = self.posts[self.current_index]
        word_count = len(post.content.split())
        budget = min(
            self.config.links.max_per_post,
            math.floor(word_count / self._words_per_link),
        )

        if budget == 0:
            self.index.mark_no_outgoing(post)
            self._mark_table_row(self.current_index, "—")
            self.notify("Post too short for link suggestions under current policy.")
            return

        self._state = STATE_LOADING
        self._mode = "outgoing"
        self._start_spinner(self.current_index, "Finding outgoing links...")
        self.query_one("#section-header", Label).update("Querying LLM...")
        self._run_outgoing(post, budget)

    def action_direct_links(self) -> None:
        """Open post picker for manual link target selection."""
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        post = self.posts[self.current_index]
        word_count = len(post.content.split())
        budget = min(
            self.config.links.max_per_post,
            math.floor(word_count / self._words_per_link),
        )

        if budget == 0:
            self.notify("Post too short for link suggestions under current policy.")
            return

        def on_pick(selected: list[dict] | None) -> None:
            if not selected:
                return
            self._clear_action_area()
            self._state = STATE_LOADING
            self._mode = "outgoing"
            self._start_spinner(self.current_index, "Finding anchors...")
            self.query_one("#section-header", Label).update("Querying LLM...")
            self._run_outgoing_manual(post, budget, selected)

        def url_fn(meta, fname):
            return self.site.post_url(meta, fname)

        replaced = {p.path for p in self._replaced_posts()}
        self.app.push_screen(
            PostPickerScreen([p for p in self.all_posts if p.path not in replaced], post, url_fn),
            on_pick,
        )

    def action_affiliates(self) -> None:
        """Open the affiliate links editor."""
        if self._state != STATE_BROWSING:
            return

        self.app.push_screen(AffiliatesScreen())

    def action_amazon(self) -> None:
        """Insert affiliate links from the keyword dictionary."""
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        affiliates = load_affiliates()
        if not affiliates:
            self.notify("No affiliates configured. Edit ~/.hugin/affiliates.toml")
            return

        post = self.posts[self.current_index]
        existing_urls = extract_existing_links(post.content)
        existing_normalized = {u.rstrip("/") for u in existing_urls}
        zones = find_protected_zones(post.content)

        # Find dictionary keywords that appear in the body
        matches = []
        already_linked = 0
        for keyword, url in affiliates.items():
            if url.rstrip("/") in existing_normalized:
                already_linked += 1
                continue
            pos = _find_whole_word(post.content, keyword)
            if pos != -1 and not is_in_protected_zone(pos, len(keyword), zones):
                matches.append({"anchor_text": keyword, "target_url": url})

        if not matches:
            if already_linked:
                self.notify("All possible affiliate links are already added to this post.")
            else:
                self.notify("No affiliate keyword matches in this post.")
            return

        self._clear_action_area()
        abs_path = str(post.path.resolve())
        for m in matches:
            m["_manual"] = True
        self._session_outgoing[abs_path] = matches
        self._state = STATE_REVIEWING
        self._mode = "outgoing"
        self._show_outgoing(matches)
        self.notify(f"{len(matches)} affiliate matches found")

    async def _find_anchors(
        self, post: Post, candidates: list[dict], existing_urls: set[str],
    ) -> list[dict]:
        """Let the LLM choose each anchor in the body, from the target's keywords.

        A candidate without link keywords is skipped: they are the only
        description of the target the LLM gets. Anchors are checked against the
        body (verbatim, with small fixes); a phrase that does not exist is
        re-asked once. Returns suggestions with anchor_text and target_url.
        """
        existing_normalized = {u.rstrip("/") for u in existing_urls}
        max_words = self.config.links.max_anchor_words
        zones = find_protected_zones(post.content)

        asked = []
        for c in candidates:
            if c["url"].rstrip("/") in existing_normalized:
                continue
            keywords = self.index.link_keywords_for_path(c["path"])
            if keywords:
                asked.append({**c, "keywords": keywords})
        self._anchor_stats = {
            "llm_asked": len(asked),
            "no_keywords": len(candidates) - len(asked),
            "repaired": 0,
            "retries": 0,
        }
        if not asked:
            return []

        candidates_json = json.dumps([
            {"target_url": c["url"], "keywords": c["keywords"]} for c in asked
        ])
        user_msg = prompts.render(
            "links.anchor_user",
            body=post.content, candidates_json=candidates_json,
        )
        system = prompts.render("links.anchor_system", max_anchor_words=max_words)
        response = await call_llm(self.engine, user_msg, system=system, task="anchors")

        by_url = {c["url"]: c for c in asked}
        entries = []
        seen_targets = set()
        for s in parse_anchor_response(response):
            anchor = (s.get("anchor_text") or "").strip()
            target = s.get("target_url", "")
            if not anchor or target not in by_url or target in seen_targets:
                continue
            if len(anchor.split()) > max_words:
                continue
            seen_targets.add(target)
            entries.append({"anchor": anchor, "target": target})

        # Anchors the LLM paraphrased: fix near-misses locally, re-ask the rest
        to_retry = []
        for e in entries:
            if _find_whole_word(post.content, e["anchor"]) != -1:
                continue
            fixed = repair_anchor(post.content, e["anchor"])
            if fixed and len(fixed.split()) <= max_words:
                e["anchor"] = fixed
                self._anchor_stats["repaired"] += 1
            else:
                to_retry.append(e)
        self._anchor_stats["retries"] = len(to_retry)
        if to_retry:
            responses = await asyncio.gather(*(
                call_llm(self.engine, prompts.render(
                    "links.anchor_retry",
                    anchor_text=e["anchor"],
                    keywords=by_url[e["target"]]["keywords"],
                    url=e["target"], body=post.content,
                ), task="anchors")
                for e in to_retry
            ))
            for e, retry_response in zip(to_retry, responses):
                e["anchor"] = retry_response.strip().strip('"').strip("'")

        validated = []
        for e in entries:
            anchor = e["anchor"]
            if not anchor or len(anchor.split()) > max_words:
                continue
            pos = _find_whole_word(post.content, anchor)
            if pos == -1 or is_in_protected_zone(pos, len(anchor), zones):
                continue
            validated.append({"anchor_text": anchor, "target_url": e["target"]})
        return validated

    def _finish_outgoing(
        self, post: Post, validated: list[dict], mark_empty: bool = False,
    ) -> None:
        """Store results and update UI after anchor finding completes."""
        abs_path = str(post.path.resolve())
        self._session_outgoing[abs_path] = validated

        self._stop_spinner()
        self._state = STATE_REVIEWING if validated else STATE_BROWSING
        self._mode = "outgoing" if validated else ""
        self._show_outgoing(validated)

        if validated:
            self.notify(f"{len(validated)} link suggestions ready")
        elif mark_empty:
            self.index.mark_no_outgoing(post)
            self._mark_table_row(self.current_index, "—")
            self.notify("No natural anchors found for this post.")
        else:
            self.notify("No natural anchors found for selected posts.")

    @work(exclusive=True)
    async def _run_outgoing_manual(
        self, post: Post, budget: int, candidates: list[dict],
    ) -> None:
        """Find anchors for manually selected candidates."""
        try:
            existing_urls = extract_existing_links(post.content)
            self._set_spinner_message(f"Asking the LLM for anchors for {len(candidates)} post(s), in one request...")
            validated = await self._find_anchors(post, candidates, existing_urls)
            for s in validated:
                s["_manual"] = True
            validated = validated[:budget]
            self._finish_outgoing(post, validated)

        except Exception as e:  # UI boundary
            log_exception("incoming links")
            self._stop_spinner()
            self._state = STATE_BROWSING
            self.notify(f"Error: {self._format_error(e)}", severity="error")

    @work(exclusive=True)
    async def _run_outgoing(self, post: Post, budget: int) -> None:
        """Find outgoing links automatically: embed + tags → rerank → LLM anchors from keywords."""
        try:
            timings: list[tuple[str, float]] = []
            t0 = time.perf_counter()

            def lap(name: str) -> None:
                nonlocal t0
                now = time.perf_counter()
                timings.append((name, now - t0))
                t0 = now

            # Step 1: always regenerate link profile on explicit trigger
            self._set_spinner_message("Step 1 — Building link profile...")
            kw_prompt = prompts.render(
                "links.keywords_user",
                title=post.metadata.get("title", post.filename),
                content=post.content[:3000],
            )
            keywords = (await call_llm(self.engine, kw_prompt, system=prompts.text("links.keywords_system"), task="profile")).strip()
            self.index.set_link_keywords(post, self.site.post_url, keywords)
            # Hugo's related posts read `keywords`, so it follows the new profile
            terms = parse_profile(self.index.get_link_keywords(post))
            if terms and terms != post.metadata.get("keywords"):
                self._write_keywords(post, terms)
            lap("profile")

            self._set_spinner_message("Step 2 — Searching similar posts...")
            # Posts a refactor or merge replaces are going away: never link to them
            existing_urls = set(extract_existing_links(post.content)) | self._replaced_urls()
            pre_filter_n = max(self.config.links.candidates * 4, 20)

            # Pool 1: semantic similarity
            semantic = self.index.find_similar(
                post, n=pre_filter_n, exclude_urls=existing_urls,
            )

            # Pool 2: shared-tag candidates (≥2 tags)
            tag_based = self.index.find_by_shared_tags(
                post, n=pre_filter_n // 2, exclude_urls=existing_urls,
            )

            # Merge pools — deduplicate by URL, keep highest score
            seen: dict[str, dict] = {}
            for c in semantic + tag_based:
                url = c["url"]
                if url not in seen or c["score"] > seen[url]["score"]:
                    seen[url] = c
            candidates = sorted(seen.values(), key=lambda x: x["score"], reverse=True)
            lap("search")

            if not candidates:
                self._stop_spinner()
                self._state = STATE_BROWSING
                self.index.mark_no_outgoing(post)
                self._mark_table_row(self.current_index, "—")
                self.notify("No similar posts found.")
                self.query_one("#section-header", Label).update("")
                return

            # Reranking prunes a big pool; on a small blog the similarity
            # order is good enough and the extra LLM call is pure latency
            if (
                len(self.all_posts) >= self.config.links.rerank_min_posts
                and len(candidates) > self.config.links.candidates
            ):
                self._set_spinner_message(f"Step 3/4 — Reranking {len(candidates)} candidates...")
                rerank_json = json.dumps([
                    {
                        "url": c["url"],
                        "keywords": self.index.link_keywords_for_path(c["path"]),
                    }
                    for c in candidates
                ])
                rerank_prompt = prompts.render(
                    "links.rerank_user",
                    title=post.metadata.get("title", post.filename),
                    body=post.content[:2000],
                    candidates_json=rerank_json,
                )
                rerank_response = await call_llm(self.engine, rerank_prompt, system=prompts.text("links.rerank_system"), task="rerank")
                relevant_urls = set(parse_rerank_response(rerank_response))

                # Keep: reranked + mention-boosted; guarantee a minimum of 3 pass through
                reranked = [
                    c for c in candidates
                    if c["url"] in relevant_urls or c.get("score", 0) > 1.0
                ]
                min_candidates = max(3, self.config.links.candidates // 2)
                if len(reranked) < min_candidates:
                    # Supplement with highest-score candidates not yet included
                    included_urls = {c["url"] for c in reranked}
                    extras = [c for c in candidates if c["url"] not in included_urls]
                    reranked += extras[:min_candidates - len(reranked)]
                candidates = reranked
                anchor_step = "Step 4/4"
                lap("rerank")
            else:
                anchor_step = "Step 3/3"

            # Only as many candidates as links could ever be placed (plus
            # slack for anchors that fail validation)
            candidates = candidates[:min(self.config.links.candidates, budget + 2)]

            if not candidates:
                self._stop_spinner()
                self._state = STATE_BROWSING
                self.index.mark_no_outgoing(post)
                self._mark_table_row(self.current_index, "—")
                self.notify("No relevant posts found after reranking.")
                self.query_one("#section-header", Label).update("")
                return

            # LLM anchor finding
            self._set_spinner_message(f"{anchor_step} — Asking the LLM for anchors for {len(candidates)} post(s), in one request...")
            validated = await self._find_anchors(post, candidates, existing_urls)
            lap("anchors")
            validated = [
                s for s in validated
                if check_anchor_viable(
                    post.content, s["anchor_text"],
                    self.config.links.max_per_paragraph,
                )
            ]

            validated = validated[:budget]
            lap("finish")
            stats = getattr(self, "_anchor_stats", {})
            log_info(
                f"outgoing {post.filename}: "
                + ", ".join(f"{n} {t:.1f}s" for n, t in timings)
                + f"; candidates={len(candidates)} {stats}"
            )
            self._finish_outgoing(post, validated, mark_empty=True)

        except Exception as e:  # UI boundary
            log_exception("outgoing links")
            self._stop_spinner()
            self._state = STATE_BROWSING
            self.notify(f"Error: {self._format_error(e)}", severity="error")
            self.query_one("#section-header", Label).update("")

    def _show_outgoing(self, suggestions: list[dict]) -> None:
        post = self.posts[self.current_index]
        container = self.query_one("#suggested-tags-container")
        container.remove_children()
        header = self.query_one("#section-header", Label)
        self._outgoing_checkboxes = []

        if not suggestions:
            header.update("")
            self.query_one("#review-buttons").add_class("hidden")
            return

        header.update("Outgoing link suggestions:")
        url_to_title = {
            entry["url"]: entry.get("title", "")
            for entry in self.index._cache.get("posts", {}).values()
            if "url" in entry
        }
        for item in suggestions:
            anchor = item["anchor_text"]
            url = item["target_url"]
            before, after = self._extract_context(post.content, anchor)
            cb = Checkbox(escape(anchor), value=False)
            self._outgoing_checkboxes.append(cb)
            container.mount(cb)
            container.mount(Static(_context_markup(before, anchor, after), classes="outgoing-context"))
            title = url_to_title.get(url, "") or url_to_title.get(url.rstrip("/") + "/", "")
            dest = f"→ {escape(url)}"
            if title:
                dest += f"\n  [dim]{escape(title)}[/dim]"
            container.mount(Static(dest, classes="outgoing-url"))

        self.query_one("#btn-apply", Button).label = "Insert links"
        self.query_one("#review-buttons").remove_class("hidden")

    def _apply_outgoing(self) -> None:
        if not self._outgoing_checkboxes:
            self.notify("No suggestions to apply.")
            return

        post = self.posts[self.current_index]
        abs_path = str(post.path.resolve())
        cached = self._session_outgoing.get(abs_path, [])
        selected = []
        for cb, suggestion in zip(self._outgoing_checkboxes, cached):
            if cb.value:
                selected.append(suggestion)

        if not selected:
            self.notify("No links selected.")
            return

        # Manual/affiliate picks bypass paragraph limits
        is_manual = any(
            s.get("_manual") for s in cached
        )
        body, skipped = apply_links(
            post.content, selected,
            max_per_paragraph=0 if is_manual else self.config.links.max_per_paragraph,
        )

        write_post_with_links(post.path, body)

        post.content = body
        post.metadata["lastmod"] = datetime.now().isoformat(timespec="seconds")
        self.index.update_post(post, self.site.post_url)
        self._build_incoming_index()
        self._session_outgoing.pop(abs_path, None)

        self._stop_spinner(done=True)

        msg = f"{len(selected) - len(skipped)} links applied"
        if skipped:
            msg += f", {len(skipped)} skipped"
        self.notify(f"{post.filename}: {msg}")

        self._state = STATE_BROWSING
        self._update_detail_panel()

    # === LIST LINKS ===

    def action_list_links(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        self._clear_action_area()
        post = self.posts[self.current_index]
        links = list_links(post.content)

        if not links:
            self.notify("No links in this post.")
            return

        self._state = STATE_REVIEWING
        self._mode = "list"
        self._show_existing_links(links, post)

    def _show_existing_links(self, links: list[dict], post: Post) -> None:
        container = self.query_one("#suggested-tags-container")
        container.remove_children()
        header = self.query_one("#section-header", Label)
        self._outgoing_checkboxes = []
        self._listed_links = links

        header.update(f"Links ({len(links)}) — check to remove:")
        for link in links:
            anchor = link["anchor_text"]
            url = link["url"]
            before, after = self._extract_context(post.content, f"[{anchor}]({url})")
            cb = Checkbox(escape(anchor), value=False)
            self._outgoing_checkboxes.append(cb)
            container.mount(cb)
            container.mount(Static(_context_markup(before, anchor, after), classes="outgoing-context"))
            container.mount(Static(f"→ {escape(url)}", classes="outgoing-url"))

        btn = self.query_one("#btn-apply", Button)
        btn.label = "Remove links"
        btn.variant = "error"
        self.query_one("#review-buttons").remove_class("hidden")

    def _do_remove_selected(self) -> None:
        post = self.posts[self.current_index]
        urls_to_remove = set()

        for cb, link in zip(self._outgoing_checkboxes, self._listed_links):
            if cb.value:
                urls_to_remove.add(link["url"])

        if not urls_to_remove:
            self.notify("No links selected for removal.")
            return

        body, removed = remove_specific_links(post.content, urls_to_remove)
        write_post_with_links(post.path, body)
        post.content = body
        post.metadata["lastmod"] = datetime.now().isoformat(timespec="seconds")
        self.index.update_post(post, self.site.post_url)
        self._build_incoming_index()

        self._state = STATE_BROWSING
        self._update_detail_panel()
        self.query_one("#post-table", DataTable).focus()
        self.notify(f"{post.filename}: {removed} links removed")

    def action_broken_links(self) -> None:
        if self._state != STATE_BROWSING:
            return


        def on_return(changed: bool) -> None:
            if changed:
                self._build_incoming_index()
                self._update_detail_panel()

        self.app.push_screen(
            BrokenLinksScreen(all_posts=self.all_posts, site=self.site),
            on_return,
        )

    # === SUGGEST TOPICS ===

    def action_suggest(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()

        self._state = STATE_LOADING
        post = self.posts[self.current_index]
        self._clear_action_area()
        self.query_one("#section-header", Label).update("Querying LLM...")
        self._start_spinner(self.current_index, "Suggesting new topics...")
        self._run_suggest(post)

    @work(exclusive=True)
    async def _run_suggest(self, post: Post) -> None:
        try:
            try:
                similar = await asyncio.to_thread(
                    self.index.find_similar, post, n=SUGGEST_N_SIMILAR
                )
            except (OSError, ValueError, KeyError):
                log_exception("suggest: similar posts")
                similar = []  # embeddings unavailable: ask without the hint
            prompt = build_suggest_prompt(
                post.metadata.get("title", post.filename),
                post.content,
                [s["title"] for s in similar],
            )
            response = await call_llm(self.engine, prompt, task="suggest")
            suggestions = parse_suggestions(response)

            if not suggestions:
                self._stop_spinner()
                self._state = STATE_BROWSING
                self.notify("No suggestions generated.")
                return

            novel = []
            for title in suggestions:
                if not self._topic_exists(title):
                    novel.append(title)

            self._stop_spinner()
            self._state = STATE_BROWSING
            self._show_suggestions(novel, len(suggestions))

        except Exception as e:  # UI boundary
            log_exception("suggest topics")
            self._stop_spinner()
            self._state = STATE_BROWSING
            self.notify(f"Error: {self._format_error(e)}", severity="error")

    def _topic_exists(self, suggested_title: str, threshold: float = 0.75) -> bool:
        cached = self.index._cache.get("posts", {})
        if not cached:
            return False


        suggested_lower = strip_accents(suggested_title.lower())
        for entry in cached.values():
            existing_lower = strip_accents(entry.get("title", "").lower())
            if suggested_lower in existing_lower or existing_lower in suggested_lower:
                return True

        if not self.index.model_available():
            return False

        suggested_vec = self.index._encode_single(suggested_title)
        for entry in cached.values():
            other_vec = np.array(entry["embedding"])
            dot = np.dot(suggested_vec, other_vec)
            norm = np.linalg.norm(suggested_vec) * np.linalg.norm(other_vec)
            score = float(dot / norm) if norm > 0 else 0.0
            if score >= threshold:
                return True

        return False

    def _show_suggestions(self, novel: list[str], total: int) -> None:
        container = self.query_one("#suggested-tags-container")
        container.remove_children()
        header = self.query_one("#section-header", Label)

        if not novel:
            header.update("All suggested topics already covered!")
            self.notify(f"{total} topics suggested, all already exist in the blog.")
            return

        filtered = total - len(novel)
        if filtered > 0:
            header.update(f"New post ideas ({filtered} already covered, filtered out):")
        else:
            header.update("New post ideas:")

        self._suggested_topics = novel
        for title in novel:
            container.mount(Static(f"  • {escape(title)}"))

        container.mount(Button("Copy to clipboard", id="btn-copy-suggestions"))
        self.notify(f"{len(novel)} new topic ideas")

    def _copy_to_clipboard(self, text: str) -> None:
        self.app.copy_to_clipboard(text)

    # === EDITOR ===

    def action_editor(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self._sync_current_post()
        self._open_editor_for_post(self.posts[self.current_index], self.current_index)

    def action_external_editor(self) -> None:
        if self._state != STATE_BROWSING or not self.posts:
            return
        # HUGIN_EDITOR first, so posts can open in a GUI editor (Typora) while
        # git and the shell keep $EDITOR
        editor = (os.environ.get("HUGIN_EDITOR", "").strip()
                  or os.environ.get("EDITOR", "").strip())
        if not editor:
            self.notify(
                "Neither $HUGIN_EDITOR nor $EDITOR is set. Export one in your shell, "
                "e.g. export HUGIN_EDITOR='open -W -n -a Typora'",
                severity="warning", timeout=8,
            )
            return
        index = self.current_index
        post = self.posts[index]

        def reload() -> None:
            self._reload_post(post, index)
            self._update_detail_panel()

        def run(settings: "ImagesSettings | None") -> None:
            added = False
            if "typora" in editor.lower():
                # Typora previews /images/... only with the static folder as root, and
                # copies pasted images straight into the post's folder when told where
                copy_to = None
                if settings is not None:
                    try:
                        copy_to, _ = images.destination(
                            post.path, find_site_root(self.directory), _convention(settings), self._base_url())
                        copy_to.mkdir(parents=True, exist_ok=True)
                    except OSError:
                        log_exception("image destination")
                        copy_to = None
                added = images.add_typora_keys(post.path, self._static_root(), copy_to)
                # Typora shows no front matter image: the featured one goes atop the body
                field = self._featured_field(settings) if added else None
                if field:
                    featured.show(post.path, field)
            images.tidy_post(post.path)  # no runs of blank lines from WordPress in the editor
            before = _read_or_none(post.path)
            ran = False
            try:
                with self.app.suspend():
                    subprocess.run([*shlex.split(editor), str(post.path)])
                ran = True
                edited = _read_or_none(post.path) != before
            finally:
                if added:
                    images.strip_typora_keys(post.path)
                if not ran:
                    featured.take(post.path)  # the editor never opened: undo show()
            if edited:
                try:
                    stamp_lastmod_file(post.path)  # an edit made through Hugin dates from now
                except OSError:
                    log_exception("stamp lastmod")
            images.tidy_post(post.path)  # Typora indents the images it inserts
            if ran:
                self._ensure_translation_key(post)

            def after_adopting() -> None:
                self._take_featured([post.path])  # after adopt(): its link is then a site path
                self._optimize_images([post.path], reload)

            self._adopt_inbox_images([post.path], after_adopting)

        if "typora" in editor.lower():
            self._image_settings(1, run)
        else:
            run(None)

    # === IMAGE PLACEHOLDERS ===

    def action_image_placeholders(self) -> None:
        if self._state != STATE_BROWSING or not self.posts:
            return
        post = self.posts[self.current_index]
        try:
            found = placeholders.descriptions(post.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as e:
            self.notify(f"Could not read {post.path.name}: {e}", severity="error")
            return
        if not found:
            self.notify("This post has no \\[img] placeholders")
            return
        title = str(post.metadata.get("title") or post.path.stem)
        self.app.push_screen(PlaceholdersScreen(title, found))

    PLACEHOLDER_TITLES_SHOWN = 5

    def _published_placeholders_block(self, content: Path) -> bool:
        """Whether a published post contains [img]; if so, tell the user which, and nothing is synced."""
        found = placeholders.published_with_marker(content)
        if not found:
            return False
        titles = []
        for path in found[: self.PLACEHOLDER_TITLES_SHOWN]:
            try:
                title = str(fm.loads(path.read_text(encoding="utf-8")).metadata.get("title") or "")
            except Exception:  # unparsable front matter: fall back to the file name
                title = ""
            titles.append(f"  {escape(title or path.relative_to(content).as_posix())}")
        rest = len(found) - len(titles)
        closing = f"These and {rest} more block the push." if rest else "These block the push."
        self.notify(
            "Sync cancelled: published posts contain \\[img]\n" + "\n".join(titles) + "\n" + closing,
            severity="error", timeout=30,
        )
        return True

    def _future_lastmod_block(self, content: Path) -> bool:
        """Whether a published post has a lastmod in the future; if so, tell the user which, and nothing is synced."""
        found = future_lastmod.find(content)
        if not found:
            return False
        lines = []
        for post in found[: self.PLACEHOLDER_TITLES_SHOWN]:
            name = post.title or post.path.relative_to(content).as_posix()
            lines.append(f"  {escape(name)} ({post.lastmod:%Y-%m-%d %H:%M})")
        rest = len(found) - len(lines)
        closing = f"These and {rest} more block the push." if rest else "These block the push."
        self.notify(
            "Sync cancelled: published posts have a last-modified date in the future\n"
            + "\n".join(lines) + "\n" + closing,
            severity="error", timeout=30,
        )
        return True

    # === IMAGES PASTED IN AN EXTERNAL EDITOR ===

    def _image_settings(self, pending: int, then) -> None:
        """Run `then` with the blog's image settings, detected and confirmed the first time.

        `then` gets None when the user declines.
        """
        project = load_project(self.directory)
        if project.images.configured:
            then(project.images)
            return
        site_root = find_site_root(self.directory)
        static_dir = self._static_root().relative_to(site_root).as_posix()
        detection = images.detect(
            self.all_posts, static_dir, self._base_url(),
            site_root=site_root, asset_dir=self._hugo_dir("assetDir", "assets"),
        )

        def on_confirm(convention: "images.Convention | None") -> None:
            if convention is None:
                then(None)
                return
            fresh = load_project(self.directory)  # settings may have changed meanwhile
            fresh.images = ImagesSettings(convention.dir, convention.url, convention.date_folders)
            save_and_sync(self.app, self.directory, fresh, "image folders")
            self._project = fresh
            then(fresh.images)

        self.app.push_screen(
            ImageConventionScreen(detection, find_site_root(self.directory), pending), on_confirm,
        )

    def _adopt_inbox_images(self, paths: list[Path], then) -> None:
        """Move images an external editor left outside the blog into it, then run `then`.

        The first time in a blog, its image folder is detected and confirmed.
        Any failure leaves the images where they are and still runs `then`.
        """
        static_root = self._static_root()
        pending = [p for p in paths if images.needs_adopting(p, static_root)]
        if not pending:
            then()
            return

        def move(settings: "ImagesSettings | None") -> None:
            if settings is None:
                self.notify(f"Images left in {images.INBOX}: their links only work on this Mac.",
                            severity="warning", timeout=10)
                then()
                return
            self._move_inbox_images(pending, settings, then)

        self._image_settings(len(pending), move)

    def _featured_field(self, settings: "ImagesSettings | None") -> str:
        """The front matter field of the featured image (see featured.resolve())."""
        configured = settings.featured if settings is not None else ""
        return featured.resolve(configured, self.all_posts, find_site_root(self.directory))

    def _take_featured(self, paths: list[Path], read=featured.take) -> None:
        """Set the featured image of each post from the line show() put atop its body."""
        for path in paths:
            try:
                taken = read(path)
            except OSError as e:
                log_exception("featured image")
                self.notify(f"Could not read the featured image of {path.name}: {e}", severity="error")
                continue
            if taken is None:
                continue
            if taken.unsafe:
                self.notify(f"Featured image not set: {taken.unsafe} is not in the blog, "
                            "so it stays in the body", severity="warning", timeout=12)
            elif not taken.found:
                if read is featured.take:
                    self.notify("Featured image unchanged: the post no longer starts with it",
                                severity="warning", timeout=10)
            elif taken.changed:
                self.notify(f"Featured image ({taken.field}): {taken.new or 'none'}")

    def _optimize_images(self, paths: list[Path], then) -> None:
        """Convert the posts' PNG/JPG images to AVIF/WebP and add width variants, then call `then`.

        The encoding runs in a thread behind a loading overlay; with nothing
        to do, `then` runs at once.
        """
        site_root = find_site_root(self.directory)
        content = site_root / "content"
        content = content if content.is_dir() else self.directory
        try:
            items, unreadable = optimize.plan(
                paths, self._static_root(), resize.read_widths(site_root), self._base_url())
        except OSError as e:
            log_exception("plan image optimization")
            self.notify(f"Could not check the images: {e}", severity="error")
            then()
            return
        for problem in unreadable:
            self.notify(f"Image not optimized: {problem}", severity="warning", timeout=12)
        if not items:
            then()
            return
        screen = LoadingScreen(f"Optimizing {len(items)} image(s)...")
        self.app.push_screen(screen)

        def progress(done: int, total: int, name: str) -> None:
            self.app.call_from_thread(screen.set_message, f"Optimizing image {done + 1}/{total}: {name}")

        def finish(result: "optimize.Result") -> None:
            try:
                screen.dismiss()
            except (ScreenError, ScreenStackError):
                pass
            if result.shrunk:
                self.notify(f"Reduced {result.shrunk} image(s) to {optimize.MAX_WIDTH}px wide")
            if result.converted:
                names = ", ".join(new.rsplit("/", 1)[-1] for _, new in result.converted)
                self.notify(f"Converted {len(result.converted)} image(s): {names}; originals in "
                            f"{trash_location()}")
            if result.renamed:
                names = ", ".join(new.rsplit("/", 1)[-1] for _, new in result.renamed)
                self.notify(f"Renamed {len(result.renamed)} image(s) to link-safe names: {names}")
            if result.variants:
                self.notify(f"Created {result.variants} smaller version(s) for srcset")
            for error in result.errors:
                self.notify(f"Image not optimized: {error}", severity="error", timeout=15)
            then()

        def work() -> None:
            try:
                result = optimize.apply(items, content, self._base_url(), progress)
            except Exception as e:  # never strand the overlay
                log_exception("optimize images")
                result = optimize.Result(errors=[str(e)])
            self.app.call_from_thread(finish, result)

        self.run_worker(work, thread=True, exclusive=False, group="optimize-images")

    def _static_root(self) -> Path:
        """The folder that serves the site's image links: where the blog keeps its images.

        The confirmed image folder decides (assets/images linked as /images is
        served from assets/, through a render hook); Hugo's staticDir otherwise.
        """
        site_root = find_site_root(self.directory)
        settings = load_project(self.directory).images
        if settings.configured:
            folder = images.site_folder(settings.dir, settings.url)
            if folder:
                return site_root / folder
        return site_root / self._hugo_dir("staticDir", "static")

    def _hugo_dir(self, key: str, default: str) -> str:
        value = self.site.config.get(key)
        return value if isinstance(value, str) and value else default

    def _base_url(self) -> str:
        return next((str(v) for k, v in self.site.config.items() if k.lower() == "baseurl"), "")

    def _move_inbox_images(self, paths: list[Path], settings: ImagesSettings, then) -> None:
        convention = _convention(settings)
        root = find_site_root(self.directory)
        moved, relinked, missing = 0, 0, []
        for path in paths:
            try:
                result = images.adopt(path, root, convention, self._static_root(), self._base_url(),
                                      moved_before=self._adopted_images)
            except OSError as e:
                log_exception("move inbox images")
                self.notify(f"Could not move images of {path.name}: {e}", severity="error", timeout=10)
                continue
            moved += len(result.moved)
            relinked += len(result.relinked)
            missing += [f"{path.name}: {name}" for name in result.missing]
        if moved:
            self.notify(f"Moved {moved} image(s) into {convention.dir} and fixed the links")
        if relinked:
            self.notify(f"Fixed {relinked} image link(s) to site paths")
        if missing:
            self.notify("Linked images no longer in the inbox: " + "; ".join(missing),
                        severity="warning", timeout=12)
        then()

    # === MANAGE TAGS ===

    def action_manage_tags(self) -> None:
        if self._state != STATE_BROWSING:
            return


        def on_return(_=None) -> None:
            self._update_detail_panel()

        self.app.push_screen(
            TagManagerScreen(
                all_posts=self.all_posts,
                pool=self.pool,
                directory=self.directory,
            ),
            on_return,
        )

    # === NEW POST ===

    def action_new_post(self) -> None:
        if self._state != STATE_BROWSING:
            return

        def on_filename(result: tuple[str, str | None] | None) -> None:
            if not result:
                return
            filename, author = result
            path = self.directory / filename
            if path.exists():
                self.notify(f"{filename} already exists", severity="error")
                return
            title = path.stem

            fm_post = create_post(
                path, title=title, slug=slugify(title), author=author,
                author_field=self._project.authors.author_field,
                featured_field=featured.field_for(self.directory, self.all_posts),
            )
            post = Post(
                path=path,
                metadata=fm_post.metadata,
                content=fm_post.content,
                has_tags=False,
                tags=[],
                date=fm_post.metadata["date"],
            )
            # Insert at top of list and rebuild table to keep index consistent
            self.posts.insert(0, post)
            self.all_posts.insert(0, post)
            self._rebuild_post_table()   # sets current_index=0, moves cursor, updates panel
            self._open_editor_for_post(post, index=0)

        self.app.push_screen(
            NewPostScreen(self._author_choices(), self._current_author()), on_filename
        )

    def _author_choices(self) -> list[str]:
        """Authors with posts first, then those that only have a profile."""

        return ordered_authors(self._project.authors, self.all_posts)

    def _current_author(self) -> str | None:
        """Author of the post under the cursor, the default for a new post."""

        return post_author(self.posts[self.current_index]) if self.posts else None

    # === LLM DRAFTS ===

    def action_new_draft(self) -> None:
        self._start_draft()

    def action_refactor_post(self) -> None:
        """Rewrite the current post as a new draft that points back to it."""
        if self._state != STATE_BROWSING or not self.posts:
            return
        self._start_draft(original=self.posts[self.current_index])

    def action_goto_original(self) -> None:
        """Jump to the post the current draft was refactored from."""
        name = self.posts[self.current_index].metadata.get("refactor_of")
        if not name:
            return
        target = next((p for p in self.all_posts if p.filename == name), None)
        if target is None:
            self.notify(f"Original post not found: {name}", severity="warning")
            return
        if target not in self.posts:
            self._close_search()
        for i, p in enumerate(self.posts):
            if p.path == target.path:
                self._navigate_to_post(i)
                return

    def _start_draft(self, original: Post | None = None) -> None:
        """Prompt, wait, and add the new draft on top; `original` = refactor mode."""
        if self._state != STATE_BROWSING:
            return


        profiles = self._project.authors.profiles
        authors = self._author_choices()
        # Coarse check; the prompt screen checks the author actually picked
        if not profiles and not any(
            has_enough_samples(self.all_posts, original, a) for a in authors or [None]
        ):
            self.notify("Not enough published posts to use as writing samples.", severity="warning")
            return
        current = self.posts[self.current_index] if self.posts else None

        def on_created(path) -> None:
            if path is None:
                return
            loaded = fm.load(str(path))
            post = Post(
                path=path,
                metadata=loaded.metadata,
                content=loaded.content,
                has_tags=False,
                tags=[],
                date=loaded.metadata.get("date"),
            )
            # Insert at top (newest first) and rebuild so the cursor lands on it
            self.posts.insert(0, post)
            self.all_posts.insert(0, post)
            self._rebuild_post_table()
            self.notify(f"Draft created: {path.name}")

        search_key = web.search_api_key()
        prompt_screen = DraftPromptScreen(
            self.all_posts, self.index, self.engine, original,
            authors=authors, profiles=profiles,
            default_author=post_author(current) if current else None,
            search_key=search_key,
        )

        def write(request: str, found=None, brief: str | None = None, check=None) -> None:
            self.app.push_screen(
                DraftWaitScreen(
                    request, list(self.all_posts), self.directory, self.engine,
                    self.index, prompt_screen.random_pick, original,
                    words=prompt_screen.target_words,
                    author=prompt_screen.author, profile=prompt_screen.profile,
                    research=found, brief=brief, fact_check=check,
                    merged=prompt_screen.merged,
                ),
                on_created,
            )

        def research(request: str) -> None:
            # The blog's language, not the prompt's: the search must find
            # pages in the language the post is written in
            text = original.content if original is not None else " ".join(
                p.content[:1000] for p in self.all_posts[:10]
            )
            language = detect_language(text or request)

            if original is not None:
                def on_check(outcome) -> None:
                    if outcome is None:
                        return
                    check, error = outcome
                    # The engine decides each claim; the author sees the
                    # decisions only when asked to, or when the check failed
                    if check is not None and not prompt_screen.review_research:
                        write(request, check=check)
                        return

                    def on_review(approved) -> None:
                        if approved is None:
                            return
                        write(request, check=approved or None)

                    self.app.push_screen(ClaimsReviewScreen(check, error), on_review)

                # A merge checks the claims of every post it fuses
                checked = original
                if prompt_screen.merged:
                    checked = replace(
                        original, content=source_text(original, prompt_screen.merged)
                    )
                self.app.push_screen(
                    FactCheckScreen(checked, self.engine, search_key, language), on_check,
                )
                return

            def on_research(outcome) -> None:
                if outcome is None:
                    return
                found, brief = outcome
                if found is not None and not prompt_screen.review_research:
                    write(request, found, brief)
                    return

                def on_review(approved: str | None) -> None:
                    if approved is None:
                        return
                    write(request, found, approved or None)

                self.app.push_screen(BriefReviewScreen(found, brief), on_review)

            self.app.push_screen(
                ResearchScreen(request, prompt_screen.research_query, self.engine,
                               search_key, language, original),
                on_research,
            )

        def on_prompt(request: str | None) -> None:
            if not request:
                return
            if prompt_screen.research_query is not None:
                research(request)
            else:
                write(request)

        self.app.push_screen(prompt_screen, on_prompt)

    def action_news_ideas(self) -> None:
        """Open the news → post ideas screen."""
        if self._state != STATE_BROWSING:
            return


        def on_created(paths: list) -> None:
            if not paths:
                return

            now = datetime.now()
            added = 0
            # Insert at top (newest first), keeping the batch's own order
            for path in paths:
                try:
                    loaded = fm.load(str(path))
                except (OSError, ValueError, yaml.YAMLError):
                    log_exception(f"news draft {path.name}")
                    continue
                post = Post(
                    path=path,
                    metadata=loaded.metadata,
                    content=loaded.content,
                    has_tags=False,
                    tags=[],
                    date=now,
                )
                self.posts.insert(added, post)
                self.all_posts.insert(added, post)
                added += 1

            if added:
                self._rebuild_post_table()
            self.notify(f"{len(paths)} draft(s) created")

        self.app.push_screen(
            NewsIdeasScreen(
                engine=self.engine, directory=self.directory,
                authors=self._author_choices(), default_author=self._current_author(),
                featured_field=featured.field_for(self.directory, self.all_posts),
            ),
            on_created,
        )

    # === REDIRECTS ===

    def action_redirects(self) -> None:
        """Open the redirects manager screen."""
        if self._state != STATE_BROWSING:
            return

        path = find_redirects_file(self.directory)
        if path is None:
            self.notify("No static/ directory found — cannot locate _redirects.", severity="warning")
            return

        # Create the file if it doesn't exist yet
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

        self.app.push_screen(RedirectsScreen(path))

    # === DELETE POST ===

    def action_delete_post(self) -> None:
        """Delete the current post and optionally add a redirect."""
        if self._state != STATE_BROWSING or self._search_mode:
            return

        post = self.posts[self.current_index]
        post_url = self.index.get_post_url(post)

        # Collect similar posts BEFORE removing from index
        existing_urls = extract_existing_links(post.content)
        candidates = self.index.find_similar(post, n=3, exclude_urls=existing_urls)
        replacement = self._replacement_for(post)

        def on_confirm(confirmed: bool) -> None:
            if not confirmed:
                return

            # Move the file to the trash (never an irreversible delete)

            try:
                trashed = move_to_trash(post.path)
            except OSError as e:
                self.notify(f"Error moving file to trash: {e}", severity="error")
                return

            # Remove from embedding index; the file is already gone, so a
            # failure here must not stop the lists below from catching up
            try:
                self.index.remove_post(post)
            except (KeyError, OSError) as e:
                self.notify(f"Index not updated ({e}); clear caches with c", severity="warning")

            # Remove from in-memory lists
            idx = self.current_index
            row_key = self._row_keys[idx]
            self.posts.pop(idx)
            self._row_keys.pop(idx)
            for i, p in enumerate(self.all_posts):
                if p.path == post.path:
                    self.all_posts.pop(i)
                    break

            # Remove from DataTable and update cursor
            table = self.query_one("#post-table", DataTable)
            table.remove_row(row_key)
            self._update_draft_counts()

            filename = post.filename
            if self.posts:
                self.current_index = min(idx, len(self.posts) - 1)
                table.move_cursor(row=self.current_index)
                self._update_detail_panel()
            else:
                self.current_index = 0
                self._clear_action_area()
                self.query_one("#progress-label", Label).update("No posts")

            self.notify(f"{filename} moved to {trashed}", timeout=10)

            # Offer a redirect only for a URL readers may have seen: a draft
            # or a post scheduled for later was never published
            if not post_url or not is_published(post):
                return

            redirects_path = find_redirects_file(self.directory)
            if redirects_path is None:
                return

            def on_redirect(dest: str | None) -> None:
                if not dest:
                    return
                append_redirect(redirects_path, post_url, dest)
                self.notify(f"Redirect: {post_url} → {dest}")

            if replacement and _same_url(replacement["url"], post_url):
                self.notify(f"{replacement['title']} keeps this address: no redirect needed")
                return

            self.app.push_screen(
                RedirectSuggestScreen(origin=post_url, candidates=candidates,
                                      replacement=replacement),
                on_redirect,
            )

        self.app.push_screen(
            ConfirmDeleteScreen(
                title=post.metadata.get("title", post.filename),
                url=post_url or "",
            ),
            on_confirm,
        )

    def _replaced_posts(self) -> list[Post]:
        """Posts on their way out: a refactor or a merge of them exists (refactor_of, merged_from)."""
        names = set()
        for p in self.all_posts:
            if p.metadata.get("refactor_of"):
                names.add(str(p.metadata["refactor_of"]))
            names.update(merged_names(p.metadata))
        return [p for p in self.all_posts if p.filename in names]

    def _replaced_urls(self) -> set[str]:
        """URLs of the posts on their way out, never offered as link targets or sources."""
        def url_of(p: Post) -> str | None:
            return self.index.get_post_url(p) or self.site.post_url(p.metadata, p.filename)

        # A refactor that kept the original's address is the live post at that URL
        replacing = {
            url_of(p) for p in self.all_posts
            if p.metadata.get("refactor_of") or merged_names(p.metadata)
        }
        return {url for p in self._replaced_posts() if (url := url_of(p)) and url not in replacing}

    def _replacement_for(self, post: Post) -> dict | None:
        """The newest refactor or merge of `post` (its file in refactor_of or merged_from)."""
        refactors = [
            p for p in self.all_posts
            if p.path != post.path and (
                p.metadata.get("refactor_of") == post.filename
                or post.filename in merged_names(p.metadata)
            )
        ]
        if not refactors:
            return None
        newest = max(refactors, key=lambda p: (p.date is not None, str(p.date or "")))
        url = self.index.get_post_url(newest) or self.site.post_url(
            newest.metadata, newest.filename
        )
        if not url:
            return None
        return {
            "url": url,
            "title": str(newest.metadata.get("title") or newest.filename),
            "draft": bool(newest.metadata.get("draft")),
        }

    def _open_editor_for_post(self, post: Post, index: int) -> None:

        def on_return(saved: bool) -> None:
            if saved:
                self._ensure_translation_key(post)  # left blank in the editor
                self._reload_post(post, index)
            self._update_detail_panel()

        self.app.push_screen(
            EditorScreen(
                post=post,
                translation_key=translation.is_multilingual(self.directory),
                categories=load_categories(self.directory),
            ),
            on_return,
        )

    def _ensure_translation_key(self, post: Post) -> None:
        """On a multilingual site, a post just edited gets a translationKey if it has none."""
        key = translation.ensure_key(self.directory, post.path)
        if key:
            self.notify(f"translationKey set: {key}")

    def _reload_post(self, post: Post, index: int) -> None:
        """Re-read a post from disk after it was edited outside the TUI."""

        try:
            post.mtime = post.path.stat().st_mtime
        except OSError:
            return
        try:
            updated = fm.load(str(post.path))
        except (yaml.YAMLError, Exception) as e:
            self.notify(
                f"Saved but can't parse frontmatter: {e}",
                severity="error", timeout=8,
            )
            return
        was_draft = bool(post.metadata.get("draft"))
        post.metadata = updated.metadata
        post.content = updated.content
        post.tags = list(updated.metadata.get("tags", []) or [])
        post.has_tags = bool(post.tags)
        if was_draft != bool(post.metadata.get("draft")):
            self._update_draft_counts()
        self.index.update_post(post, self.site.post_url)
        self._build_incoming_index()
        self._refresh_row(index)

    def _sync_from_disk(self, index: int) -> bool:
        """Reload the post at `index` if its file changed since it was read.

        Edits made in another editor while Hugin is open would otherwise be
        invisible: actions read the in-memory copy.
        """
        post = self.posts[index]
        try:
            mtime = post.path.stat().st_mtime
        except OSError:
            return False
        if mtime == post.mtime:
            return False
        self._reload_post(post, index)
        return True

    def _sync_current_post(self) -> None:
        """Pick up outside edits to the selected post before acting on it."""
        if self._sync_from_disk(self.current_index):
            self._update_detail_panel()

    # === PROJECT SETTINGS ===

    def action_project_settings(self) -> None:
        if self._state != STATE_BROWSING:
            return


        def on_return(saved: bool) -> None:
            if saved:
                self.notify("Project settings saved")

        self.app.push_screen(
            ProjectSettingsScreen(
                self._project, self.directory, self.config.links.words_per_link,
                authors=ordered_authors(self._project.authors, self.all_posts),
            ),
            on_return,
        )

    # === CLEAR CACHES ===

    def action_clear_caches(self) -> None:
        if self._state != STATE_BROWSING:
            return

        def on_confirm(confirmed: bool) -> None:
            if confirmed:
                self.index.clear_cache()
                self.app.exit(return_code=42)

        self.app.push_screen(ConfirmClearScreen(), on_confirm)

    # === BUTTON DISPATCH ===

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-apply":
            if self._mode == "tags":
                self._apply_tags()
            elif self._mode == "summary":
                self._apply_summary()
            elif self._mode == "list":
                self._do_remove_selected()
            elif self._mode == "outgoing":
                self._apply_outgoing()
        elif event.button.id == "btn-skip":
            self._leave_review()
            self.query_one("#post-table", DataTable).focus()
        elif event.button.id == "btn-copy-suggestions":
            if self._suggested_topics:
                text = "\n".join(f"• {t}" for t in self._suggested_topics)
                self._copy_to_clipboard(text)
                self.notify(f"{len(self._suggested_topics)} topics copied to clipboard")
        elif event.button.id == "btn-goto-original":
            self.action_goto_original()
        elif event.button.id == "btn-copy-post":
            post = self.posts[self.current_index]
            text = post.path.read_text(encoding="utf-8")
            self._copy_to_clipboard(text)
            self.notify(f"{post.filename} copied to clipboard")
        elif event.button.id == "btn-copy-body":

            post = self.posts[self.current_index]
            # Read from disk: the editor may have changed the file since the scan
            body = fm.loads(post.path.read_text(encoding="utf-8")).content
            self._copy_to_clipboard(body)
            self.notify(f"{post.filename} body copied to clipboard")

    # === ERROR HANDLING ===

    @staticmethod
    def _format_error(e: Exception) -> str:
        if isinstance(e, httpx.ConnectError):
            return f"Connection refused — is the engine running? ({e.request.url})"
        if isinstance(e, httpx.ReadTimeout):
            return "Timeout — model took too long to respond"
        if isinstance(e, httpx.HTTPStatusError):
            code = e.response.status_code
            try:
                body = e.response.json().get("error", {}).get("message", "")
            except (ValueError, AttributeError):
                body = e.response.text[:200]
            return f"HTTP {code}: {body}"
        if isinstance(e, ValueError):
            return f"Bad LLM response: {e}"
        return f"{type(e).__name__}: {e}" if str(e) else type(e).__name__

    def _display_error(self, error: str) -> None:
        self._state = STATE_BROWSING
        self._stop_spinner()
        self.notify(f"Error: {error}", severity="error")

    # === NAVIGATION ===

    def action_git_sync(self) -> None:
        if self._state != STATE_BROWSING:
            return

        content = find_site_root(self.directory) / "content"
        content = content if content.is_dir() else self.directory
        # Hugo would show a placeholder as text; checked first, so a blocked sync edits nothing
        if self._published_placeholders_block(content):
            return
        if self._future_lastmod_block(content):
            return

        def on_confirm(confirmed: bool) -> None:
            if confirmed:
                self._start_spinner(self.current_index, "Syncing with GitHub...")
                self._do_git_sync()

        def ask() -> None:
            changes = pending_changes(self.directory)
            self._warn_image_problems(changes)
            # Moving images reloads nothing on screen: the next action picks up the files
            self.app.push_screen(ConfirmGitSyncScreen(changes), on_confirm)

        def confirm() -> None:
            # A featured line left atop a body (Hugin did not see Typora return)
            self._take_featured(featured.posts_with_marker(content))
            # A request for an image Typora brought back after the marker was gone
            leftovers = featured.posts_with_placeholder(content)
            if leftovers:
                field = featured.field_for(self.directory, self.all_posts)
                self._take_featured(leftovers, lambda path: featured.recover(path, field))
            # PNGs edited outside Typora, or a return Hugin missed
            self._optimize_images(self._changed_posts(), ask)

        # Never commit a path on this Mac: Typora's preview root, or links to inbox images
        for path in images.posts_with_typora_keys(content):
            images.strip_typora_keys(path)
            images.tidy_post(path)
        # Posts about to be committed: no indented images, no spaces at the end of a line
        for path in self._changed_posts():
            images.tidy_post(path)
        # prompt and refactor_of are of no use once the post is out
        stripped = 0
        for path, keys in drafts_only.published_with_fields(content).items():
            try:
                stripped += drafts_only.strip_fields(path, keys)
            except OSError:
                log_exception("strip draft-only fields")
        if stripped:
            self.notify(f"Removed draft-only fields (prompt, refactor_of, merged_from) from {stripped} published post(s)")
        # A scheduled post edited before it goes out: it cannot change before it exists
        try:
            raised = future_lastmod.raise_to_publication(content)
        except OSError:
            raised = []
            log_exception("raise lastmod to publication date")
        if raised:
            self.notify(f"Moved lastmod up to the publication date in {len(raised)} post(s)")
        self._adopt_inbox_images(images.posts_to_adopt(content, self._static_root()), confirm)

    def _changed_posts(self) -> list[Path]:
        """Markdown files the next commit would include that still exist."""
        root = repo_root(self.directory) or find_site_root(self.directory)
        found = []
        for line in pending_changes(self.directory):
            path = root / line[3:].strip().strip('"').split(" -> ")[-1]
            if path.suffix == ".md" and path.is_file():
                found.append(path)
        return list(dict.fromkeys(found))

    def _warn_image_problems(self, changes: list[str]) -> None:
        """Point out narrow images and missing alt text in the published posts about to be committed."""
        root = repo_root(self.directory) or find_site_root(self.directory)
        min_width = self._project.checks.min_image_width
        report = []
        for line in changes:
            name = line[3:].strip().strip('"').split(" -> ")[-1]
            path = root / name
            if path.suffix != ".md" or not path.is_file():
                continue
            try:
                post = fm.load(str(path))
            except Exception:  # unparsable front matter: the sync reports it elsewhere
                continue
            if drafts_only.is_draft(path.read_text(encoding="utf-8")):
                continue
            found = image_check.problems(
                post.metadata, post.content, self._static_root(), self._base_url(), min_width,
            )
            report += [f"{path.name}: {problem}" for problem in found]
        if report:
            shown = report[:8] + ([f"…and {len(report) - 8} more"] if len(report) > 8 else [])
            self.notify("Image check:\n" + "\n".join(shown), severity="warning", timeout=30)

    @work(thread=True)
    def _do_git_sync(self) -> None:

        result = git_sync(self.directory)
        success = result.success
        needs_reload = result.needs_reload
        output = result.output
        self.app.call_from_thread(self._stop_spinner)

        def show_result() -> None:
            def on_close(reload: bool) -> None:
                if reload:
                    self.app.exit(return_code=42)

            self.app.push_screen(GitSyncResultScreen(success, output, needs_reload), on_close)

        self.app.call_from_thread(show_result)

    # === SEARCH ===

    def on_key(self, event) -> None:
        """Intercept '/' to activate search when the table has focus."""
        if (
            event.key == "slash"
            and self._state == STATE_BROWSING
            and not self._search_mode
        ):
            event.stop()
            self._open_search()
            bar = self.query_one("#search-bar", Input)
            bar.value = ""
            bar.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "search-bar":
            return
        # Strip leading slash that leaks from the activation key
        if event.value.startswith("/"):
            event.input.value = event.value[1:]
            return  # on_input_changed fires again with clean value
        query = event.value.strip().lower()
        # Clearing the bar on close echoes back here; rebuilding would
        # reset the cursor that _close_search just placed.
        if not query and not self._search_mode:
            return
        # Activate search mode if the user typed directly into the bar
        if query and not self._search_mode:
            self._open_search()
        if self._search_mode and query:
            filtered = [
                p for p in self._search_base
                if query in p.filename.lower()
                or query in str(p.metadata.get("title", "")).lower()
            ]
        else:
            filtered = list(self._search_base) if self._search_mode else list(self.posts)
        self.posts = filtered
        self._rebuild_post_table()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "search-bar":
            self._close_search()

    def on_input_blurred(self, event: Input.Blurred) -> None:
        """Leaving the search bar (click elsewhere, tab) restores the full list."""
        if event.input.id == "search-bar":
            # Queued on the table so a click there picks its row first
            self.query_one("#post-table", PostTable).call_later(self._close_search)

    def _open_search(self) -> None:
        self._search_mode = True
        self._search_base = list(self.posts)
        self.query_one("#post-table", PostTable).searching = True

    def _close_search(self) -> None:
        """Exit search mode: restore full list, cursor on selected post."""
        if not self._search_mode:
            return
        table = self.query_one("#post-table", PostTable)
        # The cursor, not current_index: its highlight event may still be queued
        row = table.cursor_row
        selected_post = self.posts[row] if 0 <= row < len(self.posts) else None
        self.posts = self._search_base
        self._search_base = []
        self._search_mode = False
        table.searching = False
        bar = self.query_one("#search-bar", Input)
        bar.value = ""
        self._rebuild_post_table()
        if selected_post:
            for i, p in enumerate(self.posts):
                if p.path == selected_post.path:
                    self.current_index = i
                    self.query_one("#post-table", DataTable).move_cursor(row=i)
                    break
        self._update_detail_panel()
        self.query_one("#post-table", DataTable).focus()

    def _rebuild_post_table(self) -> None:
        """Clear and repopulate the post table from self.posts."""
        table = self.query_one("#post-table", DataTable)
        table.clear()
        self._row_keys = []
        for i, post in enumerate(self.posts):
            key = f"search-{i}-{post.filename}"
            table.add_row(*self._row_cells(post), key=key)
            self._row_keys.append(key)
        self._update_draft_counts()
        # Reset cursor to first row
        self.current_index = 0
        if self.posts:
            table.move_cursor(row=0)
            self._update_detail_panel()

    def action_back(self) -> None:
        if self._search_mode:
            self._close_search()
            return
        if self._state == STATE_LOADING:
            self.workers.cancel_all()
            self._stop_spinner()
            self._state = STATE_BROWSING
            self._mode = ""
            self.query_one("#section-header", Label).update("")
            self.notify("Cancelled")
        elif self._state == STATE_REVIEWING:
            self._leave_review()

    def action_quit(self) -> None:
        post = self.posts[self.current_index]
        set_last_post(self.state, post.filename)
        save_state(self.directory, self.state)
        self.app.exit()

    def action_help(self) -> None:
        if self._state != STATE_BROWSING:
            return
        self.app.push_screen(HelpScreen(self.BINDINGS))
