"""A local, per-conversation preview window. Only the companion's own UI is changed."""
import ctypes
from ctypes import wintypes
import json
from bisect import bisect_left
import os
from pathlib import Path
import subprocess
import sys
import time
import tkinter as tk
import uuid

from PIL import ImageTk

from history import History, current_thread, session_path
from markers import clipped_edges, locate, read_rail_state
from view import Card, rail, KEY

DATA = Path(os.environ["LOCALAPPDATA"]) / "ChatDots"
STATE = DATA / "active.json"
CLICK_THROUGH = 0x00080000 | 0x00000020  # WS_EX_LAYERED | WS_EX_TRANSPARENT
user32 = ctypes.WinDLL("user32")
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def clamp(value, start, end):
    return max(start, min(value, end))


class Popup:
    def __init__(self, root, transparent=False):
        self.window = window = tk.Toplevel(root)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True, "-transparentcolor", KEY)
        self.label = tk.Label(window, borderwidth=0, highlightthickness=0, padx=0, pady=0)
        self.label.pack()
        window.update_idletasks()
        self.handle = user32.GetAncestor(window.winfo_id(), 2)
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW keeps typing focus in the chat.
        self.flags = 0x08000080 | (CLICK_THROUGH if transparent else 0)
        self.bounds = None

    def display(self, image, x, y):
        self.photo = ImageTk.PhotoImage(image)
        self.label.configure(image=self.photo)
        self.window.geometry(f"{image.width}x{image.height}+{x}+{y}")
        if not self.bounds:
            self.apply_flags()
            self.window.deiconify()
            self.window.update_idletasks()
            self.apply_flags()
        self.bounds = (x, y, x + image.width, y + image.height)

    def apply_flags(self):
        style = user32.GetWindowLongW(self.handle, -20)
        user32.SetWindowLongW(self.handle, -20, style | self.flags)

    def hide(self):
        if self.bounds:
            self.window.withdraw()
            self.bounds = None

    def contains(self, x, y):
        if not self.bounds:
            return False
        left, top, right, bottom = self.bounds
        return left <= x < right and top <= y < bottom


