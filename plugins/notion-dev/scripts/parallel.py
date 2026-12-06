"""Which tickets may run together under `/notion-dev:run-epic --parallel` (spec §5.5, parallel).

Deterministic and fail-closed. Two tickets share a batch only when neither is blocked by the
other (`## Blocked by`) and their declared surfaces are disjoint. Two surface globs overlap when
either matches the other's literal prefix (the part before its first wildcard) or one literal
prefix starts with the other; two surfaces that both reach the same `parallel.hotFiles` glob
(either matches the other's literal prefix) overlap too. A ticket with no declared surface
overlaps everything, so it always runs alone. Matching is `lanes.glob_regex`: forward slashes,
case ignored, a directory covers everything under it.
"""
import re

from lanes import glob_regex, norm
from runtime import Invalid, require

DEFAULT_MAX_CONCURRENT = 2
WILDCARD = re.compile(r"[*?\[]")


def settings(config):
    """`parallel.maxConcurrent` (an int ≥ 1, default 2) and `parallel.hotFiles` (globs)."""
    block = (config or {}).get("parallel") or {}
    require(isinstance(block, dict), "parallel must be an object")
    limit = block.get("maxConcurrent", DEFAULT_MAX_CONCURRENT)
    require(type(limit) is int and limit >= 1, "parallel.maxConcurrent must be an integer of at least 1, not " +
            repr(limit))
    hot = block.get("hotFiles", [])
    require(isinstance(hot, list) and all(isinstance(g, str) and g.strip() for g in hot),
            "parallel.hotFiles must be a list of globs")
    return {"max_concurrent": limit, "hot_files": hot}


def literal(pattern):
    """The glob's literal prefix: everything before its first wildcard, normalised as lanes.py does."""
    text = norm(pattern).casefold().lstrip("/")
    found = WILDCARD.search(text)
    return text[:found.start()] if found else text


def reaches(a, b):
    """Either glob matches the other's literal prefix."""
    return bool(glob_regex(a).match(literal(b)) or glob_regex(b).match(literal(a)))


def overlap(a, b):
    """Two surface globs may name a common file. Over-approximates: never a false 'disjoint'."""
    first, second = literal(a), literal(b)
    return reaches(a, b) or first.startswith(second) or second.startswith(first)


def compatible(one, other, hot_files=()):
    if not one["surface"] or not other["surface"]:
        return False
    if any(overlap(a, b) for a in one["surface"] for b in other["surface"]):
        return False
    touches = lambda ticket, hot: any(reaches(glob, hot) for glob in ticket["surface"])
    return not any(touches(one, hot) and touches(other, hot) for hot in hot_files)


def checked(tickets):
    require(isinstance(tickets, list), "tickets must be a JSON list of {key, blocked_by, surface}")
    seen, out = set(), []
    for item in tickets:
        require(isinstance(item, dict), "each ticket is an object {key, blocked_by, surface}")
        key = item.get("key")
        require(isinstance(key, str) and key.strip(), "each ticket names its key")
        require(key not in seen, "ticket " + key + " is listed twice")
        seen.add(key)
        blocked, surface = item.get("blocked_by", []), item.get("surface", [])
        for name, value in (("blocked_by", blocked), ("surface", surface)):
            require(isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value),
                    key + ": " + name + " must be a list of strings")
        out.append({"key": key, "blocked_by": blocked, "surface": surface})
    return out


def batches(tickets, hot_files=(), limit=None):
    """Tickets in batches, each runnable together; a ticket's batch follows every in-set blocker's.

    Input order is the priority: each ticket, once its blockers are placed, joins the earliest
    batch after theirs that has room (`limit`) and holds nothing it conflicts with. Blockers
    outside the set are the caller's: it passes only tickets whose other blockers are resolved.
    """
    tickets = checked(tickets)
    require(isinstance(hot_files, (list, tuple)) and all(isinstance(g, str) for g in hot_files),
            "hot files must be a list of globs")
    require(limit is None or (type(limit) is int and limit >= 1), "limit must be an integer of at least 1")
    keys = {t["key"] for t in tickets}
    placed, out, pending = {}, [], list(tickets)
    while pending:
        ready = next((t for t in pending if all(b in placed or b not in keys for b in t["blocked_by"])), None)
        if ready is None:
            raise Invalid("blocked-by cycle among " + ", ".join(t["key"] for t in pending))
        pending.remove(ready)
        index = max([placed[b] + 1 for b in ready["blocked_by"] if b in placed] or [0])
        while index < len(out) and not ((limit is None or len(out[index]) < limit)
                                        and all(compatible(ready, o, hot_files) for o in out[index])):
            index += 1
        if index == len(out):
            out.append([])
        out[index].append(ready)
        placed[ready["key"]] = index
    return [[t["key"] for t in batch] for batch in out]
