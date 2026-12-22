"""Reusable Textual screens. Loaders and mutations run outside the UI thread."""
import asyncio

from rich.text import Text
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Input, Static

from .models.schemas import ServiceError


class ConfirmForm(ModalScreen):
    BINDINGS = [("escape", "cancel", "Hủy")]
    DEFAULT_CSS = """
    ConfirmForm { align: center middle; }
    ConfirmForm Vertical { width: 90%; max-width: 60; height: auto;
        padding: 1; background: #152637; border: round #60e5cb; }
    ConfirmForm Input { dock: none; }
    """

    def __init__(self, label, max_length):
        super().__init__()
        self.label, self.limit = label, max_length
        self.pending = None

    def compose(self):
        with Vertical():
            yield Static(self.label, markup=False)
            yield Input(max_length=self.limit)
            yield Static("Enter xem lại · Esc hủy", id="hint", markup=False)

    def action_cancel(self):
        self.dismiss(None)

    def on_input_submitted(self, event):
        event.stop()
        value = event.value.strip()
        if not value:
            return
        if self.pending == value:
            self.dismiss(value)
            return
        self.pending = value
        self.query_one("#hint", Static).update(f'Lưu “{value}”? Enter xác nhận · Esc hủy')


class RecordList(Screen):
    PAGE = 15
    BINDINGS = [
        Binding("escape", "back", "Menu", priority=True),
        Binding("pageup", "previous", "Trước", priority=True),
        Binding("pagedown", "next", "Sau", priority=True),
        ("f3", "search", "Tìm"), ("f4", "filter", "Lọc"),
        ("f5", "reload", "Tải lại"), ("f2", "create", "Thêm"),
    ]
    DEFAULT_CSS = """
    RecordList Input { dock: none; }
    RecordList DataTable { height: 1fr; }
    RecordList #summary { color: #60e5cb; padding: 0 1; }
    """

    def __init__(self, title, columns, load, *, filters=(), form=None):
        super().__init__()
        self.caption, self.columns, self.load = title, columns, load
        self.filters, self.form = ("", *filters), form
        self.page = self.filter_index = 0
        self.term = ""
        self.more = False

    def compose(self):
        yield Static(id="summary", markup=False)
        yield Input(placeholder="Tìm kiếm · Enter áp dụng")
        yield DataTable(cursor_type="row")
        yield Footer()

    def check_action(self, action, parameters):
        if action == "create" and not self.form:
            return None
        if action == "filter" and len(self.filters) == 1:
            return None
        return True

    async def on_mount(self):
        self.query_one(DataTable).add_columns(*self.columns.values())
        await self.action_reload()
        self.query_one(DataTable).focus()

    def action_back(self):
        self.dismiss()

    def action_search(self):
        self.query_one(Input).focus()

    async def on_input_submitted(self, event):
        event.stop()
        self.term, self.page = event.value.strip(), 0
        await self.action_reload()
        self.query_one(DataTable).focus()

    async def action_filter(self):
        self.filter_index = (self.filter_index + 1) % len(self.filters)
        self.page = 0
        await self.action_reload()

    async def action_previous(self):
        if self.page:
            self.page -= 1
            await self.action_reload()

    async def action_next(self):
        if self.more:
            self.page += 1
            await self.action_reload()

    def action_create(self):
        label, limit, _ = self.form
        self.app.push_screen(ConfirmForm(label, limit), self.save)

    async def save(self, value):
        if value is None:
            return
        try:
            await asyncio.to_thread(self.form[2], value)
            self.term, self.page, self.filter_index = "", 0, 0
            self.query_one(Input).value = ""
            self.notify("Đã lưu")
        except ServiceError as exc:
            self.notify(exc.code, severity="error")
        await self.action_reload()

    async def action_reload(self):
        table = self.query_one(DataTable)
        summary = self.query_one("#summary", Static)
        table.clear()
        self.more = False
        summary.update("Đang tải…")
        selected = self.filters[self.filter_index]
        try:
            rows = await asyncio.to_thread(self.load, self.term, selected,
                                           self.PAGE + 1, self.page * self.PAGE)
        except ServiceError as exc:
            summary.update(exc.code)
            return
        self.more = len(rows) > self.PAGE
        for row in rows[:self.PAGE]:
            table.add_row(*(Text(str(row[key])) for key in self.columns))
        status = f"Trang {self.page + 1}" if rows else "Không có dữ liệu"
        summary.update(f"{self.caption} · {selected or 'Tất cả'} · {status}")

