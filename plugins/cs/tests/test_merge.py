import json
import os
from unittest import mock

from cs_tool import hook, merge, store
from tests.base import HomeCase
from tests.test_hook import prompt


class MergeCase(HomeCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "claude")})
        env.start()
        self.addCleanup(env.stop)
        for sid in ("a", "b", "c"):
            store.update(sid, lambda _: dict(store.new_record(sid), topic=sid.title(), updated=5.0))

    def state(self, *ids):
        return [store.load(i)["state"] for i in ids]


class CloseTest(MergeCase):
    def test_close_into_stores_carry_then_closes(self):
        merge.close(["a", "b"], "c", {"a": ["One.", "Two."], "b": []})
        self.assertEqual(store.load("c")["carry"], [{"from": "a", "title": "A", "facts": ["One.", "Two."]}])
        self.assertEqual(self.state("a", "b", "c"), ["done", "done", "open"])
        self.assertEqual(store.load("c")["updated"], 5.0)

    def test_a_missing_or_closed_target_closes_nothing(self):
        store.change("b", state="done")
        note = store.add_note("x")["id"]
        for ids, into in ((["a"], "ghost"), (["a"], "b"), (["a"], "a"), (["a"], note), (["a", "ghost"], None)):
            with self.assertRaises(ValueError):
                merge.close(ids, into, {"a": ["One."]})
            self.assertEqual(self.state("a"), ["open"], (ids, into))
        self.assertEqual(store.load("a")["carry"], [])

    def test_close_without_target(self):
        merge.close(["a", "b"])
        self.assertEqual(self.state("a", "b"), ["done", "done"])

    def test_a_target_that_closes_meanwhile_loses_no_details(self):
        real = store.update

        def racing(sid, fn):
            if sid == "c":
                real("c", lambda r: dict(r, state="done"))
            return real(sid, fn)
        with mock.patch.object(store, "update", racing), self.assertRaises(ValueError):
            merge.close(["a"], "c", {"a": ["One."]})
        self.assertEqual(self.state("a"), ["open"])

    def test_reopen_removes_undelivered_carry(self):
        merge.close(["a", "b"], "c", {"a": ["One."], "b": ["Two."]})
        merge.reopen(["a"])
        self.assertEqual([c["from"] for c in store.load("c")["carry"]], ["b"])
        self.assertEqual(self.state("a", "b"), ["open", "done"])

    def test_details_not_delivered_yet_move_on(self):
        merge.close(["a"], "b", {"a": ["One."]})
        merge.close(["b"], "c", {"b": ["Two."]})
        self.assertEqual([(c["title"], c["facts"]) for c in store.load("c")["carry"]], [("A", ["One."]), ("B", ["Two."])])
        merge.reopen(["b"])
        self.assertEqual((store.load("c")["carry"], [c["title"] for c in store.load("b")["carry"]]), ([], ["A"]))
        merge.close(["b"], "c", {"b": []})
        merge.reopen(["a"])
        self.assertEqual(store.load("c")["carry"], [])

    def test_closing_again_after_undo_carries_once(self):
        for _ in range(2):
            merge.close(["a"], "c", {"a": ["One."]})
            store.change("a", state="open")
        self.assertEqual(len(store.load("c")["carry"]), 1)

    def test_old_record_without_carry_loads(self):
        path = store.home() / "sessions" / "a.json"
        old = json.loads(path.read_text(encoding="utf-8"))
        old.pop("carry", None)
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(store.load("a")["carry"], [])


class DeliveryTest(MergeCase):
    def test_the_next_prompt_gets_the_details_once(self):
        merge.close(["a"], "c", {"a": ["Provider B needs a contract – 5 days."]})
        self.assertEqual(json.loads(hook.handle(prompt("/done", "b"), {}))["decision"], "block")
        hook.handle(prompt("/cs:report it broke", "c"), {})
        out = json.loads(hook.handle(prompt("go on", "c"), {}))["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        self.assertIn('"A"', out["additionalContext"])
        self.assertIn("Provider B needs a contract – 5 days.", out["additionalContext"])
        rec = store.load("c")
        self.assertEqual((rec["carry"], rec["turns"][-1]["text"]), ([], "go on"))
        self.assertEqual(hook.handle(prompt("more", "c"), {}), "")
        merge.reopen(["a"])
        self.assertEqual(self.state("a"), ["open"])

    def test_done_does_not_consume_them(self):
        merge.close(["a"], "c", {"a": ["One."]})
        hook.handle(prompt("/done", "c"), {})
        self.assertEqual(len(store.load("c")["carry"]), 1)


class TranscriptTest(MergeCase):
    def write(self, sid, rows):
        folder = self.tmp / "claude" / "projects" / "-x"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (sid + ".jsonl")).write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")

    def row(self, role, text, **extra):
        return dict({"type": role, "entrypoint": "cli", "message": {"content": text}}, **extra)

    def test_transcript_is_the_newest_60000_characters_of_what_was_said(self):
        self.write("a", [self.row("user", "FIRST " + "x" * 50000), self.row("assistant", [{"type": "text", "text": "y" * 20000},
                                                                                       {"type": "tool_use", "input": "hidden"}]),
                         self.row("user", "aside", isSidechain=True), self.row("user", "שלום LAST")])
        text = merge.transcript("a")
        self.assertEqual(len(text), 60000)
        self.assertTrue(text.endswith("שלום LAST"))
        for absent in ("FIRST", "hidden", "aside"):
            self.assertNotIn(absent, text)

    def test_without_a_transcript_the_record_speaks(self):
        store.change("a", later=["Call Dana"], context="Chose B.", refs=["SHOP-1"])
        self.assertEqual(merge.transcript("a"), "")
        text = merge.source_text(store.load("a"))
        for part in ("Call Dana", "Chose B.", "SHOP-1"):
            self.assertIn(part, text)

    def test_a_note_is_its_text(self):
        note = store.add_note("Remember the contract")
        self.assertEqual(merge.source_text(note), "Remember the contract")
