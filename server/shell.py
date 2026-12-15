"""The desktop shell: one frameless pywebview (Edge WebView2) window around the local web UI.

The page draws its own 36px title bar. It calls ``window.pywebview.api.*`` (``ShellApi``) to
move, resize, minimise, maximise and close the native window, to open file dialogs, and to keep
the native background and border in step with the theme. Files dropped on the window arrive with
their full paths through pywebview's WebView2 bridge and are handed to ``window.__cwShell``.
"""
from __future__ import annotations

import ctypes
import json
import logging
import sys
import threading
import time
from pathlib import Path

from .prefs import THEME_BACKGROUND, THEME_BORDER, THEMES

log = logging.getLogger(__name__)

# The page saves, then calls ShellApi.close; a page without the hook is closed straight away.
ASK_CLOSE = ("window.__cwShell && window.__cwShell.closeRequested ? window.__cwShell.closeRequested()"
             " : window.pywebview.api.close()")
# seconds: a page that has not even answered a close request in this long is not responding (hung,
# crashed), and the next close request closes the window without it. A page that answered decides.
CLOSE_UNHEARD = 6.0

IMAGE_TYPES = ("漫画图片 (*.png;*.jpg;*.jpeg;*.bmp;*.webp)", "所有文件 (*.*)")
PROJECT_TYPES = ("漫画工程 (*.comicproj)",)
SAVE_TYPES = {
    "page": ("PNG 图片 (*.png)", "JPEG 图片 (*.jpg;*.jpeg)", "WebP 图片 (*.webp)", "分层 PSD (*.psd)"),
    "effects": ("PNG 图片 (*.png)",),
    "book": ("漫画阅读包 (*.cbz)",),
}
MIN_SIZE = (1100, 700)
CF_UNICODETEXT = 13


def clipboard_text() -> str:
    """The text on the Windows clipboard, read the way the desktop window did (QClipboard.text()).

    WebView2 answers ``navigator.clipboard.readText()`` with a permission prompt, so 从剪贴板粘贴
    reads it here instead. Nothing on the clipboard, or a clipboard held by another program: "".
    """
    if sys.platform != "win32":
        return ""
    import time
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    for _ in range(10):  # another program may hold it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def initial_size() -> tuple[int, int]:
    """1440×900 logical pixels, or 92% of the work area on smaller screens."""
    width, height = 1440, 900
    if sys.platform == "win32":
        try:
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
            scale = ctypes.windll.user32.GetDpiForSystem() / 96.0 or 1.0
            work_w, work_h = (rect.right - rect.left) / scale, (rect.bottom - rect.top) / scale
            if work_w > 0 and work_h > 0:
                width, height = min(width, int(work_w * 0.92)), min(height, int(work_h * 0.92))
        except (AttributeError, OSError, ValueError):
            pass
    return max(width, MIN_SIZE[0]), max(height, MIN_SIZE[1])


class ShellApi:
    """Exposed to the page as ``window.pywebview.api``. Public methods only; no public attributes."""

    def __init__(self, shell: "Shell"):
        self._shell = shell

    def info(self) -> dict:
        return {"platform": "pywebview", "maximized": self._shell.maximized,
                "nativeFrame": self._shell.native_frame_ready}

    def minimize(self):
        self._shell.window.minimize()

    def toggle_maximize(self) -> bool:
        shell = self._shell
        if shell.maximized:
            shell.window.restore()
        else:
            shell.window.maximize()
        return shell.read_maximized()

    def close_heard(self):
        """The page has the close request and is settling it (saving, or asking the user)."""
        self._shell.close_heard()

    def close(self):
        """The page has saved what was typed (or the user chose to leave without it): close."""
        self._shell.may_close = True
        self._shell.window.destroy()

    def start_drag(self) -> bool:
        return self._shell.on_ui(lambda frame: frame.begin_move())

    def start_resize(self, edge: str) -> bool:
        return self._shell.on_ui(lambda frame: frame.begin_resize(str(edge)))

    def set_theme(self, theme: str):
        self._shell.apply_theme(theme)

    def pick_images(self) -> list[str]:
        import webview
        found = self._shell.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                                      file_types=IMAGE_TYPES)
        return list(found or [])

    def pick_folder(self) -> str | None:
        import webview
        found = self._shell.window.create_file_dialog(webview.FileDialog.FOLDER)
        return found[0] if found else None

    def pick_project(self) -> str | None:
        import webview
        found = self._shell.window.create_file_dialog(webview.FileDialog.OPEN, file_types=PROJECT_TYPES)
        return found[0] if found else None

    def pick_projects(self) -> list[str]:
        """ShelfDialog.browse_chapters: several chapter projects at once."""
        import webview
        found = self._shell.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                                                      file_types=PROJECT_TYPES)
        return list(found or [])

    def read_clipboard(self) -> str:
        return clipboard_text()

    def pick_save(self, folder: str = "", name: str = "", kind: str = "page") -> str | None:
        """export_actions' save dialogs: one page, its sound-effect layer, or the chapter book."""
        import webview
        found = self._shell.window.create_file_dialog(
            webview.FileDialog.SAVE, directory=folder or "", save_filename=name or "",
            file_types=SAVE_TYPES.get(kind, SAVE_TYPES["page"]))
        if not found:
            return None
        return found if isinstance(found, str) else found[0]

    def pick_new_project(self, folder: str = "") -> str | None:
        import webview
        found = self._shell.window.create_file_dialog(
            webview.FileDialog.SAVE, directory=folder or "", save_filename="未命名漫画.comicproj",
            file_types=PROJECT_TYPES)
        if not found:
            return None
        return found if isinstance(found, str) else found[0]


