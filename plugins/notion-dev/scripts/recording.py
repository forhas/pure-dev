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


def followup_body(packet, convergence=None):
    """Render already-approved requirements; missing answers require clarification.

    This builder does not prove approval, dedup, project schema or provider effects.
    The existing epic adapter/journal owns those boundaries.
    """
    require(isinstance(packet, dict), "follow-up packet must be an object")
    for name in ("title", "goal", "scope", "evidence", "provenance", "source"):
        require(isinstance(packet.get(name), str) and packet[name].strip(), "follow-up missing " + name)
    require(packet.get("decision") == "file", "only approved filed findings use the builder")
    for name in ("acceptance", "edge_cases", "dependencies", "open_questions", "premises_to_verify", "hypothesis"):
        require(isinstance(packet.get(name), list) and all(isinstance(v, str) and v.strip() for v in packet[name]), "follow-up missing explicit " + name)
    from scope import destination_problems, route_followup
    goal = packet.get("blocks_goal")
    require(isinstance(goal, dict) and goal.get("value") in {"yes", "no"}
            and isinstance(goal.get("reason"), str) and goal["reason"].strip(),
            "follow-up needs blocks_goal {value: yes|no, reason}")
    for name in ("labels", "surface"):
        require(isinstance(packet.get(name, []), list) and all(isinstance(v, str) and v.strip() for v in packet.get(name, [])),
                name + " must be a list of nonempty strings")
    if any(label.casefold() == "meta" for label in packet.get("labels", [])):
        destination = packet.get("destination")
        require(destination != "epic", "meta work cannot return to its source epic")
        if isinstance(destination, str) and destination.startswith("epic:"):
            require(packet.get("source_epic") and destination != "epic:" + packet["source_epic"],
                    "meta work needs a known, different destination from its source epic")
    routed = False
    if convergence is not None:
        # With the project's config the destination is computed, not chosen: a routing
        # rule (e.g. a severity that gates a launch) or meta-work cannot be overridden.
        expected, why = route_followup(goal["value"], packet.get("labels", []), convergence)
        require(packet.get("destination") == expected,
                "destination must be %r (%s), not %r" % (expected, why, packet.get("destination")))
        routed = not why.startswith(("blocks the epic goal", "does not block"))
    problems = destination_problems(goal["value"], packet.get("destination"), packet.get("source_epic"), routed)
    require(not problems, "; ".join(problems))
    # A claim the filer did not verify cannot become a requirement: every requirement
    # cites a verified fact, and unverified directions stay a labelled hypothesis.
    facts = packet.get("verified_facts")
    require(isinstance(facts, list) and facts and all(
        isinstance(f, dict) and all(isinstance(f.get(k), str) and f[k].strip() for k in ("fact", "citation"))
        for f in facts), "follow-up needs verified_facts [{fact, citation}] (file:line, command output or primary source)")
    requirements = packet.get("requirements")
    require(isinstance(requirements, list) and requirements and all(
        isinstance(r, dict) and isinstance(r.get("text"), str) and r["text"].strip()
        and isinstance(r.get("facts"), list) and r["facts"]
        and all(isinstance(i, int) and not isinstance(i, bool) and 1 <= i <= len(facts) for i in r["facts"])
        for r in requirements),
        "every requirement cites verified_facts by number; move an unverified claim to premises_to_verify or hypothesis")
    require(packet["acceptance"] and not packet["open_questions"], "clarify incomplete follow-up; do not invent acceptance or answers")
    body = "## Requirements\n\n" + packet["goal"] + "\n\nScope: " + packet["scope"] + "\n\n"
    body += "\n".join("- " + r["text"] + " (verified: " + ", ".join("fact %d" % i for i in r["facts"]) + ")"
                       for r in requirements)
    body += "\n\n## Acceptance Criteria\n\n" + "\n".join("- [ ] " + v for v in packet["acceptance"])
    body += "\n\n## Verified facts\n\n" + "\n".join(
        "%d. %s — %s" % (i, f["fact"], f["citation"]) for i, f in enumerate(facts, 1))
    body += "\n\n## Premises to verify\n\n" + ("\n".join("- " + v for v in packet["premises_to_verify"]) or "None.")
    body += "\n\n## Hypothesis — verify before implementing\n\n" + ("\n".join("- " + v for v in packet["hypothesis"]) or "None.")
    body += "\n\n## Context\n\n" + packet["evidence"] + "\n\n" + packet["provenance"]
    body += "\n\nBlocks epic goal: " + goal["value"] + " — " + goal["reason"]
    if packet.get("surface"):
        body += "\n\n## Surface\n\n" + "\n".join("- " + v for v in packet["surface"])
    if packet.get("lands_with"):
        require(re.fullmatch(r"[A-Z][A-Z0-9]{1,9}-\d+", str(packet["lands_with"])), "lands_with must be a ticket key")
        body += "\n\nLands with: [" + packet["lands_with"] + "] — fold into that ticket's change when it starts."
    for name, heading in (("edge_cases", "Edge cases"), ("dependencies", "Blocked by")):
        body += "\n\n## " + heading + "\n\n" + ("\n".join("- " + v for v in packet[name]) or "None (explicit in accepted finding).")
    body += "\n\n## Open Questions\n\nNone.\n\n## Source\n\n" + packet["source"] + "\n"
    return {"title": packet["title"], "body": body, "provenance": packet["provenance"],
            "blocks_goal": goal["value"], "destination": packet["destination"]}


def line(text):
    """One list line. An open HTML comment would hide the rest of the comment on GitHub."""
    return " ".join(text.split()).replace("<!--", "&lt;!--")


# Code spans are left out: GitHub neither mentions nor links in them.
SIGNS = re.compile(r"\\[\\`]|(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|((?<![A-Za-z0-9_])@(?=[A-Za-z0-9])|#(?=[0-9])|\bGH-(?=[0-9]))", re.S)


def quiet(row):
    """`@name` and `#12` as plain text, by an invisible character after the sign: a review mentions nobody
    and links no other issue."""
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


def ticket_writes(kind, key, target, facts, source="", inventory=None, review=None):
    """(the ticket changes of a planned parent as journal children, criteria that have no box to tick)."""
    if kind == "ticket-status":
        calls, missing = [("merged", "move", {"to": "merged"})], []
    else:
        # The comment first: a refused tick holds up what comes after it.
        calls = [("resolution", "comment", {"kind": "resolution", "text": resolution_comment(facts, inventory, review)})]
        verdicts, missing = criterion_verdicts(source, inventory, review) if review.get("recording") else ({}, [])
        if verdicts: calls.append(("criteria", "tick", {"verdicts": verdicts}))
    return [{"name": name, "target": target, "data": {"ticket_call": {"op": op, "args": {"key": key, **args}}}}
            for name, op, args in calls], missing
