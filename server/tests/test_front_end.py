"""The launcher's check: rebuild web/dist only when the front end changed since the last build."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from server import front_end
from server.front_end import BUILD, INSTALL, READY, state

ROOT = Path(__file__).resolve().parents[2]


class FrontEndStateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.web = Path(self._tmp.name)
        self.clock = 1_700_000_000

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, name: str):
        """Write a file one tick later than the last one written."""
        path = self.web / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
        self.clock += 10
        os.utime(path, (self.clock, self.clock))
        return path

    def built_project(self):
        for name in ("package.json", "package-lock.json", "vite.config.ts", "tsconfig.json", "index.html",
                     "src/main.tsx", "src/styles/app.css", "public/favicon.svg"):
            self.put(name)
        self.put("node_modules/.package-lock.json")
        self.put("dist/index.html")

    def test_fresh_build_is_ready(self):
        self.built_project()
        self.assertEqual(state(self.web), READY)

    def test_a_changed_source_needs_a_build(self):
        self.built_project()
        self.put("src/styles/app.css")
        self.assertEqual(state(self.web), BUILD)
        self.put("dist/index.html")
        self.assertEqual(state(self.web), READY)
        self.put("public/fonts/serif.woff2")
        self.assertEqual(state(self.web), BUILD)

    def test_tests_and_screenshots_do_not_trigger_a_build(self):
        self.built_project()
        for name in ("e2e/flow.spec.ts", "e2e/shots/40-flow-menu-light.png", "playwright.config.ts",
                     "test-results/.last-run.json", "node_modules/vite/index.js"):
            self.put(name)
        self.assertEqual(state(self.web), READY)

    def test_missing_build_needs_a_build_or_an_install_first(self):
        self.built_project()
        (self.web / "dist" / "index.html").unlink()
        self.assertEqual(state(self.web), BUILD)
        (self.web / "node_modules" / ".package-lock.json").unlink()
        self.assertEqual(state(self.web), INSTALL)

    def test_a_build_missing_its_scripts_or_styles_is_rebuilt(self):
        self.built_project()
        index = self.web / "dist" / "index.html"
        index.write_text('<script type="module" src="/assets/index-a1.js"></script>'
                         '<link rel="stylesheet" href="/assets/index-b2.css">', encoding="utf-8")
        os.utime(index, (self.clock + 10, self.clock + 10))
        self.assertEqual(state(self.web), BUILD, "index.html alone is not a build")
        for name in ("dist/assets/index-a1.js", "dist/assets/index-b2.css"):
            path = self.web / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x", encoding="utf-8")
        self.assertEqual(state(self.web), READY)

    def test_a_newer_lock_file_installs_before_building(self):
        self.built_project()
        self.put("package-lock.json")
        self.assertEqual(state(self.web), INSTALL)
        self.put("node_modules/.package-lock.json")
        self.assertEqual(state(self.web), BUILD)

    def test_a_current_build_needs_no_packages(self):
        # A copied project with a current build starts without Node.js or node_modules.
        self.built_project()
        (self.web / "node_modules" / ".package-lock.json").unlink()
        self.assertEqual(state(self.web), READY)

    def test_launcher_flag_answers_with_an_exit_code(self):
        done = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "web_app.py"), "--front-end-state"],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, front_end.EXIT_CODES[state()], done.stderr)
        self.assertEqual(front_end.EXIT_CODES, {READY: 0, BUILD: 1, INSTALL: 2})


class WindowlessStartTest(unittest.TestCase):
    """A double-click starts the window with pythonw, where sys.stdout and sys.stderr are None."""

    def test_local_server_starts_without_a_console(self):
        from unittest import mock

        from fastapi import FastAPI

        from server.runtime import LocalServer

        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            server = LocalServer(FastAPI())
            try:
                server.start()
            finally:
                server.stop()

    def test_web_app_gives_libraries_a_harmless_console(self):
        from unittest import mock

        import web_app

        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            web_app._quiet_console()
            self.assertIsNotNone(sys.stdout)
            sys.stdout.isatty()   # uvicorn's console formatter asks this
            sys.stdout.write("进度 1/3\n")
            sys.stderr.write("warning\n")
            sys.stdout.close()
            sys.stderr.close()


if __name__ == "__main__":
    unittest.main()
