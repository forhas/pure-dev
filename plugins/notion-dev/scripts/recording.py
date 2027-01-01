"""What a run writes: the pull request's text, follow-ups and the changes to its ticket. No network,
no execution; the journal runs the changes (`workflow.py record-run`).
"""
import math
import re

import ticket_model
from runtime import require

COMMENT_LIMIT = 60000   # GitHub takes 65,536 characters
VERDICTS = {"met": "Met", "not-met": "Not met", "unverified": "Not verified"}
DECISIONS = {"absorb": "handled in this change", "file": "a ticket of its own", "drop": "not pursued", "blocked": "blocked"}
BOX = re.compile(r"\s*(?:[-*+]\s+)?(?:\[[ xX]\]\s+)?")


def measured_fact(value):
    """Compute reported arithmetic; do not infer causality or population validity."""
    require(isinstance(value, dict) and value.get("kind") in {"ratio", "comparison"}, "unknown measured fact")
    for key in ("unit", "population", "source"):
        require(isinstance(value.get(key), str) and value[key].strip(), "measurement needs " + key)
    def number(v):
        require(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), "finite measurement required")
        return v
    if value["kind"] == "ratio":
        n, d = number(value.get("numerator")), number(value.get("denominator"))
        require(0 <= n <= d and d > 0, "invalid count/denominator")
        text = "%s/%s %s (%.2f%%)" % (n, d, value["unit"], 100 * n / d)
    else:
        before, after = value.get("baseline"), value.get("observed")
        require(isinstance(before, dict) and before and isinstance(after, dict) and set(before) == set(after), "comparison columns must match")
        for key in before: number(before[key]); number(after[key])
        require(isinstance(value.get("nonincrease", False), bool), "nonincrease must be boolean")
        require(not value.get("nonincrease") or all(after[k] <= before[k] for k in before), "nonincrease contradicted by measured column")
        text = "; ".join("%s: %s → %s %s" % (k, before[k], after[k], value["unit"]) for k in sorted(before))
    return text + ". Population/window: " + value["population"] + ". Source: " + value["source"] + ". No causal or significance inference."


