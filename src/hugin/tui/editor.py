"""Built-in Markdown editor with frontmatter field editing."""

import re

import frontmatter
import yaml

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Input,
    Label,
    Select,
    Static,
)
from hugin.tui.form import titled
from hugin.tui.widgets import TextArea

from hugin.scanner import Post
from hugin.tui.date_picker import DatePickerScreen, format_frontmatter_date, parse_frontmatter_date
from hugin.linker import convert_html_links_to_markdown
from hugin.writer import save_post, stamp_lastmod
from hugin.writer import save_raw


_EMOJI_RE = re.compile(
    "[\U0001f000-\U0001ffff"
    "\u2600-\u27bf"
    "\ufe00-\ufe0f"
    "\u200d"
    "]+",
)


def _quote_frontmatter_fields(raw: str, fields: tuple[str, ...] = ("title", "description")) -> str:
    """Wrap specified frontmatter fields in double quotes and normalise internal quotes.

    Handles multi-line YAML values (block indentation).
    - Values already in double quotes: left as-is (but single quotes inside normalised)
    - Values in single quotes: converted to double quotes
    - Unquoted values: wrapped in double quotes
    - Internal double quotes are escaped; single quotes are replaced with double quotes
    """
    def _quote_value(text: str) -> str:
        text = text.strip()
        if (text.startswith('"') and text.endswith('"')) or \
           (text.startswith("'") and text.endswith("'")):
            text = text[1:-1]
        text = text.replace('"', '\\"')
        text = text.replace("'", '"')
        return f'"{text}"'

    lines = raw.splitlines(keepends=True)
    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        # Check if line starts with a target field
        matched = None
        for field in fields:
            prefix = f"{field}:"
            if line.startswith(prefix) and len(line) > len(prefix) and line[len(prefix)] in (" ", "\t"):
                matched = field
                key = prefix
                break
            if line.strip() == prefix:  # key: with nothing after
                matched = field
                key = prefix
                break

        if matched:
            # Collect full value: rest of first line + indented continuation lines
            value_parts = [line[len(key):]]
            while i + 1 < len(lines) and lines[i + 1][0] in (" ", "\t"):
                i += 1
                value_parts.append(lines[i])
            full_value = "".join(value_parts)
            out.append(f'{key} {_quote_value(full_value)}\n')
        else:
            out.append(line)

        i += 1

    return "".join(out)


# Editable fields, one row per tuple (fields in a row share the line)
FIELD_ROWS = (
    ("title",),
    ("date", "lastmod"),
    ("draft", "toc", "factcheck"),
    ("slug", "translationKey"),
    ("url",),
    ("description",),
)
EDITABLE_FIELDS = tuple(name for row in FIELD_ROWS for name in row)
# Fields edited as a checkbox instead of text
BOOLEAN_FIELDS = ("draft", "toc", "factcheck")
# Dates get a picker next to the text field
DATE_FIELDS = ("date",)
# Shown in their row but not editable: saving an edit sets lastmod to the clock
INLINE_READONLY_FIELDS = ("lastmod",)
# Only on multilingual sites (EditorScreen's translation_key); blank on save means Hugin fills it
TRANSLATION_KEY_FIELD = "translationKey"
# Fields managed by other tools: show but don't edit here
READONLY_FIELDS = ("tags",)
# Picked from the site's category list (EditorScreen's categories), not typed
CATEGORY_KEYS = ("categories", "category")


def _category_key(meta: dict) -> str | None:
    """The key holding the post's category, as written (categories, category, any case)."""
    return next((k for k in meta if k.lower() in CATEGORY_KEYS), None)


def _current_category(meta: dict) -> str | None:
    """The post's category: the first entry when the field is a list."""
    key = _category_key(meta)
    value = meta.get(key) if key else None
    if isinstance(value, list):
        value = value[0] if value else None
    if value is None:
        return None
    return str(value).strip() or None


def _field_value(meta: dict, field_name: str):
    """The field's value, under any spelling of its name (Hugo reads keys case-insensitively)."""
    if field_name in meta:
        return meta[field_name]
    lowered = field_name.lower()
    return next((v for k, v in meta.items() if k.lower() == lowered), None)


def _as_bool(value) -> bool:
    return str(value).strip().lower() in ("true", "1", "yes")


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value) if value else ""


