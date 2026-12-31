import copy
import json
import re
import shutil
import subprocess
import unittest

from tests import demo
from tests.base import ROOT, HomeCase

# Enough of a DOM to run the page's script, click in it, and read back what it drew.
STUB = r"""
class El {
  constructor(tag) { this.tag = tag; this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.on = {}; this.dataset = {}; this.value = ""; this.hidden = false; this.disabled = false; this.checked = false; this._text = ""; }
  append(...c) { this.children.push(...c); if (this.tag === "textarea") this.value = this.textContent; }
  replaceChildren(...c) { this.children = c; this._text = ""; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "data-k") this.dataset.k = v; if (["value", "checked", "disabled", "hidden"].includes(k)) this[k] = v === "" ? true : v; if (k === "selected") this.selected = true; }
  addEventListener(k, f) { this.on[k] = f; }
  focus() { document.activeElement = this; } blur() { document.activeElement = null; }
  scrollIntoView() {} animate() { animated += 1; } matches() { return false; } showModal() { this.open = true; }
  prepend(...c) { this.children.unshift(...c); } get parentElement() { return this._parent || (this._parent = new El("div")); }
  get textContent() { return this._text + this.children.map(c => typeof c === "string" ? c : c.textContent).join(""); }
  set textContent(v) { this._text = v; this.children = []; }
  get firstElementChild() { return this.children[0] || (this.children[0] = new El("span")); }
  get lastElementChild() { return this.children[1] || (this.firstElementChild, this.children[1] = new El("button")); }
}
let animated = 0;
const ids = {}, sent = [], listeners = {}, store = {}, answers = {};
globalThis.document = {getElementById: i => ids[i] || (ids[i] = new El("div")), createElement: t => new El(t), createElementNS: (_, t) => new El(t),
  addEventListener: (k, f) => { const before = listeners["doc-" + k]; listeners["doc-" + k] = e => { before?.(e); f(e); }; },
  querySelectorAll: q => q === "#items .item" ? all($("items"), e => e.attrs.class === "item") : [], activeElement: null, hidden: false};
globalThis.location = {search: "?k=x"};
globalThis.localStorage = {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};
globalThis.innerWidth = 1280; globalThis.matchMedia = () => ({matches: calm}); let calm = false; globalThis.scrollTo = () => {};
let selection = "";
globalThis.getSelection = () => ({toString: () => selection, removeAllRanges: () => { selection = ""; }});
globalThis.addEventListener = (k, f) => { listeners[k] = f; };
globalThis.setInterval = () => {};
globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};
globalThis.EventSource = class {};
globalThis.fetch = async (u, o) => { const body = JSON.parse(o.body); sent.push(body); return {json: async () => answers[body.action] || {ok: true, message: ""}}; };
const all = (el, test, out = []) => { if (typeof el !== "string") { if (test(el)) out.push(el); el.children.forEach(c => all(c, test, out)); } return out; };
const pane = () => $("pane"), text = () => pane().textContent, out = {};
const press = async (label, where) => { const b = all(where || pane(), e => e.tag === "button" && e.textContent === label); if (!b.length) throw new Error("no button " + label + " in: " + text()); await b[0].on.click({}); await new Promise(r => setImmediate(r)); };
const buttons = where => all(where || pane(), e => e.tag === "button").map(e => e.textContent);
const nav = async title => { const b = all($("items"), e => e.tag === "button" && e.children[0].textContent === title); if (!b.length) throw new Error("no entry " + title); await b[0].on.click({}); };
const section = title => all(pane(), e => e.tag === "section" && all(e, x => x.tag === "h3" && x.textContent === title).length)[0];
const links = where => all(where || pane(), e => e.tag === "a");
const last = action => sent.filter(b => b.action === action).pop();
"""
NODE = shutil.which("node")


def script():
    return re.search(r"<script>(.*)</script>", (ROOT / "cs_tool" / "ui.html").read_text(encoding="utf-8"), re.S).group(1)


