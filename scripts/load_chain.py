"""Measure the instruction bytes one notion-dev phase session loads; stdlib, Python 3.8+.

    load_chain.py --plugin-root R --phase build|review|record|status [--max BYTES] [--require FILE]...

prints one JSON object: {"phase", "entry", "files", "sizes", "bytes", "via", "conditional",
"other_phase", "unresolved"} and exits 1 when bytes exceeds --max or a --require file is not
in the chain (so a budget cannot be met by a gate that silently drops the phase's routine).

The chain starts at the phase's entry (commands/work.md and the reference its action names: finish-run.md
for review and record; for build the larger of run-ticket.md alone and after pick-ticket.md;
commands/status.md for status) and follows, transitively:

- every backticked `*.md` path (with or without `${CLAUDE_PLUGIN_ROOT}/`) in a sentence with a
  reading verb — read(s), load(s), follow(s), consult(s), per — except in a sentence that reads
  it through a guide (the guide's bytes stand for it); "never/not read", "read by" and
  "read-only" are not reads,
- every `workflow.py guide --stage X`, and every further `--stage Y` in the same sentence (the
  guide's emitted bytes, run through the plugin's own workflow.py, are counted once per stage
  and its text is followed in turn),
- every skill (a directory under `skills/` with a SKILL.md), named bare or as
  `notion-dev:<skill>`, right after invoke(s), run(s), call(s), through, via, use(s), using,
  with, per or "pass of" (optionally "the"/"its"): its SKILL.md, plus, when an operation word follows the
  name ("invoke epic-doc record"), the references its router table names for that operation (a
  row may list several operations, `a / b / c`, and several references).
  A skill merely cited ("decided by the triage in `notion-dev:review-and-merge` `## 2`") is
  not loaded.

The unit is a sentence, not a line: these files are hard-wrapped, so "read" and its path often
sit on different lines. Two exclusions, each listed rather than dropped silently:

- conditional: a sentence containing `when`, `if`, `only`, `unless` or `otherwise` (whole
  words), or recording an issue-log signature (a backticked `kind:name`, which names the
  failure it is recorded on), is a path the phase may not take; its targets go to
  "conditional";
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

WORK, RUN, FINISH = "commands/work.md", "references/run-ticket.md", "references/finish-run.md"
ENTRIES = {"build": [[WORK, RUN], [WORK, "references/pick-ticket.md", RUN]],
           "review": [[WORK, FINISH]], "record": [[WORK, FINISH]],
           "status": [["commands/status.md"]]}
ROOT_VAR = "${CLAUDE_PLUGIN_ROOT}/"
HEADING = re.compile(r"^(#{1,6})\s")
BLOCK_START = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|\|)")
FENCE = re.compile(r"^\s*(```|~~~)")
# A sentence ends at . ! ? (not after a list number or "e.g."/"i.e."), or at one of them closed
# by ) ] " ' .
SENTENCE_END = re.compile(r"(?:(?<=[^\d\s][.!?])(?<!e\.g\.)(?<!i\.e\.)|(?<=[.!?][)\]\"']))\s+(?=[A-Z`*(\[])")
CONDITIONAL = re.compile(r"\b(?:when|if|only|unless|otherwise)\b", re.I)
# A sentence that records an issue-log signature (`missing-property:prProperty`) is a failure
# branch: the signature names the condition it is recorded on.
SIGNATURE = re.compile(r"`(?!notion-dev:)[a-z]+(?:-[a-z]+)*:[A-Za-z0-9<>_-]+`")
# Not a reading instruction: "never/not read", "read by", "read-only", and a past-tense report
# ("it read `false`", "was read", "had read") or a read followed by the value it returned.
READ = re.compile(r"(?<!never )(?<!not )(?<!it )(?<!they )(?<!was )(?<!were )(?<!had )(?<!has )(?<!have )"
                  r"\b(?:reads?|loads?|follows?|consults?|per)\b(?![-\w])(?! by\b)(?!\s+[`\"'*]*(?:true|false|null)\b)", re.I)
SKILL_VERB = (r"\b(?:invokes?|runs?|calls?|through|via|uses?|using|with|per|pass of)\s+(?:the\s+|its\s+)?`?"
              r"(?:notion-dev:)?")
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


def bare_skills(root):
    """`<verb> <skill>` for every skill directory of this plugin, or None when it has none."""
    names = sorted((p.name for p in (Path(root) / "skills").iterdir() if (p / "SKILL.md").is_file()),
                   key=len, reverse=True) if (Path(root) / "skills").is_dir() else []
    if not names:
        return None
    return re.compile(SKILL_VERB + "(" + "|".join(map(re.escape, names)) + r")(?![\w-]|\.\w)`?"
                      r"(?:\s+`?([a-z][\w-]*))?", re.I)


def operation_files(skill_md, operation):
    """The references an operation-router SKILL.md's table names for `operation`: every backticked
    `*.md` in the rest of the row whose first cell lists it, alone or among `a / b / c`."""
    found = []
    for line in skill_md.read_text(encoding="utf-8").split("\n"):
        cells = line.split("|")
        if len(cells) > 2 and any(re.match(r"\s*[`*]*" + re.escape(operation) + r"\b", name, re.I)
                                  for name in cells[1].split("/")):
            found += MD_PATH.findall("|".join(cells[2:]))
    return found


def targets(sentence, bare=None):
    found = [("guide", m.group(1)) for m in GUIDE.finditer(sentence)]
    if found:  # "guide --stage dispatch ... and `--stage review`": one sentence, two guides
        found = [("guide", m.group(1)) for m in STAGE.finditer(sentence)]
    # A table row names files; it is not a reading instruction ("| read | `read.md` |" is an
    # operation router row, followed only through the operation a caller invokes).
    if READ.search(sentence) and not found and not sentence.lstrip().startswith("|"):
        found += [("file", m.group(1)) for m in MD_PATH.finditer(sentence)]
    if bare is not None:
        for m in bare.finditer(sentence):
            target = ("skill", m.group(1).lower() + "|" + (m.group(2) or ""))
            if target not in found:
                found.append(target)
    return found


def scan(text, phase, bare=None):
    """Return (taken, conditional, gated) target lists for one loaded text."""
    taken, conditional, gated = [], [], []
    for block, skipped in blocks(text, phase):
        sentences = SENTENCE_END.split(block)
        block_gated = skipped or other_phase(sentences[0], phase)
        for sentence in sentences:
            for target in targets(sentence, bare):
                if block_gated or other_phase(sentence, phase):
                    gated.append((target, sentence))
                elif CONDITIONAL.search(sentence) or SIGNATURE.search(sentence):
                    conditional.append((target, sentence))
                else:
                    taken.append((target, sentence))
    return taken, conditional, gated


def resolve(root, source, kind, name):
    if kind == "skill":
        path = root / "skills" / name.split("|")[0] / "SKILL.md"
        return path if path.is_file() else None
    if name.startswith(ROOT_VAR):
        path = root / name[len(ROOT_VAR):]
        return path if path.is_file() else None
    bases = []
    if source is not None:
        bases.append(source.parent)
        parts = source.relative_to(root).parts
        if len(parts) > 2 and parts[0] == "skills":
            bases += [root / "skills" / parts[1], root / "skills" / parts[1] / "references"]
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
    return done.stdout.replace(b"\r\n", b"\n")    # the agent reads LF; Windows stdout may add CR


def measure(root, phase):
    """The phase's chain; for several possible entries, the largest."""
    results = [chain(root, phase, entries) for entries in ENTRIES[phase]]
    return max(results, key=lambda r: r["bytes"])


def chain(root, phase, entries):
    root = Path(root).resolve()
    bare = bare_skills(root)
    files, sizes, total = [], {}, 0
    conditional, gated, unresolved = {}, {}, []
    seen = set()
    via = {}
    queue = [("file", (root / e).resolve(), None, None) for e in entries if (root / e).is_file()]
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
        taken, maybe, other = scan(data.decode("utf-8"), phase, bare)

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
                operation = target[1].split("|")[1] if tkind == "skill" else ""
                for ref in operation_files(found, operation) if operation else []:
                    hit = resolve(root, found, "file", ref)
                    if hit is not None:
                        queue.append(("file", hit, None, why + " [operation " + operation + "]"))
        for bucket, items in ((conditional, maybe), (gated, other)):
            for target, sentence in items:
                tkind, found, glabel = located(target)
                if tkind == "skill" and found is None:
                    continue
                shown = glabel or (found.relative_to(root).as_posix() if found else target[1])
                bucket.setdefault(shown, name + ": " + sentence[:200])
    return {
        "phase": phase,
        "entry": entries,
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
