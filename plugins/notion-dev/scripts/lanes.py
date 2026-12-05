"""Lane classification: product (full process) or internal (tooling/CI/docs/ops; light process).

Deterministic. `internal` iff the ticket's type is the configured Internal label AND no changed
path matches `lanes.highRiskPaths`; everything else is `product`. A caller-supplied lane can
only move toward safety: an override to `internal` never survives a high-risk path, and never
makes a non-internal ticket internal.
"""
import json
from pathlib import Path
import re
import subprocess

DEFAULT_INTERNAL_LABEL = "Internal"


def norm(path):
    path = str(path).replace("\\", "/")
    return path[2:] if path.startswith("./") else path


def glob_regex(pattern):
    """Fail-closed glob: case-insensitive, a leading `/` is dropped, and a match on a directory
    (`src`, `src/`) covers everything under it. `**` crosses directories, `*` and `?` stay inside
    one, `**/` also matches zero directories. Every rule can only add matches, i.e. more product."""
    pattern = norm(pattern).casefold().lstrip("/")
    pattern = pattern.rstrip("/") or pattern
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i): out.append("(?:.*/)?"); i += 3
        elif pattern.startswith("**", i): out.append(".*"); i += 2
        elif pattern[i] == "*": out.append("[^/]*"); i += 1
        elif pattern[i] == "?": out.append("[^/]"); i += 1
        else: out.append(re.escape(pattern[i])); i += 1
    return re.compile("^(?:" + "".join(out) + ")(?:/.*)?$")


def risky(config, paths):
    globs = [glob_regex(g) for g in (config.get("lanes") or {}).get("highRiskPaths", [])]
    return [p for p in map(norm, paths) if any(g.match(p.casefold()) for g in globs)]


def internal_label(config):
    return ((config.get("ticketSystem") or {}).get("typeMap") or {}).get("internal", DEFAULT_INTERNAL_LABEL)


def classify(config, ticket_type, paths=(), override=None):
    label = internal_label(config)
    hits = risky(config, paths)
    typed = str(ticket_type or "").strip().casefold() in (label.casefold(), "internal")
    if hits:
        return {"lane": "product", "reason": "high-risk path touched: " + hits[0]}
    if override == "product":
        return {"lane": "product", "reason": "lane override to product"}
    if typed:
        return {"lane": "internal", "reason": "ticket type is " + label + ", no high-risk path"}
    return {"lane": "product", "reason": "ticket type is not " + label}


def changed_paths(project, base, head):
    raw = subprocess.check_output(["git", "-C", str(project), "diff", "--name-only", "--no-renames", "-z", base + "..." + head])
    return [norm(p) for p in raw.decode("utf-8").split("\0") if p]


def load_config(project):
    path = Path(project) / ".claude/notion-dev.config.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def recheck(project, base, head, lane, config=None):
    """Re-check a recorded lane against the actual diff; only internal can be upgraded."""
    config = load_config(project) if config is None else config
    paths = changed_paths(project, base, head)
    hits = risky(config, paths) if lane == "internal" else []
    return {"lane": "product" if hits else lane, "changed": bool(hits), "paths": paths}
