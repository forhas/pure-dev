import copy
import importlib.util
import json
import re
import shutil
import subprocess
import unittest
from unittest import mock

from cs_tool.board import Boards
from tests import demo
from tests.base import ROOT, HomeCase

# Enough of a DOM to run the page's script, click in it, and read back what it drew.
STUB = r"""
class El {
  constructor(tag) { this.tag = tag; this.tagName = tag.toUpperCase(); this.children = []; this.attrs = {}; this.on = {}; this.dataset = {}; this.value = ""; this.hidden = false; this.disabled = false; this.checked = false; this._text = ""; }
  append(...c) { this.children.push(...c); if (this.tag === "textarea") this.value = this.textContent; }
  replaceChildren(...c) { const was = this.children, on = document.activeElement, holds = list => list.some(x => typeof x !== "string" && all(x, e => e === on).length); this.children = c; this._text = ""; if (on instanceof El && holds(was) && !holds(c)) document.activeElement = null; }
  setAttribute(k, v) { this.attrs[k] = v; if (k === "data-k") this.dataset.k = v; if (["value", "checked", "disabled", "hidden"].includes(k)) this[k] = v === "" ? true : v; if (k === "selected") this.selected = true; }
  contains(e) { return all(this, x => x === e).length > 0; }
  get type() { return this.attrs.type; }
  removeAttribute(k) { delete this.attrs[k]; } click() { return this.on.click({}); }
  addEventListener(k, f) { this.on[k] = f; }
  focus() { document.activeElement = this; } blur() { document.activeElement = null; }
  setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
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
  querySelectorAll: q => q === "#items .item" ? all($("items"), e => e.attrs.class === "item")
    : q === "#pane [data-k]" ? all($("pane"), e => e.dataset.k) : q === "[data-k]" ? [...all($("items"), e => e.dataset.k), ...all($("pane"), e => e.dataset.k)] : [], activeElement: null, hidden: false};
globalThis.location = {search: "?k=x"};
globalThis.localStorage = {getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; }};
globalThis.innerWidth = 1280; globalThis.scrollY = 0; globalThis.matchMedia = () => ({matches: calm}); let calm = false; globalThis.scrollTo = () => {};
let selection = "";
globalThis.getSelection = () => ({toString: () => selection, removeAllRanges: () => { selection = ""; }});
globalThis.addEventListener = (k, f) => { listeners[k] = f; };
const every = []; globalThis.setInterval = f => every.push(f);
globalThis.setTimeout = () => 0; globalThis.clearTimeout = () => {};
globalThis.EventSource = class {};
globalThis.fetch = async (u, o) => { const body = JSON.parse(o.body); sent.push(body); const a = answers[body.action], out = typeof a === "function" ? await a(body) : a; return {json: async () => out || {ok: true, message: ""}}; };
const session = {};
globalThis.sessionStorage = {getItem: k => session[k] ?? null, setItem: (k, v) => { session[k] = v; }, removeItem: k => { delete session[k]; }};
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


class PageCase(HomeCase):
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


@unittest.skipUnless(NODE, "needs node")
class PageTest(PageCase):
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
        self.assertEqual((out["start"], out["next"], out["back"], out["typing"]), ("Overview", "Board", "Overview", "Overview"))
        self.assertEqual((out["help"], out["kept"], out["moved"], out["calm"]), (True, "j", True, 0))

    def test_keys_work_in_any_layout_and_never_drop_a_text(self):
        out = self.run_page("""
