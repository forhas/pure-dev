"""Pure rendering/building of authorized writes. No network, credentials or execution.

The adapter still establishes live scope/schema/authority. Exact old_str edits let
the provider reject changed anchors; this is not a transactional page revision API.
"""
import json
import re
import math

from host_capture import page_response
from runtime import require


def notion_source(response, ignored_properties):
    """Canonicalize a complete notion-fetch response, never a query/status projection.

    The MCP's `as of` value describes page editing, not the time of the network read.
    Keep ALL body text and unknown properties. Only configured status/PR properties
    are non-requirement metadata; never strip sections just because of their headings.
    """
    value = response
    for _ in range(5):
        require(not isinstance(value, dict) or not any(value.get(k) for k in ("isError", "truncated", "has_more")),
                "failed or incomplete fetch cannot establish full-source freshness")
        if isinstance(value, str):
            value = json.loads(value)
        elif isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict) and value[0].get("type") == "text":
            value = value[0]["text"]
        elif isinstance(value, dict) and "content" in value and not value.get("isError"):
            value = value["content"]
        else:
            break
    require(isinstance(value, dict) and isinstance(value.get("metadata"), dict) and value["metadata"].get("type") == "page"
            and isinstance(value.get("title"), str) and isinstance(value.get("text"), str),
            "requires the complete raw notion-fetch page response, not rows/status or a summary")
    text = value["text"].replace("\r\n", "\n")
    page = re.search(r'<page\s+url="([^"]+)"[^>]*>', text)
    ids = lambda url: re.findall(r"[0-9a-f]{32}", str(url).lower().replace("-", ""))
    require(page is not None and ids(page[1]) and ids(value.get("url")) == ids(page[1]),
            "full page identity missing or inconsistent")
    properties = re.findall(r"<properties>\s*(.*?)\s*</properties>", text, re.S)
    bodies = re.findall(r"<content>\n?(.*?)</content>\s*</page>", text, re.S)
    require(len(properties) == len(bodies) == 1 and "<truncated" not in text.lower(),
            "full page properties/content required; incomplete fetch is not evidence")
    props = json.loads(properties[0])
    require(isinstance(props, dict), "page properties must be an object")
    source = "# " + value["title"] + "\n\n" + json.dumps(
        {k: v for k, v in props.items() if k not in ignored_properties and k != "url"},
        ensure_ascii=False, sort_keys=True, indent=2) + "\n\n" + bodies[0]
    return ids(page[1])[-1], source.encode("utf-8"), props


