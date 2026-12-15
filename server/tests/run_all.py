"""Run the web backend tests with the same offscreen, isolated set-up as tests/run_isolated.py.

    .venv\\Scripts\\python.exe -X utf8 server/tests/run_all.py

(They are not picked up by the plain ``tests/run_isolated.py`` discovery, which keeps the
desktop workbench's own suite exactly as it was.)
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
names = [f"server.tests.{path.stem}" for path in sorted(Path(__file__).parent.glob("test_*.py"))]
sys.exit(subprocess.call([sys.executable, "-X", "utf8", str(ROOT / "tests" / "run_isolated.py"), *names], cwd=ROOT))
