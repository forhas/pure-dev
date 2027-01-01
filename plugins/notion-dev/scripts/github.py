#!/usr/bin/env python3
"""The one way to GitHub: `gh api`, with the request body on stdin so ticket text never reaches a
command line.

A path is read under the repository ("issues/3", "" for the repository itself); one that starts
with "/" is read from the API root ("/user"), and a full URL GitHub returned works as it is.
"""
from datetime import datetime, timedelta, timezone
import json
import re
import subprocess
import time

API = "https://api.github.com/"
PAUSES = (1, 3)  # between the three attempts of a read
IMPORT_ACCEPT = "application/vnd.github.golden-comet-preview+json"
INSTALL = "GitHub CLI (gh) is not installed: install it from https://cli.github.com, then run `gh auth login`"
SIGN_IN = "GitHub CLI is not signed in: run `gh auth login`"


class Unavailable(ValueError):
    """GitHub could not be used; a change may or may not have been made. `until` is when a rate
    limit ends, else None."""

    def __init__(self, message, until=None):
        super().__init__(message)
        self.until = until


class Rejected(ValueError):
    """GitHub answered and refused."""

    def __init__(self, status, message):
        super().__init__("GitHub refused (%d): %s" % (status, message))
        self.status, self.message = status, message


class Broken(Unavailable):
    """No usable answer (network, timeout, server error): a read may be tried again."""


def limited(headers):
    now = datetime.now(timezone.utc)
    if headers.get("retry-after", "").isdigit():
        until = now + timedelta(seconds=int(headers["retry-after"]))
    elif headers.get("x-ratelimit-remaining") == "0" and headers.get("x-ratelimit-reset", "").isdigit():
        until = datetime.fromtimestamp(int(headers["x-ratelimit-reset"]), timezone.utc)
    else:
        until = now + timedelta(minutes=1)  # GitHub's advice for a limit that names no time
    return Unavailable("GitHub rate limit reached; it ends at " +
                       until.astimezone().strftime("%Y-%m-%d %H:%M"), until)


class GitHub:
    def __init__(self, repo, project, budget=60):
        self.repo, self.project, self.budget = repo, project, budget
        self.deadline = None        # time.monotonic() after which no call goes on, however many there are

    def rest(self, method, path, body=None):
        """One request; a GET of a list follows every further page. None for an empty reply."""
        if path.startswith(API):
            endpoint = path[len(API):]
        elif path.startswith("/"):
            endpoint = path[1:]
        else:
            endpoint = "repos/" + self.repo + ("/" + path if path else "")
        read = method == "GET"
        if read and "per_page=" not in endpoint:
            endpoint += ("&" if "?" in endpoint else "?") + "per_page=100"
        headers, value = self._call(method, endpoint, body, read)
        while read and isinstance(value, list):
            following = re.search(r'<%s([^>]+)>;\s*rel="next"' % re.escape(API), headers.get("link", ""))
            if not following:
                break
            headers, more = self._call(method, following.group(1), None, read)
            value = value + more
        return value

    def graphql(self, query, variables):
        """The `data` of one query or mutation."""
        read = not query.lstrip().startswith("mutation")
        headers, value = self._call("POST", "graphql", {"query": query, "variables": variables}, read)
        if not isinstance(value, dict):
            raise Unavailable("GitHub sent an empty reply (network)")
        errors = value.get("errors")
        if errors:
            kind = errors[0].get("type")
            if kind == "RATE_LIMITED":
                raise limited(headers)
            raise Rejected(404 if kind == "NOT_FOUND" else 422,
                           "; ".join(error.get("message", "") for error in errors))
        return value["data"]

    def viewer(self):
        return self.rest("GET", "/user")["login"]

    def visibility(self):
        """"public", "private" or "internal"."""
        return self.rest("GET", "")["visibility"]

    def _call(self, method, endpoint, body, read):
        """A read gets three attempts. A change gets one: its reply may be all that was lost."""
        end = time.monotonic() + self.budget
        if self.deadline is not None:
            end = min(end, self.deadline)
            if end <= time.monotonic():
                raise Unavailable("GitHub did not answer everything in time (network)")
        for pause in (PAUSES if read else ()) + (None,):
            try:
                return self._once(method, endpoint, body, end - time.monotonic())
            except Broken:
                if pause is None or end - time.monotonic() <= pause:
                    raise
                time.sleep(pause)

    def _once(self, method, endpoint, body, left):
        from workflow import gh_command
        try:
            command = gh_command()
        except ValueError:
            raise Unavailable(INSTALL)
        command += ["api", "-i", "--method", method, endpoint]
        if "/import/issues" in endpoint:
            command += ["-H", "Accept: " + IMPORT_ACCEPT]
        try:
            done = subprocess.run(command + ["--input", "-"], cwd=str(self.project),
                                  input="" if body is None else json.dumps(body), capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=max(0.1, min(60, left)))
        except subprocess.TimeoutExpired:
            raise Broken("GitHub did not answer in time (network): check the connection and try again")
        except OSError:
            raise Unavailable(INSTALL)
        status = re.match(r"HTTP/\S+ (\d{3})", done.stdout)
        if not status:
            if done.returncode == 4 or "gh auth login" in done.stderr:
                raise Unavailable(SIGN_IN)
            raise Broken("could not reach GitHub (network): " + done.stderr.strip()[:200])
        status = int(status.group(1))
        head, _, text = done.stdout.replace("\r\n", "\n").partition("\n\n")
        headers = {name.lower(): value.strip() for name, _, value in
                   (line.partition(":") for line in head.split("\n")[1:])}
        try:
            value = json.loads(text) if text.strip() else None
        except ValueError:
            if status < 300:
                raise Broken("GitHub's reply was cut off (network)")
            value = None
        if status < 300:
            return headers, value
        reply = value if isinstance(value, dict) else {}
        message = str(reply.get("message") or "HTTP %d" % status)
        details = [str(e.get("message") or "%s %s" % (e.get("field", ""), e.get("code", "")))
                   for e in reply.get("errors") or [] if isinstance(e, dict)]
        if details:
            message += ": " + "; ".join(details)
        if status == 401:
            raise Unavailable(SIGN_IN)
        if status == 429 or status == 403 and (headers.get("x-ratelimit-remaining") == "0"
                                               or "retry-after" in headers or "rate limit" in message.lower()):
            raise limited(headers)
        if status >= 500:
            raise Broken("GitHub failed (%d): %s" % (status, message))
        raise Rejected(status, message)