class Shell:
    def __init__(self, url: str, *, theme: str = "light", icon: Path | None = None, debug: bool = False):
        self.url = url
        self.theme = theme if theme in THEMES else "light"
        self.icon = icon
        self.debug = debug
        self.window = None
        self.maximized = False
        self.native_frame_ready = False
        self._frame = None
        self._drop_bound = False
        self._lock = threading.Lock()
        # Closing from the system (Alt+F4, the taskbar, ×) first asks the page to save what was typed;
        # the page closes the window itself once it has, or keeps it open if the user chose to stay.
        # Pressing × again never decides for the user: it asks the page again (which joins the
        # question already open). Only a page that never answered is closed without it.
        self.may_close = False
        self._close_asked = 0.0
        self._close_heard = True        # no request waiting for the page's answer

    # -- running

    def run(self):
        import webview

        width, height = initial_size()
        self.window = webview.create_window(
            "漫译工作台", self.url, js_api=ShellApi(self), width=width, height=height,
            min_size=MIN_SIZE, frameless=True, easy_drag=False, shadow=True, text_select=True,
            background_color=THEME_BACKGROUND[self.theme])
        events = self.window.events
        events.shown += self._on_shown
        events.loaded += self._on_loaded
        events.maximized += self._on_state
        events.restored += self._on_state
        events.closing += self._on_closing
        webview.start(debug=self.debug, private_mode=True, gui="edgechromium",
                      icon=str(self.icon) if self.icon else None)

    # -- native helpers (UI thread)

    def _invoke(self, fn):
        """Run fn on the window's UI thread and return its result."""
        from System import Func, Type  # pythonnet, loaded by pywebview's WinForms backend

        form = self.window.native
        box = {}

        def call():
            box["value"] = fn()
        form.Invoke(Func[Type](call))
        return box.get("value")

    def on_ui(self, fn):
        if self._frame is None:
            return False
        try:
            return bool(self._invoke(lambda: fn(self._frame)))
        except Exception:
            log.exception("window operation failed")
            return False

    def read_maximized(self) -> bool:
        try:
            from System.Windows.Forms import FormWindowState
            self.maximized = self.window.native.WindowState == FormWindowState.Maximized
        except Exception:
            pass
        return self.maximized

    def apply_theme(self, theme: str):
        if theme not in THEMES:
            raise ValueError("未知主题。")
        self.theme = theme

        def paint():
            from System.Drawing import ColorTranslator
            self.window.native.BackColor = ColorTranslator.FromHtml(THEME_BACKGROUND[theme])
            if self._frame is not None:
                self._frame.set_border_color(THEME_BORDER[theme])
        try:
            self._invoke(paint)
        except Exception:
            log.exception("could not repaint the native window for the theme")

    # -- events

    def _on_shown(self):
        if sys.platform != "win32":
            return
        try:
            from .win_frame import NativeFrame
            hwnd = int(self.window.native.Handle.ToInt64())
            frame = NativeFrame(hwnd)
            self._invoke(frame.install)
            self._frame = frame
            self.native_frame_ready = True
            self.apply_theme(self.theme)
        except Exception:
            # The window still works: pywebview's own frameless window, without snapping.
            log.exception("native frame unavailable")

    def _on_loaded(self):
        self._push_state()
        with self._lock:
            if self._drop_bound:
                return
            self._drop_bound = True
        try:
            from webview.dom import DOMEventHandler
            self.window.dom.document.events.drop += DOMEventHandler(self._on_drop, True, False)
        except Exception:
            log.exception("file drop bridge unavailable")

    def _on_closing(self):
        """Hold the window open until the page has saved the last change (see ShellApi.close)."""
        return self.closing_allowed(time.monotonic())

    def closing_allowed(self, now: float) -> bool:
        if self.may_close:
            return True
        if not self._close_heard and now - self._close_asked >= CLOSE_UNHEARD:
            return True                 # asked before, never answered: the page is not responding
        if self._close_heard:
            self._close_asked = now
            self._close_heard = False
        # Never wait on the page from the UI thread: ask from a thread of its own.
        threading.Thread(target=self._js, args=(ASK_CLOSE,), name="cw-close", daemon=True).start()
        return False

    def close_heard(self):
        self._close_heard = True

    def _on_state(self):
        self.read_maximized()
        self._push_state()

    def _push_state(self):
        state = "maximized" if self.maximized else "normal"
        self._js(f"window.__cwShell && window.__cwShell.windowState({json.dumps(state)})")

    def _on_drop(self, event):
        files = (event or {}).get("dataTransfer", {}).get("files", []) or []
        paths = [f["pywebviewFullPath"] for f in files if isinstance(f, dict) and f.get("pywebviewFullPath")]
        if paths:
            self._js(f"window.__cwShell && window.__cwShell.dropped({json.dumps(paths, ensure_ascii=False)})")

    def _js(self, script: str):
        try:
            self.window.evaluate_js(script)
        except Exception:
            log.exception("could not reach the page")
