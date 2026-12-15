"""漫译工作台 · Web UI entry point (route two: web front end + one local Python backend).

    .venv\\Scripts\\python.exe web_app.py            desktop window (pywebview / Edge WebView2)
    .venv\\Scripts\\python.exe web_app.py --serve    local server only, prints the URL to open
    .venv\\Scripts\\python.exe web_app.py --dev      window on the Vite dev server (cd web && npm run dev)

启动工作台.bat opens this window; it first asks `web_app.py --front-end-state` and rebuilds web/dist
when the front end changed. The PySide6 workbench (app.py) is untouched and starts with 启动经典版工作台.bat.
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # the backend only paints into images

import argparse
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _logging(log_dir: Path, debug: bool):
    handlers: list[logging.Handler] = []
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_dir / "web.log", encoding="utf-8"))
    except OSError:
        pass
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if debug else logging.WARNING, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _isolate_settings(folder: Path):
    """Keep preferences and the recent list in INI files under folder (tests, screenshots)."""
    from PySide6 import QtCore

    folder.mkdir(parents=True, exist_ok=True)
    base = QtCore.QSettings

    class FolderSettings(base):
        def __init__(self, *args, **kwargs):
            if len(args) == 2 and args[0] == "ComicWorkbench":
                args = (str(folder / f"{args[1]}.ini"), base.Format.IniFormat)
            super().__init__(*args, **kwargs)

    QtCore.QSettings = FolderSettings  # before home_view imports it by name


def _quiet_console():
    """pythonw (the double-click launcher) has no console: sys.stdout and sys.stderr are None, and a
    library that writes progress there would fail mid-task. Give them somewhere harmless."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    _quiet_console()
    parser = argparse.ArgumentParser(description="漫译工作台（Web 界面）")
    parser.add_argument("--serve", action="store_true", help="只启动本地服务并打印地址，不开窗口")
    parser.add_argument("--dev", action="store_true", help="窗口加载 Vite 开发服务器（热重载）")
    parser.add_argument("--dev-url", default="http://localhost:5173", help="Vite 开发服务器地址")
    parser.add_argument("--port", type=int, default=0, help="本地端口（默认随机空闲端口）")
    parser.add_argument("--projects", help="工程保存目录（默认与桌面版相同）")
    parser.add_argument("--library", help="作品书架数据库（默认与桌面版相同）")
    parser.add_argument("--settings", help="把偏好与最近列表存到此目录（测试、截图用，不影响日常设置）")
    parser.add_argument("--debug", action="store_true", help="开启 WebView 开发者工具与调试日志")
    parser.add_argument("--inspect-port", type=int, help="本机调试端口（自动化检查窗口内页面用，仅监听 127.0.0.1）")
    parser.add_argument("--front-end-state", action="store_true",
                        help="只检查 web/dist 是否需要重新打包：退出码 0 无需，1 需打包，2 需先安装依赖再打包")
    args = parser.parse_args(argv)
    if args.front_end_state:
        from server import front_end

        state = front_end.state()
        if state != front_end.READY:
            print("The web interface has changed since it was last built." if (front_end.WEB / "dist" / "index.html").is_file()
                  else "The web interface has not been built yet.", flush=True)
        return front_end.EXIT_CODES[state]
    if args.settings:
        _isolate_settings(Path(args.settings))

    from server.app import AppContext, create_app
    from server.prefs import Folders
    from server.runtime import LocalServer

    folders = None
    if args.projects or args.library:
        defaults = Folders.default()
        folders = Folders(Path(args.projects) if args.projects else defaults.projects_home,
                          Path(args.library) if args.library else defaults.library)
    ctx = AppContext.create(folders=folders, shell="browser" if args.serve else "pywebview")
    data_dir = ctx.folders.library.parent
    _logging(data_dir, args.debug)

    dev_url = args.dev_url.rstrip("/")
    dev_origins = None
    if args.dev:
        dev_origins = sorted({dev_url, dev_url.replace("localhost", "127.0.0.1")})
    server = None
    try:
        server = LocalServer(create_app(ctx, dev_origins=dev_origins, allowed_hosts=set()), port=args.port)
        server.start()
        # The token travels in the fragment: never sent to a server, never in a log line.
        fragment = f"t={ctx.token}"
        url = f"{dev_url}/#{fragment}&api={server.origin}" if args.dev else f"{server.origin}/#{fragment}"
        if args.serve:
            print(f"漫译工作台本地服务已启动：{url}", flush=True)
            try:
                while True:
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
        else:
            from server.brand import write_icon
            from server.shell import Shell
            icon = None
            try:
                icon = ctx.core.run(write_icon, data_dir / "web-icon.ico")
            except OSError:
                logging.getLogger(__name__).warning("could not write the window icon", exc_info=True)
            if args.inspect_port:
                import webview
                webview.settings["REMOTE_DEBUGGING_PORT"] = args.inspect_port
            Shell(url, theme=ctx.prefs.theme, icon=icon, debug=args.debug).run()
    finally:
        if server is not None:
            server.stop()
        ctx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
