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

    def test_wrong_shape_records_are_reported_not_fatal(self):
        store.update("good", lambda r: store.new_record("good"))
        d = store.home() / "sessions"
        for name, text in (("m1", '{"id":"m1","updated":"yesterday"}'), ("m2", '{"id":"m2","turns":null}'),
                           ("m3", '{"id":"m3","state":5}')):
            (d / (name + ".json")).write_text(text, encoding="utf-8")
        (d / "old.json").write_text('{"id":"old"}', encoding="utf-8")
        good, damaged = store.all_records()
        self.assertEqual(sorted(r["id"] for r in good), ["good", "old"])
        self.assertEqual([p.stem for p in damaged], ["m1", "m2", "m3"])
        self.assertEqual(store.load("old")["state"], "open")

    def test_two_threads_write_one_file(self):
        failed = []

        def write(n):
            try:
                for _ in range(60):
                    store.write_json(self.tmp / "one.json", {"n": n})
            except OSError as e:
                failed.append(e)
        threads = [threading.Thread(target=write, args=(n,)) for n in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failed, [])
