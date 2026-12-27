import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        old = os.environ.get("CS_HOME")
        os.environ["CS_HOME"] = str(self.tmp / "cs")
        self.addCleanup(lambda: os.environ.pop("CS_HOME") if old is None else os.environ.__setitem__("CS_HOME", old))