def page_id(value):
    # Match whole dashed or 32-hex tokens; stripping hyphens first would join a
    # hex-ending title slug to the UUID and shift it.
    text = str(value).lower()
    dashed = re.findall(r"(?<![0-9a-f])[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}(?![0-9a-f])", text)
    ids = {d.replace("-", "") for d in dashed} | set(re.findall(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", text))
    require(len(ids) == 1, "expected one exact Notion page UUID or URL")
    return ids.pop()


def page_data(response):
    response = page_response(response)
    identity, _, props = notion_source(response, [])
    body = re.findall(r"<content>\n?(.*?)</content>\s*</page>", response["text"].replace("\r\n", "\n"), re.S)[0]
    return {"page": identity, "url": response["url"], "properties": props, "content": body}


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


def section_edits(body, sections):
    """Preserve existing human content/heading attributes, append only owned facts.

    One update_content batch for existing sections and one append for missing ones.
    Unknown block structures must use the existing adapter, not a guessed replacement.
    """
    require(isinstance(sections, dict) and sections, "sections must be a nonempty heading/content object")
    headings = section_headings(body)
    updates, additions = [], []
    for name, content in sections.items():
        require(isinstance(name, str) and name.strip() and not any(c in name for c in "\r\n{}"), "invalid heading")
        require(isinstance(content, str) and content.strip(), "section content must be nonempty")
        require(not re.search(r"^#{1,2} ", content, re.M), "section content cannot introduce peer headings")
        matches = [(i, h) for i, h in enumerate(headings)
                   if re.sub(r"\s*\{[^{}]*\}\s*$", "", h[1]).strip().casefold() == name.casefold()]
        require(len(matches) <= 1, "ambiguous duplicate heading; reconcile with adapter")
        if matches:
            i, h = matches[0]
            old = body[h.start():headings[i + 1].start() if i + 1 < len(headings) else len(body)]
            require(body.count(old) == 1, "section anchor is not unique")
            require(content.strip() not in old, "section content already present; reconcile instead of appending again")
            updates.append({"old_str": old, "new_str": old.rstrip() + "\n\n" + content.rstrip() + "\n\n"})
        else:
            color = {"Implementation": "blue", "Merged": "green", "Resolution Log": "purple", "Tasks": "blue"}.get(name)
            # A `{color}` suffix written through insert_content is stored as literal text; the block tag applies.
            heading = '<h2 color="' + color + '">' + name + "</h2>" if color else "## " + name
            additions.append(("---\n\n" if name in {"Implementation", "Merged"} else "") + heading + "\n\n" + content.rstrip())
    calls = []
    if updates: calls.append({"command": "update_content", "content_updates": updates})
    if additions: calls.append({"command": "insert_content", "position": {"type": "end"}, "content": "\n\n" + "\n\n".join(additions)})
    return calls


def section_headings(body):
    """A heading quoted in a fenced example is not a page section."""
    # An inline `<code>x</code>` span on one line hides no heading; only an unclosed or multi-line block does.
    require(not re.search(r"<code\b", re.sub(r"<code\b[^>\n]*>[^\n]*?</code>", "", body, flags=re.I), re.I),
            "HTML code blocks require adapter parsing")
    headings, fence = [], None
    for line in re.finditer(r"^.*(?:\n|$)", body, re.M):
        marker = re.match(r"[ \t]*(`{3,}|~{3,})", line[0])
        if marker:
            token = marker[1]
            if fence is None: fence = token
            elif token[0] == fence[0] and len(token) >= len(fence) and not line[0][marker.end():].strip(): fence = None
            continue
        if fence is None:
            h = re.compile(r"(?:## |<h2\b[^>]*>)([^\n]+?)(?:</h2>)?(?=\n|$)\n?").match(body, line.start())
            if h: headings.append(h)
    require(fence is None, "unclosed code fence; reconcile content before writing")
    return headings


def ticket_sections(facts, inventory, review):
    """Derive resolution facts once from the accepted result, never an author recap."""
    require(isinstance(review, dict) and isinstance(review.get("recording"), dict),
            "canonical recording unavailable; use explicit unknown-coverage recovery through the adapter")
    recording = review["recording"]
    verdicts = {v["id"]: v for v in review["requirements"]}
    coverage = []
    for item in inventory["items"]:
        v = verdicts[item["id"]]
        # The requirement text already lives on this page. Keep the evidence and
        # disposition, not a second copy of the authoritative requirement paragraph.
        coverage.append("- " + item["id"] + " — " + v["verdict"] + "\n  Evidence: " + v["citation"])
    details = ["**PR:** " + facts["pr_url"], "**Completeness**\n\n" + "\n".join(coverage)]
    for name in ("claims", "caveats", "triage"):
        audit = review[name]
        if audit["status"] != "checked" or audit["findings"]:
            details.append("**" + name.title() + " — " + audit["status"] + "**\n\n" + audit["evidence"] + "\n" +
                "\n".join("- " + f["finding"] + " — " + f["disposition"] + ": " + f["rationale"] for f in audit["findings"]))
    if review["blocking_findings"]:
        details.append("**Unresolved mandatory findings**\n\n" + "\n".join("- " + f for f in review["blocking_findings"]))
    for field, title in (("technical_delta", "Implementation"), ("claim_corrections", "Accepted corrections"), ("release_obligations", "Release obligations")):
        entries = recording[field]
        if entries:
            values = [e["fact"] + "\n  Evidence: " + e["evidence"] if isinstance(e, dict) else e for e in entries]
            details.append("**" + title + "**\n\n" + "\n".join("- " + v for v in values))
    # Compact generated merge facts, not a second narration of the implementation.
    def cell(value):
        return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    rows = [("PR", facts["pr_url"]), ("Merge commit", facts["merge_sha"]),
            ("Merge strategy", facts["strategy"]), ("Base branch", facts["base"]), ("Merged at", facts["merged_at"])]
    merged = '<callout icon="✅" color="green_bg">Merged; release obligations remain as recorded above.</callout>\n\n'
    merged += '<table header-row="true">\n<tr><td>Field</td><td>Value</td></tr>\n'
    merged += "\n".join("<tr><td>" + name + "</td><td>" + cell(value) + "</td></tr>" for name, value in rows) + "\n</table>"
    return {"Implementation": '<callout icon="🔨" color="blue_bg">Merged implementation record.</callout>\n\n' + "\n\n".join(details), "Merged": merged}


WRITE_TOOLS = {"mcp__notion__notion-update-page", "mcp__notion__notion-create-pages"}


def equivalent_write(expected, actual):
    """Version-1 equivalence, only three observed Notion serialization differences: an absent versus
    false `allow_async` on an update-page or create-pages call, and one final newline on insert_content.

    Never normalize anchors, property values, page IDs, internal whitespace or code.
    This predicate alone is NOT permission to confirm a write: readback is required.
    """
    if expected == actual: return True
    if expected.get("name") not in WRITE_TOOLS or actual.get("name") != expected["name"]:
        return False
    if not isinstance(expected.get("input"), dict) or not isinstance(actual.get("input"), dict): return False
    left, right = dict(expected["input"]), dict(actual["input"])
    for args in (left, right):
        if args.get("allow_async") is False: args.pop("allow_async")
    if left == right: return True
    if left.get("command") != "insert_content" or right.get("command") != "insert_content": return False
    a, b = left.pop("content", None), right.pop("content", None)
    return (left == right and isinstance(a, str) and isinstance(b, str)
            and (a == b + "\n" or b == a + "\n"))


def same_property(live, wanted):
    """notion-fetch returns a title property markdown-escaped (`\_`, `\[`); the written value is plain."""
    return live == wanted or (isinstance(live, str) and
                              re.sub(r"\\([\\`*_{}\[\]()<>#+.!|~$^-])", r"\1", live) == wanted)


def write_effect_present(arguments, page):
    """Conservative readback: unsupported provider reformatting remains unknown."""
    if page["page"] != page_id(arguments["page_id"]): return False
    command = arguments.get("command")
    if command == "update_properties":
        values = arguments.get("properties", {})
        return bool(values) and all(same_property(page["properties"].get(k), v) for k, v in values.items())
    body = page["content"]
    if command == "insert_content":
        content = arguments.get("content", "")
        if content.endswith("\n"): content = content[:-1]
        return bool(content.strip()) and body.count(content) == 1
    if command == "update_content":
        edits = arguments.get("content_updates", [])
        return bool(edits) and all(isinstance(e.get("new_str"), str) and e["new_str"].strip()
            and body.count(e["new_str"]) == 1 and (e["old_str"] == e["new_str"] or e["old_str"] not in body)
            for e in edits)
    return False


def acceptance_edits(body, inventory, review):
    """Tick exact existing criterion text, never reconstruct/rewrite the definition of done."""
    headings = section_headings(body)
    matches = [(i, h) for i, h in enumerate(headings)
               if re.sub(r"\s*\{[^{}]*\}\s*$", "", h[1]).strip().casefold() == "acceptance criteria"]
    require(len(matches) <= 1, "ambiguous Acceptance Criteria section")
    if not matches: return []
    i, h = matches[0]
    section = body[h.end():headings[i + 1].start() if i + 1 < len(headings) else len(body)]
    verdicts = {v["id"]: v["verdict"] for v in review["requirements"]}
    edits = []
    for item in inventory["items"]:
        if item["kind"] != "acceptance": continue
        pattern = r"(?m)^- \[([ xX])\] " + re.escape(item["text"]) + r"$"
        lines = list(re.finditer(pattern, section))
        require(len(lines) == 1, "criterion not an exact unique checkbox; use adapter without paraphrasing")
        old = lines[0][0]
        require(body.count(old) == 1, "criterion anchor is not unique on page")
        if verdicts[item["id"]] == "unverified": continue  # unknown never overwrites a human tick
        new = "- [" + ("x" if verdicts[item["id"]] == "met" else " ") + "] " + item["text"]
        if old != new: edits.append({"old_str": old, "new_str": new})
    return edits


def build_writes(kind, target, data, config, page, spec, inventory=None, review=None):
    """Return exact host_call objects for the existing journal's child protocol."""
    require(isinstance(spec, dict), "builder spec must be an object")
    require(page["page"] == page_id(target), "recording snapshot belongs to another target")
    for prop, expected in config.get("ticketSystem", {}).get("scopeProperties", {}).items():
        require(prop not in page["properties"] or page["properties"][prop] == expected, "recording page violates project scope")
    calls = []
    if kind == "ticket-status":
        require(not spec, "ticket-status derives its configured mapping, not a caller override")
        cfg = config.get("ticketSystem", {})
        prop = cfg.get("statusProperty", "Status")
        require(prop in page["properties"], "configured status property missing; revalidate live schema")
        status = cfg.get("statusMap", {}).get("implemented", "Implemented")
        require(isinstance(status, str) and status.strip(), "invalid implemented status mapping")
        live = page["properties"][prop]
        protected = [cfg.get("statusMap", {}).get(k, default) for k, default in (("done", "Done"), ("cancelled", "Cancelled"))]
        require(not isinstance(live, str) or live.casefold() == status.casefold()
                or all(not isinstance(v, str) or live.casefold() != v.casefold() for v in protected),
                "live ticket is done/cancelled; reconcile authority, never regress its status")
        calls = [{"command": "update_properties", "properties": {prop: status}}]
    elif kind == "ticket-resolution":
        require(not spec, "ticket-resolution derives accepted facts, not a caller narrative")
        calls = section_edits(page["content"], ticket_sections(data, inventory, review))
        edits = acceptance_edits(page["content"], inventory, review)
        if edits:
            update = next((c for c in calls if c["command"] == "update_content"), None)
            if update: update["content_updates"] = edits + update["content_updates"]
            else: calls.insert(0, {"command": "update_content", "content_updates": edits})
    else:
        raise ValueError("no provider builder for " + kind + "; retain its existing executor")
    return [{"name": "write-" + str(i + 1), "target": page["url"],
             "data": {"host_call": {"name": "mcp__notion__notion-update-page", "input": {"page_id": page["page"], **call}}}}
            for i, call in enumerate(calls)]
