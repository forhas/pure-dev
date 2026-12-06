"""Measure the instruction bytes one notion-dev phase session loads; stdlib, Python 3.8+.

    load_chain.py --plugin-root R --phase build|review|record [--max BYTES] [--require FILE]...

prints one JSON object: {"phase", "files", "sizes", "bytes", "via", "conditional",
"other_phase", "unresolved"} and exits 1 when bytes exceeds --max or a --require file is not
in the chain (so a budget cannot be met by a gate that silently drops the phase's routine).

The chain starts at the phase's entry command (commands/ticket.md for build, commands/finalize.md
for review and record) and follows, transitively:

- every `read`/`Read` of a backticked `*.md` path (with or without `${CLAUDE_PLUGIN_ROOT}/`),
  except in a sentence that reads it through a guide (the guide's bytes stand for it),
- every `workflow.py guide --stage X`, and every further `--stage Y` in the same sentence (the
  guide's emitted bytes, run through the plugin's own workflow.py, are counted once per stage
  and its text is followed in turn),
- every skill named as `notion-dev:<skill>` (its SKILL.md).

The unit is a sentence, not a line: these files are hard-wrapped, so "read" and its path often
sit on different lines. Two exclusions, each listed rather than dropped silently:

- conditional: a sentence containing `when`, `if`, `only`, `unless` or `otherwise` (whole
  words) is a path the phase may not take; its targets go to "conditional";
- other phase: a `--phase a|b` token names the phases a heading's section, a paragraph or
  list item (by its first sentence), or a sentence is for. When none of the named phases is
  this one, that part is skipped; its targets go to "other_phase".

A heuristic, not a parser: a conditional sentence that is in fact always taken is
undercounted, so keep conditions honest in the text it reads.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ENTRIES = {"build": "commands/ticket.md", "review": "commands/finalize.md", "record": "commands/finalize.md"}
ROOT_VAR = "${CLAUDE_PLUGIN_ROOT}/"
HEADING = re.compile(r"^(#{1,6})\s")
BLOCK_START = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|\|)")
FENCE = re.compile(r"^\s*(```|~~~)")
# A sentence ends at . ! ? (not after a list number), or at one of them closed by ) ] " ' .
SENTENCE_END = re.compile(r"(?:(?<=[^\d\s][.!?])|(?<=[.!?][)\]\"']))\s+(?=[A-Z`*(\[])")
CONDITIONAL = re.compile(r"\b(?:when|if|only|unless|otherwise)\b", re.I)
READ = re.compile(r"(?<!never )(?<!not )\bread\b(?![-\w])(?! by\b)", re.I)
MD_PATH = re.compile(r"`([^`\s]+\.md)`")
GUIDE = re.compile(r"workflow\.py\"? guide --stage ([a-z]+)")
STAGE = re.compile(r"--stage ([a-z]+)")
SKILL = re.compile(r"(?<![/\w])notion-dev:([a-z][a-z-]*)")
PHASE = re.compile(r"--phase[ =]([a-z]+(?:\|[a-z]+)*)")


def phases_named(text):
    named = set()
    for match in PHASE.finditer(text):
        named.update(match.group(1).split("|"))
    return named


def other_phase(text, phase):
    named = phases_named(text)
    return bool(named) and phase not in named


def strip_frontmatter(text):
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5:]
    return text


def blocks(text, phase):
    """Yield (block_text, skipped) pairs: paragraphs, list items, table rows, code lines."""
    skip_level = None
    current = []
    fenced = False

    def flush():
        if current:
            joined = " ".join(line.strip() for line in current)
            current.clear()
            return joined
        return None

    for line in strip_frontmatter(text).split("\n"):
        heading = HEADING.match(line)
        if heading and not fenced:
            done = flush()
            if done is not None:
                yield done, skip_level is not None
            level = len(heading.group(1))
            if skip_level is not None and level <= skip_level:
                skip_level = None
            if skip_level is None and other_phase(line, phase):
                skip_level = level
            yield line, skip_level is not None
            continue
        if FENCE.match(line):
            done = flush()
            if done is not None:
                yield done, skip_level is not None
            fenced = not fenced
            continue
        if fenced:
            yield line, skip_level is not None
            continue
        if not line.strip() or BLOCK_START.match(line):
            done = flush()
            if done is not None:
                yield done, skip_level is not None
        if line.strip():
            current.append(line)
    done = flush()
    if done is not None:
        yield done, skip_level is not None


def targets(sentence):
    found = [("guide", m.group(1)) for m in GUIDE.finditer(sentence)]
    if found:  # "guide --stage dispatch ... and `--stage review`": one sentence, two guides
        found = [("guide", m.group(1)) for m in STAGE.finditer(sentence)]
    if READ.search(sentence) and not found:
        found += [("file", m.group(1)) for m in MD_PATH.finditer(sentence)]
    found += [("skill", m.group(1)) for m in SKILL.finditer(sentence)]
    return found


def scan(text, phase):
    """Return (taken, conditional, gated) target lists for one loaded text."""
    taken, conditional, gated = [], [], []
    for block, skipped in blocks(text, phase):
        sentences = SENTENCE_END.split(block)
        block_gated = skipped or other_phase(sentences[0], phase)
        for sentence in sentences:
            for target in targets(sentence):
                if block_gated or other_phase(sentence, phase):
                    gated.append((target, sentence))
                elif CONDITIONAL.search(sentence):
                    conditional.append((target, sentence))
                else:
                    taken.append((target, sentence))
    return taken, conditional, gated


def resolve(root, source, kind, name):
    if kind == "skill":
        path = root / "skills" / name / "SKILL.md"
        return path if path.is_file() else None
    if name.startswith(ROOT_VAR):
        path = root / name[len(ROOT_VAR):]
        return path if path.is_file() else None
    bases = []
    if source is not None:
        bases.append(source.parent)
        parts = source.relative_to(root).parts
        if len(parts) > 2 and parts[0] == "skills":
            bases.append(root / "skills" / parts[1])
    bases += [root, root / "skills", root / "references"]
    for base in bases:
        path = base / name
        if path.is_file():
            return path.resolve()
    return None


def guide_text(root, stage):
    done = subprocess.run([sys.executable, str(root / "scripts" / "workflow.py"), "guide", "--stage", stage],
                          capture_output=True)
    if done.returncode != 0:
        return None
    return done.stdout


def measure(root, phase):
    root = Path(root).resolve()
    entry = (root / ENTRIES[phase]).resolve()
    files, sizes, total = [], {}, 0
    conditional, gated, unresolved = {}, {}, []
    seen = set()
    via = {}
    queue = [("file", entry, None, None)]
    while queue:
        kind, path, label, why = queue.pop(0)
        key = label or path
        if key in seen:
            continue
        seen.add(key)
        if kind == "guide":
            data = guide_text(root, label[len("workflow.py guide --stage "):])
            if data is None:
                unresolved.append(label)
                continue
            source = root / "references" / "guide"
            name = label
        else:
            data = path.read_bytes()
            source = path
            name = path.relative_to(root).as_posix()
        files.append(name)
        if why:
            via[name] = why
        sizes[name] = len(data)
        total += len(data)
        taken, maybe, other = scan(data.decode("utf-8"), phase)

        def located(target):
            tkind, tname = target
            if tkind == "guide":
                return "guide", None, "workflow.py guide --stage " + tname
            found = resolve(root, source, tkind, tname)
            return tkind, found, None

        for target, sentence in taken:
            tkind, found, glabel = located(target)
            why = name + ": " + sentence[:200]
            if tkind == "guide":
                queue.append(("guide", None, glabel, why))
            elif found is None:
                if target[0] == "file":
                    unresolved.append(name + " -> " + target[1])
            else:
                queue.append(("file", found, None, why))
        for bucket, items in ((conditional, maybe), (gated, other)):
            for target, sentence in items:
                tkind, found, glabel = located(target)
                if tkind == "skill" and found is None:
                    continue
                shown = glabel or (found.relative_to(root).as_posix() if found else target[1])
                bucket.setdefault(shown, name + ": " + sentence[:200])
    return {
        "phase": phase,
        "files": files,
        "sizes": sizes,
        "bytes": total,
        "via": via,
        "conditional": {k: v for k, v in sorted(conditional.items()) if k not in sizes},
        "other_phase": {k: v for k, v in sorted(gated.items()) if k not in sizes},
        "unresolved": unresolved,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--plugin-root", required=True)
    parser.add_argument("--phase", required=True, choices=sorted(ENTRIES))
    parser.add_argument("--max", type=int, help="exit 1 when the chain exceeds this many bytes")
    parser.add_argument("--require", action="append", default=[],
                        help="plugin-relative file the chain must contain (repeatable); exit 1 otherwise")
    args = parser.parse_args(argv)
    result = measure(args.plugin_root, args.phase)
    out = json.dumps(result, indent=2, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(out.encode("utf-8"))
    problems = []
    if args.max is not None and result["bytes"] > args.max:
        problems.append("over budget: %d > %d bytes" % (result["bytes"], args.max))
    problems += ["not in the chain: " + name for name in args.require if name not in result["sizes"]]
    for problem in problems:
        sys.stderr.buffer.write((problem + "\n").encode("utf-8"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
