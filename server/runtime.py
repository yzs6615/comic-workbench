"""Serve the guarded app on a random loopback port in a background thread."""
from __future__ import annotations

import socket
import sys
import threading
import time

import uvicorn


class LocalServer:
    def __init__(self, app, *, host: str = "127.0.0.1", port: int = 0):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":
            # No other process may bind the same port while we hold it.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, port))
        sock.listen(64)
        self._socket = sock
        self.host = host
        self.port = sock.getsockname()[1]
        allowed = getattr(app, "allowed_hosts", None)
        if allowed is not None:
            allowed.update({f"{host}:{self.port}", f"localhost:{self.port}"})
        # log_config=None: uvicorn's own console formatters probe sys.stdout, which pythonw does not
        # have; its warnings go to the process's logging setup (web.log) instead.
        config = uvicorn.Config(app, log_level="warning", log_config=None, access_log=False, lifespan="off",
                                timeout_graceful_shutdown=2)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [sock]},
                                        name="cw-http", daemon=True)

    @property
    def origin(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self, timeout: float = 15.0):
        self._thread.start()
        deadline = time.monotonic() + timeout
        while not self._server.started:
            if not self._thread.is_alive():
                raise RuntimeError("本地服务启动失败。")
            if time.monotonic() > deadline:
                raise RuntimeError("本地服务启动超时。")
            time.sleep(0.02)

    def stop(self):
        self._server.should_exit = True
        self._thread.join(timeout=5)
        try:
            self._socket.close()
        except OSError:
            pass