class Overlay:
    def __init__(self, host, token, history):
        self.host = host
        self.token = token
        self.history = history
        self.root = tk.Tk()
        self.root.withdraw()
        self.bar = Popup(self.root, transparent=True)
        self.tip = Popup(self.root)
        self.tip.label.bind("<MouseWheel>", self.move_preview)
        self.rect = self.markers = None
        self.hovered = self.reading = self.card = None
        self.mapped = []
        self.first_message = None
        self.rail_anchor = None
        self.edges = None
        self.attachments = set()
        self.last_check = self.next_scan = self.hover_time = 0
        self.next_route_check = 0
        self.status = None

    @property
    def turns(self):
        return self.history.turns if self.history else []

    def follow_chat(self, now):
        """Discard the old mapping before looking up a newly visible local chat."""
        self.next_route_check = now + .2
        thread_id = current_thread()
        if self.history and thread_id == self.history.thread_id:
            return
        if self.history:
            self.clear()
            self.history = None
        if thread_id is None:
            return
        try:
            history = History(session_path(thread_id))
            history.refresh()
        except (OSError, ValueError):
            self.next_route_check = now + 1.5
            return
        if current_thread() == thread_id:
            self.history = history
            self.next_scan = now + .08

    def report(self):
        count = len(self.markers.rows) if self.markers else 0
        style = user32.GetWindowLongW(self.bar.handle, -20)
        return {"thread": self.history.thread_id if self.history else None,
                "messages": len(self.turns), "markers": count, "attachments": len(self.attachments),
                "first": self.first_message + 1 if self.first_message is not None else None,
                "edges": self.edges,
                "reading": self.reading + 1 if self.reading is not None else None,
                "visible": bool(self.bar.bounds), "foreground": bool(self.rect),
                "click_through": (style & CLICK_THROUGH) == CLICK_THROUGH}

    def clear(self, keep_anchor=False):
        if not keep_anchor:
            self.rail_anchor = None
        self.bar.hide()
        self.tip.hide()
        self.markers = self.hovered = self.reading = self.card = None
        self.mapped = []
        self.first_message = self.edges = None
        self.attachments.clear()

    def map_messages(self):
        """Anchor long lists to the visible beginning or end, never scale indices."""
        marks = self.markers
        count = len(marks.rows)
        self.mapped = self.history.for_markers(count)
        self.first_message = 0 if self.mapped else None
        self.edges = None
        if not self.mapped and count < len(self.turns) and count >= 10:
            self.edges = clipped_edges(marks)
            above, below = self.edges
            if above and not below:
                self.first_message = len(self.turns) - count
            elif below and not above:
                self.first_message = 0
            elif above and below and self.rail_anchor is not None and self.reading is not None:
                # Scrolling just the rail leaves the conversation's reading mark
                # on the same message. Use its change in row to align the slice.
                start = self.rail_anchor - self.reading
                if 0 < start < len(self.turns) - count:
                    self.first_message = start
            elif not above and not below and self.reading in (0, count - 1):
                self.first_message = 0 if self.reading == 0 else len(self.turns) - count
            if self.first_message is not None:
                self.mapped = self.turns[self.first_message:self.first_message + count]
        self.attachments = {i for i, turn in enumerate(self.mapped) if turn.files}

    def realign(self, now, changed):
        hovering = self.bar.contains(*self.root.winfo_pointerxy())
        if hovering and not changed and self.first_message is not None and self.reading is not None:
            self.rail_anchor = self.first_message + self.reading
        self.clear(keep_anchor=hovering and not changed)
        # Give the compositor a frame to reveal the underlying dashes.
        self.next_scan = now + .06

    def align(self, now, changed):
        if self.markers:
            aligned, reading = read_rail_state(self.markers)
            if not changed and aligned:
                # Hover can temporarily flatten the native stroke colors.
                if self.edges is not None and self.edges != clipped_edges(self.markers):
                    return self.realign(now, changed)
                if reading is not None and reading != self.reading:
                    self.reading = reading
                    self.paint_bar()
                self.next_scan = now + .10
                return
            return self.realign(now, changed)
        marks = locate(self.rect, len(self.turns))
        if not marks:
            self.clear()
            self.next_scan = now + 1.5
            return
        self.markers = marks
        _, self.reading = read_rail_state(marks)
        self.map_messages()
        self.paint_bar()
        self.next_scan = now + .10

    def paint_bar(self):
        image, x, y = rail(self.markers, self.attachments, self.hovered, self.reading)
        self.bar.display(image, x, y)

    def show_card(self):
        bounds = self.bar.bounds
        gap = round(self.scale * 6)
        left, top, right, bottom = self.rect
        mid = self.markers.rows[self.hovered]
        x = bounds[0] - gap - self.card.width
        y = mid - self.card.height // 2
        if x < left:
            # When there is no room to the left, leave the native tooltip to the right.
            x = bounds[2] + gap
            if mid < (top + bottom) // 2:
                y = mid + round(100*self.scale)
            else:
                y = mid - self.card.height - round(100*self.scale)
        x = clamp(x, left + gap, right - gap - self.card.width)
        y = clamp(y, top + gap, bottom - gap - self.card.height)
        self.tip.display(self.card.render(self.scroll), x, y)

    def select(self, index):
        self.hovered = index
        self.paint_bar()
        self.tip.hide()
        self.card = None
        if index not in self.attachments:
            return
        left, top, right, bottom = self.rect
        room = self.bar.bounds[0] - left - round(13*self.scale)
        if room < round(170*self.scale):
            room = right - self.bar.bounds[2] - 24
        width = min(round(355*self.scale), room)
        height = min(round(442*self.scale), bottom - top - 36)
        if width < round(140*self.scale) or height < round(140*self.scale):
            return
        total = len(self.turns) if self.edges is not None else len(self.mapped)
        self.card = Card(self.mapped[index], self.first_message + index + 1, total,
                         self.scale, width, height)
        self.scroll = 0
        self.show_card()

    def move_preview(self, event):
        if self.card and self.card.max_offset:
            step = round(58*self.scale) * (-1 if event.delta > 0 else 1)
            self.scroll = clamp(self.scroll + step, 0, self.card.max_offset)
            self.show_card()

    def hover(self, now):
        x, y = self.root.winfo_pointerxy()
        if self.tip.contains(x, y):
            self.hover_time = now
            return
        markers = self.markers
        if self.bar.contains(x, y):
            index = bisect_left(markers.rows, y)
            if index == len(markers.rows) or (index and y-markers.rows[index-1] < markers.rows[index]-y):
                index -= 1
            if abs(y - markers.rows[index]) <= markers.pitch / 2 + .5:
                self.hover_time = now
                if index != self.hovered:
                    self.select(index)
                return
        if self.hovered is not None and now - self.hover_time > (.3 if self.card else .09):
            self.select(None)

    def tick(self):
        now = time.monotonic()
        changed = False
        if now - self.last_check >= .65:
            self.last_check = now
            if not user32.IsWindow(self.host) or read(STATE).get("token") != self.token:
                return self.root.destroy()
            if self.history and self.rect:
                try:
                    changed = self.history.refresh()
                except FileNotFoundError:
                    self.clear()
                    self.history = None
                except PermissionError:
                    pass
        rect = wintypes.RECT()
        focused = user32.GetForegroundWindow() in (self.host, self.tip.handle)
        visible = focused and not user32.IsIconic(self.host) and user32.GetWindowRect(self.host, ctypes.byref(rect))
        if visible and rect.right-rect.left > 260 and rect.bottom-rect.top > 320:
            bounds = rect.left, rect.top, rect.right, rect.bottom
            if self.rect != bounds:
                self.clear()
                self.rect = bounds
                self.scale = clamp(user32.GetDpiForWindow(self.host) / 96, 1, 3)
                self.next_scan = 0
                self.next_route_check = 0
            if now >= self.next_route_check:
                self.follow_chat(now)
            if self.history and (now >= self.next_scan or changed):
                self.align(now, changed)
            if self.markers:
                self.hover(now)
        elif self.rect:
            self.rect = None
            self.clear()
        report = self.report()
        if report != self.status and read(STATE).get("token") == self.token:
            write(STATE, {"token": self.token, "pid": os.getpid(), **report})
            self.status = report
        self.root.after(45 if visible else 220, self.tick)