const key = (k, code) => { for (const b of all($("items"), e => e.tag === "button")) b.click = () => b.on.click({}); listeners["doc-keydown"]({key: k, code, target: {}, preventDefault() {}}); };
const at = () => all($("items"), e => e.attrs["aria-current"] === "true").map(e => e.children[0].textContent)[0];
key("\u05d7", "KeyJ"); key("\u05d7", "KeyJ"); out.hebrew = at(); key("J", "KeyJ"); out.caps = at(); key("K", "KeyK");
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
read(); for (const t of ["Export timeouts", "Second payment provider", "5 fixes to approve", "Board"]) { await nav(t); read(); }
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
            "Overview": self.page["overview"], "Board": "Board", "Export timeouts": "Export timeouts", "Second payment provider": "Second payment provider",
            "Server upgrade": "Server upgrade", "New shipping rates": "New shipping rates", "Lockfile integrity": "Lockfile integrity",
            "5 fixes to approve": "5 fixes to approve", "Closed": "Closed"})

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

    def test_what_was_applied_can_be_undone(self):
        ticket = self.fix("set_ticket_status")["id"]
        self.page["applied"] = [{"id": "f1", "text": "Mark SHOP-20 as dropped", "undo": True}, {"id": "f2", "text": "Close the epic", "undo": False}]
        out = self.run_page("""const tick = () => new Promise(r => setImmediate(r)), T = %s, said = () => $("toast").firstElementChild.textContent, undo_ = async () => { await $("toast").lastElementChild.on.click(); for (let i = 0; i < 9; i++) await tick(); };
answers.apply = {ok: true, message: "SHOP-44 is merged.", undo: [T]}; answers.undo_fix = {ok: true, message: "It is taken back."}; await nav("5 fixes to approve");
const box = section("Applied in the last day"); out.rows = box.textContent; out.buttons = buttons(box); await press("Undo", box); out.sent = last("undo_fix"); out.said = said(); out.left = buttons(section("Applied in the last day"));
await press("Apply 5 fixes"); out.toast = [said(), !$("toast").lastElementChild.hidden]; sent.length = 0; await undo_(); out.back = sent.filter(b => ["reopen", "undo_fix"].includes(b.action)).map(b => b.ids ? b.ids.length : b.id);
answers.apply = {ok: false, message: "Not applied: SHOP-31 is live.", undo: [T]}; await nav("5 fixes to approve"); await applyFixes(page().fixes); out.part = [said(), !$("toast").lastElementChild.hidden];
answers.close = {ok: false, message: "Not closed."}; await applyFixes(proposals()); out.both = [said(), !$("toast").lastElementChild.hidden];
answers.undo_fix = {ok: false, message: "SHOP-44 has changed since."}; await undo_(); out.refused = said();
sent.length = 0; answers.undo_fix = {ok: true, message: ""}; await undoFixes(["b", "a"]); out.order = sent.filter(b => b.action === "undo_fix").map(b => b.id);
DATA.pages[P].fixes = []; DATA.pages[P].matters = []; draw(true); out.entry = $("items").textContent;""" % json.dumps(ticket))
        self.assertIn("Mark SHOP-20 as dropped", out["rows"])
        self.assertEqual((out["buttons"], out["sent"]["id"], out["said"], out["left"]), (["Undo"], "f1", "It is taken back.", []))
        self.assertEqual((out["toast"], out["back"]), (["3 items closed. SHOP-44 is merged.", True], [3, ticket]))
        self.assertEqual(out["part"], ["Not applied: SHOP-31 is live.", True])
        self.assertEqual(out["both"], ["Not closed. Not applied: SHOP-31 is live.", True])
        self.assertEqual((out["refused"], out["order"]), ("SHOP-44 has changed since.", ["b", "a"]))      # the server says the order
        self.assertIn("Nothing to approve", out["entry"])

    def test_apply_says_whether_a_session_opens(self):
        for f in self.page["fixes"]:
            f["matter"] = "m1"
        out = self.run_page("""await nav("Export timeouts"); out.tips = all(section("Out of step"), e => e.tag === "button" && e.textContent === "Apply").map(e => [e.attrs["data-tip"], e.attrs["aria-description"]]);""")
        for f, (tip, said) in zip(self.page["fixes"], out["tips"], strict=True):
            self.assertEqual((f["direct"], tip), ("session" not in tip, said))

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
        house = ["Overview", "Board", "5 fixes to approve", "Closed"]
        for query, matter in (("retries", ["Export timeouts"]), ("dec 15", ["Second payment provider"]), ("lee", ["New shipping rates"]), ("nothing like this", [])):
            self.assertEqual(out[query], house[:2] + matter + house[2:], query)
        self.assertEqual((out["add"]["text"], out["add"]["project"]), ("Remember", self.project))
        self.assertIn("Fix the search index", out["closed"])
        self.assertEqual(out["reopen"], {"action": "reopen", "ids": ["old"]})

    def test_overview_has_done_and_talk(self):
        out = self.run_page("""out.done = all(pane(), e => e.tag === "details")[0]; out.done = [!!out.done.attrs.open, out.done.textContent];
out.steps = all(pane(), e => e.tag === "button" && e.attrs["data-k"]?.startsWith("go")).map(e => e.children[0].textContent); await press("Talk it through"); out.sent = last("start");""")
        self.assertFalse(out["done"][0])
        self.assertIn("Upgrade the servers", out["done"][1])
        self.assertIn("Fix the search index", out["done"][1])
        self.assertEqual(out["steps"], ["Send the follow-up mail to Dana", "Send the plan to Dana", "Finish recording the ticket", "Decide about 2 tickets", "Approve 5 fixes"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("talk", ""))

    def test_what_the_board_wants_is_on_the_overview(self):
        out = self.run_page("""const p = DATA.pages[P], rows = p.board.tickets; const look = () => { draw(true); return [text(), all($("items"), e => e.tag === "button").slice(0, 2).map(e => e.textContent)]; };
out.both = look(); await all(pane(), e => e.dataset.k === "goboard")[0].on.click(); out.at = cur; cur = "home"; p.matters = []; p.fixes = []; out.alone = look(); pick("*"); out.all = text(); pick(P);
p.board.tickets = []; out.none = look();""")
        self.assertIn("Decide about 2 tickets", out["both"][0])
        self.assertEqual((out["both"][1][0], out["at"]), ("Overview3 moves for you, 2 to decide, 5 fixes", "board"))      # the run to finish is one of the moves
        self.assertNotIn("Nothing needs you", out["alone"][0])
        self.assertIn("finish 1 run", out["alone"][0])
        self.assertEqual(out["alone"][1][0], "Overview2 to decide, 1 to finish")
        self.assertIn("1 to finish", out["alone"][1][1])
        self.assertIn("2 to decide", out["all"])
        self.assertIn("Nothing needs you now.", out["none"][0])
        self.assertEqual(out["none"][1][0], "OverviewNothing for you")

    def test_the_key_of_a_matter_opens_its_ticket(self):
        out = self.run_page("""await nav("Export timeouts"); await press("SHOP-40"); out.at = cur; DATA.pages[P].board = null; draw(true); await nav("Export timeouts"); out.plain = buttons().includes("SHOP-40");""")
        self.assertEqual(out, {"at": "ticket:SHOP-40", "plain": False})

    def test_the_tickets_are_looked_at_while_the_page_is_visible(self):
        out = self.run_page("""const looks = () => { sent.length = 0; every.forEach(f => f()); return sent.map(b => [b.action, b.project]); };
out.seen = looks(); selection = "text"; looks(); await new Promise(r => setImmediate(r)); out.selected = selection; selection = ""; document.hidden = true; out.hidden = looks(); document.hidden = false;
answers.tickets = () => { throw new Error("gone"); }; $("toast").hidden = true; looks(); await new Promise(r => setImmediate(r)); out.quiet = $("toast").hidden;
project = ALL; out.all = looks(); project = NONE; out.none = looks(); project = P; DATA.pages[P].board = null; out.without = looks();""")
        self.assertEqual(out["seen"], [["tickets", self.project]])
        self.assertEqual((out["selected"], out["quiet"]), ("text", True))
        self.assertEqual([out[k] for k in ("hidden", "all", "none", "without")], [[]] * 4)

    def test_nothing_is_drawn_between_press_and_release(self):
        out = self.run_page("""let timers = []; setTimeout = f => timers.push(f); const go = () => { const now = timers; timers = []; now.forEach(f => f()); };
const fire = (type, more) => listeners["doc-" + type]({target: pane(), button: 0, ...more}), at = () => pane().children[0], news = () => { const was = at(); receive(JSON.parse(JSON.stringify(data))); return was === at(); };
fire("pointerdown"); out.held = news(); const was = at(); fire("pointerup"); out.click = was === at(); go(); out.drawn = was !== at();
out.ends = {}; for (const [name, end] of [["cancel", () => fire("pointercancel")], ["blur", () => listeners.blur({})], ["move", () => fire("pointermove", {buttons: 0})]]) { fire("pointerdown"); const held = news(), old = at(); fire("pointermove", {buttons: 1}); go(); const still = old === at(); end(); go(); out.ends[name] = [held, still, old !== at()]; }
fire("pointerdown", {button: 2}); out.right = news(); fire("pointerdown", {target: {closest: q => q === "select" ? {} : null}}); out.select = news();""")
        self.assertEqual(out, {"held": True, "click": True, "drawn": True, "ends": {k: [True, True, True] for k in ("cancel", "blur", "move")}, "right": False, "select": False})

    def test_a_hint_is_a_quiet_line_of_the_overview(self):
        out = self.run_page("""const p = DATA.pages[P]; out.without = text(); p.hint = "Tickets show here later."; draw(true);
out.at = all(pane(), e => e.textContent === "Tickets show here later.").map(e => e.attrs.class); out.warnings = $("warnings").textContent;""")
        self.assertNotIn("later", out["without"])
        self.assertEqual((out["at"], out["warnings"]), (["mut sm"], ""))

    def test_all_projects_and_no_project(self):
        lost = dict(copy.deepcopy(self.data["topics"][0]), id="lost", title="Lost", project_path="", closed=False, group="other", person="Dana")
        out = self.run_page("""
sent.length = 0; $("proj").value = "*"; $("proj").on.change(); out.all = text(); out.list = $("list").hidden;
$("proj").value = ""; $("proj").on.change(); out.none = [$("items").textContent, $("refresh").hidden]; out.looks = sent.filter(b => b.action === "look").length;
listeners.focus(); out.focus = last("refresh");
$("proj").value = "*"; $("proj").on.change(); await press(out.name = buttons()[0]); out.picked = [project === P, last("look")];""",
                            dict(self.data, topics=self.data["topics"] + [lost]))
        self.assertIn("3 moves for you, 2 to decide · waiting for Lee · reviewed 4 min ago", out["all"])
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


class BoardPageCase(PageCase):
    """The Board of `demo.shop`, which has something in every group."""

    def setUp(self):
        super().setUp()
        self.boards = Boards(lambda: None)
        self.show(demo.shop())

    def show(self, board, offline=""):
        entry = self.boards._entry(self.project)
        entry.update(known=True, board=board, offline=offline)
        self.page["board"] = self.boards.view(self.project, [], self.page["matters"], {"SHOP-51"})

    def unknown(self):
        """What cs answers when the provider does not."""
        with mock.patch("cs_tool.card.request", lambda *_: (None, "timed out after 300 s")):
            reply = Boards(lambda: None).change(self.project, "move", {"key": "SHOP-58", "to": "dropped"})
        self.assertIn("It is not known whether the change was made: timed out after 300 s.", reply["message"])
        return json.dumps(reply)

    def on_board(self, check):
        return self.run_page("""
const row = key => all(pane(), e => (e.attrs.class || "").split(" ")[0] === "tr" && all(e, x => (x.attrs.class || "") === "k" && x.textContent === key).length)[0];
const lane = id => all(pane(), e => e.attrs.id === "lane-" + id)[0];
const asked = () => all(pane(), e => (e.attrs.class || "") === "ask")[0];
const submit = async () => { await asked().on.submit({preventDefault() {}}); await tick(); };
const tick = () => new Promise(r => setImmediate(r));
const tickets = () => sent.filter(b => b.action === "ticket").map(b => [b.op, b.args]);
const said = () => $("toast").firstElementChild.textContent;
/* The next changes answer only when release(reply) is called. */
const gates = [], hold = () => { const real = fetch; fetch = (u, o) => JSON.parse(o.body).action === "ticket" ? (real(u, o), new Promise(go => gates.push(go))) : real(u, o); };
const tap = (label, where) => { press(label, where); return tick(); };
const find = v => { findTicket.value = v; findTicket.on.input(); }, field = name => all(pane(), e => e.dataset.k === name || e.attrs.id === name)[0], type = (name, v) => { const f = field(name); f.value = v; f.on.input(); return f; };
const answer = async reply => { gates.shift()({json: async () => reply}); await tick(); await tick(); };
await nav("Board");
""" + check)


@unittest.skipUnless(NODE, "needs node")
class BoardPageTest(BoardPageCase):
    def test_the_groups_are_in_order_and_hold_every_ticket(self):
        board = demo.shop()
        board["tickets"].reverse()      # the order of Start next is the provider's, not the list's
        self.show(board)
        out = self.on_board("""
out.heads = all(pane(), e => e.tag === "h3").map(e => e.textContent); out.done = all(pane(), e => e.tag === "summary").map(e => e.textContent);
out.keys = all(pane(), e => (e.attrs.class || "") === "k").map(e => e.textContent); out.start = all(lane("start-next"), e => (e.attrs.class || "") === "k").map(e => e.textContent);
out.old = /planPage|planOf/.test(SCRIPT);""".replace("SCRIPT", json.dumps(script())))
        self.assertEqual(out["heads"], ["Where we stand", "Other work", "Start next", "In progress", "To decide", "Merged, not delivered", "Blocked and on hold", "Needs detail"])
        self.assertEqual(out["done"], ["2 epics not started", "Done (3)"])
        self.assertEqual(sorted(out["keys"]), sorted(t["key"] or "#31" for t in self.page["board"]["tickets"] if t["group"]))
        self.assertEqual(out["start"], ["SHOP-46", "SHOP-14", "SHOP-59", "SHOP-52"])
        self.assertFalse(out["old"])

    def test_the_first_lines_say_what_runs_what_is_next_and_what_is_in_the_way(self):
        out = self.on_board("""out.cells = all(pane(), e => (e.attrs.class || "").startsWith("cell")).map(e => e.textContent);
out.epics = all(section("Where we stand"), e => e.attrs.class === "st").map(e => e.textContent); out.nudge = all(pane(), e => e.attrs.class === "nudge")[0].textContent;""")
        self.assertEqual(out["cells"], ["Start next4Retry a failed export once before reporting it", "In progress3Upgrade both servers",
                                        "To decide5Ask before deleting old exports", "Not delivered2Show the customer when an export will be ready"])
        for part in ("Second payment provider", "1 of 5 done", "Running: Charge cards through the second provider and 1 more", "Next: Send refunds", "1 ticket waits for SHOP-13 and SHOP-14", "Dana signs the contract"):
            self.assertIn(part, out["epics"][1])
        self.assertIn("“Done when” list cannot be read", out["epics"][3])
        self.assertIn("“SHOP-59 looks good”", out["epics"][3])
        self.assertIn("SHOP-51 is merged. Only its recording is left.", out["nudge"])

    def test_other_work_opens_its_matter(self):
        out = self.on_board("""out.stand = section("Where we stand").textContent; await press("New shipping rates"); out.at = cur;""")
        for part in ("New shipping rates", "Waiting for Lee", "Next: Lee sends the rate table"):
            self.assertIn(part, out["stand"])
        self.assertEqual(out["at"], "m4")

    def test_rows_say_why(self):
        out = self.on_board("""out.t = Object.fromEntries(["SHOP-46", "SHOP-13", "SHOP-17", "SHOP-51", "SHOP-61", "#31", "SHOP-66", "SHOP-47", "SHOP-45", "SHOP-62", "SHOP-41"].map(k => [k, row(k).textContent]));
out.b = Object.fromEntries(Object.keys(out.t).map(k => [k, buttons(row(k)).slice(1)])); out.links = links(row("SHOP-66")).map(a => a.attrs.href);""")
        for key, part in {"SHOP-46": "1 ticket waits for it", "SHOP-13": "On this computer since", "SHOP-17": "On office-pc since", "SHOP-51": "stopped before it recorded", "SHOP-61": "Its text changed since you accepted it",
                          "#31": "Has no number yet", "SHOP-66": "could not be read", "SHOP-47": "Waits for SHOP-46", "SHOP-45": "On hold: Dana confirms", "SHOP-62": "2 open questions: For guests too?", "SHOP-41": "Delivered in 3.4.8"}.items():
            self.assertIn(part, out["t"][key])
        self.assertEqual(out["b"], {"SHOP-46": ["Start"], "SHOP-13": ["Start again"], "SHOP-17": [], "SHOP-51": ["Finish it"], "SHOP-61": ["Accept", "Drop"], "#31": ["Accept", "Into an epic…", "Drop"], "SHOP-66": [],
                                    "SHOP-47": ["SHOP-46"], "SHOP-45": [], "SHOP-62": ["Add detail"], "SHOP-41": []})
        self.assertEqual(out["links"], ["https://github.com/example/shop/issues/66"])

    def test_a_session_that_cs_does_not_know_works_on_it(self):
        out = self.on_board("""const t = ticketOf("SHOP-13"), iso = minutes => new Date(Date.now() - minutes * 6e4).toISOString(), look = () => { draw(true); return [row("SHOP-13").textContent, field("stSHOP-13").attrs.class]; };
t.sessions = []; out.before = look(); t.seen = iso(2); t.claim.at = iso(0); out.row = look(); out.time = new Date(t.claim.at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}); await press("Start again", row("SHOP-13")); out.ask = asked().textContent; ask = null; show("ticket:SHOP-13"); out.step = field("step").textContent;""")
        self.assertEqual((out["before"][1], out["row"][1]), ("b", "link"))
        self.assertIn("A session works on it, last seen 2 min ago · On this computer since " + out["time"], out["row"][0])
        self.assertIn("only if that session is gone", out["ask"])
        self.assertIn("A session works on it", out["step"])

    def test_a_stopped_run_says_merged_once(self):
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-43")["finish"] = True
        out = self.on_board("""out.row = row("SHOP-43").textContent; out.board = all($("items"), e => e.dataset.k === "itboard")[0].textContent;""")
        self.assertEqual(out["row"].count("Merged"), 1)
        self.assertIn("2 to finish", out["board"])

    def test_a_stopped_run_says_why_and_how_to_go_on(self):
        long = "The handoff check failed " + "again " * 40 + "<b>x</b>"
        row = next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-13")
        row.update(stopped=True, cause=long, sessions=[])
        out = self.on_board("""const r = row("SHOP-13"); out.row = r.textContent; out.cls = field("stSHOP-13").attrs.class; out.label = field("stSHOP-13").textContent; out.epic = all(pane(), e => e.attrs.class === "st")[1].textContent; out.first = inLane("in-progress", board().tickets).filter(t => t.stopped).length;
out.items = $("items").textContent; await press(out.label, r); out.ask = asked().textContent; answers.start = {ok: true, message: ""}; await press("Go on with SHOP-13"); out.sent = last("start"); show("ticket:SHOP-13"); out.step = field("step").textContent;
cur = "home"; DATA.pages[P].matters = []; draw(true); out.home = text();""")
        self.assertIn("Its run stopped: The handoff check failed", out["row"])
        self.assertIn("\u2026", out["row"])
        self.assertNotIn("On this computer", out["row"])
        self.assertNotIn("Running: " + row["title"], out["epic"])
        self.assertIn("Stopped: " + row["title"], out["epic"])
        self.assertEqual((out["label"], out["cls"]), ("Go on", "b p"))
        self.assertIn("2 to finish", out["items"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("start", "SHOP-13"))
        self.assertIn(" ".join(long.split()), " ".join(out["step"].split()))
        self.assertIn("Its run stopped: go on with it", out["step"])
        self.assertIn("finish 2 runs", out["home"])
        self.assertIn("A run stopped before its end", out["home"])

    def test_a_stopped_run_of_an_epic(self):
        epic = next(e for e in self.page["board"]["epics"] if e["key"] == "SHOP-12")
        epic.update(stopped=True, cause="owner question: Which provider?")
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-13").update(stopped=True, cause="x", sessions=[])
        out = self.on_board("""const r = all(pane(), e => e.attrs.class === "st")[1]; out.row = r.textContent; out.items = $("items").textContent; await press("Go on", r); out.ask = asked().textContent; answers.start = {ok: true, message: ""}; await press("Go on with SHOP-12"); out.sent = last("start");
show("ticket:SHOP-12"); out.step = field("step").textContent; await press("Go on", field("step")); out.there = asked().textContent;""")
        self.assertIn("The run through its tickets stopped: owner question: Which provider?", out["row"])
        self.assertIn("2 to finish", out["items"])      # SHOP-51, and the epic's run with its ticket as one
        self.assertIn("one after the other", out["ask"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("start_all", "SHOP-12"))
        self.assertIn("Which provider?", out["step"])
        self.assertIn("one after the other", out["there"])

    def test_a_finished_ticket_whose_run_stopped_is_in_sight(self):
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-43").update(finish=True, stage="done", group="in-progress", claim={"machine": "x", "mine": True, "at": ""})
        out = self.on_board("""out.row = row("SHOP-43").textContent; out.buttons = buttons(row("SHOP-43")); out.rows = all(pane(), e => e.dataset.k === "ttSHOP-43").length; out.running = text().includes("Running: " + ticketOf("SHOP-43").title);
show("ticket:SHOP-43"); out.step = field("step").textContent;""")
        self.assertEqual((out["buttons"][-1], out["rows"], out["running"]), ("Finish it", 1, False))
        self.assertNotIn("Done", out["row"])
        self.assertNotIn("On this computer", out["row"])
        self.assertNotIn("In progress", out["step"])
        self.assertIn("Finish its recording", out["step"])

    def test_a_run_to_finish_is_the_first_of_the_merged(self):
        rows = [t for t in self.page["board"]["tickets"] if t["group"] == "merged"]
        last = min(rows, key=lambda t: t["closed"])
        last["finish"] = True
        out = self.on_board("""out.first = inLane("merged", board().tickets)[0].key;""")
        self.assertEqual(out["first"], last["key"])

    def test_the_state_of_a_ticket_it_waits_for_ends_no_undo(self):
        out = self.on_board(self.ACCEPTED + """const on = {key: "SHOP-1", title: "x", open: true, dropped: false}; left.waits_for = [on]; left.stage = "blocked"; out.can = [];
await start(); list(n + 1, {...left}); out.can.push(can()); list(n + 1, {waits_for: [{...on, title: "y", open: false, dropped: true}], stage: "can-start"}); out.can.push(can()); list(n + 1, {waits_for: []}); out.can.push(can());""")
        self.assertEqual(out["can"], [[True, True], [True, True], [False, False]])

    def test_a_dropped_ticket_no_longer_holds_up_another(self):
        board = demo.shop()
        next(t for t in board["tickets"] if t["key"] == "SHOP-46")["waits_for"] = [{"key": "SHOP-18", "title": "", "open": False, "dropped": True}]
        self.show(board)
        self.assertIn("No longer waits for SHOP-18, which was dropped", self.on_board("""out.t = row("SHOP-46").textContent;""")["t"])

    def test_begun_work_whose_text_changed_can_be_accepted_again(self):
        board = demo.shop()
        next(t for t in board["tickets"] if t["key"] == "SHOP-13").update(accepted="changed")
        self.show(board)
        out = self.on_board("""out.lane = lane("in-progress").textContent; out.b = buttons(row("SHOP-13")).slice(1);""")
        self.assertIn("Its text changed", out["lane"])
        self.assertEqual(out["b"], ["Accept"])

    def test_start_explains_first_and_sends_once(self):
        out = self.on_board("""
await press("Start", row("SHOP-46")); out.before = last("start") || null; out.asked = asked().textContent;
const go = all(asked(), e => e.textContent === "Start SHOP-46")[0]; go.on.click(); go.on.click(); await tick(); out.sent = sent.filter(b => b.action === "start"); out.row = row("SHOP-46").textContent;
answers.start = {ok: false, message: "No terminal.", command: "claude x"}; await press("Start", row("SHOP-14")); await press("Start SHOP-14"); out.manual = text();
answers.start = {ok: true, message: ""}; await press("Finish it"); await press("Finish SHOP-51"); out.finish = last("start"); await press("Add detail"); await press("Add detail to SHOP-62"); out.improve = last("start");""")
        self.assertIsNone(out["before"])
        self.assertIn("opens a pull request, has it reviewed and merges it", out["asked"])
        self.assertEqual(out["sent"], [{"action": "start", "project": self.project, "kind": "start", "target": "SHOP-46"}])
        self.assertIn("You opened a session for it", out["row"])
        self.assertIn("claude x", out["manual"])
        self.assertEqual([(out[k]["kind"], out[k]["target"]) for k in ("finish", "improve")], [("finish", "SHOP-51"), ("improve", "SHOP-62")])

    def test_accept_marks_the_row_at_once_and_sends_once(self):
        out = self.on_board("""hold();
const b = all(row("SHOP-57"), e => e.textContent === "Accept" && e.tag === "button")[0]; b.on.click(); b.on.click(); await tick();
out.sent = tickets(); out.row = row("SHOP-57").textContent; out.b = buttons(row("SHOP-57")).slice(1); out.other = buttons(row("SHOP-58")).slice(1);
await answer({ok: true, message: "SHOP-57 can start.", tickets: [{...board().tickets.find(t => t.key === "SHOP-57"), stage: "can-start", updated: "2999"}], undo: {op: "move", args: {key: "SHOP-57", to: "to-decide"}}}); out.said = said();
$("toast").lastElementChild.on.click(); await tick(); out.undo = tickets()[1]; out.undoing = row("SHOP-57").textContent;""")
        self.assertEqual(out["sent"], [["accept", {"key": "SHOP-57", "seen": "sha-57"}]])
        self.assertIn("Accepting…", out["row"])
        self.assertEqual((out["b"], out["other"]), ([], ["Accept", "Into an epic…", "Drop"]))
        self.assertEqual((out["said"], out["undo"]), ("SHOP-57 can start.", ["move", {"key": "SHOP-57", "to": "to-decide"}]))
        self.assertIn("Undoing…", out["undoing"])

    def test_a_refusal_puts_the_row_back_with_the_reason(self):
        out = self.on_board("""hold(); await tap("Drop", row("SHOP-58")); out.sent = tickets(); out.during = row("SHOP-58").textContent;
await answer({ok: false, message: "Somebody closed it."}); out.after = row("SHOP-58").textContent; out.b = buttons(row("SHOP-58")).slice(1);
await tap("Drop", row("SHOP-58")); out.again = row("SHOP-58").textContent; fetch = async () => { throw new Error("x"); };
await tap("Accept", row("SHOP-57")); await tick(); out.lost = row("SHOP-57").textContent;""")
        self.assertEqual(out["sent"], [["move", {"key": "SHOP-58", "to": "dropped"}]])
        self.assertIn("Dropping…", out["during"])
        self.assertIn("Not done. Somebody closed it.", out["after"])
        self.assertEqual(out["b"], ["Accept", "Into an epic…", "Drop"])
        self.assertNotIn("Somebody", out["again"])
        self.assertIn("not known whether this was done", out["lost"])

    def test_a_change_that_may_have_been_made_is_never_called_not_done(self):
        out = self.on_board("""answers.ticket = %s; await press("Drop", row("SHOP-58")); out.row = row("SHOP-58").textContent; show("ticket:SHOP-58"); out.page = text(); await nav("Board");
await press("Mark delivered\u2026"); type("release", "3.4.9"); await submit(); out.lane = lane("merged").textContent; show("ticket:SHOP-43"); out.delivery = text();
DATA.pages[P].fixes[0].state = "failed"; DATA.pages[P].fixes[0].note = answers.ticket.message; DATA.pages[P].fixes[0].unsure = true; receive(DATA); await nav("4 fixes to approve").catch(() => nav("5 fixes to approve")); out.fix = text();""" % self.unknown())
        for name, said in out.items():
            self.assertIn("It is not known whether the change was made: timed out after 300 s.", said, name)
            self.assertNotRegex(said, "Not (done|saved|applied)", name)

    def test_the_reason_goes_when_the_ticket_moves_on(self):
        out = self.on_board("""answers.ticket = {ok: false, message: "No."}; await press("Accept", row("SHOP-57")); out.before = row("SHOP-57").textContent;
DATA.pages[P].board.tickets.find(t => t.key === "SHOP-57").group = "blocked"; receive(DATA); out.after = row("SHOP-57").textContent;""")
        self.assertIn("Not done. No.", out["before"])
        self.assertNotIn("Not done", out["after"])

    def test_the_answer_of_another_project_does_no_harm(self):
        out = self.on_board("""hold(); await tap("Accept", row("SHOP-57")); pick("*"); await answer({ok: false, message: "No.", undo: null}); out.all = all(pane(), e => e.tag === "h2")[0].textContent;
pick(P); await nav("Board"); out.row = row("SHOP-57").textContent;""")
        self.assertEqual(out["all"], "All projects")
        self.assertIn("Not done. No.", out["row"])

    def test_accept_into_an_epic(self):
        out = self.on_board("""await press("Into an epic…", row("#31")); const s = all(asked(), e => e.tag === "select")[0]; out.epics = s.children.map(o => o.textContent);
s.value = "SHOP-60"; s.on.change(); receive(DATA); out.kept = !!asked(); await submit(); out.sent = tickets();""")
        self.assertEqual(out["epics"], ["Export timeouts", "Second payment provider", "Checkout redesign", "Delivery prices"])
        self.assertTrue(out["kept"])
        self.assertEqual(out["sent"], [["accept", {"key": "#31", "seen": "sha-31", "epic": "SHOP-60"}]])

    def test_mark_delivered_asks_for_the_release(self):
        out = self.on_board("""const box = k => all(row(k), e => e.tag === "input")[0];
box("SHOP-44").checked = false; box("SHOP-44").on.change(); await press("Mark delivered…"); out.text = asked().textContent;
out.known = all(asked(), e => e.tag === "datalist")[0].children.map(o => o.attrs.value);
await submit(); out.none = tickets(); const r = all(asked(), e => e.tag === "input")[0]; r.value = " 3.4.9 "; r.on.input(); hold(); asked().on.submit({preventDefault() {}}); await tick();
out.sent = tickets(); out.row = row("SHOP-43").textContent; await answer({ok: false, message: "Only merged tickets."}); out.lane = lane("merged").textContent;
await press("Mark delivered…"); out.typed = all(asked(), e => e.tag === "input")[0].value;""")
        self.assertIn("get SHOP-43?", out["text"])
        self.assertIn("The last one was 3.4.8.", out["text"])
        self.assertEqual((out["known"], out["none"]), (["3.4.8", "3.4.7"], []))
        self.assertEqual(out["sent"], [["deliver", {"keys": ["SHOP-43"], "release": "3.4.9"}]])
        self.assertIn("Marking as delivered…", out["row"])
        self.assertIn("Not done. Only merged tickets.", out["lane"])
        self.assertEqual(out["typed"], "3.4.9")

    def test_only_what_the_filter_shows_is_delivered(self):
        out = self.on_board("""findTicket.value = "log the"; findTicket.on.input(); await press("Mark delivered…"); const r = all(asked(), e => e.tag === "input")[0]; r.value = "4"; r.on.input(); await submit(); out.sent = tickets();""")
        self.assertEqual(out["sent"], [["deliver", {"keys": ["SHOP-44"], "release": "4"}]])

    def test_a_change_of_another_window_is_marked(self):
        self.page["board"]["changing"] = [{"op": "accept", "keys": ["SHOP-57"]}]
        out = self.on_board("""out.b = buttons(row("SHOP-57")).slice(1); out.row = row("SHOP-57").textContent;""")
        self.assertEqual(out["b"], [])
        self.assertIn("Accepting…", out["row"])

    def test_many_changes_leave_the_browser_connections_free(self):
        out = self.on_board("""hold(); for (const k of ["SHOP-57", "SHOP-58", "SHOP-61", "#31"]) await tap("Accept", row(k)); out.sent = tickets().length;
let kept = false; listeners.beforeunload({preventDefault: () => { kept = true; }}); out.kept = kept; out.marked = row("#31").textContent;
await answer({ok: true, message: ""}); out.then = tickets().length;""")
        self.assertEqual((out["sent"], out["kept"], out["then"]), (3, True, 4))
        self.assertIn("Accepting…", out["marked"])

    def test_offline_shows_the_age_and_turns_changes_off(self):
        self.show(dict(demo.shop(), synced=demo._days_ago(.13)), "GitHub cannot be reached.")
        out = self.on_board("""out.text = text(); const b = all(pane(), e => e.tag === "button" && /^(Accept|Drop|Start|Finish it|Add detail|Into an epic…|Mark delivered…)$/.test(e.textContent));
out.off = b.map(e => [e.attrs["aria-disabled"], e.attrs["data-tip"]]); for (const e of b) await e.on.click({}); out.sent = sent.filter(x => ["ticket", "start"].includes(x.action)); out.asked = !!asked(); out.said = said();""")
        self.assertIn("This list is from 3 h ago. GitHub cannot be reached.", out["text"])
        self.assertEqual({tuple(x) for x in out["off"]}, {("true", "The tickets cannot be reached, so nothing can be changed now.")})
        self.assertEqual((out["sent"], out["asked"], out["said"]), ([], False, "The tickets cannot be reached, so nothing can be changed now."))

    def test_a_list_that_was_never_read_and_an_empty_one(self):
        self.show(None, "No network.")
        out = self.on_board("""out.text = text(); out.nav = $("items").textContent;""")
        self.assertIn("The tickets have not been read yet. No network.", out["text"])
        self.assertIn("BoardNot read yet", out["nav"])
        self.show(demo.empty())
        out = self.on_board("out.text = text(); out.inputs = all(pane(), e => e.tag === 'input').length;")
        self.assertIn("No tickets yet.", out["text"])
        self.assertEqual(out["inputs"], 0)

    def test_an_epic_is_closed_only_when_it_can_be(self):
        board = demo.shop()
        board["nudges"] = [{"kind": "epic-complete", "key": k, "text": k + " is complete. Close it?", "since": ""} for k in ("SHOP-65", "SHOP-60")]
        for t in board["tickets"]:
            t["epic"] = "" if t["epic"] == "SHOP-65" else t["epic"]
        self.show(board)
        out = self.on_board("""out.b = buttons().filter(b => b === "Close epic").length; out.text = text();""")
        self.assertEqual(out["b"], 0)       # one list cannot be read, the other epic has open tickets
        self.assertIn("It still has open tickets.", out["text"])
        board["epics"][3]["goal_state"] = "met"
        self.show(board)
        out = self.on_board("""answers.ticket = {ok: false, message: "No."}; await press("Close epic"); out.sent = tickets(); out.text = text();""")
        self.assertEqual(out["sent"], [["close_epic", {"key": "SHOP-65"}]])
        self.assertIn("Not done. No.", out["text"])
        out = self.on_board("""answers.ticket = () => { throw new Error("gone"); }; await press("Close epic"); await tick(); out.lost = text(); const fresh = JSON.parse(JSON.stringify(data)), b = fresh.pages[P].board;
Object.assign(b.tickets.find(t => t.key === "SHOP-65"), {stage: "done", open: false}); receive(fresh); show("ticket:SHOP-65"); out.closed = text();""")
        self.assertIn("not known", out["lost"])
        self.assertNotIn("not known", out["closed"])

    def test_search_and_epic_filter_reach_every_group(self):
        out = self.on_board("""const keys = () => all(pane(), e => (e.attrs.class || "") === "k").map(e => e.textContent);
const epic = v => { pickEpic.value = v; pickEpic.on.change(); };
find("SHOP-4"); out.key = keys(); find("nothing like it"); out.none = text(); await press("Show everything"); out.all = keys().length;
epic("SHOP-60"); out.epic = keys(); out.stand = section("Where we stand").textContent; epic("-"); out.no = keys(); pick(P); await nav("Board"); out.reset = keys().length;""")
        self.assertEqual(out["key"], ["SHOP-46", "SHOP-43", "SHOP-44", "SHOP-47", "SHOP-45", "SHOP-41"])
        self.assertIn("Nothing matches.", out["none"])
        self.assertEqual((out["all"], out["reset"]), (21, 21))
        self.assertEqual(out["epic"], ["SHOP-61", "SHOP-62"])
        self.assertNotIn("Export timeouts", out["stand"])
        self.assertEqual(out["no"], ["SHOP-52", "SHOP-51", "SHOP-58", "SHOP-57", "#31", "SHOP-66", "SHOP-18"])

    def test_a_long_group_shows_its_first_rows(self):
        self.show(demo.big())
        out = self.on_board("""const n = () => all(lane("start-next"), e => (e.attrs.class || "") === "k").length; out.first = n(); await press("Show 52 more"); out.all = n();
out.ticks = all(lane("merged"), e => e.tag === "input").length; await press("Mark delivered…"); out.seen = all(lane("merged"), e => e.tag === "input" && e.attrs.type === "checkbox").length;""")
        self.assertEqual((out["first"], out["all"], out["ticks"], out["seen"]), (8, 60, 8, 30))

    def test_titles_stay_text_and_hebrew_reads_its_own_way(self):
        board = demo.shop()
        board["tickets"][0].update(title="<img src=x onerror=alert(1)>")
        board["epics"][0].update(title="<b>x</b>", goal="<img>")
        next(t for t in board["tickets"] if t["key"] == "SHOP-45").update(hold="<img>")
        self.show(board)
        out = self.on_board("""out.img = all(pane(), e => ["img", "script"].includes(e.tag)).length; out.title = row("SHOP-46").textContent; out.dir = all(row("SHOP-59"), e => e.attrs.class === "t")[0].attrs.dir;
await press("<img src=x onerror=alert(1)>"); out.page = all(pane(), e => e.tag === "h2")[0].textContent;""")
        self.assertEqual((out["img"], out["dir"], out["page"]), (0, "auto", "<img src=x onerror=alert(1)>"))
        self.assertIn("<img src=x onerror=alert(1)>", out["title"])

    def test_every_button_says_what_it_does(self):
        out = self.on_board("""out.bare = []; const read = () => out.bare.push(...all(pane(), e => e.tag === "button" && e.attrs.class !== "t" && !e.attrs["data-tip"]).map(e => e.textContent));
read(); await press("Start", row("SHOP-46")); read(); await press("Into an epic…", row("#31")); read(); await press("Mark delivered…"); read(); await nav("Board"); await press("Export timeouts"); read();""")
        self.assertEqual(set(out["bare"]) - {"Cancel", "Start SHOP-46"}, set())

    def test_a_ticket_and_an_epic_open_and_escape_goes_back(self):
        out = self.on_board("""await press("Second payment provider"); out.epic = text(); out.at = all($("items"), e => e.attrs["aria-current"] === "true").map(e => e.children[0].textContent);
await press("Send refunds to the provider that took the payment"); out.ticket = [cur, text(), buttons()];
$("addform").hidden = true; listeners["doc-keydown"]({key: "Escape", target: {}, preventDefault() {}}); out.back = cur; show("ticket:SHOP-14"); DATA.pages[P].board.tickets = DATA.pages[P].board.tickets.filter(t => t.key !== "SHOP-14"); receive(DATA); out.gone = cur;""")
        for part in ("Payments keep working", "1 of 5 done", "Dana signs the contract", "SHOP-15"):
            self.assertIn(part, out["epic"])
        self.assertEqual(out["at"], ["Board"])
        self.assertEqual(out["ticket"][0], "ticket:SHOP-14")
        self.assertIn("Can start", out["ticket"][1])
        self.assertIn("Start", out["ticket"][2])
        self.assertEqual((out["back"], out["gone"]), ("board", "board"))

    def test_an_open_session_is_shown_and_opened(self):
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-13")["sessions"] = ["gone", "logs", "pay"]
        out = self.on_board("""out.row = row("SHOP-13").textContent; answers.open = {ok: false, message: "No terminal."}; await press("Open session", row("SHOP-13")); out.sent = last("open"); out.ask = asked().textContent;""")
        self.assertIn("Open in a terminal", out["row"])
        self.assertEqual(out["sent"], {"action": "open", "id": "pay"})
        self.assertIn("claude --resume pay", out["ask"])

    def test_a_question_stays_in_view_and_never_holds_refreshes_back(self):
        out = self.on_board("""const key = k => listeners["doc-keydown"]({key: k, target: {}, preventDefault() {}}); $("addform").hidden = true;
await press("Into an epic\u2026", row("SHOP-57")); find("upgrade"); out.kept = [!!asked(), !!row("SHOP-57"), !!row("SHOP-58")]; await press("Cancel"); out.hidden = !row("SHOP-57"); find("");
await press("Start", row("SHOP-46")); find("upgrade"); out.start = [!!asked(), !!row("SHOP-46")]; await press("Cancel"); find("");
await press("Mark delivered\u2026"); find("upgrade"); out.deliver = [!!asked(), !!row("SHOP-43"), !!row("SHOP-44")]; await press("Cancel"); find("");
await press("Into an epic\u2026", row("SHOP-57")); DATA.pages[P].board.tickets = DATA.pages[P].board.tickets.filter(t => t.key !== "SHOP-57"); draw(true); out.gone = [form, !!asked()];
DATA.pages[P].board.tickets.find(t => t.key === "SHOP-58").title = "A newer title"; receive(DATA); out.fresh = row("SHOP-58").textContent; key("j"); out.at = cur;""")
        self.assertEqual((out["kept"], out["hidden"], out["start"], out["deliver"]), ([True, True, False], True, [True, True], [True, True, True]))
        self.assertEqual(out["gone"], [None, False])
        self.assertIn("A newer title", out["fresh"])
        self.assertNotEqual(out["at"], "board")

    def test_a_question_far_down_a_long_group_is_shown(self):
        self.show(demo.big())
        out = self.on_board("""const n = () => all(lane("start-next"), e => (e.attrs.class || "") === "k").length, far = inLane("start-next", board().tickets)[30].key;
ask = "start" + far; draw(true); out.n = n(); out.asked = asked().textContent.includes(far);""")
        self.assertEqual((out["n"], out["asked"]), (9, True))

    def test_a_change_that_ends_is_shown_beside_an_open_question(self):
        out = self.on_board("""hold(); await tap("Accept", row("SHOP-57")); await tap("Drop", row("SHOP-61")); await press("Mark delivered\u2026"); const f = type("release", "3.4"); f.focus(); f.setSelectionRange(1, 2);
await answer({ok: true, message: ""}); out.row = row("SHOP-57").textContent; const now = field("release"); out.typed = [now.value, document.activeElement === now, now.selectionStart, now.selectionEnd];
await press("Cancel"); await press("Into an epic\u2026", row("#31")); field("into").value = "SHOP-60"; field("into").on.change(); field("into").focus();
await answer({ok: false, message: "No."}); out.second = row("SHOP-61").textContent; out.epic = [form.epic, document.activeElement === field("into")];""")
        self.assertNotIn("Accepting", out["row"])
        self.assertEqual(out["typed"], ["3.4", True, 1, 2])
        self.assertIn("Not done. No.", out["second"])
        self.assertEqual(out["epic"], ["SHOP-60", True])

    def test_the_list_after_a_change_is_shown_beside_an_open_question(self):
        out = self.on_board("""const fresh = f => { const d = JSON.parse(JSON.stringify(data)); f(d.pages[P].board); receive(d); };
await press("Into an epic\u2026", row("#31")); field("into").focus(); fresh(b => { b.changing = [{op: "accept", keys: ["SHOP-57"]}]; }); out.during = row("SHOP-57").textContent;
fresh(b => { b.changing = []; }); out.after = row("SHOP-57").textContent; fresh(b => { Object.assign(b.tickets.find(t => t.key === "SHOP-57"), {stage: "can-start", group: "start-next"}); });
out.moved = lane("start-next").textContent; out.kept = [form.id, document.activeElement === field("into")];""")
        self.assertIn("Accepting", out["during"])
        self.assertNotIn("Accepting", out["after"])
        self.assertIn("SHOP-57", out["moved"])
        self.assertEqual(out["kept"], ["#31", True])

    def test_nothing_is_drawn_while_a_text_is_composed(self):
        out = self.on_board("""const timers = new Map(); let ids = 0; clearTimeout = n => timers.delete(n); setTimeout = f => { timers.set(++ids, f); return ids; }; const go = () => { for (const [n, f] of timers) { timers.delete(n); f(); } }, fire = type => listeners["doc-" + type]({target: field("release")});
hold(); await tap("Accept", row("SHOP-57")); await press("Mark delivered\u2026"); const f = field("release"); f.focus(); fire("compositionstart"); f.value = "3";
await answer({ok: false, message: "No."}); draw(true); out.during = [field("release") === f, row("SHOP-57").textContent.includes("Accepting")];
fire("compositionend"); f.on.input(); go(); out.after = [field("release") !== f, field("release").value, document.activeElement === field("release"), row("SHOP-57").textContent];
fire("compositionstart"); fire("compositionend"); fire("compositionstart"); const g = field("release"); go(); draw(true); out.again = field("release") === g;""")
        self.assertEqual((out["during"], out["after"][:3], out["again"]), ([True, True], [True, "3", True], True))
        self.assertIn("Not done. No.", out["after"][3])

    def test_ticket_news_does_not_touch_the_form_of_a_note(self):
        out = self.on_board("""const fresh = f => { const d = JSON.parse(JSON.stringify(data)); f(d.pages[P].board); receive(d); };
hold(); await tap("Accept", row("SHOP-57")); await nav("Export timeouts"); await press("Add note"); field("ntext").focus(); const f = field("ntext"), due = field("ndue");
fresh(b => { b.tickets[0].title = "New"; }); await answer({ok: false, message: "No."}); out.text = field("ntext") === f; due.focus(); draw(true); out.due = field("ndue") === due; form = null; draw(true); out.end = !field("ndue");""")
        self.assertEqual(out, {"text": True, "due": True, "end": True})

    def test_the_date_of_the_add_form_holds_nothing_back(self):
        out = self.on_board("""hold(); await tap("Accept", row("SHOP-57")); await press("Mark delivered\u2026"); $("adddue").attrs.type = "date"; $("adddue").focus();
await answer({ok: false, message: "No."}); out.row = row("SHOP-57").textContent; out.focus = document.activeElement === $("adddue");""")
        self.assertIn("Not done. No.", out["row"])
        self.assertTrue(out["focus"])

    def test_a_draw_held_back_by_a_date_is_done_when_the_date_is_left(self):
        out = self.on_board("""let timers = []; setTimeout = f => timers.push(f); const go = () => { const now = timers; timers = []; now.forEach(f => f()); }, fire = type => listeners["doc-" + type]({target: field("ndue")});
await nav("Export timeouts"); await press("Add note"); const due = field("ndue"), again = () => field("ndue") !== due; due.focus(); connected = false; draw(true); out.held = [again(), $("warnings").textContent];
fire("focusout"); go(); out.window = again();      // the browser lost the focus, the date did not
fire("pointerdown"); field("save").focus(); fire("focusout"); go(); out.pressed = again(); fire("pointerup"); go(); out.left = [again(), document.activeElement === field("save"), $("warnings").textContent];""")
        self.assertEqual((out["held"], out["window"], out["pressed"]), ([False, ""], False, False))
        self.assertEqual(out["left"][:2], [True, True])
        self.assertIn("Not connected.", out["left"][2])

    def test_a_redraw_keeps_the_place_on_the_page(self):
        out = self.on_board("""let y = 0; Object.defineProperty(globalThis, "scrollY", {get: () => y}); scrollTo = (_, to) => { y = to; };
await press("Mark delivered\u2026"); field("release").focus(); const real = pane().replaceChildren; pane().replaceChildren = function (...c) { real.apply(this, c); this.scrollTop = 0; y = 0; };
pane().scrollTop = 840; y = 310; draw(true); out.at = [pane().scrollTop, y];""")
        self.assertEqual(out["at"], [840, 310])

    # SHOP-57 is accepted: `left` is what the reply shows, with the `updated` of before, `list(ended, row)` a list.
    ACCEPTED = """hold(); const can = () => [buttons(row("SHOP-57")).includes("Undo"), !$("toast").lastElementChild.hidden], find57 = d => d.pages[P].board.tickets.find(t => t.key === "SHOP-57"), first = {under_way: false, ...JSON.parse(JSON.stringify(find57(data)))};
const list = (ended, row) => { const d = JSON.parse(JSON.stringify(data)); d.pages[P].board.ended = ended; Object.assign(find57(d), row); receive(d); };
const left = {...first, stage: "can-start", accepted: "yes", claim: {machine: "box", mine: true, at: "2030-01-01T00:00:00Z"}}; for (const k of ["sessions", "group", "finish"]) delete left[k];
const undo57 = {op: "move", args: {key: "SHOP-57", to: "to-decide"}}; let n = 0;
const start = async () => { n += 2; list(n, first); undos.clear(); gates.length = 0; await tap("Accept", row("SHOP-57")); await answer({ok: true, message: "SHOP-57 can start.", tickets: [left], undo: undo57, ended: n + 1}); };
await start(); list(n + 1, {...left, group: "start-next"});
"""

    @staticmethod
    def fields():
        """The fields of a ticket's row, from the program that writes it."""
        spec = importlib.util.spec_from_file_location("ticket_model", ROOT.parent / "notion-dev" / "scripts" / "ticket_model.py")
        model = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(model)
        return set(model.FIELDS)

    def test_undo_stays_while_only_times_move_and_ends_with_anything_else(self):
        times = {"updated", "last_activity", "created", "closed"}
        others = self.fields() - times - {"key", "number"}      # these two name it
        out = self.on_board(self.ACCEPTED + """out.same = can(); out.times = {}; out.ended = {}; const other = (v, k) => typeof v === "boolean" ? !v : typeof v === "string" ? v + "x" : Array.isArray(v) ? [...v, k === "waits_for" ? {key: "SHOP-1", title: "x", open: false, dropped: false} : "https://github.com/example/shop/pull/9"] : null;
for (const k of %s) { await start(); list(n + 1, {...left, group: "start-next"}); list(n + 1, {[k]: "2031-01-01T00:00:05Z"}); out.times[k] = can(); }
await start(); list(n + 1, {...left, group: "start-next", sessions: ["pay"], finish: false, claim: {...left.claim, at: "2031-01-01T00:00:05Z"}}); out.claim = can();
for (const k of %s) { await start(); list(n + 1, {...left, group: "start-next"}); const was = undos.size; list(n + 1, {[k]: other(left[k], k)}); out.ended[k] = [was, undos.size, $("toast").lastElementChild.hidden]; list(n + 1, {...left}); out.ended[k].push(undos.size); }""" % (
            json.dumps(sorted(times)), json.dumps(sorted(others))))
        self.maxDiff = None
        self.assertEqual((out["same"], out["claim"]), ([True, True], [True, True]))
        self.assertEqual(out["times"], {k: [True, True] for k in times})
        self.assertEqual(out["ended"], {k: [1, 0, True, 0] for k in others})       # and it does not come back

    def test_an_undo_asks_for_the_ticket_as_it_was_left(self):
        out = self.on_board(self.ACCEPTED + """const gone = {ok: false, message: "SHOP-57 has changed since, so this can no longer be undone.", ended: n + 2}, asks = () => { const b = sent.filter(x => x.action === "ticket").pop(); return [b.op, b.left?.key, b.left?.accepted, b.left?.claim?.machine]; };
$("toast").lastElementChild.on.click(); await tick(); out.toast = asks(); await answer(gone); out.said = $("toast").firstElementChild.textContent; list(n + 2, {...left, claim: {machine: "laptop", mine: false, at: ""}, under_way: true, group: "in-progress"}); out.can = can(); out.row = row("SHOP-57").textContent;
await start(); list(n + 1, {...left, group: "start-next"}); await tap("Undo", row("SHOP-57")); out.link = asks(); await answer({ok: true, message: "", tickets: [first], ended: n + 2}); out.done = can();""")
        asked = ["move", "SHOP-57", "yes", "box"]
        self.assertEqual((out["toast"], out["link"]), (asked, asked))
        self.assertEqual((out["said"], out["can"], out["done"]), ("SHOP-57 has changed since, so this can no longer be undone.", [False, False], [False, False]))

    def test_a_list_from_before_the_change_does_not_end_its_undo(self):
        out = self.on_board(self.ACCEPTED + """await start(); out.late = []; list(n, first); out.late.push(can()); list(n, {...first, title: "Older"}); out.late.push(can()); list(n + 1, {...left, group: "start-next"}); out.now = can();
list(n + 2, first); out.back = [undos.size, can()[1]];""")
        self.assertEqual(out["late"], [[False, True]] * 2)
        self.assertEqual((out["now"], out["back"]), ([True, True], [0, False]))

    def test_an_undo_that_ended_sends_nothing(self):
        out = self.on_board(self.ACCEPTED + """const old = undos.get(mark("SHOP-57")); sendTicket("deliver", {keys: ["SHOP-57"], release: "1"}, "x"); await tick(); await answer({ok: true, message: "", tickets: [left], undo: null}); out.newer = can();
const before = tickets().length; old.go(); await tick(); out.sent = tickets().length - before; out.said = said();""")
        self.assertEqual((out["newer"], out["sent"]), ([False, False], 0))
        self.assertIn("changed since", out["said"])

    def test_another_project_keeps_what_was_chosen_for_the_delivery(self):
        out = self.on_board("""const box = field("tickSHOP-44"); box.checked = false; box.on.change(); await press("Mark delivered\u2026"); type("release", "3.4.9");
pick("*"); pick(P); await nav("Board"); out.ticks = ["SHOP-43", "SHOP-44"].map(k => field("tick" + k).checked); await press("Mark delivered\u2026"); out.typed = field("release").value; out.asked = asked().textContent;
hold(); submit(); await tick(); await answer({ok: true, message: ""}); await press("Mark delivered\u2026"); out.after = field("release").attrs.value;""")
        self.assertEqual((out["ticks"], out["typed"], out["after"]), ([True, False], "3.4.9", ""))
        self.assertIn("get SHOP-43?", out["asked"])

    def test_every_recent_change_can_be_undone_on_its_row(self):
        out = self.on_board("""hold(); const t = k => DATA.pages[P].board.tickets.find(x => x.key === k), undo = (k, to) => ({op: "move", args: {key: k, to}}), moved = (k, stage, group) => { Object.assign(t(k), {stage, group, open: stage !== "dropped"}); receive(DATA); return [{...t(k)}]; };
await tap("Accept", row("SHOP-57")); await tap("Drop", row("SHOP-61"));
await answer({ok: true, message: "SHOP-57 can start.", tickets: moved("SHOP-57", "can-start", "start-next"), undo: undo("SHOP-57", "to-decide")});
await answer({ok: true, message: "SHOP-61 is dropped.", tickets: moved("SHOP-61", "dropped", "done"), undo: undo("SHOP-61", "to-decide")});
out.b = ["SHOP-57", "SHOP-61", "SHOP-58"].map(k => buttons(row(k)).includes("Undo")); out.tip = all(row("SHOP-57"), e => e.textContent === "Undo")[0].attrs["data-tip"];
await tap("Undo", row("SHOP-57")); out.sent = tickets().pop(); out.during = row("SHOP-57").textContent; await answer({ok: true, message: "", tickets: moved("SHOP-57", "to-decide", "to-decide"), undo: undo("SHOP-57", "ready")});
moved("SHOP-61", "in-progress", "in-progress"); out.after = ["SHOP-57", "SHOP-61"].map(k => buttons(row(k)).includes("Undo"));
DATA.pages[P].board.nudges = [{kind: "epic-complete", key: "SHOP-12", text: "Complete.", since: ""}]; for (const x of DATA.pages[P].board.tickets) if (x.epic === "SHOP-12") x.epic = ""; DATA.pages[P].board.epics.find(e => e.key === "SHOP-12").closable = true; receive(DATA);
await tap("Close epic"); Object.assign(t("SHOP-12"), {open: false}); await answer({ok: true, message: "Closed.", tickets: moved("SHOP-12", "done", ""), undo: undo("SHOP-12", "open")}); out.epic = buttons(row("SHOP-12")).includes("Undo");""")
        self.assertEqual(out["b"], [True, True, False])
        self.assertIn("SHOP-57 can start.", out["tip"])
        self.assertEqual(out["sent"], ["move", {"key": "SHOP-57", "to": "to-decide"}])
        self.assertIn("Undoing\u2026", out["during"])
        self.assertEqual((out["after"], out["epic"]), ([False, False], True))

    def test_every_control_has_its_own_key_and_a_refresh_keeps_the_focus(self):
        check = """const seen = new Set(), controls = () => all(pane(), e => ["a", "button", "input", "select", "textarea", "summary"].includes(e.tag));
const read = where => { const keys = controls().map(e => e.dataset.k || "none: " + e.textContent); for (const [i, k] of keys.entries()) if (k.startsWith("none") || keys.indexOf(k) !== i) seen.add(where + " " + k); };
read("board"); wide.add("start-next"); wide.add("done"); expanded = "pay"; ask = "start" + (board().start_next[0] || {}).key; form = {kind: "into", id: nameOf(board().tickets.find(t => t.group === "to-decide" && !t.epic && !t.problem)), epic: ""}; draw(true); read("questions");
form = null; ask = "nudgefinish" + board().nudges[0]?.key; draw(true); read("nudge"); await press("Mark delivered\u2026"); read("deliver");
const few = board().tickets.length < 100;
for (const t of board().tickets.filter(t => few || t.is_epic)) { show("ticket:" + nameOf(t)); read(nameOf(t)); }
for (const m of page().matters) { show(m.id); for (const r of m.members) { expanded = r.id; draw(true); read(m.id); } } for (const x of ["home", "fixes", "closed"]) { show(x); read(x); }
show("board"); if (few) for (const e of controls()) { const k = e.dataset.k, i = spots().indexOf(spots().find(x => x.dataset.k === k)); spots()[i].focus(); receive(DATA); if (e.tag !== "select" && spots().indexOf(document.activeElement) !== i) seen.add("moved " + k); }
out.bad = [...seen];"""
        for scene in (demo.shop(), demo.big()):
            for t in scene["tickets"][:6]:
                t["prs"] = ["https://github.com/example/shop/pull/7", "https://github.com/example/api/pull/7"]
            for key in ("SHOP-13", "SHOP-17"):
                for t in scene["tickets"]:
                    if t["key"] == key:
                        t["sessions"] = ["pay"]
            self.show(scene)
            for t in self.page["board"]["tickets"]:
                if t["key"] in ("SHOP-13", "SHOP-17"):
                    t["sessions"] = ["pay"]
            self.assertEqual(self.on_board(check)["bad"], [])

    def test_an_open_question_goes_off_when_github_goes_away(self):
        out = self.on_board("""const lose = on => { const fresh = JSON.parse(JSON.stringify(data)); fresh.pages[P].board.offline = on ? "GitHub cannot be reached." : ""; receive(fresh); }, off = k => field(k).attrs["aria-disabled"];
await press("Start", row("SHOP-46")); lose(true); out.start = off("dostartSHOP-46"); await field("dostartSHOP-46").on.click({}); lose(false); out.back = off("dostartSHOP-46") || ""; await press("Cancel");
await press("Mark delivered\u2026"); type("release", "3.5"); lose(true); out.deliver = [off("go"), field("release").value]; await submit(); out.still = !!asked(); lose(false); await press("Cancel");
await press("Into an epic\u2026", row("#31")); lose(true); out.into = off("go"); await submit(); out.sent = sent.filter(x => ["ticket", "start"].includes(x.action)).length;""")
        self.assertEqual((out["start"], out["back"], out["deliver"], out["still"], out["into"], out["sent"]), ("true", "", ["true", "3.5"], True, "true", 0))

    def test_the_delivery_holds_the_tickets_it_was_opened_with(self):
        out = self.on_board("""await press("Mark delivered\u2026"); out.before = asked().textContent;
Object.assign(DATA.pages[P].board.tickets.find(t => t.key === "SHOP-57"), {group: "merged", stage: "merged", open: false}); draw(true); out.after = asked().textContent; out.tick = field("tickSHOP-57").checked;
type("release", "   "); await submit(); out.none = [tickets().length, asked().textContent, document.activeElement === field("release")];
const box = field("tickSHOP-57"); box.checked = true; box.on.change(); type("release", "4"); await submit(); out.sent = tickets()[0][1].keys;""")
        self.assertIn("these 2 tickets", out["before"])
        self.assertIn("these 2 tickets", out["after"])
        self.assertFalse(out["tick"])
        self.assertEqual((out["none"][0], out["none"][2]), (0, True))
        self.assertIn("Write the release first.", out["none"][1])
        self.assertEqual(sorted(out["sent"]), ["SHOP-43", "SHOP-44", "SHOP-57"])

    def test_a_merged_ticket_is_finished_from_its_nudge(self):
        board = demo.shop()
        board["nudges"] = [{"kind": "stale", "key": "SHOP-51", "text": "SHOP-51 is in progress, but nothing has happened for 3 days.", "since": demo._days_ago(3)}]
        self.show(board)
        out = self.on_board("""const n = all(pane(), e => e.attrs.class === "nudge")[0]; out.text = n.textContent; await press("Finish it", n); await press("Finish SHOP-51"); out.sent = last("start");""")
        self.assertIn("SHOP-51 is merged. Only its recording is left.", out["text"])
        self.assertNotIn("nothing has happened", out["text"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("finish", "SHOP-51"))

    def test_what_is_in_the_way_is_named(self):
        out = self.on_board("""out.tips = all(section("Where we stand"), e => e.tag === "button" && ["SHOP-13", "SHOP-14"].includes(e.textContent)).map(e => e.attrs["data-tip"]);""")
        self.assertEqual(out["tips"], ["Charge cards through the second provider", "Send refunds to the provider that took the payment"])

    def test_a_project_without_tickets_has_no_board(self):
        self.page["board"] = None
        out = self.run_page("""out.nav = all($("items"), e => e.tag === "button").map(e => e.children[0].textContent); show("board"); out.at = cur;""")
        self.assertNotIn("Board", out["nav"])
        self.assertEqual(out["at"], "home")


TEXT = """## Requirements

When an export fails, it runs **once more**. See SHOP-47 and [the log](https://example.com/log).

## Acceptance criteria

- [x] It runs again
- [ ] The log shows `both` tries

<!-- notion-dev:note 1 -->"""


@unittest.skipUnless(NODE, "needs node")
class TicketPageTest(BoardPageCase):
    """The page of a ticket and of an epic, and the form for a new one."""

    def on_ticket(self, key, check, text=TEXT, comments=()):
        self.maxDiff = None
        return self.on_board("""
const TEXT = {title: "%s", body: %s, seen: "seen-1", sections: {}, comments: %s};
let onGitHub = {...TEXT}, sha = "sha-shown";
answers.ticket_text = b => { const t = ticketOf(b.key); return {ok: true, message: "", tickets: [{...t, text_sha: sha}], text: {...onGitHub, title: onGitHub.title === "@" ? t.title : onGitHub.title}}; };
const settle = async () => { for (let i = 0; i < 6; i++) await tick(); };
const open = async key => { show("ticket:" + key); await settle(); };
const has = name => buttons().includes(name), texts = () => sent.filter(b => b.action === "ticket_text").length;
const save = async () => { await field("editor").on.submit({preventDefault() {}}); await settle(); };
const typing = (name, v) => { const f = type(name, v); f.focus(); f.setSelectionRange(2, 3); return f; };
await open("%s");
""" % ("@", json.dumps(text), json.dumps(list(comments)), key) + check)

    def test_it_says_what_it_is_where_it_stands_and_what_is_next(self):
        out = self.on_ticket("SHOP-46", """out.at = field("step").textContent; out.b = buttons(field("step")); out.all = text(); out.heads = all(pane(), e => e.tag === "h3").map(e => e.textContent);
out.links = links().map(a => [a.textContent, a.attrs.href, a.attrs.rel]); out.ask = (await press("Start", field("step")), asked().textContent);""")
        self.assertIn("Can start", out["at"])
        self.assertIn("1 ticket waits for it", out["at"])
        self.assertEqual(out["b"], ["Start"])
        self.assertLess(out["all"].index("Can start"), out["all"].index("When an export fails"))
        self.assertEqual(out["heads"], ["Text", "Details", "History"])
        self.assertIn(["Open on GitHub", "https://github.com/example/shop/issues/46", "noopener noreferrer"], out["links"])
        self.assertIn(["the log", "https://example.com/log", "noopener noreferrer"], out["links"])
        self.assertIn("opens a pull request", out["ask"])

    def test_what_the_list_knows_is_there_before_the_text(self):
        out = self.on_ticket("SHOP-46", """let go; answers.ticket_text = () => new Promise(r => { go = r; }); show("ticket:SHOP-14"); await settle(); out.early = text(); out.b = [has("Start"), has("Edit")];
go({ok: false, message: "GitHub is slow."}); await settle(); out.late = text(); out.again = has("Try again");""")
        self.assertIn("Send refunds to the provider", out["early"])
        self.assertIn("Reading the text", out["early"])
        self.assertEqual(out["b"], [True, False])
        self.assertIn("GitHub is slow.", out["late"])
        self.assertTrue(out["again"])

    def test_the_text_is_headings_lists_ticks_and_links_and_never_markup(self):
        body = "# One\n\nA <b>tag</b> <!-- of Dana --> and *this*.\n<!-- notion-dev:note hidden -->\n\n- a\n  - [x] done\n  - [ ] open\n- b\n\n1. first\n\n```\n<!-- kept -->\nx < y\n```\n\n[bad](javascript:alert(1)) ![A picture](https://example.com/p.png) https://example.com/a.\n\n> said\n\n---\n\nשלום"
        out = self.on_ticket("SHOP-46", """const t = field("text"), tags = n => all(t, e => e.tag === n).map(e => e.textContent); out.all = t.textContent;
for (const n of ["h4", "ol", "pre", "em", "blockquote"]) out[n] = tags(n); out.li = tags("li"); out.ticks = all(t, e => (e.attrs.class || "").startsWith("tick")).map(e => e.attrs["aria-label"]);
out.bad = all(t, e => ["b", "img", "script"].includes(e.tag)).length; out.links = links(t).map(a => [a.textContent, a.attrs.href]); out.dirs = [...new Set(all(t, e => ["p", "h4", "ul", "ol"].includes(e.tag)).map(e => e.attrs.dir))]; out.pre = all(t, e => e.tag === "pre")[0].attrs.dir;""", body)
        self.assertEqual((out["h4"], out["ol"], out["em"], out["blockquote"]), (["One"], ["first"], ["this"], ["said"]))
        self.assertEqual(out["pre"], "ltr")
        self.assertEqual(out["dirs"], ["auto"])
        self.assertEqual(out["ticks"], ["Done", "Open"])
        self.assertEqual(out["bad"], 0)
        self.assertIn("A <b>tag</b>", out["all"])
        self.assertIn("<!-- of Dana -->", out["all"])      # what the owner accepts is never hidden
        self.assertNotIn("hidden", out["all"])
        self.assertIn("<!-- kept -->", out["all"])
        self.assertEqual(out["links"], [["Picture: A picture", "https://example.com/p.png"], ["https://example.com/a", "https://example.com/a"]])
        self.assertIn("[bad](javascript:alert(1))", out["all"])

    def test_odd_texts_are_drawn_quickly_and_whole(self):
        for body in ("- " * 20000 + "x", "**" * 20000, "[" * 30000, "> " * 20000 + "x", "`" * 30001, "<!--" * 10000, "*a " * 15000, "```\nopen", "", "| a | b |\n|---|---|\n| 1 | 2 |"):
            out = self.on_ticket("SHOP-46", """const t = Date.now(); draw(true); out.ms = Date.now() - t; out.n = field("text").textContent.length;""", body)
            self.assertLess(out["ms"], 1500, body[:20])

    def test_accepting_accepts_the_text_that_is_shown(self):
        out = self.on_ticket("SHOP-57", """hold(); const b = field("acSHOP-57"); b.on.click(); b.on.click(); await settle(); out.sent = tickets(); out.step = field("step").textContent; out.focus = document.activeElement?.dataset.k;
onGitHub = {...TEXT, body: "Newer words", seen: "seen-2"}; sha = "sha-newer"; await answer({ok: false, message: "The text changed since you saw it.", text: {...onGitHub, title: "Warn"}}); await settle(); out.after = text();
await tap("Accept"); out.again = tickets().pop();""")
        self.assertEqual(out["sent"], [["accept", {"key": "SHOP-57", "seen": "sha-shown"}]])
        self.assertIn("Accepting", out["step"])
        self.assertEqual(out["focus"], "step")
        self.assertIn("Newer words", out["after"])
        self.assertIn("Not done. The text changed", out["after"])
        self.assertEqual(out["again"], ["accept", {"key": "SHOP-57", "seen": "sha-newer"}])

    def test_nothing_is_accepted_before_its_text_is_there(self):
        out = self.on_ticket("SHOP-46", """answers.ticket_text = () => new Promise(() => {}); show("ticket:SHOP-57"); await settle(); out.off = field("acSHOP-57").attrs["aria-disabled"]; await tap("Accept"); out.sent = tickets();""")
        self.assertEqual((out["off"], out["sent"]), ("true", []))

    def test_saving_sends_what_was_seen_and_the_hidden_lines(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); out.first = field("etext").value; out.say = field("editor").textContent; typing("etext", "New text"); hold(); save(); await settle(); save(); await settle();
out.sent = tickets(); out.during = [field("editor").textContent, field("etext").readOnly]; onGitHub = {...TEXT, body: "New text", seen: "seen-2"}; await answer({ok: true, message: "SHOP-46 can start."}); await settle(); out.after = [!!field("editor"), field("text").textContent, Object.keys(session)];""")
        self.assertEqual(out["first"], TEXT)
        self.assertIn("stays accepted", out["say"])
        self.assertEqual(out["sent"], [["edit", {"key": "SHOP-46", "body": "New text\n\n<!-- notion-dev:note 1 -->", "seen": "seen-1"}]])
        self.assertIn("Saving", out["during"][0])
        self.assertTrue(out["during"][1])
        self.assertEqual((out["after"][0], out["after"][1].endswith("EditNew text"), out["after"][2]), (False, True, []))

    def test_a_newer_text_keeps_the_typed_one_and_shows_both(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "My words"); onGitHub = {...TEXT, title: "@", body: "Line of Dana", seen: "seen-2"};
answers.ticket = {ok: false, message: "The text changed since you opened it.", text: {...onGitHub, title: ticketOf("SHOP-46").title}}; await save();
out.typed = field("etext").value; out.both = field("editor").textContent; out.b = buttons(field("editor")); const n = tickets().length; await save(); out.more = tickets().length - n; answers.ticket = {ok: true, message: ""}; await press("Save mine instead"); await settle(); out.sent = tickets().pop();""")
        self.assertEqual((out["typed"], out["more"]), ("My words", 0))       # Ctrl+Enter is no answer to the question
        self.assertIn("Line of Dana", out["both"])
        self.assertEqual(out["b"], ["Save mine instead", "Take the newer text", "Cancel"])
        self.assertEqual(out["sent"], ["edit", {"key": "SHOP-46", "body": "My words", "seen": "seen-2"}])

    def test_taking_the_newer_text_can_be_undone(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "My words"); answers.ticket = {ok: false, message: "No.", text: {...TEXT, title: ticketOf("SHOP-46").title, body: "Dana's", seen: "seen-2"}}; onGitHub = {...TEXT, body: "Dana's", seen: "seen-2"}; await save();
await press("Take the newer text"); out.now = field("etext").value; $("toast").lastElementChild.on.click(); out.back = field("etext").value;""")
        self.assertEqual((out["now"], out["back"]), ("Dana's", "My words"))

    def test_news_while_typing_touches_no_field(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); const f = typing("etext", "My words"); onGitHub = {...TEXT, body: "Dana's", seen: "seen-2"};
const fresh = JSON.parse(JSON.stringify(data)); fresh.pages[P].board.tickets.find(t => t.key === "SHOP-46").updated = "2999-01-01T00:00:00Z"; receive(fresh); await settle(); await settle();
out.same = [field("etext") === f, document.activeElement === f, f.value, f.selectionStart, f.selectionEnd]; out.says = field("editor").textContent;""")
        self.assertEqual(out["same"], [True, True, "My words", 2, 3])
        self.assertIn("changed while you were writing", out["says"])
        self.assertIn("Dana's", out["says"])

    def test_typed_text_outlives_a_failure_a_reload_and_another_project(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "My words"); answers.ticket = {ok: false, message: "GitHub is away."}; await save(); out.no = [field("etext").value, field("editor").textContent];
pick("*"); pick(P); typed.clear(); await open("SHOP-46"); out.notice = text(); await press("Go on editing"); out.back = field("etext").value;
$("addform").hidden = true; listeners["doc-keydown"]({key: "Escape", target: {}, preventDefault() {}}); out.esc = has("Go on editing"); await press("Go on editing"); await press("Cancel"); out.gone = [has("Edit"), Object.keys(session)]; $("toast").lastElementChild.on.click(); out.undone = has("Go on editing");""")
        self.assertEqual(out["no"][0], "My words")
        self.assertIn("Not saved. GitHub is away.", out["no"][1])
        self.assertIn("not saved", out["notice"])
        self.assertEqual((out["back"], out["esc"], out["gone"], out["undone"]), ("My words", True, [True, []], True))

    def test_what_saving_does_to_the_acceptance_is_said(self):
        out = self.on_ticket("SHOP-46", """for (const k of ["SHOP-57", "SHOP-61", "SHOP-13", "SHOP-40"]) { await open(k); await press("Edit"); out[k] = field("editor").textContent; }""")
        self.assertIn("stays in To decide until you accept it", out["SHOP-57"])
        self.assertIn("accept it again", out["SHOP-61"])
        self.assertIn("Work on it has begun", out["SHOP-13"])
        self.assertNotIn("accept", out["SHOP-40"])

    def test_details_are_changed_one_at_a_time(self):
        out = self.on_ticket("SHOP-47", """const choose = async (b, v) => { await press(b.split("/")[0], field(b.split("/")[1])); const f = field("value"); f.value = v; (f.on.change || f.on.input)(); await field("detail").on.submit({preventDefault() {}}); await settle(); };
out.text = field("details").textContent; await choose("Change/dtype", "bug"); await choose("Change/depic", ""); await choose("Add/dwaits", "SHOP-14"); await choose("Put on hold\u2026/dhold", "Dana decides"); await choose("Change/dstage", "merged");
await press("Remove", field("dwaits")); await press("Pin", field("dorder")); out.sent = tickets(); await open("SHOP-45"); await press("Take off hold"); out.hold = tickets().pop();""")
        for part in ("Feature", "Export timeouts", "Retry a failed export once", "Not on hold"):
            self.assertIn(part, out["text"])
        self.assertEqual(out["sent"], [["edit", {"key": "SHOP-47", "type": "bug"}], ["edit", {"key": "SHOP-47", "epic": "none"}], ["block", {"key": "SHOP-47", "by": ["SHOP-14"]}],
                                       ["hold", {"key": "SHOP-47", "reason": "Dana decides"}], ["move", {"key": "SHOP-47", "to": "merged"}], ["unblock", {"key": "SHOP-47", "by": ["SHOP-46"]}], ["order", {"key": "SHOP-47", "pin": True}]])
        self.assertEqual(out["hold"], ["resume", {"key": "SHOP-45"}])

    def test_sessions_pull_requests_and_history(self):
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-13")["sessions"] = ["pay"]
        out = self.on_ticket("SHOP-13", """out.work = section("Sessions").textContent; out.step = field("step").textContent; out.history = section("History").textContent; out.folds = all(section("History"), e => e.tag === "summary").map(e => e.textContent);""",
                             comments=[{"by": "dana", "at": "2026-12-20T10:00:00Z", "kind": "", "text": "Please hurry"}, {"by": "example", "at": "2026-12-22T10:00:00Z", "kind": "implementation", "text": "It is built"}])
        self.assertIn("Payment provider re-plan", out["work"])
        self.assertIn("Pull request 188", out["step"])      # said once
        self.assertNotIn("Pull request", out["work"])
        self.assertLess(out["history"].index("It is built"), out["history"].index("Please hurry"))
        self.assertEqual(len(out["folds"]), 1)
        self.assertIn("What was built", out["folds"][0])

    def test_claude_works_on_the_text(self):
        out = self.on_ticket("SHOP-46", """await press("Work on it with Claude"); out.ask = asked().textContent; await press("Open a session"); out.sent = last("start"); await open("SHOP-41"); out.closed = has("Work on it with Claude");""")
        self.assertIn("opens a new Claude Code session", out["ask"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"], out["closed"]), ("improve", "SHOP-46", False))

    def test_a_ticket_that_cannot_be_read_says_so(self):
        next(t for t in self.page["board"]["tickets"] if t["key"] == "SHOP-66")["text_sha"] = ""
        out = self.on_ticket("SHOP-66", """out.text = text(); out.asked = texts(); out.b = [has("Edit"), has("Accept")]; out.links = links().map(a => a.textContent);""")
        self.assertIn("could not be read", out["text"])
        self.assertEqual((out["asked"], out["b"]), (0, [False, False]))
        self.assertEqual(out["links"], ["Look at it on GitHub"])

    def test_offline_the_page_reads_and_changes_nothing(self):
        out = self.on_ticket("SHOP-57", """await press("Edit"); typing("etext", "Mine"); const fresh = JSON.parse(JSON.stringify(data)); fresh.pages[P].board.offline = "GitHub cannot be reached."; receive(fresh); await save(); out.kept = field("etext").value;
await press("Cancel"); out.off = all(pane(), e => e.tag === "button" && e.attrs["aria-disabled"] === "true").map(e => e.textContent); await press("Accept"); out.sent = tickets(); out.text = field("text").textContent;""")
        self.assertEqual((out["kept"], out["sent"]), ("Mine", []))
        self.assertLessEqual({"Accept", "Drop", "Edit", "Work on it with Claude", "Change"}, set(out["off"]))
        self.assertIn("When an export fails", out["text"])

    EPIC = "## Goal\n\nNo customer waits.\n\nDone when:\n- [SHOP-43] resolved\n- external: Dana signs — open\n\n## Context\n\nMails."

    def epic(self, key, **more):
        next(e for e in self.page["board"]["epics"] if e["key"] == key).update(more)

    def test_an_epic_shows_its_goal_what_done_means_and_its_tickets(self):
        self.epic("SHOP-40", done_when=[{"kind": "ticket", "key": "SHOP-43", "text": "resolved", "met": True}, {"kind": "external", "key": "", "text": "Dana signs", "met": False}])
        out = self.on_ticket("SHOP-40", """out.step = field("step").textContent; out.goal = section("Goal").textContent; out.order = all(section("Its tickets"), e => (e.attrs.class || "") === "k").map(e => e.textContent); out.heads = all(pane(), e => e.tag === "h3").map(e => e.textContent);
await press("Mark as met"); await settle(); out.sent = tickets();""", self.EPIC)
        self.assertIn("3 of 6 done", out["step"])
        self.assertIn("Retry a failed export once", out["step"])
        for part in ("No customer waits for an export", "1 of 2 met", "Show the customer when an export will be ready", "Dana signs"):
            self.assertIn(part, out["goal"])
        self.assertEqual(out["order"][:3], ["SHOP-46", "SHOP-47", "SHOP-45"])
        self.assertEqual(out["heads"][:2], ["Goal", "Its tickets"])
        self.assertEqual(out["sent"], [["edit", {"key": "SHOP-40", "body": self.EPIC.replace("— open", "— met"), "seen": "seen-1"}]])

    def test_an_unreadable_list_names_its_lines_and_offers_editing(self):
        self.epic("SHOP-65", goal_errors=["unparsed Done when item: SHOP-59 looks good"])
        out = self.on_ticket("SHOP-65", """out.text = text(); out.b = buttons(field("step")); await press("Edit", field("step")); out.open = !!field("editor");""", self.EPIC)
        self.assertIn("SHOP-59 looks good", out["text"])
        self.assertNotIn("unparsed", out["text"])
        self.assertIn("Edit", out["b"])
        self.assertTrue(out["open"])

    def test_tickets_move_up_and_down_at_once(self):
        out = self.on_ticket("SHOP-40", """const order = () => all(section("Its tickets"), e => (e.attrs.class || "") === "k").map(e => e.textContent).slice(0, 3); hold();
field("upSHOP-45").focus(); field("upSHOP-45").on.click(); await tick(); out.at_once = order(); out.focus = document.activeElement.dataset.k; field("upSHOP-45").on.click(); await tick(); out.twice = [order(), tickets().length];
await answer({ok: true, message: ""}); out.sent = tickets(); await answer({ok: false, message: "No."}); await settle(); out.back = order(); out.says = section("Its tickets").textContent; out.top = field("upSHOP-46").attrs["aria-disabled"];""", self.EPIC)
        self.assertEqual(out["at_once"], ["SHOP-46", "SHOP-45", "SHOP-47"])
        self.assertEqual(out["focus"], "upSHOP-45")
        self.assertEqual(out["twice"], [["SHOP-45", "SHOP-46", "SHOP-47"], 1])
        self.assertEqual(out["sent"], [["order", {"key": "SHOP-45", "before": "SHOP-47"}], ["order", {"key": "SHOP-45", "before": "SHOP-46"}]])
        self.assertEqual((out["back"], out["top"]), (["SHOP-46", "SHOP-47", "SHOP-45"], "true"))
        self.assertIn("The order was not saved. No.", out["says"])

    def test_closing_an_epic_asks_about_each_open_ticket(self):
        out = self.on_ticket("SHOP-40", """answers.ticket = b => ({ok: true, message: "ok"}); await press("Close epic\u2026"); out.ask = asked().textContent; out.none = tickets().length; await submit(); await settle(); out.keep = tickets().splice(0);
sent.length = 0; await press("Close epic\u2026"); const pick = k => { const e = field("drop" + k); e.checked = true; e.on.change(); }; pick("SHOP-45"); out.label = field("go").textContent; await submit(); await settle(); out.mixed = tickets();
sent.length = 0; await press("Close epic\u2026"); for (const k of ["SHOP-45", "SHOP-46", "SHOP-47"]) pick(k); await submit(); await settle(); out.drop = tickets();
sent.length = 0; answers.ticket = b => b.op === "move" ? {ok: false, message: "No."} : {ok: true, message: ""}; await press("Close epic\u2026"); pick("SHOP-45"); await submit(); await settle(); out.refused = [tickets(), text()];""", self.EPIC)
        for part in ("SHOP-45", "SHOP-46", "SHOP-47"):
            self.assertIn(part, out["ask"])
        self.assertEqual(out["none"], 0)
        moved = lambda key, drop: ["move", {"key": key, "to": "dropped"}] if drop else ["edit", {"key": key, "epic": "none"}]
        keys, close = ("SHOP-46", "SHOP-47", "SHOP-45"), [["close_epic", {"key": "SHOP-40"}]]      # without a word about tickets it did not list
        self.assertEqual(out["keep"], [moved(k, False) for k in keys] + close)
        self.assertIn("drop 1", out["label"])
        self.assertEqual(out["mixed"], [moved(k, k == "SHOP-45") for k in keys] + close)
        self.assertEqual(out["drop"], [moved(k, True) for k in keys] + close)
        self.assertEqual(out["refused"][0], [moved("SHOP-46", False), moved("SHOP-47", False), moved("SHOP-45", True)])
        self.assertIn("SHOP-45 was not dropped. No.", out["refused"][1])

    # `closing`: SHOP-40 is closed, SHOP-46 and those of `more` are dropped, the rest stays. `answers.ticket` refuses what `no`
    # names and loses the answer to what `lost` names. `list`: the next list. `q`: the question, or null.
    CLOSE = """let no = "", lost = "", year = 2100; const q = () => { const f = asked(); return f ? f.textContent : null; }, is = b => b.op + b.args.key;
const list = change => { const fresh = JSON.parse(JSON.stringify(data)), b = fresh.pages[P].board; change(b.tickets.find(t => t.key === "SHOP-40"), k => b.tickets.find(t => t.key === k), b); b.synced = ++year + "-01-01T00:00:00Z"; receive(fresh); };
const drops = (t, ...keys) => keys.forEach(k => Object.assign(t(k), {stage: "dropped", open: false, group: "done", updated: "2998-01-01T00:00:00Z"})), leaves = (t, ...keys) => keys.forEach(k => { t(k).epic = ""; });
const closed = (e, t, b) => { Object.assign(e, {stage: "done", open: false}); Object.assign(b.epics.find(x => x.key === "SHOP-40"), {stage: "done", closable: false}); };
const real = fetch; fetch = (u, o) => { const b = JSON.parse(o.body); return b.action === "ticket" && is(b) === lost ? (sent.push(b), Promise.reject(new Error("gone"))) : real(u, o); };
answers.ticket = b => is(b) === no ? {ok: false, message: "No."} : {ok: true, message: "ok", tickets: [{...ticketOf(b.args.key), updated: "2998-01-01T00:00:00Z", ...(b.op === "move" ? {stage: "dropped", open: false} : {epic: ""})}]};
const choose = k => { const e = field("drop" + k); e.checked = true; e.on.change(); }, closing = async (...more) => { await press("Close epic\u2026"); ["SHOP-46", ...more].forEach(choose); await submit(); await settle(); };
"""

    def close(self, check):
        return self.on_ticket("SHOP-40", self.CLOSE + check, self.EPIC)

    def test_a_close_that_stops_keeps_its_question(self):
        out = self.close("""no = "editSHOP-45"; await closing(); list((e, t) => { drops(t, "SHOP-46"); leaves(t, "SHOP-47"); }); out.q = q(); out.toast = said(); out.page = text().replace(q(), ""); out.go = field("go").textContent; out.radios = !!field("dropSHOP-45") && !field("dropSHOP-46");
no = ""; sent.length = 0; choose("SHOP-45"); out.drop = field("go").textContent; await submit(); await settle(); out.sent = tickets(); out.end = q();""")
        self.assertRegex(out["q"], "SHOP-46.*Dropped.*SHOP-47.*Taken out of the epic.*SHOP-45.*SHOP-45 was not taken out of the epic. No.Close the epicCancel$")
        self.assertIn("the open ticket?", out["q"])
        self.assertEqual((out["toast"], out["go"], out["drop"], out["radios"]), ("ok", "Close the epic", "Close the epic and drop it", True))
        self.assertNotIn("No.", out["page"])
        self.assertEqual(out["sent"], [["move", {"key": "SHOP-45", "to": "dropped"}], ["close_epic", {"key": "SHOP-40"}]])
        self.assertIsNone(out["end"])

    def test_a_ticket_counts_as_handled_only_while_the_list_says_so(self):
        out = self.close("""no = "editSHOP-45"; await closing(); out.early = !!field("dropSHOP-46"); list((e, t) => drops(t, "SHOP-46")); out.done = !field("dropSHOP-46"); list((e, t) => Object.assign(t("SHOP-46"), {stage: "can-start", open: true, group: "start-next"}));
out.undone = !!field("keepSHOP-46")?.checked || !!field("keepSHOP-46")?.attrs.checked; out.q = q(); out.go = field("go").textContent; list((e, t) => leaves(t, "SHOP-45", "SHOP-46")); out.after = q();""")
        self.assertEqual((out["early"], out["done"], out["undone"], out["go"]), (True, True, True, "Close the epic"))
        self.assertNotIn("Dropped", out["q"])
        self.assertIn("No.", out["q"])
        self.assertNotIn("Dropped", out["after"])
        self.assertNotIn("No.", out["after"])       # SHOP-45 has left the epic after all

    def test_a_lost_last_answer_is_decided_by_the_next_list(self):
        for then in ("closed", "() => {}"):
            out = self.close("""lost = "close_epicSHOP-40"; await closing(); list((e, t) => {}); out.forgot = q(); list((e, t) => { drops(t, "SHOP-46"); leaves(t, "SHOP-47", "SHOP-45"); }); lost = "close_epicSHOP-40"; await submit(); await settle();
out.q = q(); list(%s); out.after = q(); out.text = text(); out.refused = [...refused.keys()];""" % then)
            self.assertIn("Closing the epic stopped at its last step: The window lost its server, so it is not known whether this was done.", out["q"])
            self.assertNotIn("not known", out["forgot"])
            self.assertNotIn("No.", out["q"])
            self.assertNotIn("not known", out["text"])
            self.assertEqual((out["after"] is None, out["refused"]), (then == "closed", []))

    def test_a_close_without_an_answer_claims_no_outcome(self):
        unknown = self.unknown()
        for step, at in (("editSHOP-45", "SHOP-45"), ("moveSHOP-46", "SHOP-46"), ("close_epicSHOP-40", "its last step")):
            out = self.close("""const good = answers.ticket; answers.ticket = b => is(b) === %s ? %s : good(b); await closing(); out.q = q(); list((e, t) => { if (%s) { drops(t, "SHOP-46"); leaves(t, "SHOP-47", "SHOP-45"); } }); out.later = q(); list(closed); out.end = q();
answers.ticket = good; list((e, t, b) => { Object.assign(e, {stage: "open", open: true}); Object.assign(b.epics.find(x => x.key === "SHOP-40"), {stage: "open", closable: true}); for (const k of ["SHOP-45", "SHOP-46"]) Object.assign(t(k), {epic: "SHOP-40", open: true, stage: "can-start", group: "start-next"}); });
answers.ticket = b => is(b) === %s ? %s : good(b); await press("Close epic\u2026"); choose("SHOP-46"); const on = asked().on.submit; on({preventDefault() {}}); show("board"); await settle(); await settle(); out.said = said();""" % (
                json.dumps(step), unknown, json.dumps(at == "its last step"), json.dumps(step), unknown))
            where = "Closing the epic stopped at %s: It is not known whether the change was made: timed out after 300 s." % at
            self.assertIn(where, out["q"])
            self.assertIn("Closing the epic stopped at %s.Close the epic" % at, out["later"])       # the list has come: now it is known
            self.assertIsNone(out["end"])
            self.assertTrue(out["said"].startswith(where), out["said"])
            self.assertNotRegex(out["q"] + out["later"] + out["said"], "was not (closed|dropped|taken)")

    def test_a_refused_last_step_shows_what_joined(self):
        out = self.close("""no = "close_epicSHOP-40"; await closing(); list((e, t) => { drops(t, "SHOP-46"); leaves(t, "SHOP-47", "SHOP-45"); t("SHOP-52").epic = "SHOP-40"; }); out.q = q(); no = ""; sent.length = 0; await submit(); out.first = [tickets().length, said()]; await submit(); await settle(); out.sent = tickets();""")
        self.assertRegex(out["q"], "What happens to the open ticket.*SHOP-52.*The epic was not closed. No.")
        self.assertEqual(out["first"], [0, "A ticket joined the epic meanwhile. Look at the list again."])
        self.assertEqual(out["sent"], [["edit", {"key": "SHOP-52", "epic": "none"}], ["close_epic", {"key": "SHOP-40"}]])

    def test_only_tickets_of_the_epic_settle_a_refusal(self):
        for message, unsure, gone in (("The text is not UTF-8, see SHOP-999.", False, False), ("SHOP-45 was busy, UTF-8.", True, False), ("SHOP-45 is still open.", False, True)):
            out = self.close("""const good = answers.ticket; answers.ticket = b => b.op === "close_epic" ? {ok: false, message: %s, unsure: %s} : good(b); await closing(); out.before = q(); list((e, t) => { drops(t, "SHOP-46"); leaves(t, "SHOP-47"); }); out.there = q(); list((e, t) => leaves(t, "SHOP-45")); out.q = q();""" % (json.dumps(message), json.dumps(unsure)))
            self.assertIn(message, out["before"])
            self.assertEqual("stopped at its last step" in out["q"] or message in out["q"], not gone, message)

    # The closing of SHOP-40: SHOP-46 is dropped, SHOP-47 and SHOP-45 stay; then the message's Undo.
    REOPEN = """let refuse = {}, ended = 100; answers.ticket = b => { const t = ticketOf(b.args.key), was = {...t}; if (refuse[b.op + b.args.key]) return {ok: false, message: refuse[b.op + b.args.key]};
  const undo = b.op === "edit" ? {op: "edit", args: {key: b.args.key, epic: was.epic || "none"}} : {op: "move", args: {key: b.args.key, to: "ready", seen: was.text_sha}};
  return {ok: true, message: b.op, ended: ++ended, tickets: [{...t, ...(b.op === "edit" ? {epic: b.args.epic === "none" ? "" : b.args.epic} : b.op === "order" ? {} : b.args.to === "ready" ? {open: true, stage: t.is_epic ? "open" : "can-start"} : {open: false, stage: b.op === "move" ? "dropped" : "done"})}], undo: b.op === "order" ? null : undo}; };
const take = async () => { await $("toast").lastElementChild.on.click(); await settle(); }, shut = async () => { await press("Close epic\u2026"); choose("SHOP-46"); await submit(); await settle(); };
const follow = () => list((e, t, bo) => { bo.ended = ended; for (const b of sent.filter(x => x.action === "ticket")) { const x = t(b.args.key); if (b.op === "close_epic") closed(e, t, bo); if (b.op === "move" && x.is_epic) for (const y of [x, bo.epics.find(y => y.key === x.key)]) Object.assign(y, {stage: "open", open: true}); if (b.op === "edit") x.epic = b.args.epic === "none" ? "" : b.args.epic; if (b.op === "move" && !x.is_epic) Object.assign(x, b.args.to === "ready" ? {open: true, stage: "can-start", group: "start-next"} : {open: false, stage: "dropped", group: "done"}); } });
"""

    def test_undo_of_a_closing_asks_for_each_ticket_as_it_was_left(self):
        out = self.close(self.REOPEN + """await shut(); follow(); sent.length = 0; await take(); out.sent = sent.filter(b => b.action === "ticket").map(b => [b.op, b.args, b.left?.key || ""]); out.said = said(); out.offer = !$("toast").lastElementChild.hidden;""")
        order = next(e for e in self.page["board"]["epics"] if e["key"] == "SHOP-40")["order"]
        self.assertEqual([(op, args["key"], left) for op, args, left in out["sent"][:4]],
                         [("move", "SHOP-40", "SHOP-40"), ("move", "SHOP-46", "SHOP-46"), ("edit", "SHOP-47", "SHOP-47"), ("edit", "SHOP-45", "SHOP-45")])
        line = [k for k in order if k not in ("SHOP-47", "SHOP-45")] + ["SHOP-47", "SHOP-45"]       # the provider adds at the end
        for op, args, _ in out["sent"][4:]:
            self.assertEqual(op, "order")
            line.remove(args["key"])
            line.insert(line.index(args["after"]) + 1 if "after" in args else line.index(args["before"]), args["key"])
        self.assertEqual(line, order)
        self.assertEqual((out["said"], out["offer"]), ("SHOP-40 is open again, and SHOP-46, SHOP-47 and SHOP-45 are back.", False))

    def test_undo_of_a_closing_names_what_it_could_not_put_back(self):
        out = self.close(self.REOPEN + """await shut(); follow(); refuse = {"editSHOP-47": "SHOP-47 has changed since, so this can no longer be undone.", "moveSHOP-46": "No."}; await take(); out.said = said(); follow(); out.page = text();""")
        out.update(self.close(self.REOPEN + """await shut(); follow(); refuse = {"moveSHOP-40": "GitHub cannot be reached."}; sent.length = 0; await take(); out.none = [said(), sent.filter(b => b.action === "ticket").length];"""))
        self.assertEqual(out["said"], "SHOP-40 is open again, and SHOP-45 is back. Not put back: SHOP-46: No. SHOP-47 has changed since, so this can no longer be undone.")
        self.assertIn("Not put back: SHOP-46", out["page"])
        self.assertEqual(out["none"], ["GitHub cannot be reached.", 1])

    def test_undo_of_a_closing_leaves_alone_what_was_undone_by_hand(self):
        out = self.close(self.REOPEN + """await shut(); follow(); list((e, t, bo) => { closed(e, t, bo); Object.assign(t("SHOP-46"), {open: true, stage: "can-start", group: "start-next"}); t("SHOP-47").epic = "SHOP-40"; }); sent.length = 0; await take();
out.sent = sent.filter(b => b.action === "ticket" && b.op !== "order").map(b => b.args.key); out.said = said();""")
        self.assertEqual((out["sent"], out["said"]), (["SHOP-40", "SHOP-45"], "SHOP-40 is open again, and SHOP-45 is back."))

    def test_a_close_is_sent_once_and_a_new_one_knows_nothing_of_the_last(self):
        out = self.close("""hold(); await press("Close epic\u2026"); const on = asked().on.submit; on({preventDefault() {}}); on({preventDefault() {}}); await submit(); await settle(); out.sent = tickets().length; out.running = [q(), buttons(asked()), field("step").textContent];
await answer({ok: false, message: "First."}); await settle(); out.stopped = q(); await submit(); await settle(); out.retry = q(); await answer({ok: false, message: "Second."}); await settle(); await press("Cancel"); out.clean = text(); await press("Close epic\u2026"); out.again = q(); out.steps = steps;
sent.length = 0; list((e, t, b) => { b.changing = [{op: "close_epic", keys: ["SHOP-40"]}]; }); await submit(); out.other = [q().includes("Closing"), tickets().length];""")
        self.assertEqual((out["sent"], out["steps"]), (1, 0))
        self.assertIn("Closing", out["running"][0])
        self.assertEqual(out["running"][1], ["Closing\u2026"])
        self.assertIn("Closing", out["running"][2])
        self.assertIn("First.", out["stopped"])
        self.assertNotIn("First.", out["retry"])
        self.assertNotIn("Second.", out["clean"] + out["again"])
        self.assertEqual(out["other"], [True, 0])       # another window closes it

    def test_a_close_that_stops_elsewhere_says_it_once_in_the_message(self):
        out = self.close("""hold(); await press("Close epic\u2026"); choose("SHOP-46"); await submit(); await settle(); show("board"); field("ttSHOP-57").focus(); const ok = (k, more) => ({ok: true, message: "ok", tickets: [{...ticketOf(k), updated: "2998-01-01T00:00:00Z", ...more}]});
await answer(ok("SHOP-46", {stage: "dropped", open: false})); await settle(); await answer(ok("SHOP-47", {epic: ""})); await settle(); out.focus = document.activeElement?.dataset.k; await answer({ok: false, message: "No."}); await settle(); out.said = said(); await open("SHOP-40"); out.text = text();""")
        self.assertEqual(out["said"], "SHOP-45 was not taken out of the epic. No. Already done: SHOP-46 dropped; SHOP-47 taken out of the epic.")
        self.assertEqual(out["focus"], "ttSHOP-57")
        self.assertNotIn("Already done", out["text"])
        self.assertNotIn("No.", out["text"])

    def test_what_was_done_elsewhere_is_known_before_the_clock_of_github_moves(self):
        out = self.close("""hold(); data.pages[P].board.ended = 4; await press("Close epic\u2026"); choose("SHOP-46"); await submit(); await settle(); show("board"); await answer({ok: true, message: "ok", ended: 5, tickets: [{...ticketOf("SHOP-46"), stage: "dropped", open: false}]}); await settle(); await answer({ok: false, message: "No."}); await settle(); out.said = said();""")
        self.assertEqual(out["said"], "SHOP-47 was not taken out of the epic. No. Already done: SHOP-46 dropped.")

    def test_a_newer_text_is_read_also_when_the_time_has_not_moved(self):
        out = self.on_ticket("SHOP-46", """const list = row => { const d = JSON.parse(JSON.stringify(data)); Object.assign(d.pages[P].board.tickets.find(t => t.key === "SHOP-46"), row); receive(d); return settle(); };
sha = ticketOf("SHOP-46").text_sha; await list({}); count_ = texts; await open("SHOP-46"); await list({}); const n = count_(); await list({}); out.same = count_() - n;
onGitHub.body = "Newer words"; sha = "other"; await list({text_sha: "other"}); out.newer = [count_() - n, text().includes("Newer words")]; await list({}); await list({}); out.once = count_() - n; await list({updated: "2999-01-01T00:00:00Z"}); await list({}); out.time = count_() - n;""")
        self.assertEqual((out["same"], out["newer"], out["once"], out["time"]), (0, [1, True], 1, 2))

    def test_a_choice_stays_with_its_ticket_when_it_gets_a_key(self):
        out = self.close("""list((e, t, b) => b.tickets.push({...t("SHOP-45"), key: "", number: 245})); await press("Close epic\u2026"); choose("#245"); list((e, t, b) => { b.tickets.find(x => x.number === 245).key = "SHOP-77"; }); out.go = field("go").textContent; await submit(); await settle(); out.sent = tickets().filter(t => t[0] === "move");""")
        self.assertEqual((out["go"], out["sent"]), ("Close the epic, drop 1", [["move", {"key": "SHOP-77", "to": "dropped"}]]))

    def test_after_enter_on_a_choice_the_focus_is_in_the_question(self):
        out = self.close("""hold(); out.at = []; for (const k of ["keepSHOP-46", "dropSHOP-46", "keepSHOP-45"]) { await press("Close epic\u2026"); field(k).focus(); submit(); await settle(); out.at.push(document.activeElement?.dataset.k); await answer({ok: false, message: "No."}); await settle(); out.at.push(document.activeElement?.dataset.k); await press("Cancel"); }""")
        self.assertEqual(out["at"], ["go"] * 6)

    def test_a_refusal_goes_with_the_ticket_it_names(self):
        out = self.close("""const good = answers.ticket, joins = (t, epic) => { t("SHOP-52").epic = epic; }, done = t => { drops(t, "SHOP-46"); leaves(t, "SHOP-47", "SHOP-45"); }; answers.ticket = b => b.op === "close_epic" ? {ok: false, message: "SHOP-40 still has open tickets (SHOP-52): say keep or drop."} : good(b);
await closing(); out.before = q(); list((e, t) => { done(t); joins(t, "SHOP-40"); }); out.there = q(); list((e, t) => joins(t, "")); out.left = q();
answers.ticket = b => b.op === "close_epic" ? {ok: false, message: "No."} : good(b); await submit(); await settle(); list(() => {}); out.plain = q();""")
        for name in ("before", "there"):
            self.assertIn("The epic was not closed. SHOP-40 still has open tickets (SHOP-52)", out[name], name)
        self.assertNotIn("not closed", out["left"])
        self.assertIn("The epic was not closed. No.", out["plain"])

    def test_one_click_closes_an_epic_that_is_finished_and_a_refusal_stands_in_the_question(self):
        out = self.close("""list((e, t, b) => { leaves(t, "SHOP-46", "SHOP-47", "SHOP-45"); Object.assign(b.epics.find(x => x.key === "SHOP-40"), {goal_state: "met", done_when: []}); }); no = "close_epicSHOP-40"; await press("Close epic"); await settle(); out.q = q(); out.sent = tickets(); list(closed); out.text = text();""")
        self.assertEqual((out["q"], out["sent"]), ("Close this epic?The epic was not closed. No.Close the epicCancel", [["close_epic", {"key": "SHOP-40"}]]))
        self.assertNotIn("No.", out["text"])

    def test_two_tickets_with_one_key_are_named_by_their_issue(self):
        board = demo.shop()
        twin = next(t for t in board["tickets"] if t["key"] == "SHOP-45")
        board["tickets"].append(dict(twin, number=245, problem="2 issues have the number SHOP-45."))
        self.show(board)
        out = self.on_ticket("SHOP-40", """answers.ticket = {ok: true, message: ""}; await press("Close epic\u2026"); const e = field("drop#245"); e.checked = true; e.on.change(); await submit(); await settle(); out.sent = tickets();""", self.EPIC)
        self.assertEqual(out["sent"][1:], [["edit", {"key": "SHOP-47", "epic": "none"}], ["edit", {"key": "#45", "epic": "none"}],
                                           ["move", {"key": "#245", "to": "dropped"}], ["close_epic", {"key": "SHOP-40"}]])

    def test_a_ticket_that_joins_while_the_question_is_open_is_shown_first(self):
        out = self.on_ticket("SHOP-40", """await press("Close epic\u2026"); ticketOf("SHOP-52").epic = "SHOP-40"; await submit(); out.sent = tickets(); out.ask = asked().textContent;""", self.EPIC)
        self.assertEqual(out["sent"], [])
        self.assertIn("SHOP-52", out["ask"])

    def test_a_new_ticket_goes_to_decide_and_is_made_once(self):
        out = self.on_ticket("SHOP-46", """await $("new").on.click({}); out.at = document.activeElement.dataset.k; await save(); out.empty = [tickets().length, field("editor").textContent];
type("newtitle", "Count the boxes"); type("newtext", "A few words"); answers.ticket = () => { throw new Error("gone"); }; await save(); out.lost = [field("newtext").value, field("editor").textContent];
pick("*"); pick(P); typed.clear(); await $("new").on.click({}); out.reload = [field("newtitle").value || field("newtitle").attrs.value, field("newtext").value];
onGitHub = {...TEXT, title: "Count the boxes", body: "A few words"}; answers.ticket_text = () => ({ok: true, message: "", tickets: [{}], text: onGitHub}); answers.ticket = {ok: true, message: "SHOP-67 is in To decide.", tickets: [{key: "SHOP-67", title: "Count the boxes", type: "feature", stage: "to-decide"}]}; await save(); out.sent = tickets(); out.cur = cur; out.said = said(); await $("new").on.click({}); out.clean = field("newtext").value; out.stored = Object.keys(session);""")
        self.assertEqual(out["at"], "newtitle")
        self.assertEqual(out["empty"][0], 0)
        self.assertIn("Write a title first", out["empty"][1])
        self.assertEqual(out["lost"][0], "A few words")
        self.assertIn("makes no second ticket", out["lost"][1])
        self.assertEqual(out["reload"], ["Count the boxes", "A few words"])
        first, second = out["sent"]
        self.assertEqual(first, second)
        once = first[1].pop("once")
        self.assertRegex(once, r"^[0-9a-f-]{32,36}$")
        self.assertEqual(first, ["create", {"title": "Count the boxes", "type": "feature", "body": "A few words", "to_decide": True}])
        self.assertEqual((out["cur"], out["said"], out["clean"], out["stored"]), ("board", "SHOP-67 is in To decide.", "", []))

    def test_words_changed_after_a_lost_answer_are_not_lost(self):
        out = self.on_ticket("SHOP-46", """await $("new").on.click({}); type("newtitle", "Count"); type("newtext", "First"); answers.ticket = () => { throw new Error("gone"); }; await save(); type("newtext", "Second");
const made = ticketOf("SHOP-57"); onGitHub = {...TEXT, title: "Count", body: "First", seen: "seen-9"}; answers.ticket = {ok: true, message: "", tickets: [made]}; await save(); out.cur = cur; out.typed = field("etext").value; out.says = text(); await save(); out.sent = tickets().pop();""")
        self.assertEqual((out["cur"], out["typed"]), ("ticket:SHOP-57", "Second"))
        self.assertEqual(out["sent"], ["edit", {"key": "SHOP-57", "body": "Second", "seen": "seen-9"}])

    def test_a_refused_save_leaves_nothing_under_way(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); type("etext", "Mine"); hold(); save(); await settle(); const now = JSON.parse(JSON.stringify(data)); now.pages[P].board.changing = [{op: "edit", keys: ["SHOP-46"]}]; receive(now); draw(true); out.during = text();
await answer({ok: false, message: "No.", tickets: []}); await settle(); out.after = text(); out.said = said();""")
        self.assertIn("Saving", out["during"])
        self.assertNotIn("Saving", out["after"])
        self.assertIn("Not saved. No.", out["after"])
        self.assertNotEqual(out["said"], "No.")

    def test_the_new_row_has_the_focus(self):
        out = self.on_ticket("SHOP-46", """await $("new").on.click({}); type("newtitle", "Count"); onGitHub = {...TEXT, title: "Count", body: ""}; answers.ticket = {ok: true, message: "", tickets: [ticketOf("SHOP-57")]}; await save(); out.at = document.activeElement.dataset.k;""")
        self.assertEqual(out["at"], "ttSHOP-57")

    def test_a_save_without_an_answer_is_not_called_unsaved(self):
        out = self.on_ticket("SHOP-46", """answers.ticket = %s; await press("Edit"); type("etext", "Mine"); await save(); out.editor = field("editor").textContent; await open("SHOP-46"); out.left = text(); await press("Discard");
await press("Put on hold\u2026"); type("value", "Dana is away"); await field("detail").on.submit({preventDefault() {}}); await settle(); out.hold = text(); ticketOf("SHOP-46").hold = "Dana is away"; draw(true); out.held = field("dhold").textContent;
await open("SHOP-40"); await all(pane(), e => e.dataset.k?.startsWith("dn"))[0].on.click({}); await settle(); out.order = text();
await $("new").on.click({}); type("newtitle", "Count"); await save(); out.new = field("editor").textContent; answers.ticket = {ok: false, message: "No."}; await save(); out.refused = field("editor").textContent;""" % self.unknown())
        for name in ("editor", "left", "hold", "order", "new"):
            self.assertIn("It is not known whether the change was made: timed out after 300 s.", out[name], name)
            self.assertNotRegex(out[name], "Not (done|saved)|was not saved|have not saved", name)
        self.assertIn("Perhaps not saved: Dana is away", out["hold"])
        self.assertNotIn("saved", out["held"])
        self.assertIn("Not saved. No.", out["refused"])

    def test_after_a_reload_an_unknown_save_is_still_unknown(self):
        out = self.on_ticket("SHOP-46", """const reload = async () => { refused.clear(); typed.clear(); show("board"); await open("SHOP-46"); return text(); }, hold_ = async () => { await press("Put on hold\u2026"); type("value", "Dana is away"); await field("detail").on.submit({preventDefault() {}}); await settle(); };
answers.ticket = %s; await press("Edit"); type("etext", "Mine"); await save(); out.text = await reload(); await press("Go on editing"); answers.ticket = {ok: false, message: "No."}; await save(); out.no = await reload(); await press("Discard");
answers.ticket = %s; await hold_(); out.hold = await reload(); answers.ticket = {ok: false, message: "No."}; await hold_(); out.holdno = await reload();""" % (self.unknown(), self.unknown()))
        self.assertIn("it may not be saved yet", out["text"])
        self.assertIn("have not saved it", out["no"])
        self.assertIn("Perhaps not saved: Dana is away", out["hold"])
        self.assertIn("Not saved: Dana is away", out["holdno"])

    def test_an_answer_never_takes_the_focus_out_of_a_note_or_a_search(self):
        out = self.close("""const at = () => Object.keys(ids).find(k => ids[k] === document.activeElement) || document.activeElement?.dataset.k || ""; out.at = {}; hold(); const ok = more => ({ok: true, message: "ok", tickets: [{...ticketOf("SHOP-57"), ...more}]});
const finish = async () => { while (gates.length) { await answer(ok()); await settle(); } };
for (const beside of ["addtext", "q", null, "pane"]) { const name = String(beside), go = () => { if (beside !== "pane") document.activeElement = beside && $(beside); }; out.at[name] = [];
  await open("SHOP-40"); await press("Close epic\u2026"); submit(); await settle(); go(); await finish(); out.at[name].push(at());
  await open("SHOP-46"); await press("Edit"); type("etext", "Mine " + name); save(); await settle(); go(); await answer({ok: false, message: "No."}); await settle(); out.at[name].push(at());
  field("editor").on.submit({preventDefault() {}}); await settle(); go(); await finish(); out.at[name].push(at());
  await $("new").on.click({}); type("newtitle", "Count"); onGitHub = {...TEXT, title: "Count", body: ""}; save(); await settle(); go(); await finish(); out.at[name].push(at()); onGitHub = {...TEXT}; await open("SHOP-46"); if (has("Discard")) await press("Discard"); }
fetch = real; show("board"); field("findticket").focus(); landed = "SHOP-58"; draw(true); out.find = at();""")
        for name in ("addtext", "q"):
            self.assertEqual(out["at"][name], [name] * 4)
        for name in ("null", "pane"):
            self.assertEqual(out["at"][name], ["step", "go", "editSHOP-46", "ttSHOP-57"], name)
        self.assertEqual(out["find"], "findticket")

    def test_a_second_click_on_save_makes_nothing(self):
        out = self.on_ticket("SHOP-46", """await $("new").on.click({}); type("newtitle", "Count"); hold(); save(); save(); await settle(); out.n = tickets().length; out.says = field("editor").textContent; receive(JSON.parse(JSON.stringify(data))); out.still = field("newtitle").readOnly;""")
        self.assertEqual((out["n"], out["still"]), (1, True))
        self.assertIn("Saving", out["says"])

    def test_claude_writes_the_new_ticket(self):
        out = self.on_ticket("SHOP-46", """await $("new").on.click({}); type("newtitle", "Count"); type("newtext", "Boxes"); answers.write = {ok: false, message: "No terminal.", command: "claude new"}; await press("Write it with Claude"); await settle(); out.manual = field("editor").textContent; out.kept = field("newtext").value;
answers.write = {ok: true, message: "It opens."}; await press("Write it with Claude"); await settle(); out.sent = last("write"); out.cur = cur;""")
        self.assertIn("claude new", out["manual"])
        self.assertEqual((out["kept"], out["sent"]["text"], out["cur"]), ("Boxes", "Count\n\nBoxes", "board"))

    def test_unsaved_words_hold_back_accepting_and_starting(self):
        out = self.on_ticket("SHOP-57", """const off = k => field(k).attrs["aria-disabled"] === "true"; await press("Edit"); out.clean = off("acSHOP-57"); const f = typing("etext", "Mine"); out.same = document.activeElement === f;
out.b = [off("acSHOP-57"), off("inSHOP-57"), off("drSHOP-57"), field("acSHOP-57").attrs["data-tip"]]; await press("Accept"); out.sent = tickets().length; type("etext", TEXT.body); out.back = off("acSHOP-57");
await open("SHOP-46"); await press("Edit"); await press("Start", field("step")); typing("etext", "Mine"); out.start = off("stSHOP-46"); await press("Start SHOP-46"); await press("Cancel", field("editor")); out.started = !!last("start"); out.free = off("stSHOP-46");""")
        self.assertEqual((out["clean"], out["same"], out["back"]), (False, True, False))
        self.assertEqual(out["b"], [True, True, False, "Save or cancel your changes first."])
        self.assertEqual((out["sent"], out["start"], out["started"], out["free"]), (0, True, False, False))

    def test_the_reader_works_in_step_with_the_length(self):
        """Counted, so that a busy machine changes nothing: the characters that strings and expressions go over, and the rounds of the loops in a copy of the reader."""
        out = self.on_ticket("SHOP-46", """let work = 0; const S = String.prototype, run = RegExp.prototype.exec, wrap = (name, cost) => { const real = S[name]; S[name] = function (...a) { const r = real.apply(this, a); work += cost(this, r, a); return r; }; };
wrap("indexOf", (s, r, [, from = 0]) => (r < 0 ? s.length : r) - Math.min(from, s.length) + 1); wrap("slice", (s, r) => r.length); for (const name of ["split", "replace", "trim", "trimEnd", "trimStart", "includes", "startsWith"]) wrap(name, s => s.length);
RegExp.prototype.exec = function (s) { const from = this.global || this.sticky ? this.lastIndex : 0, m = run.call(this, s); work += (m ? m.index + m[0].length : this.sticky ? from : s.length) - from + 1; return m; };
const copy = eval("(" + readMarkdown.toString().replace(/\\bwhile \\(/g, "while (++work && ").replace(/\\bfor \\(([^;()]*);/g, "for ($1; ++work && ") + ")"), count = text => { work = 0; copy(text, "z", ticketOf); return work; }, repeat = (piece, n) => piece.repeat(Math.ceil(n / piece.length)) + "b"; out.slow = {}; out.least = 1e9;
const given = Object.fromEntries(["**`[ ", "https://x/....", "`a ", "**x", "[a](b ", "_a ", ".", "``a`", "` ", "a\\n", "- a\\n"].map(piece => [piece, n => repeat(piece, n)])); given.dots = n => "https://x/" + ".".repeat(n);
for (const [name, text] of Object.entries(given)) { const small = count(text(4000)), big = count(text(16000)); out.least = Math.min(out.least, big / 16000); if (big > 5 * small) out.slow[name] = [small, big]; }
const slow = text => { let n = 0; for (let i = 0; i < text.length; i++) n += text.indexOf("]", i); return n; }; work = 0; slow("a".repeat(1000)); const a = work; work = 0; slow("a".repeat(4000)); out.sees = work > 12 * a;""")
        self.assertEqual(out["slow"], {})
        self.assertTrue(out["sees"])
        self.assertGreaterEqual(out["least"], 1)        # the counting is on

    def test_a_text_is_drawn_once_and_its_direction_last(self):
        out = self.on_ticket("SHOP-46", """const one = markdown("a **b**", "q"), add = El.prototype.append; El.prototype.append = function (...c) { if (this.attrs.dir === "auto" && c.length) out.rescans = true; add.apply(this, c); }; readMarkdown("- a **b**\\n\\n> c", "z", ticketOf); out.kept = one === markdown("a **b**", "q") && one !== markdown("a **c**", "q");""")
        self.assertEqual(out, {"kept": True})

    def test_the_marks_inside_a_line(self):
        cases = ["a **b** __c__ *d* _e_ f_g_h 2*3*4", "`` a`b `` `c", "**a `b**", "***x***", "see https://example.com/a_(b), and (https://example.com/c).", "[a](https://example.com/x_(y)) [b](mailto:x)", r"\*no\*", "** no ** *no *", "**a *b* c**", "SHOP-47 xSHOP-47 SHOP-47x"]
        out = self.on_ticket("SHOP-46", """const shape = e => typeof e === "string" ? e : Array.isArray(e) ? e.map(shape).join("") : "<" + e.tag + ">" + e.children.map(shape).join("") + "</>"; out.r = %s.map((c, i) => shape(markdown(c, "m" + i)[0].children));""" % json.dumps(cases))
        self.assertEqual(out["r"], ["a <strong>b</> <strong>c</> <em>d</> <em>e</> f_g_h 2*3*4", "<code> a`b </> `c", "<strong>a `b</>", "<strong>*x</>*", "see <a>https://example.com/a_(b)</>, and (<a>https://example.com/c</>).",
                                    "<a>a</> [b](mailto:x)", "*no*", "** no ** *no *", "<strong>a <em>b</> c</>", "<button>SHOP-47</> xSHOP-47 SHOP-47x"])

    def test_a_copied_tab_makes_its_own_ticket(self):
        out = self.on_ticket("SHOP-46", """const made = ticketOf("SHOP-57"), firsts = new Map(); answers.ticket = b => { if (b.op === "create" && !firsts.has(b.args.once)) firsts.set(b.args.once, b.args); onGitHub = {...TEXT, title: firsts.get(b.args.once).title, body: firsts.get(b.args.once).body}; return {ok: true, message: "", tickets: [{...made, title: onGitHub.title}]}; };
await $("new").on.click({}); type("newtitle", "First wish"); firsts.set(form.once, {title: "Of the other tab", body: ""}); await save(); out.sent = tickets().map(t => [t[1].title, t[1].once]); out.cur = cur; out.left = Object.keys(session);""")
        self.assertEqual([t for t, _ in out["sent"]], ["First wish", "First wish"])
        self.assertNotEqual(out["sent"][0][1], out["sent"][1][1])
        self.assertEqual((out["cur"], out["left"]), ("board", []))

    # A new ticket was made, and its text could not be read back.
    UNREAD = """const made = {...ticketOf("SHOP-57"), title: "Count"}; answers.ticket = {ok: true, message: "ok", tickets: [made]}; const read = answers.ticket_text; answers.ticket_text = () => ({ok: false, message: "GitHub is slow."});
await $("new").on.click({}); type("newtitle", "Count"); type("newtext", "Mine"); await save(); const once = () => tickets().map(t => t[1].once); out.says = field("editor").textContent; out.kept = field("newtext").value;
"""

    def test_a_made_ticket_that_cannot_be_read_keeps_the_form(self):
        out = self.on_ticket("SHOP-46", self.UNREAD + """out.cur = cur; await save(); out.still = [cur, field("editor").textContent]; out.same = new Set(once()).size; pick("*"); pick(P); typed.clear(); await $("new").on.click({}); out.reload = field("editor").textContent;
answers.ticket_text = read; onGitHub = {...TEXT, title: "Count", body: "Mine"}; await save(); out.end = [cur, new Set(once()).size, tickets().length, Object.keys(session)];""")
        says = "SHOP-57 was made, but its text could not be read to compare. Save again checks it."
        for text in (out["says"], out["still"][1], out["reload"]):
            self.assertIn(says, text)
            self.assertNotIn("not known", text)
        self.assertEqual((out["cur"], out["kept"], out["still"][0], out["same"]), ("new", "Mine", "new", 1))
        self.assertEqual(out["end"], ["board", 1, 3, []])

    def test_a_later_refusal_still_says_that_the_ticket_was_made(self):
        out = self.on_ticket("SHOP-46", self.UNREAD + """answers.ticket = {ok: false, message: "No."}; await save(); out.refused = field("editor").textContent; answers.ticket = () => { throw new Error("gone"); }; await save(); out.lost = field("editor").textContent;""")
        made = "SHOP-57 was made, but its text could not be read to compare."
        self.assertIn(made + " The last Save was refused: No.", out["refused"])
        self.assertIn(made + " The window lost its server, so it is not known", out["lost"])

    def test_a_made_ticket_that_was_taken_back_is_made_anew(self):
        out = self.on_ticket("SHOP-46", self.UNREAD + """const first = form.once, gone = {...made, open: false, stage: "dropped"}; answers.ticket_text = b => ({ok: true, message: "", tickets: [{}], text: {...TEXT, title: "Count", body: "Mine"}});
Object.assign(ticketOf("SHOP-57"), gone); draw(); out.says = field("editor").textContent; answers.ticket = b => b.args.once === first ? {ok: true, message: "SHOP-57 is dropped.", tickets: [gone]} : {ok: true, message: "SHOP-67 is in To decide.", tickets: [{...made, key: "SHOP-67", open: true}]};
await save(); out.once = once(); out.end = [cur, said(), tickets().pop()[1].body, Object.keys(session)];""")
        self.assertIn("SHOP-57 was taken back. Save makes a new ticket.", out["says"])
        first, again, new = out["once"]
        self.assertEqual(first, again)
        self.assertNotEqual(first, new)
        self.assertEqual(out["end"], ["board", "SHOP-67 is in To decide.", "Mine", []])
        out = self.on_ticket("SHOP-46", self.UNREAD + """ticketOf("SHOP-57").open = false; await press("Cancel"); out.said = said();""")
        self.assertEqual(out["said"], "The new ticket was thrown away.")

    def test_a_made_ticket_with_other_words_was_of_another_tab(self):
        out = self.on_ticket("SHOP-46", self.UNREAD + """answers.ticket_text = read; onGitHub = {...TEXT, title: "Count", body: "Of the other tab"}; await save(); out.once = once(); out.body = tickets().pop()[1].body; out.end = [cur, Object.keys(session)];""")
        first, second, third = out["once"]
        self.assertEqual(first, second)
        self.assertNotEqual(second, third)
        self.assertEqual((out["body"], out["end"]), ("Mine", ["board", []]))

    def test_cancel_throws_the_words_of_an_unread_ticket_away_with_undo(self):
        out = self.on_ticket("SHOP-46", self.UNREAD + """const n = tickets().length; await press("Cancel"); await settle(); out.gone = [cur, Object.keys(session), said()]; undo(); await settle(); out.back = [cur, field("newtext").value, field("editor").textContent, tickets().length - n];""")
        self.assertEqual(out["gone"][:2], ["board", []])
        self.assertIn("thrown away", out["gone"][2])
        self.assertIn("SHOP-57", out["gone"][2])
        self.assertEqual(out["back"][:2] + out["back"][3:], ["new", "Mine", 0])
        self.assertIn("could not be read", out["back"][2])

    def test_a_refusal_goes_with_the_draft_that_is_on_github_already(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); type("etext", "Mine"); answers.ticket = {ok: false, message: "No answer."}; await save(); form = null; draw(true); out.before = text();
onGitHub = {...TEXT, body: tickets().pop()[1].body}; ticketOf("SHOP-46").updated = "2999-01-01T00:00:00Z"; await open("SHOP-46"); out.after = text(); out.left = Object.keys(session);""")
        self.assertIn("Not done. No answer.", out["before"])
        self.assertNotIn("No answer.", out["after"])
        self.assertEqual(out["left"], [])

    def test_the_demo_gives_each_ticket_its_own_key(self):
        tickets = demo.Tickets("shop", 0)
        ask = lambda op, **args: tickets(None, {"op": op, "args": args}, 9)[0]
        new = lambda once: ask("create", title="T", type="bug", body="B", once=once)
        new("a"), ask("accept", key="#31"), new("b"), new("c")
        keys = [t["key"] for t in tickets.board["tickets"] if t["key"]]
        self.assertEqual(len(keys), len(set(keys)))

    def test_a_reason_for_the_hold_outlives_a_failure_and_a_reload(self):
        out = self.on_ticket("SHOP-52", """await press("Put on hold\u2026"); type("value", "Dana decides"); answers.ticket = {ok: false, message: "No."}; await field("detail").on.submit({preventDefault() {}}); await settle(); out.says = field("dhold").textContent;
pick("*"); pick(P); typed.clear(); await open("SHOP-52"); await press("Put on hold\u2026"); out.back = field("value").attrs.value || field("value").value; answers.ticket = {ok: true, message: ""}; await field("detail").on.submit({preventDefault() {}}); await settle(); out.sent = tickets().pop(); out.left = Object.keys(session);
await press("Put on hold\u2026"); type("value", "x"); await press("Cancel", field("dhold")); out.cancelled = Object.keys(session);""")
        self.assertIn("Dana decides", out["says"])
        self.assertEqual((out["back"], out["sent"], out["left"], out["cancelled"]), ("Dana decides", ["hold", {"key": "SHOP-52", "reason": "Dana decides"}], [], []))

    def test_only_github_is_called_github(self):
        for key in ("SHOP-46", "SHOP-17", "SHOP-66"):
            out = self.on_ticket(key, """ticketOf(cur.slice(7)).url = "https://github.com.evil.example/x"; draw(true); out.links = links().filter(a => /GitHub/.test(a.textContent)).length; show("board"); out.board = links().filter(a => (a.attrs.href || "").includes("evil")).length;""")
            self.assertEqual(out, {"links": 0, "board": 0}, key)

    def test_a_reached_goal_offers_closing_first(self):
        self.epic("SHOP-40", goal_state="met")
        out = self.on_ticket("SHOP-40", """out.step = field("step").textContent; out.b = buttons(field("step")); out.main = field("closeSHOP-40").attrs.class;""", self.EPIC)
        self.assertIn("Its goal is reached: close it, or go on with what is left", out["step"])
        self.assertEqual((out["b"].count("Close epic…"), out["main"]), (1, "b p"))
        self.assertNotIn("Start", out["b"])

    def test_a_mark_inside_a_code_block_stays_deleted_and_an_indent_stays(self):
        body = "    code first\n\n```\n<!-- notion-dev:note in -->\n```\n\n<!-- notion-dev:note out -->"
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "\\n\\n    code first\\n"); await save(); out.sent = tickets().pop()[1].body;""", body)
        self.assertEqual(out["sent"], "    code first\n\n<!-- notion-dev:note out -->")

    def test_a_save_whose_answer_was_lost_is_noticed(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "Mine"); answers.ticket = b => { onGitHub = {...TEXT, title: "@", body: b.args.body, seen: "seen-2"}; throw new Error("gone"); }; await save(); await settle(); out.closed = !field("editor"); out.left = Object.keys(session); out.said = said(); out.text = text();""")
        self.assertEqual((out["closed"], out["left"], out["said"]), (True, [], "Your text is saved."))
        self.assertNotIn("Not done", out["text"])

    def test_a_number_that_got_a_key_is_followed(self):
        out = self.on_ticket("#31", """const fresh = JSON.parse(JSON.stringify(data)), t = fresh.pages[P].board.tickets.find(t => t.number === 31); t.key = "SHOP-67"; receive(fresh); out.cur = cur;""")
        self.assertEqual(out["cur"], "ticket:SHOP-67")

    def test_words_for_a_ticket_that_is_gone_can_be_copied_or_discarded(self):
        out = self.on_ticket("SHOP-52", """await press("Edit"); typing("etext", "An hour of work"); const fresh = JSON.parse(JSON.stringify(data)), b = fresh.pages[P].board; b.tickets = b.tickets.filter(t => t.key !== "SHOP-52"); b.start_next = b.start_next.filter(e => e.key !== "SHOP-52"); receive(fresh); await settle();
