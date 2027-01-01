"""An in-memory GitHub repository behind $NOTION_DEV_GH_FAKE. Not a test module.

A test builds `World(path)`, puts `world.env()` into the environment, and github.py runs this file
as `gh`. State is the JSON file at `path`, so it survives from call to call and a test can read it.

Served: `gh api -i --method M ENDPOINT [-H header] --input -` for the REST endpoints in `rest`
below, shaped like GitHub's (note: a sub-issue is removed with DELETE .../sub_issue, singular, and
a blocker with DELETE .../dependencies/blocked_by/{issue_id}). Lists page with a Link header.

GraphQL is not executed. `gh api graphql` is answered by the OPERATION NAME in the query, whatever
it selects, always with the whole shape; a real query must select these fields under these names.

  query Viewer                              {viewer{login}}
  query Repository($owner,$name)            {repository{nameWithOwner visibility isPrivate
                                              defaultBranchRef{name target{oid tree{oid}}}}}
  query Tickets($owner,$name,$cursor)       {viewer{login} repository{id issues{pageInfo nodes[Issue]}}}
                                              all states, no pull requests, by number
  query Ticket($owner,$name,$number,$cursor) {repository{issue: Issue}}; $cursor pages its comments
  query Look($owner,$name)                  {repository{recent:issues{nodes[Issue]} i31:issue(number:31)…}}
                                              the 30 last updated, and each issue the query names so
  mutation UpdateRefs($repository,$refs)    refs: [{name beforeOid afterOid}]; 40 zeros: no such reference.
                                              One that is not at beforeOid is answered with GitHub's generic error
  query Activity($owner,$name,$cursor)      {repository{
                                              refs{pageInfo nodes{prefix name target{committedDate}}}
                                                always those under refs/heads/ticket/
                                              pullRequests{nodes{url updatedAt headRefName
                                                isCrossRepository}}}}  the 100 last updated

  pageInfo {hasNextPage endCursor}
  Issue {number databaseId title body state(OPEN|CLOSED) stateReason url author{login}
         createdAt updatedAt closedAt labels{nodes{name}} milestone{number title}|null
         parent{number}|null subIssues{nodes{number}} (in order)
         blockedBy{nodes{number title state stateReason}}
         comments{pageInfo nodes{databaseId author{login} editor{login}|null body createdAt updatedAt}}}

A world also: `calls` (every argv), `writes` ([method, path, body] of every non-GET request that
attempted, refused ones
included, with the full path), `fail_next` = n (the next n calls fail before anything happens), `lose_reply` = k (the
k-th write from now is made and its reply lost), `refuse(...)`, `signed_out`, `viewer`,
`visibility`, `page_size`, `import_available` (True, or the status it is refused with), `import_fails`
(titles), `import_pending` (calls an import stays pending), `others` ({repository: the file of its own World}: what is
asked of that repository is answered, and counted, there too).

Each call holds the world's lock from reading it to saving it, as GitHub takes changes one at a time.
A bug in this file is answered as HTTP 418 "fake gh crashed: ...", which nothing else sends.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from time import monotonic, sleep     # the real ones for the lock, also while a test moves the clock
import traceback
from urllib.parse import parse_qsl, unquote, urlencode

WORLD = "NOTION_DEV_FAKE_GITHUB_WORLD"
LOCK_WAIT = "NOTION_DEV_FAKE_GITHUB_WAIT"  # seconds a call waits for the world's lock (30)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
API = "https://api.github.com/"
NO_COMMIT = "0" * 40
BODY_LIMIT = 65536
CHILD_LIMIT = 100
IMPORT_ACCEPT = "application/vnd.github.golden-comet-preview+json"
PLAIN = ("viewer", "visibility", "page_size", "signed_out", "fail_next", "lose_reply", "import_available",
         "import_fails", "import_pending", "clock", "calls", "writes", "collaborators", "others")


class Refuse(Exception):
    def __init__(self, status, message, headers=None, kind=None):
        super().__init__(message)
        self.status, self.message, self.headers, self.kind = status, message, headers or {}, kind


def sha_of(value):
    return hashlib.sha1(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def new_state(repo):
    root = sha_of("root")
    return {"repo": repo, "viewer": repo.split("/")[0], "visibility": "private", "page_size": 100,
            "clock": "2026-12-01T00:00:00Z", "signed_out": False, "fail_next": 0, "lose_reply": 0,
            "calls": [], "writes": [], "refusals": [], "collaborators": [repo.split("/")[0]],
            "issues": {}, "next_number": 1, "next_comment": 9000, "labels": {}, "milestones": {},
            "next_milestone": 1,
            "refs": {"refs/heads/main": root},
            "commits": {root: {"message": "root", "tree": sha_of("tree"), "parents": []}},
            "imports": {}, "import_available": True, "import_fails": [], "import_pending": 1, "others": {}}


class World:
    def __init__(self, path, repo="dana/shop"):
        object.__setattr__(self, "path", Path(path))
        with self.lock():
            if not self.path.exists():
                self.save(new_state(repo))

    def env(self):
        return {"NOTION_DEV_GH_FAKE": str(Path(__file__).resolve()), WORLD: str(self.path)}

    def load(self):
        return json.loads(patiently(lambda: self.path.read_text(encoding="utf-8")))

    def save(self, state):
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(state))
        patiently(lambda: os.replace(temporary, str(self.path)))

    @contextmanager
    def lock(self):
        name = str(self.path) + ".lock"
        end = monotonic() + float(os.environ.get(LOCK_WAIT, 30))
        while True:
            try:
                os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except (FileExistsError, PermissionError):  # Windows: the latter while it is being removed
                if monotonic() > end:
                    raise RuntimeError("fake gh: the world stayed locked: " + name)
                sleep(0.01)
        try:
            yield
        finally:
            patiently(lambda: os.remove(name))  # Windows: a virus scanner may still hold it

    @contextmanager
    def edit(self):
        """Not re-entrant: the helpers below must not be called inside it."""
        with self.lock():
            state = self.load()
            yield state
            self.save(state)

    def __getattr__(self, name):
        if name in PLAIN:
            return self.load()[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        assert name in PLAIN, "unknown world setting " + name
        with self.edit() as state:
            state[name] = value

    def refuse(self, status, message, headers=None, times=1, kind=None):
        with self.edit() as state:
            state["refusals"] += [[status, message, headers or {}, kind]] * times

    def issue(self, number):
        return self.load()["issues"][str(number)]

    def add_issue(self, title, body="", labels=(), state="open", reason=None, user=None, parent=None,
                  blocked_by=(), milestone=None, created=None, updated=None):
        with self.edit() as world:
            issue = make_issue(world, title, body, user)
            set_labels(world, issue, list(labels))
            if state == "closed":
                close(world, issue, reason)
            issue.update(milestone=milestone, blocked_by=list(blocked_by))
            issue["created_at"] = created or issue["created_at"]
            issue["updated_at"] = updated or issue["updated_at"]
            if parent:
                issue["parent"] = parent
                world["issues"][str(parent)]["sub_issues"].append(issue["number"])
            return issue["number"]

    def add_pull(self, title, head="", state="open", updated=None, fork=False, merged="", base="main"):
        """`merged`: the commit of the branch that was merged into `base`."""
        with self.edit() as world:
            issue = make_issue(world, title, "", None)
            issue.update(pull=True, head=head, state="closed" if merged else state, fork=fork, base=base,
                         head_sha=merged, merged_at=issue["updated_at"] if merged else None)
            issue["updated_at"] = updated or issue["updated_at"]
            return issue["number"]

    def add_branch(self, name, committed):
        with self.edit() as world:
            sha = sha_of([name, committed])
            world["commits"][sha] = {"message": name, "tree": sha_of("tree"), "parents": [], "date": committed}
            world["refs"]["refs/heads/" + name] = sha

    def add_comment(self, number, body, user=None, editor=None):
        with self.edit() as world:
            comment = make_comment(world, world["issues"][str(number)], body, user)
            comment["editor"] = editor
            return comment["id"]


def patiently(action):
    """Windows refuses to replace or open a file for the instant another process holds it."""
    for attempt in range(200):
        try:
            return action()
        except PermissionError:
            if attempt == 199:
                raise
            time.sleep(0.01)


def only(method, *allowed):
    if method not in allowed:
        raise Refuse(404, "Not Found")


def need(body, field):
    if body.get(field) in (None, ""):
        raise Refuse(422, 'Invalid request.\n\n"%s" wasn\'t supplied.' % field)
    return body[field]


def now(world):
    moment = datetime.strptime(world["clock"], "%Y-%m-%dT%H:%M:%SZ") + timedelta(seconds=1)
    world["clock"] = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
    return world["clock"]


def make_issue(world, title, body, user):
    number, at = world["next_number"], now(world)
    world["next_number"] += 1
    issue = {"number": number, "id": 700000 + number, "title": title, "body": body, "state": "open",
             "reason": None, "user": user or world["viewer"], "created_at": at, "updated_at": at,
             "closed_at": None, "labels": [], "milestone": None, "parent": None, "sub_issues": [],
             "blocked_by": [], "comments": [], "pull": False}
    world["issues"][str(number)] = issue
    return issue


def make_comment(world, issue, body, user, created=None):
    world["next_comment"] += 1
    at = created or now(world)
    comment = {"id": world["next_comment"], "body": body, "user": user or world["viewer"], "editor": None,
               "created_at": at, "updated_at": at}
    issue["comments"].append(comment)
    return comment


def set_labels(world, issue, names):
    """Naming a missing label creates it; names compare without case, as on GitHub."""
    known = {name.lower(): name for name in world["labels"]}
    issue["labels"] = []
    for name in names:
        if name.lower() not in known:
            world["labels"][name] = {"color": "ededed", "description": None}
            known[name.lower()] = name
        if known[name.lower()] not in issue["labels"]:
            issue["labels"].append(known[name.lower()])


def close(world, issue, reason):
    if issue["state"] != "closed":
        issue["closed_at"] = now(world)
    issue.update(state="closed", reason=reason or "completed")


def check_text(title, body):
    if title is not None and not str(title).strip():
        raise Refuse(422, "Validation Failed: title is missing")
    if body and len(body) > BODY_LIMIT:
        raise Refuse(422, "Validation Failed: body is too long (maximum is %d characters)" % BODY_LIMIT)


def check_state(body):
    if body.get("state_reason") not in (None, "completed", "not_planned", "duplicate", "reopened"):
        raise Refuse(422, "Please specify a valid state reason.")
    if "state" in body and body["state"] not in ("open", "closed"):
        raise Refuse(422, "Validation Failed: state is invalid")


def milestone_number(world, value):
    if value is not None and str(value) not in world["milestones"]:
        raise Refuse(422, "Validation Failed: milestone is invalid")
    return value


def reaches(world, start, target, field):
    seen, queue = set(), [start]
    while queue:
        number = queue.pop()
        if number == target:
            return True
        if number not in seen:
            seen.add(number)
            queue += world["issues"][str(number)][field]
    return False


def found(mapping, key):
    if str(key) not in mapping:
        raise Refuse(404, "Not Found")
    return mapping[str(key)]


def by_id(world, database_id):
    for issue in world["issues"].values():
        if issue["id"] == database_id and not issue["pull"]:
            return issue
    raise Refuse(404, "The provided issue does not exist")


# ---- REST shapes ----

def who(login):
    return {"login": login}


def milestone_view(world, number):
    return None if number is None else world["milestones"][str(number)]


def view(world, issue):
    base = API + "repos/" + world["repo"]
    out = {"number": issue["number"], "id": issue["id"], "title": issue["title"], "body": issue["body"],
           "state": issue["state"], "state_reason": issue["reason"], "user": who(issue["user"]),
           "url": "%s/issues/%d" % (base, issue["number"]),
           "html_url": "https://github.com/%s/issues/%d" % (world["repo"], issue["number"]),
           "labels": [{"name": name, "color": world["labels"][name]["color"]} for name in issue["labels"]],
           "milestone": milestone_view(world, issue["milestone"]), "comments": len(issue["comments"]),
           "created_at": issue["created_at"], "updated_at": issue["updated_at"], "closed_at": issue["closed_at"]}
    if issue["pull"]:
        out["pull_request"] = {"url": "%s/pulls/%d" % (base, issue["number"])}
    return out


def comment_view(comment):
    return {"id": comment["id"], "body": comment["body"], "user": who(comment["user"]),
            "created_at": comment["created_at"], "updated_at": comment["updated_at"]}


def commit_view(world, sha):
    commit = found(world["commits"], sha)
    return {"sha": sha, "message": commit["message"], "tree": {"sha": commit["tree"]},
            "parents": [{"sha": parent} for parent in commit["parents"]]}


def ref_view(world, ref):
    return {"ref": ref, "object": {"type": "commit", "sha": world["refs"][ref]}}


# ---- REST routes: each returns (status, value) and validates before it changes anything ----

def rest(world, method, path, query, body, headers):
    if path == "user" and method == "GET":
        return 200, who(world["viewer"])
    prefix = "repos/" + world["repo"]
    if path != prefix and not path.startswith(prefix + "/"):
        raise Refuse(404, "Not Found")
    parts = [unquote(part) for part in path[len(prefix) + 1:].split("/")] if path != prefix else []
    if not parts and method == "GET":
        return 200, {"full_name": world["repo"], "visibility": world["visibility"],
                     "private": world["visibility"] != "public", "default_branch": "main",
                     "owner": who(world["repo"].split("/")[0]), "has_issues": True,
                     "permissions": {"admin": True, "push": True, "pull": True}}
    head, rest_parts = (parts[0], parts[1:]) if parts else ("", [])
    route = {"issues": issues_route, "labels": labels_route, "milestones": milestones_route,
             "git": git_route, "import": import_route, "pulls": pulls_route}.get(head)
    if head == "collaborators" and method == "GET":
        return 200, [who(login) for login in world["collaborators"]]
    if route is None:
        raise Refuse(404, "Not Found")
    return route(world, method, rest_parts, query, body, headers)


def issues_route(world, method, parts, query, body, headers):
    issues = world["issues"]
    if not parts:
        if method == "GET":
            state = query.get("state", "open")
            wanted = [name.lower() for name in query.get("labels", "").split(",") if name]
            listed = [i for i in issues.values()
                      if state in ("all", i["state"])
                      and set(wanted) <= {name.lower() for name in i["labels"]}
                      and query.get("milestone") in (None, str(i["milestone"]))]
            listed.sort(key=lambda i: i["number"], reverse=query.get("direction", "desc") == "desc")
            return 200, [view(world, i) for i in listed]
        if method == "POST":
            check_text(body.get("title", ""), body.get("body"))
            milestone = milestone_number(world, body.get("milestone"))
            issue = make_issue(world, body["title"], body.get("body") or "", None)
            set_labels(world, issue, body.get("labels", []))
            issue["milestone"] = milestone
            return 201, view(world, issue)
    if parts[:1] == ["comments"] and len(parts) == 2:
        only(method, "GET", "PATCH", "DELETE")
        for issue in issues.values():
            for comment in issue["comments"]:
                if str(comment["id"]) != parts[1]:
                    continue
                if method == "DELETE":
                    issue["comments"].remove(comment)
                    return 204, None
                if method == "PATCH":
                    check_text(None, need(body, "body"))
                    comment.update(body=body["body"], editor=world["viewer"], updated_at=now(world))
                return 200, comment_view(comment)
        raise Refuse(404, "Not Found")
    issue = found(issues, parts[0] if parts else "")
    tail = parts[1:]
    if not tail:
        only(method, "GET", "PATCH")
        if method == "PATCH":
            check_state(body)
            check_text(body.get("title"), body.get("body"))
            if "milestone" in body:
                issue["milestone"] = milestone_number(world, body["milestone"])
            for field in ("title", "body"):
                if field in body:
                    issue[field] = body[field] or ""
            if "labels" in body:
                set_labels(world, issue, body["labels"])
            if body.get("state") == "closed":
                close(world, issue, body.get("state_reason"))
            elif body.get("state") == "open" and issue["state"] == "closed":
                issue.update(state="open", reason="reopened", closed_at=None)
            issue["updated_at"] = now(world)
        return 200, view(world, issue)
    if tail == ["comments"]:
        only(method, "GET", "POST")
        if method == "POST":
            check_text(None, need(body, "body"))
            comment = make_comment(world, issue, body["body"], None)
            issue["updated_at"] = comment["created_at"]
            return 201, comment_view(comment)
        return 200, [comment_view(c) for c in issue["comments"]]
    if tail[0] == "labels":
        only(method, *(("DELETE",) if len(tail) == 2 else ("GET", "POST", "PUT")))
        if method == "DELETE":
            match = [name for name in issue["labels"] if name.lower() == tail[1].lower()]
            if not match:
                raise Refuse(404, "Label does not exist")
            issue["labels"].remove(match[0])
        elif method != "GET":
            set_labels(world, issue, (issue["labels"] if method == "POST" else []) + need(body, "labels"))
        if method != "GET":
            issue["updated_at"] = now(world)
        return 200, [{"name": name} for name in issue["labels"]]
    if tail == ["parent"] and method == "GET":
        return 200, view(world, found(issues, issue["parent"]))
    if tail[0] in ("sub_issues", "sub_issue"):
        return sub_issues_route(world, method, issue, tail, body)
    if tail[:2] == ["dependencies", "blocked_by"]:
        return blocked_route(world, method, issue, tail[2:], body)
    raise Refuse(404, "Not Found")


def sub_issues_route(world, method, issue, tail, body):
    children = issue["sub_issues"]
    listed = lambda: [view(world, world["issues"][str(n)]) for n in children]
    if method == "GET" and tail == ["sub_issues"]:
        return 200, listed()
    if method == "POST" and tail == ["sub_issues"]:
        child = by_id(world, body.get("sub_issue_id"))
        if child["number"] in children:
            raise Refuse(422, "Sub issue may only have one parent")
        if reaches(world, child["number"], issue["number"], "sub_issues"):
            raise Refuse(422, "Sub issue may not create a circular dependency")
        if child["parent"] and not body.get("replace_parent"):
            raise Refuse(422, "Sub issue may only have one parent")
        if len(children) >= CHILD_LIMIT:
            raise Refuse(422, "Parent cannot have more than %d sub-issues" % CHILD_LIMIT)
        if child["parent"]:
            world["issues"][str(child["parent"])]["sub_issues"].remove(child["number"])
        children.append(child["number"])
        child["parent"] = issue["number"]
        return 201, view(world, issue)
    if method == "DELETE" and tail == ["sub_issue"]:
        child = by_id(world, body.get("sub_issue_id"))
        if child["number"] not in children:
            raise Refuse(404, "Not Found")
        children.remove(child["number"])
        child["parent"] = None
        return 200, view(world, issue)
    if method == "PATCH" and tail == ["sub_issues", "priority"]:
        moved = by_id(world, body.get("sub_issue_id"))["number"]
        anchors = [(key, body[key]) for key in ("after_id", "before_id") if body.get(key) is not None]
        if len(anchors) != 1:
            raise Refuse(422, "Exactly one of after_id or before_id must be specified")
        anchor = by_id(world, anchors[0][1])["number"]
        if moved not in children or anchor not in children or moved == anchor:
            raise Refuse(422, "Sub-issue to be prioritized must be a sub-issue of the parent")
        children.remove(moved)
        children.insert(children.index(anchor) + (anchors[0][0] == "after_id"), moved)
        return 200, view(world, issue)
    raise Refuse(404, "Not Found")


def blocked_route(world, method, issue, tail, body):
    blockers = issue["blocked_by"]
    if method == "GET" and not tail:
        return 200, [view(world, world["issues"][str(n)]) for n in blockers]
    if method == "POST" and not tail:
        blocker = by_id(world, body.get("issue_id"))["number"]
        if blocker in blockers:
            raise Refuse(422, "Target issue has already been taken")
        if reaches(world, blocker, issue["number"], "blocked_by"):
            raise Refuse(422, "Validation Failed: this would create a circular dependency")
        blockers.append(blocker)
        return 201, view(world, issue)
    if method == "DELETE" and len(tail) == 1:
        match = [n for n in blockers if str(world["issues"][str(n)]["id"]) == tail[0]]
        if not match:
            raise Refuse(404, "Not Found")
        blockers.remove(match[0])
        return 200, view(world, issue)
    raise Refuse(404, "Not Found")


def labels_route(world, method, parts, query, body, headers):
    labels = world["labels"]
    shape = lambda name: dict(labels[name], name=name)
    if not parts:
        if method == "GET":
            return 200, [shape(name) for name in labels]
        only(method, "GET", "POST")
        if method == "POST":
            if need(body, "name").lower() in (name.lower() for name in labels):
                raise Refuse(422, "Validation Failed: already_exists")
            labels[body["name"]] = {"color": body.get("color", "ededed"), "description": body.get("description")}
            return 201, shape(body["name"])
    only(method, "GET", "PATCH", "DELETE")
    name = parts[0]
    found(labels, name)
    if method == "DELETE":
        del labels[name]
        for issue in world["issues"].values():
            if name in issue["labels"]:
                issue["labels"].remove(name)
        return 204, None
    if method == "PATCH":
        labels[name].update({k: v for k, v in body.items() if k in ("color", "description")})
    return 200, shape(name)


def milestones_route(world, method, parts, query, body, headers):
    milestones = world["milestones"]
    taken = lambda title: any(m["title"] == title for m in milestones.values())
    if not parts:
        only(method, "GET", "POST")
        if method == "GET":
            state = query.get("state", "open")
            return 200, [m for m in milestones.values() if state in ("all", m["state"])]
        if method == "POST":
            if not body.get("title") or taken(body["title"]):
                raise Refuse(422, "Validation Failed: title already_exists or is missing")
            number = world["next_milestone"]
            world["next_milestone"] += 1
            milestones[str(number)] = {"number": number, "title": body["title"], "state": body.get("state", "open"),
                                       "description": body.get("description"), "due_on": body.get("due_on")}
            return 201, milestones[str(number)]
    only(method, "GET", "PATCH", "DELETE")
    milestone = found(milestones, parts[0])
    if method == "PATCH":
        if body.get("title", milestone["title"]) != milestone["title"] and taken(body["title"]):
            raise Refuse(422, "Validation Failed: title already_exists")
        milestone.update({k: v for k, v in body.items() if k in ("title", "state", "description", "due_on")})
    elif method == "DELETE":
        del milestones[parts[0]]
        for issue in world["issues"].values():
            if issue["milestone"] == milestone["number"]:
                issue["milestone"] = None
        return 204, None
    return 200, milestone


def git_route(world, method, parts, query, body, headers):
    kind, name = (parts[0] if parts else ""), "refs/" + "/".join(parts[1:])
    refs, commits = world["refs"], world["commits"]
    if kind == "commits":
        if method == "POST" and len(parts) == 1:
            trees = [EMPTY_TREE] + [c["tree"] for c in commits.values()]
            if body.get("tree") not in trees or any(p not in commits for p in body.get("parents", [])):
                raise Refuse(422, "Tree SHA does not exist")
            commit = {"message": need(body, "message"), "tree": body["tree"], "parents": body.get("parents", [])}
            sha = sha_of([commit, now(world)])
            commits[sha] = commit
            return 201, commit_view(world, sha)
        only(method, "GET")
        return 200, commit_view(world, parts[-1])
    if kind == "matching-refs" and method == "GET":
        return 200, [ref_view(world, ref) for ref in sorted(refs) if ref.startswith(name)]
    if kind == "ref" and method == "GET":
        found(refs, name)
        return 200, ref_view(world, name)
    if kind == "refs" and method == "POST" and len(parts) == 1:
        ref = body.get("ref", "")
        if not ref.startswith("refs/") or ref.count("/") < 2:
            raise Refuse(422, "Reference name must start with 'refs/' and contain at least two slashes")
        if ref in refs:
            raise Refuse(422, "Reference already exists")
        if body.get("sha") not in commits:
            raise Refuse(422, "Object does not exist")
        refs[ref] = body["sha"]
        return 201, ref_view(world, ref)
    if kind == "refs" and method in ("PATCH", "DELETE"):
        if name not in refs:
            raise Refuse(422, "Reference does not exist")
        if method == "DELETE":
            del refs[name]
            return 204, None
        if body.get("sha") not in commits:
            raise Refuse(422, "Object does not exist")
        if not body.get("force") and refs[name] not in commits[body["sha"]]["parents"]:
            raise Refuse(422, "Update is not a fast forward")
        refs[name] = body["sha"]
        return 200, ref_view(world, name)
    raise Refuse(404, "Not Found")


def pulls_route(world, method, parts, query, body, headers):
    owner = world["repo"].split("/")[0]
    shape = lambda i: {"number": i["number"], "title": i["title"], "state": i["state"],
                       "head": {"ref": i["head"], "label": owner + ":" + i["head"], "sha": i.get("head_sha", "")},
                       "base": {"ref": i.get("base", "main")},
                       "html_url": "https://github.com/%s/pull/%d" % (world["repo"], i["number"]),
                       "updated_at": i["updated_at"], "merged_at": i.get("merged_at")}
    pulls = [i for i in world["issues"].values() if i["pull"]]
    if method != "GET":
        raise Refuse(404, "Not Found")
    if parts:
        return 200, shape(found({str(i["number"]): i for i in pulls}, parts[0]))
    state = query.get("state", "open")
    return 200, [shape(i) for i in pulls if state in ("all", i["state"])
                 and query.get("head") in (None, owner + ":" + i["head"])]


def import_view(world, ident):
    record = found(world["imports"], ident)
    base = API + "repos/" + world["repo"]
    out = {"id": record["id"], "status": record["status"], "url": "%s/import/issues/%d" % (base, record["id"])}
    if record["status"] == "imported":
        out["issue_url"] = "%s/issues/%d" % (base, record["number"])
    if record["status"] == "failed":
        out["errors"] = [{"location": "/issue", "resource": "Issue", "field": "title", "value": None,
                          "code": "invalid"}]
    return out


def import_route(world, method, parts, query, body, headers):
    if world["import_available"] is not True or parts[:1] != ["issues"]:
        raise Refuse(world["import_available"] or 404, "Not Found")
    if headers.get("accept") != IMPORT_ACCEPT:
        raise Refuse(415, "Unsupported Media Type")
    if method == "GET" and len(parts) == 2:
        return 200, import_view(world, parts[1])
    if method == "POST" and len(parts) == 1:
        if not isinstance(need(body, "issue"), dict):
            raise Refuse(422, "Validation Failed: issue is invalid")
        need(body["issue"], "title")
        for comment in body.get("comments", []):
            need(comment, "body")
        ident = len(world["imports"]) + 1
        world["imports"][str(ident)] = {"id": ident, "status": "pending", "wait": world["import_pending"],
                                        "posted": len(world["calls"]), "request": body}
        return 202, import_view(world, ident)
    raise Refuse(404, "Not Found")


def finish_imports(world):
    """Imports complete on their own, a set number of calls after the one that asked."""
    for record in world["imports"].values():
        if record["status"] != "pending" or len(world["calls"]) - record["posted"] < record["wait"]:
            continue
        source = record["request"]["issue"]
        title, body = source.get("title", ""), source.get("body", "")
        if not title or title in world["import_fails"] or len(body) > BODY_LIMIT:
            record["status"] = "failed"
            continue
        issue = make_issue(world, title, body, None)
        set_labels(world, issue, source.get("labels", []))
        issue["milestone"] = source.get("milestone")
        issue["created_at"] = source.get("created_at") or issue["created_at"]
        issue["updated_at"] = source.get("updated_at") or issue["created_at"]
        if source.get("closed"):
            issue.update(state="closed", reason="completed",
                         closed_at=source.get("closed_at") or issue["updated_at"])
        for comment in record["request"].get("comments", []):
            make_comment(world, issue, comment["body"], None, comment.get("created_at"))
        record.update(status="imported", number=issue["number"])


# ---- GraphQL ----

def page(items, cursor, size):
    start = int(cursor[1:]) if cursor else 0
    end = start + size
    return items[start:end], {"hasNextPage": end < len(items), "endCursor": "c%d" % min(end, len(items))}


def node(world, issue, cursor=None):
    upper = lambda value: value.upper() if value else None
    comments, info = page(issue["comments"], cursor, world["page_size"])
    milestone = milestone_view(world, issue["milestone"])
    blockers = [world["issues"][str(n)] for n in issue["blocked_by"]]
    return {
        "number": issue["number"], "databaseId": issue["id"], "title": issue["title"], "body": issue["body"],
        "state": issue["state"].upper(), "stateReason": upper(issue["reason"]),
        "url": view(world, issue)["html_url"], "author": who(issue["user"]),
        "createdAt": issue["created_at"], "updatedAt": issue["updated_at"], "closedAt": issue["closed_at"],
        "labels": {"nodes": [{"name": name} for name in issue["labels"]]},
        "milestone": milestone and {"number": milestone["number"], "title": milestone["title"]},
        "parent": {"number": issue["parent"]} if issue["parent"] else None,
        "subIssues": {"nodes": [{"number": n} for n in issue["sub_issues"]]},
        "blockedBy": {"nodes": [{"number": b["number"], "title": b["title"], "state": b["state"].upper(),
                                 "stateReason": upper(b["reason"])} for b in blockers]},
        "comments": {"pageInfo": info, "nodes": [
            {"databaseId": c["id"], "author": who(c["user"]), "editor": who(c["editor"]) if c["editor"] else None,
             "body": c["body"], "createdAt": c["created_at"], "updatedAt": c["updated_at"]} for c in comments]}}


def update_refs(world, updates):
    for update in updates:
        if (world["refs"].get(update["name"], NO_COMMIT) != update["beforeOid"]
                or update["afterOid"] not in [NO_COMMIT] + list(world["commits"])):
            raise Refuse(200, "Something went wrong while executing your query. Please include `0:0` when reporting this issue.")
    for update in updates:
        world["refs"].pop(update["name"], None)
        if update["afterOid"] != NO_COMMIT:
            world["refs"][update["name"]] = update["afterOid"]
    return {"updateRefs": {"clientMutationId": None}}


def graphql(world, query, variables):
    if re.match(r"\s*mutation\s+UpdateRefs\b", query):
        if variables.get("repository") != "R_" + world["repo"]:
            raise Refuse(200, "Could not resolve to a node", kind="NOT_FOUND")
        return update_refs(world, variables["refs"])
    match = re.match(r"\s*query\s+(\w+)", query)
    name = match.group(1) if match else ""
    if name == "Viewer":
        return {"viewer": who(world["viewer"])}
    if name not in ("Repository", "Tickets", "Ticket", "Look", "Activity"):
        raise Refuse(200, "fake gh: unknown operation " + repr(name), kind="UNKNOWN")
    if "%s/%s" % (variables.get("owner"), variables.get("name")) != world["repo"]:
        raise Refuse(200, "Could not resolve to a Repository", kind="NOT_FOUND")
    if name == "Repository":
        head = world["refs"]["refs/heads/main"]
        return {"repository": {
            "nameWithOwner": world["repo"], "visibility": world["visibility"].upper(),
            "isPrivate": world["visibility"] != "public",
            "defaultBranchRef": {"name": "main", "target": {
                "oid": head, "tree": {"oid": world["commits"][head]["tree"]}}}}}
    if name == "Activity":
        prefix = "refs/heads/ticket/"
        refs, info = page(sorted(ref for ref in world["refs"] if ref.startswith(prefix)),
                          variables.get("cursor"), world["page_size"])
        pulls = sorted((i for i in world["issues"].values() if i["pull"]), key=lambda i: i["updated_at"],
                       reverse=True)
        return {"repository": {
            "refs": {"pageInfo": info, "nodes": [
                {"prefix": prefix, "name": ref[len(prefix):],
                 "target": {"committedDate": world["commits"][world["refs"][ref]].get("date")}} for ref in refs]},
            "pullRequests": {"nodes": [
                {"url": "https://github.com/%s/pull/%d" % (world["repo"], i["number"]), "headRefName": i["head"],
                 "updatedAt": i["updated_at"], "isCrossRepository": bool(i.get("fork"))} for i in pulls[:100]]}}}
    issues = sorted((i for i in world["issues"].values() if not i["pull"]), key=lambda i: i["number"])
    if name == "Look":
        asked = [int(number) for number in re.findall(r"\bi([0-9]+):issue\(number:\1\)", query)]
        by_number = {i["number"]: i for i in issues}
        if [number for number in asked if number not in by_number]:
            raise Refuse(200, "Could not resolve to an Issue", kind="NOT_FOUND")
        recent = sorted(issues, key=lambda i: i["updated_at"], reverse=True)[:30]
        return {"repository": dict({"i%d" % number: node(world, by_number[number]) for number in asked},
                                   recent={"nodes": [node(world, i) for i in recent]})}
    if name == "Ticket":
        match = [i for i in issues if i["number"] == variables.get("number")]
        if not match:
            raise Refuse(200, "Could not resolve to an Issue", kind="NOT_FOUND")
        return {"repository": {"issue": node(world, match[0], variables.get("cursor"))}}
    listed, info = page(issues, variables.get("cursor"), world["page_size"])
    return {"viewer": who(world["viewer"]),
            "repository": {"id": "R_" + world["repo"],
                           "issues": {"pageInfo": info, "nodes": [node(world, i) for i in listed]}}}


# ---- the `gh` process ----

def reply(status, value, headers=None, message=None):
    sys.stdout.write("HTTP/2.0 %d x\n" % status)
    for name, text in (headers or {}).items():
        sys.stdout.write("%s: %s\n" % (name.title(), text))
    sys.stdout.write("\n" + ("" if value is None else json.dumps(value)))
    if message:
        print("gh: %s (HTTP %d)" % (message, status), file=sys.stderr)
    return 1 if message else 0


def network_error():
    print("error connecting to api.github.com\ncheck your internet connection", file=sys.stderr)
    return 1


def parse_argv(argv):
    method, endpoint, headers, rest_args = "GET", "", {}, iter(argv[1:])
    for arg in rest_args:
        if arg == "--method":
            method = next(rest_args)
        elif arg == "-H":
            name, _, text = next(rest_args).partition(":")
            headers[name.lower()] = text.strip()
        elif arg == "--input":
            next(rest_args)
        elif not arg.startswith("-"):
            endpoint = arg
    return method, endpoint, headers


def handle(world, argv, text):
    method, endpoint, headers = parse_argv(argv)
    body = json.loads(text) if text.strip() else {}
    path, _, query = endpoint.partition("?")
    named = body.get("variables") or {}
    asked = "%s/%s" % (named.get("owner"), named.get("name")) if path == "graphql" else "/".join(path.split("/")[1:3])
    if asked in world["others"]:
        with World(world["others"][asked]).edit() as other:
            other["calls"].append(argv)
            return handle(other, argv, text)
    query = dict(parse_qsl(query))
    write = method != "GET" and (path != "graphql" or body.get("query", "").lstrip().startswith("mutation"))
    if write:
        world["writes"].append([method, path, body])
    if world["signed_out"]:
        print("To get started with GitHub CLI, please run:  gh auth login", file=sys.stderr)
        return 4
    if world["fail_next"]:
        world["fail_next"] -= 1
        return network_error()
    if world["refusals"]:
        status, message, extra, kind = world["refusals"].pop(0)
        value = {"message": message} if status != 200 else {"data": None,
                                                            "errors": [{"type": kind, "message": message}]}
        return reply(status, value, extra, message)
    try:
        if path == "graphql":
            status, value = 200, {"data": graphql(world, body.get("query", ""), body.get("variables") or {})}
        else:
            status, value = rest(world, method, path, query, body, headers)
    except Refuse as error:
        if path == "graphql":
            return reply(200, {"data": None, "errors": [{"type": error.kind, "message": error.message}]},
                         message=error.message)
        return reply(error.status, {"message": error.message}, error.headers, error.message)
    link = {}
    if method == "GET" and isinstance(value, list) and "/matching-refs/" not in path:
        size = min(int(query.get("per_page", 30)), world["page_size"])
        number = int(query.get("page", 1))
        if number * size < len(value):
            link = {"link": '<%s%s?%s>; rel="next"' % (API, path, urlencode(dict(query, page=number + 1)))}
        value = value[(number - 1) * size:number * size]
    if write and world["lose_reply"]:
        world["lose_reply"] -= 1
        if not world["lose_reply"]:
            return network_error()
    return reply(status, value, link)


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    argv = sys.argv[1:]
    if argv[:1] != ["api"]:
        print("fake gh: unsupported " + repr(argv), file=sys.stderr)
        return 1
    text = sys.stdin.read()
    try:
        world = World(os.environ[WORLD])
        with world.edit() as state:
            finish_imports(state)
            state["calls"].append(argv)
            return handle(state, argv, text)
    except Exception as error:
        traceback.print_exc()
        message = "fake gh crashed: %r" % (error,)
        return reply(418, {"message": message}, message=message)


if __name__ == "__main__":
    sys.exit(main())
