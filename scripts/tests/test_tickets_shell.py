"""`bin/tickets` through a real bash, from a plugin folder and a project whose paths have spaces: what Git Bash
on Windows changes on the way (arguments that look like paths, line ends, the code page). Run by
verify-windows.sh."""
import json
from pathlib import Path
import shutil
import unittest

import test_ticket_store as stores

PLUGIN = stores.ROOT / "plugins/notion-dev"
BASH = shutil.which("bash") or "bash"       # on Windows a bare "bash" can be the WSL launcher


class ShellTests(stores.Base):
    def setUp(self):
        super().setUp()
        self.plugin = self.folder / "plugin cache" / "notion dev"
        for name in ("bin", "scripts"):
            shutil.copytree(str(PLUGIN / name), str(self.plugin / name), ignore=shutil.ignore_patterns("__pycache__"))
        self.inside = self.root / "src of the shop"
        self.inside.mkdir()

    def tickets(self, *argv, stdin=b""):
        done = self.real_run([BASH, (self.plugin / "bin/tickets").as_posix(), *argv], input=stdin,
                             capture_output=True, cwd=str(self.inside))
        self.assertNotIn(b"\r", done.stdout)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def made(self, title):
        code, out, err = self.tickets("create", "--title", title, "--type", "bug", "--body-file", "-", stdin=b"Text\n")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(self.world.issue(1)["title"], "[SHOP-1] " + title)
        self.assertIn(title, self.tickets("list")[1])

    def test_a_hebrew_title(self):
        self.made("עגלת הקניות ריקה")

    def test_a_title_that_starts_with_a_slash(self):
        self.made("/cart answers with an error")

    def test_a_text_file_in_a_folder_with_spaces(self):
        path = self.inside / "the text.md"
        path.write_bytes("שורה\r\nעוד\r\n".encode("utf-8"))
        code, out, err = self.tickets("create", "--title", "Cart", "--type", "bug", "--body-file", path.as_posix())
        self.assertEqual((code, err), (0, ""), out)
        self.assertTrue(self.world.issue(1)["body"].startswith("שורה\nעוד"))

    def test_rpc_with_crlf_on_stdin(self):
        request = {"version": 1, "op": "create", "args": {"title": "/עגלה", "type": "bug", "body": "שורה\r\nעוד"}}
        raw = json.dumps(request, indent=1, ensure_ascii=False).replace("\n", "\r\n") + "\r\n"
        code, out, err = self.tickets("rpc", stdin=raw.encode("utf-8"))
        self.assertEqual((code, err), (0, ""))
        reply = json.loads(out)
        self.assertEqual((reply["version"], reply["ok"], [t["key"] for t in reply["tickets"]]), (1, True, ["SHOP-1"]), reply)
        issue = self.world.issue(1)
        self.assertEqual(issue["title"], "[SHOP-1] /עגלה")
        self.assertTrue(issue["body"].startswith("שורה\nעוד"))


if __name__ == "__main__":
    unittest.main()