class ConfirmDiscardScreen(ModalScreen[bool]):
    """Confirm discarding unsaved changes."""

    BINDINGS = [("escape", "cancel", "Cancel")]

    DEFAULT_CSS = """
    ConfirmDiscardScreen {
        align: center middle;
    }

    #discard-modal {
        width: 50;
        height: auto;
        border: solid $warning;
        background: $surface;
        padding: 1 2;
    }

    #discard-modal Label {
        text-style: bold;
        margin-bottom: 1;
    }

    #discard-buttons {
        height: auto;
        margin-top: 1;
    }

    #discard-buttons Button {
        margin: 0 1;
    }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="discard-modal"):
            yield Label("Discard unsaved changes?")
            yield Static("Your edits will be lost.")
            with Horizontal(id="discard-buttons"):
                yield Button("Discard", id="btn-discard", variant="warning")
                yield Button("Cancel", id="btn-cancel-discard")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "btn-discard")

    def action_cancel(self) -> None:
        self.dismiss(False)


class EditorScreen(Screen[bool]):
    """Full-screen editor for post frontmatter and body."""

    BINDINGS = [
        ("ctrl+s", "save", "Save"),
        ("ctrl+r", "toggle_raw", "Raw"),
        ("ctrl+e", "strip_emojis", "Strip emojis"),
        ("ctrl+l", "links_to_markdown", "HTML→MD links"),
        ("escape", "back", "Back"),
    ]

    DEFAULT_CSS = """
    #editor-container {
        height: 1fr;
    }

    #raw-panel {
        height: 1fr;
        padding: 0 1;
        display: none;
    }

    #raw-editor {
        height: 1fr;
        max-width: 82;
    }

    #frontmatter-panel {
        height: auto;
        max-height: 40%;
        padding: 0 1;
        border-bottom: solid $accent;
    }

    .field-row {
        height: auto;
    }

    /* Checkboxes keep their label beside the box, on one compact line */
    .field-row Checkbox, .field-row Checkbox:focus {
        width: auto;
        height: 1;
        border: none;
        padding: 0 1;
        margin-right: 2;
        background: transparent;
    }

    .field-readonly {
        color: $text-muted;
    }

    #body-panel {
        height: 1fr;
        padding: 0 1;
    }

    #body-editor {
        height: 1fr;
        max-width: 82;
    }

    #editor-buttons {
        height: auto;
        padding: 1;
        dock: bottom;
    }

    #editor-buttons Button {
        margin: 0 1;
    }

    #editor-title {
        text-style: bold;
        padding: 1;
        color: $accent;
    }
    """

    def __init__(
        self, post: Post, translation_key: bool = False, categories: list[str] | None = None,
    ) -> None:
        super().__init__()
        self.post = post
        self._show_translation_key = translation_key
        self._categories = list(categories or [])
        self._category_select: Select | None = None
        self._field_inputs: dict[str, Input | Checkbox] = {}
        self._extra_fields: dict[str, str] = {}
        self._original_meta = dict(post.metadata)
        self._original_content = post.content
        self._raw_mode = False
        self._original_raw = post.path.read_text(encoding="utf-8")

    def compose(self) -> ComposeResult:
        yield Static(f"Editing: {self.post.filename}", id="editor-title")

        with Vertical(id="editor-container"):
            with Vertical(id="raw-panel"):
                yield TextArea(
                    self._original_raw,
                    language="markdown",
                    id="raw-editor",
                )

            # Scrolls: on a short terminal the fields don't all fit in its max height
            with VerticalScroll(id="frontmatter-panel"):
                meta = self.post.metadata

                # Editable fields
                for row in FIELD_ROWS:
                    with Horizontal(classes="field-row"):
                        for field_name in row:
                            if field_name == TRANSLATION_KEY_FIELD and not self._show_translation_key:
                                continue
                            if field_name in INLINE_READONLY_FIELDS:
                                yield titled(field_name, Static(
                                    _as_text(meta.get(field_name)), id=f"field-{field_name}",
                                    classes="field-readonly", markup=False,
                                ))
                                continue
                            if field_name in BOOLEAN_FIELDS:
                                widget = Checkbox(
                                    field_name, value=_as_bool(meta.get(field_name)),
                                    id=f"field-{field_name}",
                                )
                                self._field_inputs[field_name] = widget
                                yield widget
                                continue
                            widget = Input(
                                value=_as_text(_field_value(meta, field_name)),
                                id=f"field-{field_name}",
                            )
                            self._field_inputs[field_name] = widget
                            parts = [widget]
                            if field_name in DATE_FIELDS:
                                parts.append(Button("\U000F00ED", id=f"pick-{field_name}"))
                            yield titled(field_name, *parts)

                if self._categories:
                    yield titled("category", self._build_category_select(meta))

                # Read-only fields
                for field_name in READONLY_FIELDS:
                    value = meta.get(field_name, "")
                    if isinstance(value, list):
                        display = ", ".join(str(v) for v in value)
                    else:
                        display = str(value) if value else ""

                    yield titled(field_name, Static(display, classes="field-readonly", markup=False))

                # Track extra fields not in EDITABLE_FIELDS or READONLY_FIELDS
                known = set(EDITABLE_FIELDS) | set(READONLY_FIELDS)
                for key, value in meta.items():
                    if key not in known:
                        if isinstance(value, list):
                            self._extra_fields[key] = ", ".join(str(v) for v in value)
                        else:
                            self._extra_fields[key] = str(value) if value is not None else ""

            with Vertical(id="body-panel"):
                yield TextArea(
                    self.post.content,
                    language="markdown",
                    id="body-editor",
                )

        with Horizontal(id="editor-buttons"):
            yield Button("Raw (Ctrl+R)", id="btn-toggle-raw")
            yield Button("Strip emojis (Ctrl+E)", id="btn-strip-emojis")
            yield Button("HTML→MD links (Ctrl+L)", id="btn-links-to-md")
            yield Button("Save (Ctrl+S)", id="btn-save", variant="primary")
            yield Button("Cancel", id="btn-cancel-edit")

        yield Footer()

    def _build_category_select(self, meta: dict) -> Select:
        current = _current_category(meta)
        options = list(self._categories)
        if current and current not in options:
            options.insert(0, current)  # e.g. TBD, or a category since removed from the list
        self._category_select = Select(
            [(c, c) for c in options],
            value=current if current else Select.NULL,
            prompt="(none)",
            id="field-category",
        )
        return self._category_select

    def _selected_category(self) -> str | None:
        select = self._category_select
        if select is None or select.is_blank():
            return None
        return str(select.value)

    def _set_category(self, meta: dict) -> None:
        """Point the category picker at meta's category (after a raw edit)."""
        select = self._category_select
        if select is None:
            return
        current = _current_category(meta)
        options = list(self._categories)
        if current and current not in options:
            options.insert(0, current)
        select.set_options([(c, c) for c in options])
        select.value = current if current else Select.NULL

    def _apply_category(self, meta: dict) -> None:
        """Write the picked category into meta, keeping the key's spelling and shape.

        Untouched, the field stays exactly as written (a multi-category list survives).
        """
        if self._category_select is None:
            return
        picked = self._selected_category()
        if picked == _current_category(meta):
            return
        key = _category_key(meta)
        if picked is None:
            if key:
                del meta[key]
            return
        if key and not isinstance(meta[key], list):
            meta[key] = picked
        else:
            meta[key or "categories"] = [picked]

    def _is_dirty(self) -> bool:
        """Check if anything has been modified."""
        if self._raw_mode:
            return self.query_one("#raw-editor", TextArea).text != self._original_raw

        for field_name, widget in self._field_inputs.items():
            original = _field_value(self._original_meta, field_name)
            if isinstance(widget, Checkbox):
                if widget.value != _as_bool(original):
                    return True
            elif widget.value != _as_text(original):
                return True

        if self._category_select is not None and \
                self._selected_category() != _current_category(self._original_meta):
            return True

        try:
            body_editor = self.query_one("#body-editor", TextArea)
            if body_editor.text != self._original_content:
                return True
        except NoMatches:
            pass  # body editor not mounted (raw mode)

        return False

    def action_toggle_raw(self) -> None:
        """Switch between structured and raw editing modes."""
        self._raw_mode = not self._raw_mode

        raw_panel = self.query_one("#raw-panel")
        frontmatter_panel = self.query_one("#frontmatter-panel")
        body_panel = self.query_one("#body-panel")
        btn = self.query_one("#btn-toggle-raw", Button)

        if self._raw_mode:
            # Populate raw editor with current file on disk
            raw_panel.display = True
            frontmatter_panel.display = False
            body_panel.display = False
            btn.label = "Structured (Ctrl+R)"
            self.query_one("#raw-editor", TextArea).focus()
        else:
            # Parse raw text and repopulate structured fields
            raw_text = self.query_one("#raw-editor", TextArea).text
            raw_text = _quote_frontmatter_fields(raw_text)
            try:
                parsed = frontmatter.loads(raw_text)
            except (yaml.YAMLError, ValueError) as exc:
                # Stay in raw mode — don't switch to empty structured fields
                self._raw_mode = True
                self.notify(f"YAML error: {exc}", severity="error", timeout=8)
                return

            meta = parsed.metadata
            for field_name, widget in self._field_inputs.items():
                if isinstance(widget, Checkbox):
                    widget.value = _as_bool(meta.get(field_name))
                else:
                    widget.value = _as_text(meta.get(field_name))
            self._set_category(meta)
            self.query_one("#body-editor", TextArea).load_text(parsed.content)

            raw_panel.display = False
            frontmatter_panel.display = True
            body_panel.display = True
            btn.label = "Raw (Ctrl+R)"
            self.query_one("#body-editor", TextArea).focus()

    def action_links_to_markdown(self) -> None:
        """Convert HTML anchor tags to Markdown links in the body text."""
        editor_id = "#raw-editor" if self._raw_mode else "#body-editor"
        editor = self.query_one(editor_id, TextArea)
        original = editor.text
        converted = convert_html_links_to_markdown(original)
        if converted == original:
            self.notify("No convertible HTML links found")
            return
        editor.load_text(converted)
        self.notify("HTML links converted to Markdown")

    def action_strip_emojis(self) -> None:
        """Remove all emojis from the body text."""
        editor_id = "#raw-editor" if self._raw_mode else "#body-editor"
        editor = self.query_one(editor_id, TextArea)
        original = editor.text
        cleaned = _EMOJI_RE.sub("", original)
        cleaned = re.sub(r"  +", " ", cleaned)
        if cleaned == original:
            self.notify("No emojis found")
            return
        editor.load_text(cleaned)
        self.notify("Emojis removed")

    def action_save(self) -> None:
        """Save the post — raw text or structured frontmatter+body."""
        post = self.post

        if self._raw_mode:
            raw_text = self.query_one("#raw-editor", TextArea).text
            # Auto-fix common YAML issues (quotes on title/description)
            fixed = _quote_frontmatter_fields(raw_text)
            try:
                frontmatter.loads(fixed)
            except (yaml.YAMLError, ValueError) as exc:
                self.notify(f"Can't save — invalid YAML: {exc}", severity="error", timeout=8)
                return
            if raw_text != self._original_raw:  # an edit, not just the quoting fix
                fixed = stamp_lastmod(fixed)
            save_raw(post.path, fixed)
            self.notify(f"{post.filename}: saved (raw)")
            self.dismiss(True)
            return

        for field_name in DATE_FIELDS:
            text = self._field_inputs[field_name].value.strip()
            if text and parse_frontmatter_date(text) is None:
                self.notify(f"{field_name}: use YYYY-MM-DD HH:MM:SS", severity="error", timeout=8)
                return

        # Build new metadata starting from original (preserves order and extra fields)
        new_meta = dict(self._original_meta)

        # Update editable fields from inputs
        for field_name, widget in self._field_inputs.items():
            if isinstance(widget, Checkbox):
                # Written when set, or when the post already carries the key
                if widget.value or field_name in new_meta:
                    new_meta[field_name] = widget.value
                continue

            # A variant spelling (Hugo reads keys case-insensitively) gives way to the field's
            for key in [k for k in new_meta if k != field_name and k.lower() == field_name.lower()]:
                new_meta[field_name] = new_meta.pop(key)
            value = widget.value.strip()
            if field_name in DATE_FIELDS and value == _as_text(new_meta.get(field_name)).strip():
                continue  # unchanged: keep the value as it was written (a bare day stays one)
            if not value:
                if field_name != "title" and field_name in new_meta:
                    del new_meta[field_name]
                continue
            new_meta[field_name] = value

        self._apply_category(new_meta)

        # Get body content
        body_editor = self.query_one("#body-editor", TextArea)
        new_content = body_editor.text

        # Build post object and save through centralised writer

        fm_post = frontmatter.Post(new_content, **new_meta)
        save_post(post.path, fm_post, edited=self._is_dirty())

        self.notify(f"{post.filename}: saved")
        self.dismiss(True)

    def action_back(self) -> None:
        """Go back, confirming if dirty."""
        if self._is_dirty():
            def on_confirm(discard: bool) -> None:
                if discard:
                    self.dismiss(False)

            self.app.push_screen(ConfirmDiscardScreen(), on_confirm)
        else:
            self.dismiss(False)

    def _pick_date(self, field_name: str) -> None:
        widget = self._field_inputs[field_name]

        def on_picked(value) -> None:
            if value is not None:
                widget.value = format_frontmatter_date(value)

        self.app.push_screen(DatePickerScreen(parse_frontmatter_date(widget.value)), on_picked)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id and event.button.id.startswith("pick-"):
            self._pick_date(event.button.id.removeprefix("pick-"))
        elif event.button.id == "btn-toggle-raw":
            self.action_toggle_raw()
        elif event.button.id == "btn-strip-emojis":
            self.action_strip_emojis()
        elif event.button.id == "btn-links-to-md":
            self.action_links_to_markdown()
        elif event.button.id == "btn-save":
            self.action_save()
        elif event.button.id == "btn-cancel-edit":
            self.action_back()
