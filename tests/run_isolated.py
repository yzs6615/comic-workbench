"""Run unittest with an offscreen Qt application and isolated user preferences."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from PySide6 import QtCore

if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        class Settings(QtCore.QSettings):
            def __init__(self, *args, **kwargs):
                if len(args) == 2 and args[0] == "ComicWorkbench":
                    args = (str(Path(tmp) / (args[1] + ".ini")), self.Format.IniFormat)
                super().__init__(*args, **kwargs)
        QtCore.QSettings = Settings
        QtCore.QStandardPaths.setTestModeEnabled(True)
        tests = (unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:]) if sys.argv[1:]
                 else unittest.defaultTestLoader.discover(str(root)))
        result = unittest.TextTestRunner().run(tests)
        sys.exit(not result.wasSuccessful())
