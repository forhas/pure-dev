#!/usr/bin/env python3
"""The checked handoff a build phase leaves for the fresh session that reviews it.

`context.md` must carry `## Decisions` and `## Rejected alternatives`, each with at least one
non-empty bullet, and must name every changed file outside the project's generated paths --
unless a `## Decisions` bullet says `no non-obvious choices`. The script checks presence and
non-emptiness; whether the listing is any good stays the model's judgment. Standard library
only; run with knowledge.python.
"""
import os
from pathlib import Path
import re
import sys

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))

SECTIONS = ("## Decisions", "## Rejected alternatives")
NO_CHOICES = "no non-obvious choices"
BULLET = re.compile(r"^\s*(?:[-*+]|[0-9]+[.)])\s+(\S.*)$")
HEADING = re.compile(r"^#{1,6}\s")
FENCE = re.compile(r"^\s*(```|~~~)")


def sections(text):
    """Heading line (exact, trailing space ignored) -> the bullet texts under it."""
    found, current, fenced = {}, None, False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
        elif fenced:
            continue
        elif HEADING.match(line):
            current = line.rstrip()
            found.setdefault(current, [])
        elif current is not None:
            bullet = BULLET.match(line)
            if bullet:
                found[current].append(bullet.group(1).strip())
    return found


def check(context_path, diff_names, generated=()):
    """{"passed", "missing"}: what the handoff still lacks, in a stable order."""
    from scope import is_generated
    path = Path(context_path)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    found = sections(text)
    missing = []
    for heading in SECTIONS:
        if heading not in found:
            missing.append(heading)
        elif not found[heading]:
            missing.append("a bullet under " + heading)
    declared = any(NO_CHOICES in bullet.casefold() for bullet in found.get(SECTIONS[0], []))
    if not declared:
        for name in diff_names:
            name = str(name).replace("\\", "/")
            if not is_generated(name, list(generated)) and not named(name, text) and name not in missing:
                missing.append(name)
    return {"passed": not missing, "missing": missing}


def named(path, text):
    """`path` appears whole: `src/app.py` does not name `app.py`, nor `app.py.bak` name `app.py`.

    No path character may precede it except one leading `./` (itself not preceded by a path
    character, so `../src/app.py` and `lib/src/app.py` still name something else); after it,
    neither a path character nor a further extension. A sentence's closing period still ends
    it. Windows separators in the text read as `/`, as the changed names already do.
    """
    text = text.replace("\\", "/")
    pattern = r"(?:^|(?<=[^\w./-]))(?:\./)?" + re.escape(path) + r"(?![\w/-]|\.\w)"
    return re.search(pattern, text, re.M) is not None