def run(host, token):
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    history = History(session_path(os.environ["CODEX_THREAD_ID"]))
    history.refresh()
    if not history.turns or not user32.IsWindow(host):
        raise RuntimeError("请在 ChatGPT 窗口打开一条有本地消息的对话。")
    app = Overlay(host, token, history)
    try:
        write(STATE, {"token": token, "pid": os.getpid()})
        app.tick()
        write(DATA / (token + ".ready"), app.report())
        app.root.mainloop()
    finally:
        if read(STATE).get("token") == token:
            STATE.unlink(missing_ok=True)


def start():
    session_path(os.environ.get("CODEX_THREAD_ID", ""))
    # Only query the chat window handle. The program never sends it keys or clicks.
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    handles = subprocess.check_output([str(shell), "-NoProfile", "-NonInteractive", "-Command",
        "Get-Process -Name ChatGPT -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object { $_.MainWindowHandle.ToInt64() }"],
        text=True, creationflags=subprocess.CREATE_NO_WINDOW).split()
    if not handles:
        raise RuntimeError("没有找到打开的 ChatGPT 桌面窗口。")
    active = str(user32.GetForegroundWindow())
    if len(handles) > 1 and active not in handles:
        raise RuntimeError("请先将需要圆点的 ChatGPT 窗口放到前台。")
    handle = active if active in handles else handles[0]
    token = uuid.uuid4().hex
    ready = DATA / (token + ".ready")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    child = subprocess.Popen([str(pythonw), "-B", "-X", "utf8", str(Path(__file__).resolve()),
                              "show", handle, token], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        for _ in range(120):
            result = read(ready)
            if result:
                print(result)
                return
            if child.poll() is not None:
                raise RuntimeError("圆点未能启动，请检查这条对话的记录和 Python 依赖。")
            time.sleep(.1)
        raise RuntimeError("等待圆点启动超时。")
    finally:
        ready.unlink(missing_ok=True)


if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    if action == "show":
        run(int(sys.argv[2]), sys.argv[3])
    elif action == "start":
        start()
    elif action == "stop":
        STATE.unlink(missing_ok=True)
        print("已请求关闭对话圆点")
    else:
        raise SystemExit("使用 start 或 stop")