def pr_body(facts, units=()):
    """Stable implementation facts only; review status is a separate runtime view."""
    fields = ("requirement", "behavior", "validation", "risks", "mandatory")
    require(isinstance(facts, dict) and set(facts) == set(fields),
            "PR facts require requirement/behavior/validation/risks/mandatory; no review-history field")
    require(isinstance(facts["requirement"], str) and facts["requirement"].strip(), "requirement must be nonempty")
    # A figure is a claim: it cites the artifact that produced it (test, receipt, export,
    # diff) or arrives as a measured fact carrying its source. Prose restatement is refused.
    from scope import unreferenced_figures
    for name in fields:
        raw = facts[name]
        values = [raw] if isinstance(raw, str) else list(raw.values()) if isinstance(raw, dict) else raw
        for value in values if isinstance(values, list) else []:
            figures = unreferenced_figures(value, units) if isinstance(value, str) else []
            require(not figures, "quantitative claim %r needs an (artifact: <test, receipt, export or diff>) "
                    "reference, a (spec: <section>) citation for a specified parameter, or a measured fact; "
                    "restating a figure is not evidence" % (figures[:1] or [""])[0])
    facts = dict(facts)
    for name in fields[1:]:
        if isinstance(facts[name], dict):
            require(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", k) for k in facts[name]), "facts require stable semantic keys")
            values = [measured_fact(v) if isinstance(v, dict) else v for v in facts[name].values()]
            require(all(isinstance(v, str) and v.strip() for v in values), "named facts must be nonempty")
            require(len(set(v.strip() for v in values)) == len(values), "duplicate named fact; replace the original key")
            facts[name] = values
        require(isinstance(facts[name], list) and all(isinstance(v, str) and v.strip() for v in facts[name]),
                name + " must be an explicit list of facts; preserve required wording")
    require(facts["behavior"] and facts["validation"], "behavior and actual validation evidence required")
    parts = ["## Requirement\n\n" + facts["requirement"]]
    for name, title in (("behavior", "Behavior"), ("validation", "Validation"), ("risks", "Known risks"), ("mandatory", "Required disclosures")):
        if facts[name]: parts.append("## " + title + "\n\n" + "\n\n".join(facts[name]))
    return "\n\n".join(parts) + "\n"


FOLLOWUP_TEXTS = ("title", "type", "goal", "scope", "evidence")
FOLLOWUP_LISTS = ("acceptance", "premises_to_verify", "hypothesis", "edge_cases", "open_questions", "surface", "labels", "waits_for")


def followup_body(packet, convergence, origin, takes=lambda epic: True):
    """The ticket of a filed finding: what `create` takes, and `blocks_goal`. `origin`: the run's ticket, its
    epic or None, and its pull request. `takes`: whether an epic takes one more ticket. Nobody is asked: what a
    run may not decide waits for the owner."""
    from scope import is_meta, route_followup
    from ticket_store import TYPES
    def filled(value): return isinstance(value, str) and bool(value.strip())
    require(isinstance(packet, dict), "a follow-up is an object")
    unknown = set(packet) - {*FOLLOWUP_TEXTS, *FOLLOWUP_LISTS, "blocks_goal", "verified_facts", "requirements", "lands_with"}
    require(not unknown, "a follow-up has no " + ", ".join(sorted(unknown)))
    for name in FOLLOWUP_TEXTS:
        require(filled(packet.get(name)), "follow-up missing " + name)
    require(not re.match(r"\s*\[" + ticket_model.KEY, packet["title"]), "a follow-up's title has no key: it gets one of its own")
    require(packet["type"] in TYPES, "a follow-up's type is one of " + ", ".join(TYPES))
    lists = {name: packet.get(name, []) for name in FOLLOWUP_LISTS}
    for name, value in lists.items():
        require(isinstance(value, list) and all(map(filled, value)), name + " is a list of texts")
    goal = packet.get("blocks_goal")
    require(isinstance(goal, dict) and goal.get("value") in {"yes", "no"} and filled(goal.get("reason")),
            "follow-up needs blocks_goal {value: yes|no, reason}")
    # A claim the filer did not verify cannot become a requirement: every requirement
    # cites a verified fact, and unverified directions stay a labelled hypothesis.
    facts, requirements = packet.get("verified_facts"), packet.get("requirements")
    require(isinstance(facts, list) and facts and all(
        isinstance(f, dict) and filled(f.get("fact")) and filled(f.get("citation")) for f in facts),
        "follow-up needs verified_facts [{fact, citation}] (file:line, command output or primary source)")
    require(isinstance(requirements, list) and requirements and all(
        isinstance(r, dict) and filled(r.get("text")) and isinstance(r.get("facts"), list) and r["facts"]
        and all(isinstance(i, int) and not isinstance(i, bool) and 1 <= i <= len(facts) for i in r["facts"])
        for r in requirements),
        "every requirement cites verified_facts by number; move an unverified claim to premises_to_verify or hypothesis")
    require(lists["acceptance"], "follow-up needs acceptance: what can be observed when it is done")
    lands = packet.get("lands_with")
    for key in lists["waits_for"] + ([] if lands is None else [lands]):
        require(re.fullmatch(ticket_model.KEY, str(key)), "waits_for and lands_with take ticket keys")

    destination, _, accepted = route_followup(goal["value"], lists["labels"], convergence)
    epic = origin["epic"] if destination == "epic" else destination[5:] if destination.startswith("epic:") else ""
    meta = is_meta(lists["labels"])
    if meta and epic == origin["epic"]: epic = ""       # tooling never joins the product epic it was found in
    joins = bool(accepted and epic and takes(epic))
    proposed = "" if joins else epic or not meta and origin["epic"]
    require(not (epic or proposed) or (epic or proposed) not in lists["waits_for"], "a ticket cannot wait for its own epic")

    def say(text): return quiet(line(text))
    def items(name): return "\n".join("- " + say(v) for v in lists[name])
    context = [say(packet["evidence"]), "Found while working on [%s]: %s" % (origin["ticket"], origin["pr_url"]),
               "Blocks the goal of %s: %s. %s" % (origin["epic"], goal["value"], say(goal["reason"])) if origin["epic"] else "",
               "Proposed epic: " + proposed if proposed else "",
               "Lands with: [%s]. Fold it into that ticket's change when that starts." % lands if lands else ""]
    sections = (
        ("Requirements", "\n\n".join([say(packet["goal"]), "Scope: " + say(packet["scope"]), "\n".join(
            "- %s (%s)" % (say(r["text"]), ", ".join("fact %d" % i for i in r["facts"])) for r in requirements)])),
        ("Acceptance criteria", "\n".join("- [ ] " + say(v) for v in lists["acceptance"])),
        ("Verified facts", "\n".join("%d. %s — %s" % (i, say(f["fact"]), say(f["citation"])) for i, f in enumerate(facts, 1))),
        ("Premises to verify", items("premises_to_verify")), ("Hypothesis — verify before implementing", items("hypothesis")),
        ("Edge cases", items("edge_cases")),
        # In backticks a path is read as one, also with an @ in it.
        ("Surface", "\n".join("- " + ("`%s`" % v if not re.search(r"[\s`]", v) else say(v)) for v in lists["surface"])),
        ("Context", "\n\n".join(filter(None, context))), ("Open questions", items("open_questions")))
    return {"title": line(packet["title"]), "type": packet["type"], "epic": epic if joins else "", "to_decide": not joins,
            "waits_for": lists["waits_for"], "blocks_goal": goal["value"] == "yes",
            "body": "\n\n".join("## %s\n\n%s" % (name, text) for name, text in sections if text) + "\n"}


def line(text):
    """One list line. An open HTML comment would hide the rest of the comment on GitHub."""
    return " ".join(text.split()).replace("<!--", "&lt;!--")


# Code spans and addresses stay as they are: GitHub mentions nobody in them. An address ends at a closing bracket
# that it did not open.
SIGNS = re.compile(r"\\[\\`]|https?://(?:[^\s<>()\[\]]|\([^\s<>()]*\)|\[[^\s<>\[\]]*\])+|(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|"
                   r"((?<![A-Za-z0-9])@(?=[A-Za-z0-9])|#(?=[0-9])|(?<![A-Za-z0-9])[Gg][Hh]-(?=[0-9]))", re.S)


def quiet(row):
    """`@name` and `#12` as plain text, by an invisible character after the sign: a review mentions nobody
    and links no other issue by its number. The full address of an issue still links to it."""
    return SIGNS.sub(lambda found: found.group() + ("\u200b" if found.group(2) else ""), row)


def resolution_comment(facts, inventory, review):
    """The one comment, for people, on what this run delivered: from the accepted review, never an author's recap.
    `review` without a `recording` is a merge whose review did not survive."""
    parts = ["Merged into `%s` with %s (%s), %s." % (facts["base"], facts["pr_url"], facts["strategy"], facts["merged_at"])]
    def add(title, rows):
        if rows: parts.append("**" + title + "**\n\n" + "\n".join("- " + quiet(row) for row in rows))
    def proven(entry):
        return line(entry["fact"]) + "\n  Evidence: " + line(entry["evidence"]) if isinstance(entry, dict) else line(entry)
    recording = review.get("recording")
    if recording:
        verdicts = {v["id"]: v for v in review["requirements"]}
        add("Requirements", ["%s: %s\n  Evidence: %s" % (
            VERDICTS[verdicts[i["id"]]["verdict"]], line(BOX.sub("", i["text"], count=1)), line(verdicts[i["id"]]["citation"]))
            for i in inventory["items"]])
        add("What was done", [proven(entry) for entry in recording["technical_delta"]])
        for name, title in (("claims", "Claims"), ("caveats", "Caveats"), ("triage", "Findings and decisions")):
            audit = review[name]
            if audit["status"] != "checked" or audit["findings"]:
                add(title, [("" if audit["status"] == "checked" else "Not verified. ") + line(audit["evidence"])] + [
                    "%s: %s. %s" % (line(f["finding"]), DECISIONS[f["disposition"]], line(f["rationale"])) for f in audit["findings"]])
        add("Open points", [line(finding) for finding in review["blocking_findings"]])
    else:
        parts.append("**Requirements**\n\nNo independent review of this change is on record, so it is not known which "
                     "requirements it meets.")
    add("Corrected statements", [proven(entry) for entry in facts.get("accepted_claim_corrections", [])])
    add("Before the release", [proven(entry) for entry in facts.get("release_obligations", [])])
    text = "\n\n".join(parts)
    if len(text) > COMMENT_LIMIT:
        text = text[:text.rindex("\n", 0, COMMENT_LIMIT)] + ("\n\nThe rest was too long for a comment. All of it is in "
                "the run's files on the machine that did the work.")
    return text


def criterion_verdicts(source, inventory, review):
    """(criterion text -> verdict, texts without a tick box of their own in the ticket's text)."""
    verdicts, found, missing = {v["id"]: v["verdict"] for v in review["requirements"]}, {}, []
    for item in inventory["items"]:
        if item["kind"] != "acceptance": continue
        text, verdict = BOX.sub("", item["text"].strip().split("\n")[0], count=1).strip(), verdicts[item["id"]]
        try:
            ticket_model.tick(source, {text: "unverified"})
        except ValueError:
            missing.append(text)
            continue
        found[text] = verdict if found.get(text, verdict) == verdict else "unverified"
    return found, missing


def epic_log(data):
    """The epic's one comment on this resolution. `knowledge.py epic-goal` counts the follow-ups by their keys, and
    `{{follow-up-1}}` becomes the ticket that the change of that name made."""
    rows = ["### [%s] resolved — %s" % (data["ticket"], data["merged_at"]), "",
            "**Done** — " + " ".join(filter(None, [quiet(line(data["title"])), data["pr_url"]]))]
    rows += ["- " + quiet(line(fact)) for fact in data["done"]]
    for heading, goal in (("Follow-ups filed", True), ("Follow-ups filed outside the goal", False)):
        filed = ["{{follow-up-%d}} %s%s" % (i, quiet(re.sub(r"[\[\]]", "", f["title"])), " (waits for a decision)" if f["to_decide"] else "")
                 for i, f in enumerate(data["followups"], 1) if (f["blocks_goal"] and f["epic"] == data["epic"]) == goal]
        if filed: rows += ["", "**%s** — %s" % (heading, ", ".join(filed))]
    return "\n".join(rows)


def epic_writes(data, target):
    """The follow-ups of a run, then the entry on its epic."""
    calls = [("follow-up-%d" % i, "create", {k: v for k, v in f.items() if k != "blocks_goal"})
             for i, f in enumerate(data["followups"], 1)]
    if data["epic"]: calls.append(("epic-log", "comment", {"key": data["epic"], "kind": "epic-log", "text": epic_log(data)}))
    return children(calls, target)


def children(calls, target):
    return [{"name": name, "target": target, "data": {"ticket_call": {"op": op, "args": args}}} for name, op, args in calls]


def ticket_writes(kind, key, target, facts, source="", inventory=None, review=None):
    """(the ticket changes of a planned parent as journal children, criteria that have no box to tick)."""
    if kind == "ticket-status":
        calls, missing = [("merged", "move", {"to": "merged"})], []
    else:
        # The comment first: a refused tick holds up what comes after it.
        calls = [("resolution", "comment", {"kind": "resolution", "text": resolution_comment(facts, inventory, review)})]
        verdicts, missing = criterion_verdicts(source, inventory, review) if review.get("recording") else ({}, [])
        if verdicts: calls.append(("criteria", "tick", {"verdicts": verdicts}))
    return children([(name, op, {"key": key, **args}) for name, op, args in calls], target), missing