out.text = text(); out.b = buttons(); show("board"); out.board = text(); await press("Look at it", all(pane(), e => e.attrs.class === "nudge").find(e => e.textContent.includes("unsaved text"))); await press("Discard"); let warned = false; listeners.beforeunload({preventDefault() { warned = true; }}); out.end = [cur, warned, Object.keys(session)];""")
        self.assertIn("An hour of work", out["text"])
        self.assertIn("Copy", out["b"])
        self.assertIn("Your unsaved text for SHOP-52", out["board"])
        self.assertEqual(out["end"], ["board", False, []])

    def test_enter_twice_does_not_overwrite_and_undo_does_not_either(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "Mine"); onGitHub = {...TEXT, title: "@", body: "Dana's", seen: "s2"}; answers.ticket = {ok: false, message: "Changed.", text: {...onGitHub, title: ticketOf("SHOP-46").title}}; await save(); out.at = document.activeElement?.dataset.k; out.go = !!field("go");
await press("Cancel"); const back = $("toast").lastElementChild.on.click; await press("Edit"); typing("etext", "Newer"); back(); out.kept = draftOf("SHOP-46").body;""")
        self.assertEqual((out["at"], out["go"], out["kept"]), ("newer", False, "Newer"))

    def test_a_refusal_of_something_else_is_said_beside_the_editor(self):
        out = self.on_ticket("SHOP-57", """hold(); field("acSHOP-57").on.click(); await settle(); await open("SHOP-46"); await press("Edit"); await answer({ok: false, message: "No."}); out.other = said();
await open("SHOP-57"); await press("Edit"); out.same = field("editor").textContent;""")
        self.assertEqual(out["other"], "No.")
        self.assertIn("Not done. No.", out["same"])
        self.assertNotIn("Not saved", out["same"])

    def test_the_order_when_a_ticket_joins_meanwhile(self):
        out = self.on_ticket("SHOP-40", """hold(); field("dnSHOP-46").on.click(); await tick(); const fresh = JSON.parse(JSON.stringify(data)), b = fresh.pages[P].board; b.tickets.find(t => t.key === "SHOP-52").epic = "SHOP-40"; b.epics.find(e => e.key === "SHOP-40").order.push("SHOP-52"); receive(fresh);
field("dnSHOP-46").on.click(); await tick(); while (gates.length) { await answer({ok: true, message: ""}); await settle(); } out.sent = tickets().map(t => [t[1].key, t[1].before]); out.text = text();""", self.EPIC)
        self.assertEqual(out["sent"], [["SHOP-47", "SHOP-46"], ["SHOP-45", "SHOP-46"]])
        self.assertNotIn("was not saved", out["text"])

    def test_a_text_too_long_to_compare_is_shown_without_marks(self):
        out = self.on_ticket("SHOP-46", """await press("Edit"); typing("etext", "Mine"); onGitHub = {...TEXT, title: "@", body: "line\\n".repeat(1600) + "End", seen: "s2"}; textOf("SHOP-46").stale = true; textOf("SHOP-46"); await settle(); out.says = field("newer").textContent.slice(0, 400);""", "old\n" * 1600)
        self.assertIn("changed while you were writing", out["says"])
        self.assertNotIn("with what changed", out["says"])

    def test_begun_work_without_a_session_says_where_and_offers_what_helps(self):
        rows = {t["key"]: t for t in self.page["board"]["tickets"]}
        rows["SHOP-13"].update(sessions=[], claim={"mine": True, "machine": "laptop", "at": "2026-12-31T10:00:00Z"})
        rows["SHOP-17"].update(sessions=[], claim={"mine": False, "machine": "office-pc", "at": "2026-12-31T10:00:00Z"})
        out = self.on_ticket("SHOP-13", """await press("Start again"); out.ask = asked().textContent; await press("Go on with SHOP-13"); out.sent = last("start"); await open("SHOP-17"); out.other = field("step").textContent; out.links = links().filter(a => a.textContent === "Open on GitHub").length;
show("board"); out.rows = [buttons(row("SHOP-13")), links(row("SHOP-17")).map(a => a.textContent)];""")
        self.assertIn("goes on with the work", out["ask"])
        self.assertEqual((out["sent"]["kind"], out["sent"]["target"]), ("start", "SHOP-13"))
        self.assertIn("office-pc", out["other"])
        self.assertEqual(out["links"], 1)
        self.assertIn("Start again", out["rows"][0])
        self.assertIn("Open on GitHub", out["rows"][1])

    def test_keys_open_the_form_and_every_control_has_a_key_and_a_reason(self):
        out = self.on_ticket("SHOP-46", """const controls = () => all(pane(), e => ["a", "button", "input", "select", "textarea", "summary"].includes(e.tag)), bad = new Set();
const read = where => { const keys = controls().map(e => e.dataset.k || "none " + e.textContent); keys.forEach((k, i) => { if (k.startsWith("none") || keys.indexOf(k) !== i) bad.add(where + " " + k); });
  for (const e of controls()) if (e.tag === "button" && !["t", "ref"].includes(e.attrs.class) && !e.attrs["data-tip"] && !/^(Cancel|Start SHOP|Finish SHOP)/.test(e.textContent)) bad.add("no tip " + where + " " + e.textContent); };
for (const t of board().tickets) { await open(nameOf(t)); read(nameOf(t)); for (const k of ["dtype", "depic", "dwaits", "dhold", "dstage"]) if (field(k)) { const b = all(field(k), e => e.tag === "button" && /Change|Add|hold…/.test(e.textContent))[0]; if (b) { await b.on.click({}); read(nameOf(t) + k); form = null; draw(true); } }
  if (has("Edit")) { await field("edit" + nameOf(t)).on.click({}); read("editor " + nameOf(t)); } if (has("Close epic\u2026")) { form = null; draw(true); await press("Close epic\u2026"); read("close"); } }
out.bad = [...bad]; $("new").click = () => $("new").on.click({}); form = null; show("board"); listeners["doc-keydown"]({key: "t", target: {}, preventDefault() {}}); out.cur = cur; read("new"); out.bad.push(...bad);""")
        self.assertEqual(out["bad"], [])
        self.assertEqual(out["cur"], "new")


if __name__ == "__main__":
    unittest.main()