@unittest.skipUnless(NODE, "needs node")
class PageTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.project, self.data = demo.payload(self.tmp)
        self.page = self.data["pages"][self.project]

    def run_page(self, check, data=None):
        """Run check (JavaScript that fills `out`) on the page after it received data."""
        code = "%s%s\n(async () => {\nconst DATA = %s, P = %s;\nreceive(DATA);\n%s\nconsole.log(JSON.stringify(out));\n})();" % (
            STUB, script(), json.dumps(data or self.data), json.dumps(self.project), check)
        p = subprocess.run([NODE, "--unhandled-rejections=strict", "-"], input=code.encode("utf-8"), capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace")[-1500:])
        return json.loads(p.stdout.decode("utf-8"))

    def fix(self, kind):
        return next(f for f in self.page["fixes"] if f["kind"] == kind)

    def test_the_top_line_tells_what_the_review_cost(self):
        out = self.run_page("""
const tip = cost => { DATA.pages[P].cost = cost; receive(DATA); return $("meta").dataset.tip || ""; };
out.full = tip({calls: 2, seconds: 61, input: 41200, output: 3100}); out.time = tip({calls: 1, seconds: 1, input: 0, output: 0}); out.none = tip({});""")
        self.assertEqual(out["full"], "Claude took 61 seconds for this review: 41,200 tokens in, 3,100 out")
        self.assertEqual((out["time"], out["none"]), ("Claude took 1 second for this review", ""))

    def test_keys_move_through_the_list(self):
        out = self.run_page("""
const key = (k, target) => listeners["doc-keydown"]({key: k, target: target || {}, preventDefault: () => { out.kept = k; }});
const at = () => all($("items"), e => e.attrs["aria-current"] === "true").map(e => e.children[0].textContent)[0];
for (const b of all($("items"), e => e.tag === "button")) b.click = () => b.on.click({});
const go = k => { for (const b of all($("items"), e => e.tag === "button")) b.click = () => b.on.click({}); key(k); };
out.start = at(); go("j"); out.next = at(); go("k"); go("k"); out.back = at();
key("j", {closest: () => ({})}); out.typing = at(); key("?"); out.help = $("keys").open; key("x"); out.moved = animated > 0; $("keys").open = false;
calm = true; animated = 0; go("j"); out.calm = animated;""")
        self.assertEqual((out["start"], out["next"], out["back"], out["typing"]), ("Overview", "Export timeouts", "Overview", "Overview"))
        self.assertEqual((out["help"], out["kept"], out["moved"], out["calm"]), (True, "j", True, 0))

    def test_keys_work_in_any_layout_and_never_drop_a_text(self):
        out = self.run_page("""
const key = (k, code) => { for (const b of all($("items"), e => e.tag === "button")) b.click = () => b.on.click({}); listeners["doc-keydown"]({key: k, code, target: {}, preventDefault() {}}); };
const at = () => all($("items"), e => e.attrs["aria-current"] === "true").map(e => e.children[0].textContent)[0];
key("\u05d7", "KeyJ"); out.hebrew = at(); key("J", "KeyJ"); out.caps = at(); key("K", "KeyK");
document.activeElement = null; key(".", "Slash"); out.search = document.activeElement === $("q"); document.activeElement = null;
await press("Edit"); document.activeElement = null; key("j", "KeyJ"); out.editing = at();""")
        self.assertEqual((out["hebrew"], out["caps"], out["search"], out["editing"]),
                         ("Export timeouts", "Second payment provider", True, "Export timeouts"))

    def test_escape_closes_the_note_form_and_only_the_open_key_list(self):
        out = self.run_page("""
const esc = () => listeners["doc-keydown"]({key: "Escape", target: {}, preventDefault() {}});
$("addform").hidden = true; await $("add").on.click({}); out.open = !$("addform").hidden; $("addtext").value = "Call Dana"; esc();
out.closed = $("addform").hidden; out.kept = $("addtext").value;
await nav("Export timeouts"); await press("Edit"); $("keys").open = true; esc(); out.editing = buttons().includes("Cancel");
$("keys").open = false; esc(); out.done = !buttons().includes("Cancel");""")
        self.assertEqual(out, {"open": True, "closed": True, "kept": "Call Dana", "editing": True, "done": True})

    def test_buttons_say_what_they_do(self):
        out = self.run_page("""
const tips = {}; const read = () => { for (const b of all(pane(), e => e.tag === "button" && /^(b|b p|link)$/.test(e.attrs.class))) tips[b.textContent] = b.attrs["data-tip"] || ""; };
read(); for (const t of ["Export timeouts", "Second payment provider", "5 fixes to approve", "Plan"]) { await nav(t); read(); }
out.tips = tips;""")
        plain = {"Close all 2", "Apply 5 fixes"}       # the text says it, or stands beside it
        self.assertEqual({k for k, v in out["tips"].items() if not v}, plain)

    def test_page_script_parses(self):
        p = subprocess.run([NODE, "--check", "-"], input=script().encode("utf-8"), capture_output=True)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))

    def test_opens_on_the_last_project_and_its_overview(self):
        data = dict(self.data, projects=self.data["projects"] + [{"id": "/other", "name": "other"}])
        out = self.run_page("""
out.first = [project, sent.filter(b => b.action === "look")];
project = null; store["cs-project"] = P; receive(DATA);
out.then = [project, sent.filter(b => b.action === "look"), text()];
out.groups = all($("items"), e => e.tag === "p").map(e => e.textContent);
out.meta = $("meta").textContent;""", data)
        self.assertEqual(out["first"], ["*", []])
        self.assertEqual(out["then"][:2], [self.project, [{"action": "look", "project": self.project}]])
        self.assertTrue(out["then"][2].startswith("Two mails to Dana"))
        self.assertEqual(out["groups"], ["Your move", "Waiting for Lee", "Parked", "Housekeeping"])
        self.assertEqual(out["meta"], "Reviewed 4 min ago, with Client mail")

    def test_every_left_entry_changes_the_detail_pane(self):
        out = self.run_page("""
out.shown = {};
for (const name of all($("items"), e => e.tag === "button").map(e => e.children[0].textContent)) { await nav(name); out.shown[name] = all(pane(), e => e.tag === "h2")[0].textContent; }""")
        self.assertEqual(out["shown"], {
            "Overview": self.page["overview"], "Export timeouts": "Export timeouts", "Second payment provider": "Second payment provider",
            "Server upgrade": "Server upgrade", "New shipping rates": "New shipping rates", "Lockfile integrity": "Lockfile integrity",
            "5 fixes to approve": "5 fixes to approve", "Plan": "Plan", "Closed": "Closed"})

    def test_a_matter_says_what_continues_and_what_can_close(self):
        out = self.run_page("""
await nav("Export timeouts");
out.heads = all(pane(), e => e.tag === "h3").map(e => e.textContent);
out.close = section("2 sessions you can close").textContent;
await press("Copy and close");
out.sent = last("close"); out.undo = !$("toast").lastElementChild.hidden;
$("toast").lastElementChild.on.click();
out.reopen = last("reopen");""")
        self.assertEqual(out["heads"], ["Continue in this session", "Also open", "2 sessions you can close", "Out of step"])
        self.assertIn("It first copies 2 details to “Logs from Dana”.", out["close"])
        self.assertIn("level=warn", out["close"])
        self.assertEqual(out["sent"], {"action": "close", "ids": ["timeout"], "project": self.project, "reviewed": True, "into": "logs"})
        self.assertTrue(out["undo"])
        self.assertEqual(out["reopen"], {"action": "reopen", "ids": ["timeout"]})

    def test_close_all_sends_each_group(self):
        out = self.run_page("""await nav("Export timeouts"); await press("Close all 2"); out.sent = sent.filter(b => b.action === "close");
$("toast").lastElementChild.on.click(); out.reopen = last("reopen");""")
        self.assertEqual([b.get("into") for b in out["sent"]], ["logs", None])
        self.assertEqual(sorted(out["reopen"]["ids"]), ["timeout", "upgrade-logs"])

    def test_a_refused_close_keeps_the_undo_of_the_others(self):
        out = self.run_page("""await nav("Export timeouts"); let n = 0;
const real = fetch; fetch = async (u, o) => JSON.parse(o.body).action === "close" && ++n === 2 ? {json: async () => ({ok: false, message: "Not closed: B"})} : real(u, o);
await press("Close all 2"); out.toast = $("toast").firstElementChild.textContent; out.undo = !$("toast").lastElementChild.hidden;""")
        self.assertIn("Not closed: B", out["toast"])
        self.assertTrue(out["undo"])

    def test_fixes_are_unticked_applied_and_dismissed(self):
        run, ticket = self.fix("clear_run")["id"], self.fix("set_ticket_status")["id"]
        out = self.run_page("""
answers.apply = {ok: true, message: "A session opens and applies 1 fix."};
await nav("5 fixes to approve");
const box = all(pane(), e => e.tag === "input");
out.ticked = box.map(b => b.checked);
const one = box.find(b => b.attrs["data-k"] === "fx" + %s); one.checked = false; one.on.change();
out.label = buttons().find(b => b.startsWith("Apply"));
await press(out.label);
out.apply = last("apply"); out.close = sent.filter(b => b.action === "close"); out.toast = $("toast").firstElementChild.textContent;
const row = all(pane(), e => e.attrs.class === "fix").find(e => e.textContent.includes("Clear the stopped run"));
await press("Not this", row); out.dismiss = last("dismiss");""" % json.dumps(ticket))
        self.assertEqual(out["ticked"], [True] * 5)
        self.assertEqual(out["label"], "Apply 4 fixes")
        self.assertEqual(out["apply"], {"action": "apply", "project": self.project, "ids": [run]})
        self.assertEqual(sum(len(b["ids"]) for b in out["close"]), 3)
        self.assertEqual(out["toast"], "3 items closed. A session opens and applies 1 fix.")
        self.assertEqual(out["dismiss"], {"action": "dismiss", "project": self.project, "id": run})

    def test_applying_and_failed_fixes(self):
        self.page["fixes"][0]["state"] = "applying"
        self.page["fixes"][1].update(state="failed", note="The run is live.")
        self.page["dismissed"] = [{"id": "x1", "text": "Close “B”", "reason": "Because."}]
        out = self.run_page("""await nav("5 fixes to approve"); out.boxes = all(pane(), e => e.tag === "input").map(b => [b.checked, b.disabled]);
out.text = text(); out.apply = buttons().find(b => b.startsWith("Apply")); await press("Bring back"); out.back = last("dismiss");""")
        self.assertEqual(out["boxes"][-2:], [[False, True], [False, False]])
        self.assertIn("This is being applied.", out["text"])
        self.assertIn("Not applied: The run is live.", out["text"])
        self.assertEqual(out["apply"], "Apply 3 fixes")
        self.assertEqual((out["back"]["id"], out["back"]["back"]), ("x1", True))

    def test_start_first_explains(self):
        out = self.run_page("""
await nav("Plan"); out.text = text(); out.starts = buttons().filter(b => b === "Start").length;
await press("Start"); out.before = last("start") || null; out.asked = text();
await press("Start SHOP-20"); out.after = last("start");
answers.start = {ok: false, message: "No terminal.", command: "claude x"};
await press("Start"); await press("Start SHOP-20"); out.manual = text();""")
        self.assertEqual((out["starts"], out["before"]), (1, None))
        self.assertIn("opens a pull request, has it reviewed and merges it", out["asked"])
        self.assertEqual(out["after"], {"action": "start", "project": self.project, "kind": "start", "target": "SHOP-20"})
        self.assertIn("claude x", out["manual"])
        for part in ("On hold: until batching is turned on", "Waits for SHOP-20", "1 open question", "Already started", "No open epic", "The ticket list is from"):
            self.assertIn(part, out["text"])

    def test_finish_a_run(self):
        out = self.run_page("""await nav("Server upgrade"); await press("Finish it"); await press("Finish SHOP-51"); out.sent = last("start");""")
        self.assertEqual(out["sent"], {"action": "start", "project": self.project, "kind": "finish", "target": "SHOP-51"})

    def test_a_draft_is_read_in_the_window(self):
        out = self.run_page("""
answers.draft = {ok: true, text: "Hi Dana,\\n<b>plan</b>", people: "me -> dana@example.com", subject: "Plan", link: ""};
await nav("Second payment provider");
out.link = links().filter(a => a.textContent === "Open in mail").map(a => a.attrs);
await press("Read draft"); out.sent = last("draft"); out.text = text(); out.bold = all(pane(), e => e.tag === "b").length;
receive(DATA); out.kept = text().includes("Hi Dana");
DATA.pages[P].evidence["src:0:d1"].link = "http://plain.example"; draw(true); out.plain = links().filter(a => a.textContent === "Open in mail").length;""")
        self.assertEqual(out["sent"]["id"], "src:0:d1")
        self.assertIn("Hi Dana,\n<b>plan</b>", out["text"])
        self.assertIn("Draft, not sent.", out["text"])
        self.assertEqual((out["bold"], out["kept"], out["plain"]), (0, True, 0))
        self.assertEqual((out["link"][0]["href"], out["link"][0]["rel"]), ("https://mail.example.com/d1", "noopener noreferrer"))

    def test_text_never_becomes_markup(self):
        data = copy.deepcopy(self.data)
        data["pages"][self.project]["matters"][0]["title"] = "<img onerror=x>"
        out = self.run_page("""out.nav = all($("items"), e => e.tag === "img").length; await nav("<img onerror=x>"); out.title = all(pane(), e => e.tag === "h2")[0].textContent;""", data)
        self.assertEqual((out["nav"], out["title"]), (0, "<img onerror=x>"))
        self.assertNotRegex(script(), r"innerHTML|insertAdjacentHTML|document\.write|eval\(")

    def test_why_lists_the_evidence(self):
        out = self.run_page("""
const whys = () => all(pane(), e => e.tag === "details" && e.children[0].textContent === "Why?").map(e => e.children[1].textContent);
await nav("Export timeouts"); out.matter = whys(); await nav("5 fixes to approve"); out.fixes = whys();""")
        self.assertIn("2026-12-18 14:14Z · Client mail (sent): Re: Logs", out["matter"][0])
        self.assertGreaterEqual(len(out["matter"]), 5)
        self.assertEqual(len(out["fixes"]), 5)

    def test_an_expanded_session_keeps_its_details(self):
        out = self.run_page("""
await nav("Export timeouts"); await press("Logs from Dana"); out.text = text(); out.dots = all(pane(), e => (e.attrs.class || "").startsWith("dot")).length;
await press("Edit next action"); out.form = all(pane(), e => e.tag === "textarea").length;
receive(DATA); out.kept = all(pane(), e => e.tag === "textarea").length;
await all(pane(), e => e.tag === "form")[0].on.submit({preventDefault: () => {}}); await new Promise(r => setImmediate(r)); out.next = last("next");
const move = all(pane(), e => e.tag === "select")[0]; move.value = "m2"; await move.on.change(); out.move = last("move");""")
        for part in ("Ask for a second log run", "The log analysis shows", "Demo shop", "Open manually", "claude --resume logs"):
            self.assertIn(part, out["text"])
        self.assertEqual((out["form"], out["kept"], out["dots"]), (1, 1, 4))
        self.assertEqual(out["next"], {"action": "next", "id": "logs", "text": "Send the draft"})
        self.assertEqual(out["move"], {"action": "move", "project": self.project, "id": "logs", "matter": "m2"})

    def test_the_owner_types_a_next_step(self):
        out = self.run_page("""
await nav("New shipping rates"); await press("Edit"); const box = all(pane(), e => e.tag === "textarea")[0]; box.value = "Call Lee"; box.on.input();
await all(pane(), e => e.tag === "form")[0].on.submit({preventDefault: () => {}}); await new Promise(r => setImmediate(r)); out.sent = last("type");""")
        self.assertEqual(out["sent"], {"action": "type", "project": self.project, "matter": "m4", "next": "Call Lee", "move": "person", "person": "Lee"})

    def test_changing_only_the_move_keeps_the_reviews_step(self):
        out = self.run_page("""
await nav("Second payment provider"); await press("Edit"); const s = all(pane(), e => e.tag === "select")[0]; s.value = "parked"; s.on.change();
await all(pane(), e => e.tag === "form")[0].on.submit({preventDefault: () => {}}); await new Promise(r => setImmediate(r)); out.sent = last("type");""")
        self.assertEqual((out["sent"]["next"], out["sent"]["move"]), ("", "parked"))

    def test_details_on_their_way_are_shown(self):
        next(t for t in self.data["topics"] if t["id"] == "logs")["carry"] = [{"title": "Timeout", "facts": ["The filter is warn."]}]
        out = self.run_page("""await nav("Export timeouts"); out.text = section("Continue in this session").textContent;""")
        self.assertIn("1 detail from “Timeout” will be added when you next write in this session", out["text"])
        self.assertIn("The filter is warn.", out["text"])

    def test_a_note_of_a_matter(self):
        note = next(t["id"] for t in self.data["topics"] if t["kind"] == "note")
        home = next(m for m in self.page["matters"] if note in [r["id"] for r in m["members"]])
        other = next(m for m in self.page["matters"] if m["id"] not in (home["id"], "unsorted"))
        out = self.run_page("""
await nav(%s); await press("Add note");
const area = all(pane(), e => e.tag === "textarea")[0]; area.value = "Ask Lee"; area.on.input();
await all(pane(), e => e.tag === "form")[0].on.submit({preventDefault: () => {}}); await new Promise(r => setImmediate(r)); out.add = last("add");
out.closed = all(pane(), e => e.tag === "form").length; out.again = buttons().filter(b => b === "Add note").length;
await nav(%s); const move = all(pane(), e => e.dataset.k === "mv" + %s)[0]; move.value = %s; await move.on.change(); out.move = last("move");
""" % tuple(map(json.dumps, (other["title"], home["title"], note, other["id"]))))
        self.assertEqual(out["add"], {"action": "add", "text": "Ask Lee", "due": "", "project": self.project, "matter": other["id"]})
        self.assertEqual((out["closed"], out["again"]), (0, 1))
        self.assertEqual(out["move"], {"action": "move", "id": note, "matter": other["id"], "project": self.project})

    def test_a_note_can_be_edited_and_done(self):
        note = next(t["id"] for t in self.data["topics"] if t["kind"] == "note")
        out = self.run_page("""
await nav("Second payment provider"); const s = () => section("Note"); out.text = s().textContent;
await press("Edit", s()); const [box, due] = [all(pane(), e => e.tag === "textarea")[0], all(pane(), e => e.tag === "input")[0]];
box.value = "New"; box.on.input(); due.value = "2099-01-01"; due.on.input();
await all(pane(), e => e.tag === "form")[0].on.submit({preventDefault: () => {}}); await new Promise(r => setImmediate(r)); out.edit = last("edit_note");
await press("Done", s()); out.done = last("close");""")
        self.assertIn("Plan mail to Dana was sent on Dec 15", out["text"])
        self.assertIn("Can go: The mailbox has only a draft", out["text"])
        self.assertEqual(out["edit"], {"action": "edit_note", "id": note, "text": "New", "due": "2099-01-01"})
        self.assertEqual(out["done"], {"action": "close", "ids": [note]})

    def test_search_add_and_closed(self):
        out = self.run_page("""
const names = () => all($("items"), e => e.tag === "button").map(e => e.children[0].textContent);
for (const q of ["retries", "dec 15", "lee", "nothing like this"]) { $("q").value = q; $("q").on.input(); out[q] = names(); }
$("q").value = ""; $("q").on.input();
$("add").on.click(); $("addtext").value = "Remember"; await $("addform").on.submit({preventDefault: () => {}}); out.add = last("add");
await nav("Closed"); out.closed = text(); await press("Reopen"); out.reopen = last("reopen");""")
        house = ["Overview", "5 fixes to approve", "Plan", "Closed"]
        for query, matter in (("retries", ["Export timeouts"]), ("dec 15", ["Second payment provider"]), ("lee", ["New shipping rates"]), ("nothing like this", [])):
            self.assertEqual(out[query], house[:1] + matter + house[1:], query)
        self.assertEqual((out["add"]["text"], out["add"]["project"]), ("Remember", self.project))
        self.assertIn("Fix the search index", out["closed"])
        self.assertEqual(out["reopen"], {"action": "reopen", "ids": ["old"]})

    def test_overview_has_done_and_talk(self):
        out = self.run_page("""out.done = all(pane(), e => e.tag === "details")[0]; out.done = [!!out.done.attrs.open, out.done.textContent];
out.steps = all(pane(), e => e.tag === "button" && e.attrs["data-k"]?.startsWith("go")).map(e => e.children[0].textContent); await press("Talk it through"); out.sent = last("start");""")
        self.assertFalse(out["done"][0])
        self.assertIn("Upgrade the servers", out["done"][1])
        self.assertIn("Fix the search index", out["done"][1])
        self.assertEqual(out["steps"], ["Send the follow-up mail to Dana", "Send the plan to Dana", "Finish recording the ticket", "Approve 5 fixes"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("talk", ""))

    def test_all_projects_and_no_project(self):
        lost = dict(copy.deepcopy(self.data["topics"][0]), id="lost", title="Lost", project_path="", closed=False, group="other", person="Dana")
        out = self.run_page("""
sent.length = 0; $("proj").value = "*"; $("proj").on.change(); out.all = text(); out.list = $("list").hidden;
$("proj").value = ""; $("proj").on.change(); out.none = [$("items").textContent, $("refresh").hidden]; out.looks = sent.filter(b => b.action === "look").length;
listeners.focus(); out.focus = last("refresh");
$("proj").value = "*"; $("proj").on.change(); await press(out.name = buttons()[0]); out.picked = [project === P, last("look")];""",
                            dict(self.data, topics=self.data["topics"] + [lost]))
        self.assertIn("3 moves for you · waiting for Lee · reviewed 4 min ago", out["all"])
        self.assertEqual((out["list"], out["looks"], out["focus"]), (True, 0, {"action": "refresh"}))
        self.assertIn("Waiting for someone elseLost", out["none"][0])
        self.assertTrue(out["none"][1])
        self.assertEqual(out["picked"], [True, {"action": "look", "project": self.project}])

    def test_window_focus_refreshes_the_project_without_a_look(self):
        out = self.run_page("""sent.length = 0; listeners.focus(); out.sent = sent; await $("refresh").on.click(); out.review = last("review");""")
        self.assertEqual(out["sent"][0], {"action": "refresh", "project": self.project})
        self.assertEqual(out["review"], {"action": "review", "project": self.project})

    def test_states_of_the_review(self):
        out = self.run_page("""
const p = DATA.pages[P], show = () => { draw(true); return [$("meta").textContent, $("warnings").textContent, all(pane(), e => e.tag === "h2")[0].textContent]; };
p.changes = 3; out.changes = show(); p.changes = 0; p.state = "reviewing"; out.reviewing = show(); p.state = "idle";
p.with = []; p.warnings = ["Client mail could not be read."]; out.source = show();
p.warnings = ["The review failed: Claude did not answer in time."]; out.failed = show(); p.warnings = [];
p.reviewed = ""; p.overview = ""; out.none = show(); connected = false; out.lost = show();
delete DATA.pages[P]; connected = true; out.plain = [show(), $("items").textContent];""")
        self.assertEqual(out["changes"][0], "Reviewed 4 min ago, with Client mail. 3 changes since")
        self.assertEqual((out["reviewing"][0], out["reviewing"][2]), ("Reviewing...", self.page["overview"]))
        self.assertEqual(out["source"][:2], ["Reviewed 4 min ago", "Client mail could not be read."])
        self.assertIn("did not answer", out["failed"][1])
        self.assertEqual((out["none"][0], out["none"][2]), ("Not reviewed yet", "This project has no review yet."))
        self.assertIn("Not connected", out["lost"][1])
        self.assertIn("Needs you", out["plain"][1])

    def test_an_open_form_or_selected_text_is_not_replaced(self):
        out = self.run_page("""
await nav("Export timeouts"); selection = "some text"; const before = pane().children[0]; receive(DATA); out.kept = pane().children[0] === before;
selection = ""; listeners["doc-selectionchange"](); out.redrawn = pane().children[0] !== before;""")
        self.assertEqual((out["kept"], out["redrawn"]), (True, True))


if __name__ == "__main__":
    unittest.main()
