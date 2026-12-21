import threading

from cs_tool import store
from tests.base import HomeCase


class StoreTest(HomeCase):
    def test_parallel_updates_lose_nothing(self):
        def add(i):
            def fn(rec):
                rec = rec or store.new_record("abc")
                store.add_turn(rec, "user", "t%d" % i)
                return rec
            store.update("abc", fn)

        threads = [threading.Thread(target=add, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        rec = store.load("abc")
        self.assertEqual(len(rec["turns"]), 20)
        self.assertEqual(sorted(t["seq"] for t in rec["turns"]), list(range(1, 21)))

    def test_damaged_record_is_reported(self):
        store.update("good", lambda r: store.new_record("good"))
        bad = store.home() / "sessions" / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        good, damaged = store.all_records()
        self.assertEqual([r["id"] for r in good], ["good"])
        self.assertEqual(damaged, [bad])

    def test_update_returning_none_writes_nothing(self):
        store.update("x", lambda r: None)
        self.assertIsNone(store.load("x"))
