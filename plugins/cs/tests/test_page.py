import json
import re
import shutil
import subprocess
import unittest

from tests.base import ROOT

# Enough of a DOM to run the page's script and read back what it drew.
STUB = r"""
class El {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.on = {}; this.dataset = {}; this.value = ""; this.hidden = false; this._text = ""; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this.children = c; this._text = ""; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "data-k") this.dataset.k = v; if (k === "value") this.value = v; }
  addEventListener(k, f) { this.on[k] = f; }
  focus() {}
  get textContent() { return this._text + this.children.map(c => typeof c === "string" ? c : c.textContent).join(""); }
  set textContent(v) { this._text = v; this.children = []; }
  get firstElementChild() { return this.children[0] || (this.children[0] = new El("span")); }
  get lastElementChild() { return this.children[1] || (this.firstElementChild, this.children[1] = new El("button")); }
}
const ids = {}, sent = [], listeners = {};
globalThis.document = {getElementById: i => ids[i] || (ids[i] = new El("div")), createElement: t => new El(t),
  addEventListener: () => {}, querySelectorAll: () => [], activeElement: null, hidden: false};
globalThis.location = {search: "?k=x"};
globalThis.getSelection = () => ({toString: () => "", removeAllRanges: () => {}});
globalThis.addEventListener = (k, f) => { listeners[k] = f; };
globalThis.setInterval = () => {};
globalThis.EventSource = class {};
globalThis.fetch = async (u, o) => { sent.push(JSON.parse(o.body)); return {json: async () => ({ok: true, message: ""})}; };
function all(el, test, out = []) { if (typeof el !== "string") { if (test(el)) out.push(el); el.children.forEach(c => all(c, test, out)); } return out; }
"""


def script():
    return re.search(r"<script>(.*)</script>", (ROOT / "cs_tool" / "ui.html").read_text(encoding="utf-8"), re.S).group(1)


@unittest.skipUnless(shutil.which("node"), "needs node")
class PageTest(unittest.TestCase):
    def test_page_script_parses(self):
        p = subprocess.run(["node", "--check", "-"], input=script().encode("utf-8"), capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))

    def test_selecting_a_project_filters_the_list_and_shows_its_card(self):
        def topic(tid, title, project):
            return {"id": tid, "kind": "session", "closed": False, "title": title, "project": project,
                    "project_path": "/" + project, "worktree": "", "group": "you", "person": "", "action": "",
                    "short": "", "later": [], "context": "", "refs": [], "folder": "", "updated": 1,
                    "runtime": "stopped", "manual_action": False, "manual_status": False, "command": "",
                    "due": "", "due_mark": ""}

        card = json.loads((ROOT / "tests" / "fixtures" / "card-basic.json").read_text(encoding="utf-8"))
        data = {"warnings": [], "updating": False, "topics": [topic("a", "Alpha", "demo"), topic("b", "Beta", "other")],
                "projects": [{"id": "/demo", "name": "demo"}, {"id": "/other", "name": "other"}],
                "cards": {"/demo": {"since": "2026-12-20T09:00:00Z", "loading": False, "error": "",
                                    "sections": card["sections"],
                                    "actions": [{"label": "Talk it through", "command": "claude x"}]},
                          "/other": {"since": "2026-12-20T09:00:00Z", "loading": False,
                                     "error": "timed out after 20 s", "sections": [], "actions": []}}}
        check = """
data = %s; connected = true;
const out = {};
draw(true);
out.all = $("app").textContent;
const pick = v => { $("proj").value = v; $("proj").on.change(); };
pick("/demo");
out.demo = $("app").textContent;
out.warn = all($("app"), e => e.attrs.class === "l-warn").map(e => e.textContent);
out.stale = all($("app"), e => e.attrs.class === "l-stale").length;
const press = label => all($("app"), e => e.tag === "button" && e.textContent === label)[0].on.click({stopPropagation: () => {}});
press("Talk it through"); press("Mark seen"); listeners.focus();
pick("/other");
out.other = $("app").textContent;
out.sent = sent;
console.log(JSON.stringify(out));
""" % json.dumps(data)
        p = subprocess.run(["node", "-"], input=(STUB + script() + check).encode("utf-8"), capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        out = json.loads(p.stdout.decode("utf-8"))
        self.assertIn("Alpha", out["all"])
        self.assertIn("Beta", out["all"])
        self.assertNotIn("In flight", out["all"])
        self.assertLess(out["demo"].index("In flight"), out["demo"].index("Needs you"))
        self.assertIn("tickets as of 2026-12-10 (stale)", out["demo"])
        self.assertIn("since ", out["demo"])
        self.assertNotIn("Beta", out["demo"])
        self.assertEqual(len(out["warn"]), 2)
        self.assertEqual(out["stale"], 2)
        self.assertIn("card unavailable: timed out after 20 s", out["other"])
        self.assertIn("Beta", out["other"])
        for body in ({"action": "card", "project": "/demo"}, {"action": "card_action", "project": "/demo", "index": 0},
                     {"action": "seen", "project": "/demo"}, {"action": "card", "project": "/other"}):
            self.assertIn(body, out["sent"])
        self.assertEqual(out["sent"].count({"action": "card", "project": "/demo"}), 2)  # select and focus
