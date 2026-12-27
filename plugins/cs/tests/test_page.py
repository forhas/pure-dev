import re
import shutil
import subprocess
import unittest

from tests.base import ROOT


class PageTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_page_script_parses(self):
        script = re.search(r"<script>(.*)</script>", (ROOT / "cs_tool" / "ui.html").read_text(encoding="utf-8"), re.S).group(1)
        p = subprocess.run(["node", "--check", "-"], input=script.encode("utf-8"), capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
