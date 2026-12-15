"""Modal to route each LLM task to its own engine (the [tasks] table)."""

from rich.markup import escape
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Label, Static

from hugin.engines import TASKS, Engine, raw_task_map, save_task_map

PICKED = "(engine picked with n)"


class TaskEnginesScreen(ModalScreen[bool]):
    """Table of tasks and their engines; dismisses with True when saved."""

    BINDINGS = [
        ("escape", "cancel", "Back / Cancel"),
        ("s", "save", "Save"),
        ("delete,backspace", "clear", "Use the n engine"),
    ]

    DEFAULT_CSS = """
    TaskEnginesScreen {
        align: center middle;
    }

    #tasks-modal {
        width: 100;
        height: auto;
        max-height: 90%;
        border: solid $accent;
        background: $surface;
        padding: 1 2;
    }

    #tasks-title {
        text-style: bold;
        margin-bottom: 1;
    }

    #tasks-table {
        height: auto;
        max-height: 24;
    }

    #tasks-hint {
        margin-top: 1;
        color: $text-muted;
    }
    """

    def __init__(self, engines: list[Engine], picked_id: str) -> None:
        super().__init__()
        self.engines = engines
        self.picked_id = picked_id
        self.mapping, self.dropped = raw_task_map()
        self._choosing: str | None = None  # the task whose engine is being picked
        self._dirty = False

    def compose(self) -> ComposeResult:
        with Vertical(id="tasks-modal"):
            yield Label("Engine per task", id="tasks-title")
            yield DataTable(id="tasks-table", cursor_type="row", zebra_stripes=True)
            yield Static("", id="tasks-hint")
        yield Footer()

    def on_mount(self) -> None:
        self._show_tasks()
        if self.dropped:
            self.notify(
                f"Not shown, and left out on save: {', '.join(self.dropped)} "
                "(unknown task or no engine name)",
                severity="warning",
            )

    def _hint(self, text: str) -> None:
        self.query_one("#tasks-hint", Static).update(text)

    def _engine(self, engine_id: str) -> Engine | None:
        return next((e for e in self.engines if e.id == engine_id), None)

    def _show_tasks(self, cursor: int = 0) -> None:
        self._choosing = None
        self.query_one("#tasks-title", Label).update("Engine per task")
        self._hint(
            "Enter picks the engine for a task, Del sends it back to the n engine "
            f"({escape(self.picked_id)}), s saves, Escape cancels"
        )
        table = self.query_one("#tasks-table", DataTable)
        table.clear(columns=True)
        table.add_column("Task", key="task")
        table.add_column("What", key="what")
        table.add_column("Engine", key="engine")
        table.add_column("Model", key="model")
        for task, what in TASKS.items():
            engine_id = self.mapping.get(task)
            engine = self._engine(engine_id) if engine_id else None
            if engine_id is None:
                shown, model = PICKED, ""
            elif engine is None:
                shown, model = f"{engine_id} (not in engines.toml)", ""
            else:
                shown = engine_id if engine.available else f"{engine_id} (unavailable)"
                model = engine.model
            table.add_row(task, what, escape(shown), escape(model), key=task)
        table.move_cursor(row=cursor)
        table.focus()

    def _show_engines(self, task: str) -> None:
        self._choosing = task
        self.query_one("#tasks-title", Label).update(f"Engine for {task} ({TASKS[task]})")
        self._hint("Enter to pick, Escape to go back")
        table = self.query_one("#tasks-table", DataTable)
        table.clear(columns=True)
        table.add_column("", key="active", width=2)
        table.add_column("Engine", key="engine")
        table.add_column("Model", key="model")
        table.add_column("Status", key="status")
        current = self.mapping.get(task)
        table.add_row(" ●" if current is None else "", PICKED, "", "", key="__picked__")
        for engine in self.engines:
            table.add_row(
                " ●" if engine.id == current else "", escape(engine.id), escape(engine.model),
                "ready" if engine.available else "no key", key=engine.id,
            )
        table.move_cursor(row=0)
        table.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        key = event.row_key.value
        if self._choosing is None:
            self._show_engines(key)
            return
        task = self._choosing
        if key == "__picked__":
            self.mapping.pop(task, None)
        else:
            engine = self._engine(key)
            if engine is None or not engine.available:
                self.notify(engine.missing if engine else f"No engine {key}", severity="warning")
                return
            self.mapping[task] = key
        self._dirty = True
        self._show_tasks(cursor=list(TASKS).index(task))

    def action_clear(self) -> None:
        if self._choosing is not None:
            return
        table = self.query_one("#tasks-table", DataTable)
        task = list(TASKS)[table.cursor_row]
        if self.mapping.pop(task, None) is not None:
            self._dirty = True
            self._show_tasks(cursor=table.cursor_row)

    def action_save(self) -> None:
        if self._choosing is not None:
            return
        try:
            save_task_map(self.mapping)
        except OSError as e:
            self.notify(f"Could not save engines.toml: {e}", severity="error")
            return
        self.dismiss(True)

    def action_cancel(self) -> None:
        if self._choosing is not None:
            self._show_tasks(cursor=list(TASKS).index(self._choosing))
        elif self._dirty:
            self._dirty = False  # a second Escape leaves
            self.notify("Unsaved changes: s saves, Escape again discards.", severity="warning")
        else:
            self.dismiss(False)
