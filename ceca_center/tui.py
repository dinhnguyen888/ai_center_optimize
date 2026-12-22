"""Optional Textual frontend for trusted local operators."""
import asyncio
import importlib
import importlib.util
import json
from dataclasses import dataclass

from textual.app import App, ComposeResult
from textual.screen import Screen
from rich.table import Table
from rich.text import Text
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Footer, Header, Input, OptionList, Static

from .models.schemas import ServiceError


@dataclass(frozen=True)
class Menu:
    key: str
    label: str
    action: object
    roles: tuple
    sequence: int
    parent: str | None


class Menus:
    def __init__(self, env):
        self.env = env
        self.items = {}
        self.menu("core.home", "Tổng quan", lambda e: {
            "Workspace": e.workspace, "Người dùng": e.subject,
            "Addon đang bật": list(e.registry.plan)}, sequence=0)
        for package in env.registry.plan.values():
            path = package + ".tui"
            if importlib.util.find_spec(path):
                importlib.import_module(path).register_tui(self)

    def menu(self, key, label, action=None, *, roles=(), sequence=50, parent=None):
        if (not key or key in self.items or isinstance(roles, str)
                or (parent is not None and parent not in self.items)
                or (action is not None and not callable(action))):
            raise ValueError(f"Invalid menu: {key}")
        self.items[key] = Menu(key, label, action, tuple(roles), sequence, parent)

    def visible(self):
        roles = set(self.env.current()["role_ids"])
        def walk(parent, prefix):
            children = [m for m in self.items.values() if m.parent == parent]
            for item in sorted(children, key=lambda m: (m.sequence, m.key)):
                if item.roles and not roles.intersection(item.roles):
                    continue
                if item.action:
                    yield item.key, prefix + item.label
                yield from walk(item.key, prefix + item.label + " / ")
        return dict(walk(None, ""))

    def open(self, key):
        if key not in self.visible():
            raise ServiceError(403, "menu_forbidden")
        return self.items[key].action(self.env)


def render_data(data):
    if isinstance(data, dict):
        table = Table.grid(padding=(0, 3), expand=True)
        table.add_column(style="bold cyan", ratio=1)
        table.add_column(ratio=2)
        for key, value in data.items():
            cell = "\n".join(map(str, value)) if isinstance(value, list) else str(value)
            table.add_row(Text(str(key)), Text(cell))
        return table
    if isinstance(data, list) and data and all(isinstance(r, dict) for r in data):
        keys = list(data[0])
        table = Table(*keys, header_style="bold cyan", show_lines=True)
        for row in data:
            table.add_row(*(Text("—" if row.get(k) is None else str(row[k])) for k in keys))
        return table
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


class Console(App):
    TITLE = "CECA Center"
    BINDINGS = [("q", "quit", "Thoát"), ("f5", "refresh_view", "Làm mới"),
                ("escape", "navigate", "Menu")]
    CSS = """
    Screen { background: #101822; }
    Header, Footer { background: #173346; }
    OptionList { width: 28; background: #152637; padding: 1; }
    #panel { padding: 1 2; }
    #heading { color: #60e5cb; text-style: bold; margin-bottom: 1; }
    #answer { height: auto; }
    Input { dock: bottom; }
    """

    def __init__(self, env, initial="core.home"):
        super().__init__()
        self.menus = Menus(env)
        self.keys = self.menus.visible()
        if initial not in self.keys:
            raise ServiceError(403, "menu_unavailable")
        self.current_key = initial
        self.revision = 0
        self.sub_title = env.workspace

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(*self.keys.values())
            with Vertical(id="panel"):
                yield Static(id="heading", markup=False)
                with VerticalScroll() as viewport:
                    viewport.styles.overflow_x = "auto"
                    yield Static(id="answer", markup=False)
                yield Input(placeholder="Nhập câu hỏi rồi nhấn Enter")
        yield Footer()

    async def on_mount(self):
        self.query_one(OptionList).highlighted = list(self.keys).index(self.current_key)
        await self.action_refresh_view()

    def action_navigate(self):
        self.query_one(OptionList).focus()

    async def on_option_list_option_selected(self, event):
        self.current_key = list(self.keys)[event.option_index]
        await self.action_refresh_view()

    async def action_refresh_view(self):
        self.revision += 1
        box = self.query_one(Input)
        box.display = False
        self.query_one("#heading", Static).update(self.keys[self.current_key])
        view = self.query_one("#answer", Static)
        view.update("Đang tải…")
        try:
            data = await asyncio.to_thread(self.menus.open, self.current_key)
            if isinstance(data, Screen):
                view.update("Nhấn Enter để mở lại.")
                self.push_screen(data)
            elif callable(data):
                view.update("Đặt câu hỏi để bắt đầu.")
                box.display = True
                box.focus()
            elif isinstance(data, list) and not data:
                view.update("Chưa có dữ liệu.")
            else:
                view.update(render_data(data))
        except ServiceError as exc:
            view.update(exc.code)
        except Exception:
            view.update("Không tải được dữ liệu. Nhấn F5 để thử lại.")

    def on_input_submitted(self, event):
        if not event.value.strip():
            return
        event.input.value = ""
        self.query_one("#answer", Static).update("Đang xử lý…")
        self.run_worker(self.ask(self.current_key, event.value, self.revision), exclusive=True)

    async def ask(self, key, question, revision):
        try:
            handler = await asyncio.to_thread(self.menus.open, key)
            answer = await handler(question)
        except ServiceError as exc:
            answer = exc.code
        except Exception:
            answer = "Không thể xử lý yêu cầu."
        if revision == self.revision:
            self.query_one("#answer", Static).update(str(answer))

