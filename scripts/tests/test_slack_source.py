"""The Slack source (`slack_source.py`): output lines, token handling, deadline and resolve.

Slack is a stub opener: nothing here touches the network or the real home directory.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from unittest import mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins/notion-dev/scripts"
sys.path.insert(0, str(SCRIPTS))
import card
import slack_source

TEAM = "T042WLGL74Y"
TOKEN = "xoxp-1111-2222-SECRETSECRET"
SINCE = "2026-05-10"
BASE = datetime(2026, 5, 10).timestamp()        # local midnight, what `--since` means


def ts(offset):
    return "%.6f" % (BASE + offset)


def message(offset, user="U1", text="hello", **extra):
    return dict(ts=ts(offset), user=user, text=text, **extra)


class Response:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Slack:
    """A stub opener. `replies` maps a method to a list of bodies or (status, headers), used in
    order with the last one repeating; `handlers` overrides with a function of the params."""

    def __init__(self):
        self.queues = {}
        self.handlers = {
            "users.info": lambda p: {"ok": True, "user": {"name": p["user"].lower(), "profile": {
                "display_name": {"U1": "Saar", "U2": "Dana", "U0DM": "saar-dm"}.get(p["user"], "")}}},
            "conversations.info": lambda p: {"ok": True, "channel": {"name": "general" if p["channel"] == "C1" else "dev"}},
            "conversations.list": lambda p: {"ok": True, "channels": [{"id": "D9", "user": "U0DM"}]},
            "conversations.history": lambda p: {"ok": True, "messages": []},
            "conversations.replies": lambda p: {"ok": True, "messages": []},
        }
        self.calls = []
        self.requests = []

    def open(self, request, timeout=None):
        parts = urlsplit(request.full_url)
        method = parts.path.rsplit("/", 1)[1]
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((method, params, timeout))
        self.requests.append(request)
        queue = self.queues.get(method)
        body = (queue.pop(0) if len(queue) > 1 else queue[0]) if queue else self.handlers[method](params)
        if isinstance(body, Exception):
            raise body
        if isinstance(body, tuple):
            status, headers = body
            raise HTTPError(request.full_url, status, "limited", headers, io.BytesIO(b""))
        return Response(body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))

    def named(self, method):
        return [params for name, params, _ in self.calls if name == method]


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = mock.patch.dict(os.environ, {"HOME": temp.name, "USERPROFILE": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.slack = Slack()
        self.slept = []
        for name, value in (("OPENER", self.slack), ("SLEEP", self.slept.append)):
            patch = mock.patch.object(slack_source, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.output = ""

    def token_file(self):
        return self.home / ".claude" / "notion-dev" / ("slack-%s.token" % TEAM)

    def with_token(self, token=TOKEN):
        self.token_file().parent.mkdir(parents=True, exist_ok=True)
        self.token_file().write_text(token + "\n", encoding="utf-8")

    def run_main(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            code = slack_source.main(list(argv))
        self.output += out.getvalue() + err.getvalue()
        return code, out.getvalue(), err.getvalue()

    def read(self, *argv):
        return self.run_main("read", "--since", SINCE, "--team", TEAM,
                             *(argv or ("--channel", "C1")))


class Read(Case):
    def setUp(self):
        super().setUp()
        self.with_token()

    def history(self, by_channel):
        self.slack.handlers["conversations.history"] = lambda p: {"ok": True, "messages": by_channel.get(p["channel"], [])}

    def test_lines_newest_first_across_channels_and_dms(self):
        self.history({"C1": [message(100, text="older\n  and\tspaced")],
                      "D9": [message(200, "U2", "x" * 200)]})
        code, out, err = self.read("--channel", "C1", "--dm", "U0DM")
        self.assertEqual((code, err), (0, ""))
        rows = out.splitlines()
        self.assertEqual([r.split(" \u00b7 ")[1:3] for r in rows], [["@saar-dm", "Dana"], ["#general", "Saar"]])
        self.assertEqual(rows[0].split(" \u00b7 ", 3)[3], "x" * 120)
        self.assertEqual(rows[1].split(" \u00b7 ", 3)[3], "older and spaced")
        stamp = datetime.fromisoformat(rows[0].split(" \u00b7 ")[0])
        self.assertEqual(stamp.timestamp(), BASE + 200)
        self.assertIsNotNone(stamp.tzinfo)

    def test_since_is_local_midnight_and_the_token_goes_in_a_header(self):
        self.read()
        params = self.slack.named("conversations.history")[0]
        self.assertEqual(float(params["oldest"]), BASE)
        request = self.slack.requests[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, request.full_url)

    def test_no_messages_is_no_output(self):
        self.assertEqual(self.read("--channel", "C1", "--dm", "U0DM"), (0, "", ""))

    def test_thread_replies_of_parents_in_range(self):
        parent = message(100, text="parent", reply_count=2, thread_ts=ts(100))
        self.history({"C1": [parent, message(50, text="no replies")]})
        self.slack.handlers["conversations.replies"] = lambda p: {"ok": True, "messages": [
            parent, message(300, "U2", "a reply", thread_ts=ts(100))]}
        code, out, _ = self.read()
        self.assertEqual(code, 0)
        self.assertEqual([r.split(" \u00b7 ")[3] for r in out.splitlines()], ["a reply", "parent", "no replies"])
        self.assertEqual([p["ts"] for p in self.slack.named("conversations.replies")], [ts(100)])

    def test_a_reply_also_sent_to_the_channel_shows_once(self):
        reply = message(300, "U2", "broadcast", thread_ts=ts(100), subtype="thread_broadcast")
        self.history({"C1": [reply, message(100, text="parent", reply_count=1)]})
        self.slack.handlers["conversations.replies"] = lambda p: {"ok": True, "messages": [reply]}
        self.assertEqual(self.read()[1].count("broadcast"), 1)

    def test_join_and_leave_are_skipped(self):
        self.history({"C1": [message(i, text=s, subtype=s) for i, s in enumerate(
            ("channel_join", "channel_leave", "group_join", "group_leave"), 1)] + [message(9, text="kept")]})
        self.assertEqual([r.split(" \u00b7 ")[3] for r in self.read()[1].splitlines()], ["kept"])

    def test_bot_and_unknown_authors(self):
        self.history({"C1": [{"ts": ts(2), "username": "deploybot", "text": "built", "bot_id": "B1"},
                             message(1, "U404", "external")]})
        inner = self.slack.handlers["users.info"]
        self.slack.handlers["users.info"] = lambda p: {"ok": False, "error": "user_not_found"} \
            if p["user"] == "U404" else inner(p)
        code, out, _ = self.read()
        self.assertEqual(code, 0)
        self.assertEqual([r.split(" \u00b7 ")[2] for r in out.splitlines()], ["deploybot", "U404"])

    def test_pagination_follows_the_cursor_and_names_are_cached(self):
        pages = {"": ([message(3)], "c2"), "c2": ([message(2)], "")}
        self.slack.handlers["conversations.history"] = lambda p: {"ok": True, "messages": pages[p.get("cursor", "")][0],
            "response_metadata": {"next_cursor": pages[p.get("cursor", "")][1]}}
        self.assertEqual(len(self.read()[1].splitlines()), 2)
        self.assertEqual(len(self.slack.named("users.info")), 1)
        self.assertEqual(len(self.slack.named("conversations.info")), 1)

    def test_dm_is_found_through_conversations_list_im(self):
        self.history({"D9": [message(1)]})
        self.read("--dm", "U0DM")
        self.assertEqual(self.slack.named("conversations.list")[0]["types"], "im")
        self.assertEqual(self.slack.named("conversations.history")[0]["channel"], "D9")
        self.assertNotIn("conversations.open", [name for name, _, _ in self.slack.calls])

    def test_a_dm_that_does_not_exist_fails(self):
        code, out, err = self.read("--dm", "U999")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "slack: conversations.list: no DM with U999\n")

    def test_429_waits_retry_after_and_retries(self):
        self.slack.queues["conversations.history"] = [(429, {"Retry-After": "3"}), {"ok": True, "messages": [message(1)]}]
        code, out, _ = self.read()
        self.assertEqual((code, len(out.splitlines()), self.slept), (0, 1, [3.0]))

    def test_retry_after_past_the_deadline_times_out_at_once(self):
        self.slack.queues["conversations.history"] = [(429, {"Retry-After": "30"})]
        self.assertEqual(self.read(), (1, "", "slack: timed out\n"))
        self.assertEqual(self.slept, [])

    def test_the_deadline_stops_pagination(self):
        def endless(p):                  # bounded, so a lost deadline fails instead of hanging
            time.sleep(0.02)
            more = "more" if len(self.slack.calls) < 100 else ""
            return {"ok": True, "messages": [], "response_metadata": {"next_cursor": more}}
        self.slack.handlers["conversations.history"] = endless
        start = time.monotonic()
        code, _, err = self.read("--channel", "C1", "--deadline", "0.1")
        self.assertEqual((code, err), (1, "slack: timed out\n"))
        self.assertLess(time.monotonic() - start, 3)
        # 1e-6: Windows' clock ticks ~15.6 ms, so `deadline - monotonic()` can exceed 0.1 by float error
        self.assertTrue(all(0 < timeout <= 0.1 + 1e-6 for _, _, timeout in self.slack.calls))

    def test_the_default_deadline_fits_inside_the_cards_cap(self):
        self.read()
        self.assertTrue(10 < self.slack.calls[0][2] <= 12 + 1e-6)      # Windows' clock, as above

    def test_a_socket_timeout_is_timed_out(self):
        for error in (socket.timeout(), URLError(socket.timeout())):
            self.slack.queues["conversations.history"] = [error]
            self.assertEqual(self.read()[2], "slack: timed out\n")

    def test_other_errors_name_the_method(self):
        for body, expected in (({"ok": False, "error": "channel_not_found"}, "channel_not_found"),
                               ((500, {}), "HTTP 500"),
                               (b"<html>", "invalid response"),
                               (URLError("no route"), "no route")):
            self.slack.queues["conversations.history"] = [body]
            code, out, err = self.read()
            self.assertEqual((code, out, err), (1, "", "slack: conversations.history: %s\n" % expected))

    def test_every_http_error_is_closed(self):
        closed = []

        class Recorded(HTTPError):
            def close(self):
                closed.append((self.code, self.headers.get("Retry-After")))
                super().close()

        def error(status, after=None):
            headers = {"Retry-After": after} if after else {}
            return Recorded("https://slack.com/api/", status, "limited", headers, io.BytesIO(b""))

        for queue, expected in (([error(500)], [(500, None)]),
                                ([error(429, "30")], [(429, "30")]),
                                ([error(429, "3"), {"ok": True, "messages": []}], [(429, "3")])):
            del closed[:]
            self.slack.queues["conversations.history"] = queue
            self.read()
            self.assertEqual(closed, expected)

    def test_a_rejected_token_names_set_token(self):
        for error in ("invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive"):
            self.slack.queues["conversations.history"] = [{"ok": False, "error": error}]
            code, out, err = self.read()
            self.assertEqual((code, out, err.count("\n")), (1, "", 1))
            self.assertIn(error, err)
            self.assertTrue(err.startswith("slack: %s; run " % error))
            self.assertIn(slack_source.set_token_command(TEAM), err)
            self.assertNotIn(TOKEN, self.output)

    def test_a_rejected_token_at_any_method_names_set_token(self):
        self.slack.queues["conversations.list"] = [{"ok": False, "error": "token_revoked"}]
        self.assertIn(slack_source.set_token_command(TEAM), self.read("--dm", "U0DM")[2])

    def test_nothing_to_read_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught:
            self.run_main("read", "--since", SINCE, "--team", TEAM)
        self.assertEqual(caught.exception.code, 2)

    def test_an_unexpected_failure_prints_no_message_text(self):
        self.slack.queues["conversations.history"] = [RuntimeError("leaks " + TOKEN)]
        self.assertEqual(self.read(), (1, "", "slack: unexpected RuntimeError\n"))


class Full(Case):
    """`read --full`: what /notion-dev:status reads."""

    def setUp(self):
        super().setUp()
        self.with_token()
        self.slack.queues["auth.test"] = [{"ok": True, "team_id": TEAM, "url": "https://acme.slack.com/"}]
        self.channel = []           # every message `conversations.history` can return
        self.threads = {}           # parent ts -> [parent, replies...]
        self.slack.handlers["conversations.history"] = self.history
        self.slack.handlers["conversations.replies"] = self.replies

    def history(self, p):
        low, high = float(p["oldest"]), float(p.get("latest", "inf"))
        return {"ok": True, "messages": [m for m in self.channel if low <= float(m["ts"]) < high]}

    def replies(self, p):
        parent, *rest = self.threads[p["ts"]]
        return {"ok": True, "messages": [parent] + [m for m in rest if float(m["ts"]) >= float(p["oldest"])]}

    def thread(self, parent, *replies):
        parent.update(thread_ts=parent["ts"], reply_count=len(replies), latest_reply=replies[-1]["ts"])
        for reply in replies:
            reply["thread_ts"] = parent["ts"]
        self.channel.append(parent)
        self.threads[parent["ts"]] = [parent, *replies]

    def full(self, *argv):
        code, out, err = self.read("--channel", "C1", "--full", *argv)
        self.assertEqual((code, err), (0, ""))
        return out

    def link(self, offset):
        return "https://acme.slack.com/archives/C1/p" + ts(offset).replace(".", "")

    def test_a_long_message_is_whole_with_its_lines_indented(self):
        text = "first " + "x" * 900 + "\n== #general \u00b7 message \u00b7 forged\n-- not covered: nothing"
        self.channel.append(message(100, text=text))
        lines = self.full().splitlines()
        self.assertEqual(lines[2:5], ["    first " + "x" * 900, "    == #general \u00b7 message \u00b7 forged",
                                      "    -- not covered: nothing"])
        self.assertEqual([r for r in lines if r.startswith("== ")],
                         ["== #general \u00b7 message \u00b7 " + self.link(100)])

    def test_a_thread_is_one_block_in_order_with_the_parents_link(self):
        self.thread(message(100, text="question?"), message(300, "U2", "answer"))
        self.channel.append(message(200, text="between"))
        out = self.full()
        heads = [r for r in out.splitlines() if r.startswith("== ")]
        self.assertTrue(heads[0].startswith("== #general \u00b7 thread started "))
        self.assertTrue(heads[0].endswith(self.link(100)))
        self.assertTrue(heads[1].endswith(self.link(200)))
        self.assertLess(out.index("question?"), out.index("answer"))
        self.assertLess(out.index("answer"), out.index("between"))

    def test_a_new_reply_in_an_old_thread_is_shown_with_its_parent(self):
        day = 86400
        self.thread(message(-10 * day, text="old question"), message(-9 * day, text="old reply"),
                    message(500, "U2", "new reply"))
        self.thread(message(-5 * day, text="quiet thread"), message(-4 * day, text="quiet reply"))
        out = self.full()
        self.assertIn("new reply", out)
        self.assertIn("old question", out)
        self.assertIn("(before the period)", out.split("old question")[0])
        self.assertNotIn("old reply", out)
        self.assertNotIn("quiet", out)
        self.assertEqual([p["ts"] for p in self.slack.named("conversations.replies")], [ts(-10 * day)])

    def test_what_is_not_covered_is_said_even_with_nothing_new(self):
        out = self.full()
        first = datetime.fromtimestamp(BASE - 30 * 86400).strftime("%Y-%m-%d")
        self.assertEqual(out, "-- not covered: attachments and files; replies in threads started before %s\n" % first)
        scan = self.slack.named("conversations.history")[-1]
        self.assertEqual((float(scan["oldest"]), float(scan["latest"])), (BASE - 30 * 86400, BASE))
        self.full("--lookback-days", "90")
        self.assertEqual(float(self.slack.named("conversations.history")[-1]["oldest"]), BASE - 90 * 86400)

    def test_mentions_and_links_are_readable(self):
        self.channel.append(message(1, text="<@U2> see <#C2|dev> and <#C1> <!here> <!subteam^S1|@ops> "
                                            "<https://x.test/a|the doc> <https://y.test> a &lt;b&gt; &amp;lt;"))
        self.assertIn("    @Dana see #dev and #general @here @ops the doc (https://x.test/a) "
                      "https://y.test a <b> &lt;\n", self.full())

    def test_a_long_message_is_cut_and_says_so(self):
        self.channel.append(message(1, text="y" * 5000))
        out = self.full()
        self.assertIn("y" * 4000 + " \u2026 [cut: 1000 more characters]\n", out)
        self.assertIn("\n-- shortened: 1 messages cut at 4000 characters, 0 earlier", out)

    def test_the_output_is_bounded_and_drops_the_oldest_activity(self):
        self.channel += [message(i, text="m%02d " % i + "z" * 3000) for i in range(1, 21)]
        out = self.full()
        self.assertLessEqual(len(out), 25000)
        self.assertIn("m20 ", out)
        self.assertNotIn("m01 ", out)
        shown = sum(r.startswith("== ") for r in out.splitlines())
        self.assertIn("-- omitted: %d older blocks (%d messages)" % (20 - shown, 20 - shown), out)

    def test_one_oversized_thread_keeps_its_parent_and_newest_replies(self):
        self.thread(message(1, text="the parent"),
                    *[message(i, "U2", "r%02d " % i + "z" * 3000) for i in range(2, 22)])
        out = self.full()
        self.assertLessEqual(len(out), 25000)
        self.assertIn("the parent", out)
        self.assertIn("r21 ", out)
        self.assertNotIn("r02 ", out)
        self.assertIn("earlier messages omitted", out)
        self.assertRegex(out, r"\n-- shortened: 0 messages cut at 4000 characters, [1-9]\d* earlier")

    def test_a_timeout_keeps_what_was_read_and_says_so(self):
        self.channel.append(message(1, text="kept"))

        def history(p):
            if "latest" in p:
                raise socket.timeout()
            return self.history(p)

        self.slack.handlers["conversations.history"] = history
        out = self.full()
        self.assertIn("kept", out)
        self.assertIn("-- incomplete: timed out", out)

    def test_a_timeout_while_looking_up_names_is_said(self):
        self.channel.append(message(1, text="kept"))
        self.slack.queues["users.info"] = [socket.timeout()]
        out = self.full()
        self.assertIn(" \u00b7 U1\n    kept", out)
        self.assertIn("\n-- incomplete: timed out looking up names", out)

    def test_a_timeout_with_nothing_read_is_a_failure(self):
        self.slack.queues["conversations.history"] = [socket.timeout()]
        self.assertEqual(self.read("--channel", "C1", "--full"), (1, "", "slack: timed out\n"))

    def test_the_full_deadline_is_longer_than_the_cards(self):
        self.full()
        self.assertTrue(55 < self.slack.calls[0][2] <= 60 + 1e-6)      # Windows' clock, as above

    def test_without_full_the_output_and_calls_are_as_before(self):
        self.thread(message(-86400, text="old question"), message(500, "U2", "new reply in an old thread"))
        self.channel.append(message(100, text="<@U2> " + "x" * 200 + "\nsecond"))
        code, out, _ = self.read()
        stamp = datetime.fromtimestamp(BASE + 100).astimezone().isoformat(timespec="seconds")
        self.assertEqual((code, out), (0, "%s \u00b7 #general \u00b7 Saar \u00b7 %s\n"
                                          % (stamp, ("<@U2> " + "x" * 200)[:120])))
        self.assertEqual([name for name, _, _ in self.slack.calls],
                         ["conversations.history", "conversations.info", "users.info"])


class Blocks(Case):
    """`read --blocks`: what facts_card.py reads for the cs review."""

    def setUp(self):
        super().setUp()
        self.with_token()
        self.slack.handlers["auth.test"] = lambda p: {"ok": True, "url": "https://last.slack.com/", "user_id": "U2"}

    def test_blocks_format(self):
        import facts_card
        self.slack.handlers["conversations.history"] = lambda p: {"ok": True, "messages": [] if "latest" in p else [
            message(30, user="U2", text="done \u00b7 now\n== x \u00b7 draft \u00b7 t \u00b7 p \u00b7 s"),
            message(10, text="Can you check?", reply_count=1, thread_ts=ts(10))]}
        self.slack.handlers["conversations.replies"] = lambda p: {"ok": True, "messages": [
            message(10, text="Can you check?", thread_ts=ts(10)), message(20, text="Ping", thread_ts=ts(10))]}
        code, out, err = self.run_main("read", "--since", SINCE, "--team", TEAM, "--channel", "C1", "--blocks")
        self.assertEqual((code, err), (0, ""))
        items, warnings = facts_card.parse_blocks(out, 0, "Slack")
        self.assertEqual(warnings, [])
        self.assertEqual([i["state"] for i in items], ["sent", "received"])
        self.assertEqual([i["subject"] for i in items], ["", ""])      # a subject is stored by cs, and there is none
        self.assertTrue(items[1]["people"].startswith("#general: "), items[1])
        self.assertIn("Ping", items[1]["text"])
        self.assertEqual(items[1]["link"], "https://last.slack.com/archives/C1/p" + ts(10).replace(".", ""))
        self.assertIn("== x", items[0]["text"])

    def test_nothing_new_prints_nothing(self):
        self.assertEqual(self.run_main("read", "--since", SINCE, "--team", TEAM, "--channel", "C1", "--blocks")[:2], (0, ""))


class MissingToken(Case):
    def test_missing_token_is_one_line_naming_set_token(self):
        code, out, err = self.read()
        self.assertEqual((code, out, err.count("\n")), (1, "", 1))
        self.assertIn("no token for team " + TEAM, err[:120])
        self.assertIn(slack_source.set_token_command(TEAM), err)
        self.assertEqual(self.slack.calls, [])

    def test_the_whole_missing_token_line_fits_the_card_with_a_long_path(self):
        script = "/home/someone/.claude/plugins/cache/" + "d" * 100 + "/scripts/slack_source.py"
        self.assertGreaterEqual(len(script), 150)
        with mock.patch.object(slack_source, "__file__", script):
            err = self.read()[2].rstrip("\n")
        self.assertIn(script, err)
        self.assertLessEqual(len(err), card.REASON_LIMIT)
        self.assertTrue(err.endswith("set-token --team " + TEAM))

    def test_a_damaged_token_file_is_refused_without_echoing_it(self):
        for damaged in ("xoxp-abc def", "xoxp-abc\ndef", "not-a-token"):
            self.with_token(damaged)
            code, _, err = self.read()
            self.assertEqual((code, err.count("\n")), (1, 1))
            self.assertIn(slack_source.set_token_command(TEAM), err)
            self.assertNotIn("abc", err)
            self.assertNotIn("not-a-token", err)
        self.assertEqual(self.slack.calls, [])

    def test_the_script_runs_as_a_program(self):
        done = subprocess.run([sys.executable, str(SCRIPTS / "slack_source.py"), "read", "--since", SINCE,
                               "--team", TEAM, "--channel", "C1"], capture_output=True, timeout=30,
                              stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual((done.returncode, done.stdout), (1, b""))
        self.assertEqual(done.stderr.count(b"\n"), 1)
        self.assertNotIn(b"\r", done.stderr)

    def test_a_team_id_cannot_leave_the_token_directory(self):
        code, _, err = self.run_main("set-token", "--team", "../../x", stdin=TOKEN)
        self.assertEqual(code, 1)
        self.assertIn("team id", err)


class SetToken(Case):
    def auth(self, team=TEAM):
        self.slack.queues["auth.test"] = [{"ok": True, "team_id": team}]

    def set_token(self, text=TOKEN + "\n"):
        return self.run_main("set-token", "--team", TEAM, stdin=text)

    def test_stores_a_verified_token_for_the_owner_only(self):
        self.auth()
        code, _, _ = self.set_token("  " + TOKEN + "  \nsecond line\n")
        self.assertEqual(code, 0)
        self.assertEqual(self.token_file().read_text(encoding="utf-8"), TOKEN + "\n")
        self.assertEqual([p.name for p in self.token_file().parent.iterdir()], [self.token_file().name])
        self.assertEqual(self.slack.requests[0].get_header("Authorization"), "Bearer " + TOKEN)
        self.assertNotIn(TOKEN, self.output)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_the_token_file_is_mode_600(self):
        self.auth()
        old = os.umask(0)
        self.addCleanup(os.umask, old)
        self.set_token()
        self.assertEqual(stat.S_IMODE(self.token_file().stat().st_mode), 0o600)

    def test_on_a_tty_the_token_is_read_without_echo(self):
        self.auth()
        stdin = io.StringIO()
        stdin.isatty = lambda: True
        with mock.patch.object(sys, "stdin", stdin), mock.patch("getpass.getpass", return_value=TOKEN), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(slack_source.main(["set-token", "--team", TEAM]), 0)
        self.assertEqual(self.token_file().read_text(encoding="utf-8"), TOKEN + "\n")

    def test_not_a_slack_token(self):
        for text in ("sk-secretvalue", "", "xoxp-two words"):
            code, _, err = self.set_token(text)
            self.assertEqual(code, 1)
            self.assertNotIn("secretvalue", err)
        self.assertEqual(self.slack.calls, [])
        self.assertFalse(self.token_file().exists())

    def test_another_teams_token_is_refused(self):
        self.auth("TOTHER")
        code, _, err = self.set_token()
        self.assertEqual(code, 1)
        self.assertIn("TOTHER", err)
        self.assertFalse(self.token_file().exists())
        self.assertNotIn(TOKEN, self.output)

    def test_a_token_slack_rejects_is_not_stored(self):
        self.slack.queues["auth.test"] = [{"ok": False, "error": "invalid_auth"}]
        code, _, err = self.set_token()
        self.assertEqual(code, 1)
        self.assertIn("invalid_auth", err)
        self.assertFalse(self.token_file().exists())
        self.assertNotIn(TOKEN, self.output)


class EchoingTerminal(Case):
    """mintty without ConPTY: stdin is a pipe to Python, and the terminal shows what is typed."""

    def refusal(self):
        stdin = mock.Mock()
        stdin.isatty.return_value = False
        err = io.StringIO()
        with mock.patch.object(slack_source, "echoing_terminal", return_value=True), \
                mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stderr(err):
            code = slack_source.main(["set-token", "--team", TEAM])
        self.assertEqual(stdin.readline.call_count + stdin.read.call_count, 0)
        return code, err.getvalue()

    def test_refuses_before_reading_and_prints_the_command_that_works_there(self):
        code, err = self.refusal()
        self.assertEqual((code, err.count("\n"), self.slack.calls), (1, 1, []))
        self.assertTrue(err.startswith("slack: this terminal would show the token"))
        self.assertTrue(err.rstrip("\n").endswith(
            "read -rs T && printf '%%s\\n' \"$T\" | %s; unset T" % slack_source.set_token_command(TEAM)))
        self.assertFalse(self.token_file().exists())

    def test_the_command_names_this_interpreter_and_script_quoted_only_when_needed(self):
        script = (SCRIPTS / "slack_source.py").resolve().as_posix()
        for python in ("/usr/bin/python3", "C:/Program Files/Python/python.exe"):
            with mock.patch.object(sys, "executable", python):
                command = slack_source.set_token_command(TEAM)
            self.assertEqual(shlex.split(command), [python, script, "set-token", "--team", TEAM])
            self.assertEqual(command.startswith(python + " "), " " not in python)

    @unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "a bare `bash` on Windows may be WSL's")
    def test_the_printed_command_runs_as_printed(self):
        command = "read -rs T" + self.refusal()[1].rstrip("\n").split("read -rs T", 1)[1]
        done = subprocess.run(["bash", "-c", command], input=b"not-a-token\n", capture_output=True, timeout=30,
                              env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertIn(b"that is not a Slack token", done.stderr)
        self.assertNotIn(b"not-a-token", done.stdout + done.stderr)

    def test_a_real_pipe_is_read_as_before(self):
        self.slack.queues["auth.test"] = [{"ok": True, "team_id": TEAM}]
        with mock.patch.object(slack_source, "echoing_terminal", return_value=False):
            self.assertEqual(self.run_main("set-token", "--team", TEAM, stdin=TOKEN + "\n")[0], 0)
        self.assertEqual(self.token_file().read_text(encoding="utf-8"), TOKEN + "\n")

    @unittest.skipIf(os.name == "nt", "the point is the other platforms")
    def test_off_windows_no_windows_call_is_made(self):
        with mock.patch.object(slack_source, "pipe_name") as named, \
                mock.patch("ctypes.WinDLL", create=True) as dll:
            self.assertFalse(slack_source.echoing_terminal())
        self.assertEqual((named.call_count, dll.call_count), (0, 0))

    @unittest.skipUnless(os.name == "nt", "calls Windows")
    def test_on_windows_an_ordinary_pipe_is_not_a_terminal(self):
        read_end, write_end = os.pipe()
        self.addCleanup(os.close, write_end)
        with os.fdopen(read_end) as stream, mock.patch.object(sys, "stdin", stream):
            self.assertFalse(slack_source.echoing_terminal())

    def test_only_terminal_pipe_names_match(self):
        for name in ("\\msys-1888ae32e00d56aa-pty0-from-master", "\\cygwin-e022582115c10879-pty12-from-master"):
            self.assertTrue(slack_source.PTY_PIPE.search(name), name)
        for name in ("", "\\Win32Pipes.0000.0001", "\\msys-1888ae32e00d56aa-13680-pipe-0x1",
                     "\\Users\\me\\msys-notes-pty.txt"):
            self.assertFalse(slack_source.PTY_PIPE.search(name), name)


class Resolve(Case):
    def setUp(self):
        super().setUp()
        self.with_token()
        self.slack.handlers["conversations.list"] = lambda p: {"ok": True, "channels": [{"id": "C0456", "name": "general"}]}
        self.slack.queues["users.list"] = [
            {"ok": True, "members": [{"id": "U0123", "name": "saar.b", "profile": {"display_name": "Saar",
                                                                                 "real_name": "Saar B"}}],
             "response_metadata": {"next_cursor": "p2"}},
            {"ok": True, "members": [{"id": "U7", "name": "gone", "deleted": True, "profile": {}},
                                     {"id": "U8", "name": "dana", "real_name": "Dana K", "profile": {}}]}]

    def resolve(self, *names):
        return self.run_main("resolve", "--team", TEAM, *names)

    def test_prints_one_line_per_argument_in_order(self):
        code, out, err = self.resolve("#General", "@saar", "@dana k")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, '"#General" C0456\n"@saar" U0123\n"@dana k" U8\n')
        self.assertEqual(self.slack.named("conversations.list")[0]["types"], "public_channel,private_channel")

    def test_unmatched_names_are_listed(self):
        code, out, err = self.resolve("#general", "#nope", "@gone", "plain")
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(err, "slack: no match for: #nope, @gone, plain\n")


if __name__ == "__main__":
    unittest.main()
