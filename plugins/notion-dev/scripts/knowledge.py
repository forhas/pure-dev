#!/usr/bin/env python3
"""knowledge.py — the mechanical checks notion-dev's knowledge skill needs and iwe lacks.

Subcommands: check | touched | migrate | epic-goal | brief-plan-out | lock | retrieve.
Exit 0 clean, 1 findings, 2 cannot run.
Never parses YAML: frontmatter comes from `iwe find -f json`; shape from `iwe schema validate`.
Exit 2 is never downgraded: a check that cannot run says so and fails. An iwe call that
exits non-zero for any reason other than reported violations, or whose JSON does not parse,
is exit 2 — never an empty result standing in for a clean bundle.

Spec: docs/superpowers/specs/2026-09-14-knowledge-bundle-design.md §2, §3, §7, §9;
docs/superpowers/specs/2026-09-15-brief-freshness-and-parallel-tickets-design.md §3, §4, §5.
Windows: Git Bash + `knowledge.python`.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
import difflib
import fnmatch
import io
import tarfile
import tempfile

import ticket_model
from ticket_model import logical as _logical, region as _section

CANONICAL_TYPES = ["epic", "ticket", "decision", "gotcha", "component", "spec", "domain", "release"]
IWE_FILES = ["config.toml", "schemas/okf.yaml", "schemas/okf-index.yaml", "schemas/okf-log.yaml"]
KNOWLEDGE_IWE_REF = os.path.join("skills", "knowledge", "references", "iwe")
DROP_FRONTMATTER_KEYS = {"stale_after", "reconciled", "verified", "vouch"}
MIGRATE_AT_SENTINEL = "1970-01-01T00:00:00Z"
MIGRATE_SEED_DATE = "1970-01-01"
DEFAULT_EPIC_DOCS_DIR = "docs/epics"


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(2)


_IWE_EXE = None


def _iwe_exe():
    """Resolve the `iwe` binary once via shutil.which, falling back to the bare name.

    Windows `CreateProcess` (what `subprocess.run` uses there with `shell=False`) appends
    only `.exe` when resolving an extensionless command, and npm installs `iwe`, `iwe.cmd`
    and `iwe.ps1` — never `iwe.exe` — so spawning literal `"iwe"` raises FileNotFoundError
    even though `iwe` is on PATH. `shutil.which` honours PATHEXT and returns the `.cmd`
    path, which `CreateProcess` launches correctly. Elsewhere (POSIX) this is a no-op:
    `shutil.which("iwe")` already returns the same path `"iwe"` alone would resolve to.
    """
    global _IWE_EXE
    if _IWE_EXE is None:
        _IWE_EXE = shutil.which("iwe") or "iwe"
    return _IWE_EXE


def iwe(args, cwd, violations_exit=()):
    """Run iwe; exit 2 if the binary is missing or the call fails.

    `violations_exit` names the exit codes this subcommand uses to *report violations* —
    `iwe schema validate` exits 1 with a violation list. Every other non-zero exit is a
    call that could not run, and is exit 2: accepting it and reading `"" or "[]"` as an
    empty result is a check that passes because it never ran.

    `encoding="utf-8"` is explicit because `text=True` alone decodes with the locale
    encoding, which on native Windows is the ANSI code page (commonly cp1252) — iwe emits
    UTF-8 JSON, so a bundle with non-ASCII keys would decode to mojibake (false dangling
    links) or raise UnicodeDecodeError before `iwe_json` parses it. main()'s stream
    reconfigure fixes this process's own output, never what it reads back from a child.
    """
    try:
        p = subprocess.run([_iwe_exe(), *args], cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8")
    except FileNotFoundError:
        die("iwe is not on PATH — install: cargo install iwe --root ~/.local (or brew/npm where GLIBC >= 2.39)")
    if p.returncode != 0 and p.returncode not in violations_exit:
        die(f"iwe {' '.join(args)} failed (exit {p.returncode}): {p.stderr.strip()}")
    return p


def iwe_json(args, cwd, violations_exit=()):
    """iwe() plus the JSON parse; unparseable output is exit 2, never an empty list."""
    p = iwe(args, cwd, violations_exit)
    out = p.stdout.strip()
    if not out:
        return []
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        die(f"iwe {' '.join(args)} produced unparseable JSON: {exc}")


def docs(bundle):
    """[{key, type, status, references:[{key}], superseded_by, applies_to, ...}] via iwe find."""
    if not os.path.isfile(os.path.join(bundle, ".iwe", "config.toml")):
        die(f"{bundle} is not a knowledge bundle (no .iwe/config.toml)")
    return iwe_json(["find", "--filter", "", "-f", "json"], bundle)


def concept_dirs(bundle):
    """Top-level non-dot directories that contain .md files."""
    out = []
    if not os.path.isdir(bundle):
        return out
    for name in sorted(os.listdir(bundle)):
        if name.startswith("."):
            continue
        full = os.path.join(bundle, name)
        if not os.path.isdir(full):
            continue
        for _root, _dirs, files in os.walk(full):
            if any(f.endswith(".md") for f in files):
                out.append(name)
                break
    return out


def _resolve_key(base_dir, rel):
    """Resolve a relative-link-style string to the doc key it points at."""
    rel = rel[:-3] if rel.endswith(".md") else rel
    joined = os.path.normpath(os.path.join(base_dir, rel))
    return joined.replace(os.sep, "/")


DEFAULT_PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_REL = os.path.join(".claude", "notion-dev.config.json")


def _git_toplevel(start):
    """The git work-tree root containing `start`, or None."""
    try:
        p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=start,
                           capture_output=True, text=True)
    except FileNotFoundError:
        return None
    if p.returncode != 0:
        return None
    return p.stdout.strip() or None


def load_config(config_path):
    """The parsed config, or {} when there is none. Malformed JSON is exit 2, not {} —
    a config that cannot be read must not silently become the defaults it was written
    to override."""
    if not config_path or not os.path.isfile(config_path):
        return {}
    try:
        with open(config_path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        die(f"{config_path} could not be read: {exc}")


def resolve_check_args(a):
    """Fills `check`'s optional flags from `.claude/notion-dev.config.json` (spec §9).

    The client CI one-liner of spec §13 passes no per-repo flags, so every one of them
    has to come from the config when it is absent: `--config` defaults to the file at the
    git top level, and `dir`, `extraTypes` and `warnBytes` come from its `knowledge` block.
    An explicit flag always wins over the config.
    """
    cwd = os.getcwd()
    config_path = os.path.abspath(a.config) if a.config else None
    if config_path is None:
        top = _git_toplevel(cwd)
        if top:
            candidate = os.path.join(top, DEFAULT_CONFIG_REL)
            if os.path.isfile(candidate):
                config_path = candidate
    cfg = load_config(config_path)
    kn = cfg.get("knowledge") if isinstance(cfg.get("knowledge"), dict) else {}
    base = os.path.dirname(os.path.dirname(config_path)) if config_path else cwd

    if a.dir is None:
        a.dir = os.path.join(base, kn.get("dir") or "knowledge")
    if a.extra_types is None:
        extras = kn.get("extraTypes")
        a.extra_types = ",".join(extras) if isinstance(extras, list) else ""
    if a.warn_bytes is None:
        wb = kn.get("warnBytes")
        a.warn_bytes = wb if isinstance(wb, int) else 8192
    if a.plugin_root is None:
        a.plugin_root = DEFAULT_PLUGIN_ROOT
    return a


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

def run_check(a):
    """Runs every check rule; prints findings then warnings; returns True iff clean."""
    bundle = os.path.abspath(a.dir)
    findings = []
    warnings = []

    # 1. iwe copy drift. `--plugin-root` defaults to this script's own plugin directory
    # (spec §9); when the shipped reference copy is not there the rule cannot run at all,
    # and a drift rule that silently skips is exactly what lets a client loosen the schema
    # it is checked against — so that is exit 2, never a pass.
    plugin_iwe_dir = os.path.join(os.path.abspath(a.plugin_root or DEFAULT_PLUGIN_ROOT),
                                  KNOWLEDGE_IWE_REF)
    if not os.path.isdir(plugin_iwe_dir):
        die(f"--plugin-root {a.plugin_root}: no {KNOWLEDGE_IWE_REF}/ — the .iwe drift rule cannot run")
    for rel in IWE_FILES:
        bpath = os.path.join(bundle, ".iwe", rel)
        ppath = os.path.join(plugin_iwe_dir, rel)
        relname = ".iwe/" + rel
        if not os.path.isfile(bpath):
            findings.append(f"{relname}: iwe: missing")
            continue
        if not os.path.isfile(ppath):
            continue
        with open(bpath, "rb") as f:
            b = f.read()
        with open(ppath, "rb") as f:
            p = f.read()
        # Compare the text, not the bytes: line endings are not drift. The two sides are
        # checked out by different tooling — the bundle by the client's git, the plugin copy
        # by whatever installed the plugin — and those disagree in practice. Measured on a
        # Windows client: the installed 0.27.0 cache carries CRLF while the repo's own
        # `.gitattributes` pins LF, so a byte comparison reported all four files as drifted,
        # `check` exited non-zero, and `capture` wrote nothing on every merge — quietly, since
        # the run itself still succeeds. `normalise_text` is the same fold `migrate` already
        # applies to concepts for the same reason.
        b_text = normalise_text(b.decode("utf-8", "replace"))
        p_text = normalise_text(p.decode("utf-8", "replace"))
        if b_text != p_text:
            diff = list(difflib.unified_diff(
                b_text.splitlines(keepends=True),
                p_text.splitlines(keepends=True),
            ))
            findings.append(f"{relname}: iwe: differs from plugin copy ({len(diff)} diff lines)")

    all_docs = docs(bundle)
    by_key = {d["key"]: d for d in all_docs}
    keys = set(by_key)

    # 2. schema. Exit 1 is how `iwe schema validate` reports violations; anything else,
    # or output that does not parse, is a validation that did not happen (F10).
    violations_list = iwe_json(["schema", "validate", "-f", "json"], bundle,
                               violations_exit=(1,))
    for entry in violations_list:
        key = entry.get("key", "?")
        for v in entry.get("violations", []):
            msg = v.get("message", "")
            breadcrumb = " > ".join(v.get("breadcrumb", []) or [])
            findings.append(f"{key}.md: schema: {msg} ({breadcrumb})")

    # 3. type dirs
    extra_types = {t for t in (a.extra_types or "").split(",") if t}
    for d in concept_dirs(bundle):
        if d in CANONICAL_TYPES or d in extra_types:
            continue
        for root, _dirs, files in os.walk(os.path.join(bundle, d)):
            for fn in files:
                if fn.endswith(".md"):
                    relf = os.path.relpath(os.path.join(root, fn), bundle).replace(os.sep, "/")
                    findings.append(f"{relf}: type: undeclared directory {d}")

    # 4. links. A reference key that climbs out of the bundle root (iwe renders those as
    # `../...` keys — every key iwe emits is bundle-root-relative, so a link resolved against
    # its own file and re-expressed against the bundle root lands outside it) points at a file
    # the OKF-managed collection doesn't own. It still has to exist: silently skipping it would
    # be a check that passes when it cannot actually verify anything — the "checks that pass
    # when they cannot run" failure mode CLAUDE.md and spec decision 9 both forbid — so it is
    # resolved on disk instead of against a doc key (bundle root + key, with `.md` appended
    # when the key carries no extension, since iwe strips it from in-bundle keys too).
    top_p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=bundle,
                           capture_output=True, text=True)
    repo_top = top_p.stdout.strip() if top_p.returncode == 0 else None
    for d in all_docs:
        for r in d.get("references", []) or []:
            key = r["key"]
            if key.split("/")[0] == "..":
                # iwe strips `.md` from keys but leaves an extensionless target (`../LICENSE`)
                # as is, so try the exact path first and the `.md` form only as the fallback.
                exact = os.path.normpath(os.path.join(bundle, key))
                disk_path = exact if os.path.isfile(exact) else exact + ".md"
                if not os.path.isfile(disk_path):
                    findings.append(f"{d['key']}.md: link: {key} (outside bundle, not on disk)")
                continue
            if key not in keys:
                # iwe renders a root-relative target (`/docs/guide.md`) as the bare key
                # `docs/guide`, indistinguishable from an in-bundle key — so before calling it
                # dangling, try it on disk against the repository root (a git top level, when
                # the bundle sits in one). Still absent → dangling, as before.
                if repo_top and (os.path.isfile(os.path.join(repo_top, key))
                                 or os.path.isfile(os.path.join(repo_top, key + ".md"))):
                    continue
                findings.append(f"{d['key']}.md: link: {key}")

    # 5. superseded_by
    for d in all_docs:
        if d.get("status") != "deprecated":
            continue
        sb = d.get("superseded_by")
        if not sb:
            continue
        # Spec §3: a bundle key (`gotcha/new-trap`) or a path. Resolved against the bundle
        # root first, then against the concept's own directory, `.md` appended when absent —
        # both clients' existing spellings validate, and neither needs a rewrite.
        root_key = _resolve_key("", sb)
        own_key = _resolve_key(os.path.dirname(d["key"]), sb)
        target_key = root_key if root_key in keys else own_key
        if target_key not in keys:
            findings.append(f"{d['key']}.md: superseded_by: {target_key}")
        elif by_key[target_key].get("status") == "deprecated":
            findings.append(f"{d['key']}.md: superseded_by: target is deprecated ({target_key})")

    # 6. index and log. A bundle missing either is a finding, never a skipped rule: an
    # absent catalog made rule 6 vacuous and an absent log was never schema-checked at all,
    # so a bundle holding nothing but `.iwe/` used to exit 0 (F9, spec §9).
    for required in ("index", "log"):
        if not os.path.isfile(os.path.join(bundle, required + ".md")):
            findings.append(f"{required}.md: missing: the bundle has no {required}.md")
    index_doc = by_key.get("index")
    if index_doc is not None:
        idx_targets = {r["key"] for r in index_doc.get("references", []) or []}
        for d in all_docs:
            if d["key"] in ("index", "log"):
                continue
            if d.get("status") == "stable" and d["key"] not in idx_targets:
                findings.append(f"index.md: index: {d['key']}")

    # 7. size
    for d in all_docs:
        fp = os.path.join(bundle, d["key"] + ".md")
        if os.path.isfile(fp):
            sz = os.path.getsize(fp)
            if sz > a.warn_bytes:
                warnings.append(f"{d['key']}.md: warn: {sz} bytes exceeds warnBytes {a.warn_bytes}")

    for line in findings:
        print(line)
    for line in warnings:
        print(line)
    return not findings


def cmd_check(a):
    ok = run_check(resolve_check_args(a))
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------------------
# touched
# ---------------------------------------------------------------------------

def cmd_touched(a):
    bundle = os.path.abspath(a.dir)
    try:
        root_p = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=bundle,
                                 capture_output=True, text=True)
    except FileNotFoundError:
        die("git is not on PATH")
    if root_p.returncode != 0:
        die(f"git rev-parse --show-toplevel failed: {root_p.stderr.strip()}")
    repo_root = root_p.stdout.strip()

    # Diff against the FIRST PARENT, never `git show`: for a two-parent merge commit
    # (`git.mergeStrategy: merge`) plain `git show` emits no changed paths at all, so every
    # `applies_to` concept would be silently skipped. `<sha>^1..<sha>` is the PR's landed diff
    # for a merge and the ordinary diff for a squash; a root commit has no `^1`, so fall back
    # to the commit's own tree there.
    # `--name-status -M`, not `--name-only`: a rename or copy record (`R100\told\tnew`)
    # carries BOTH paths, and a concept whose `applies_to` matched the old path must be
    # re-read when its subject moved away — `--name-only` reports only the destination.
    show_p = subprocess.run(["git", "diff", "--name-status", "-M", f"{a.sha}^1", a.sha],
                             cwd=repo_root, capture_output=True, text=True)
    if show_p.returncode != 0:
        show_p = subprocess.run(["git", "show", "--name-status", "-M", "--pretty=format:", a.sha],
                                 cwd=repo_root, capture_output=True, text=True)
        if show_p.returncode != 0:
            die(f"git diff {a.sha}^1 {a.sha} failed: {show_p.stderr.strip()}")
    changed = []
    for ln in show_p.stdout.splitlines():
        parts = ln.rstrip("\n").split("\t")
        if len(parts) < 2 or not parts[0]:
            continue
        changed.extend(pth for pth in parts[1:] if pth)

    for d in docs(bundle):
        if d.get("status") != "stable":
            continue
        globs = d.get("applies_to") or []
        for g in globs:
            if any(fnmatch.fnmatch(c, g) for c in changed):
                print(f"{d['key']}.md")
                break
    sys.exit(0)


# ---------------------------------------------------------------------------
# migrate
# ---------------------------------------------------------------------------

def normalise_text(text):
    """Strip a UTF-8 BOM and fold CRLF to LF.

    Spec §9: migrate writes `\n` regardless of host. One client's bundle lives on a
    Windows drive under WSL and 76 of its 132 concepts are CRLF; without this every one
    of them failed the `---\n` opener below and was returned unmigrated, silently.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _split_frontmatter(text):
    """('---'-delimited frontmatter lines, body-text) or (None, text) when there is none."""
    if not text.startswith("---\n") and text != "---":
        return None, text
    lines = text.split("\n")
    close_idx = None
    for i in range(1, len(lines)):
        if lines[i] == "---":
            close_idx = i
            break
    if close_idx is None:
        return None, text
    fm_lines = lines[1:close_idx]
    body = "\n".join(lines[close_idx + 1:])
    return fm_lines, body


FM_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)\s*:")


def frontmatter_blocks(fm_lines):
    """[(key | None, [lines])] — each frontmatter key with the lines that belong to it.

    A key opens at column 0; every following line that is indented, blank, or otherwise
    does not open a key of its own is that key's continuation. Real concepts wrap flow
    mappings (`reconciled: { at: …,\n              against: [...] }`) and nest block
    sequences (`sources:\n  - id: …`), and dropping a key one physical line at a time
    left the orphaned continuation behind — which destroys the whole frontmatter (F4).
    """
    blocks = []
    for ln in fm_lines:
        m = FM_KEY_RE.match(ln)
        if m and not ln[:1].isspace():
            blocks.append((m.group(1), [ln]))
        elif blocks:
            blocks[-1][1].append(ln)
        else:
            blocks.append((None, [ln]))
    return blocks


def concept_frontmatter_value(text, key):
    """The scalar value of a top-level frontmatter key, or None. Reads the migrated text
    the script itself just produced, so the catalog never needs a second iwe pass."""
    fm_lines, _ = _split_frontmatter(text)
    if fm_lines is None:
        return None
    for k, lines in frontmatter_blocks(fm_lines):
        if k == key:
            return lines[0].split(":", 1)[1].strip().strip('"').strip("'")
    return None


def migrate_concept_text(text, own_relpath, bundle_name=None):
    """Frontmatter migration (spec §7 step 3), key block by key block, never line by line.
    Body prose is untouched except the documented `## Reconciliation notes` → `## Updates`
    heading rename."""
    text = normalise_text(text)
    fm_lines, body = _split_frontmatter(text)
    if fm_lines is None:
        return text
    blocks = frontmatter_blocks(fm_lines)

    kept = []
    has_sources = False
    for key, lines in blocks:
        if key in DROP_FRONTMATTER_KEYS:
            continue                      # the key AND its continuation lines
        if key == "sources":
            has_sources = True
        if key == "status" and lines[0].split(":", 1)[1].strip() == "current":
            lines = ["status: stable"] + lines[1:]
        if key == "superseded_by":
            # Normalise the one spelling spec §3 does not resolve: a value written from the
            # REPO root, carrying the bundle directory itself (`knowledge/spec/x.md`). One
            # client stores it that way; `check` resolves bundle-root-first, so strip the
            # prefix here rather than teach the check a third base.
            value = lines[0].split(":", 1)[1].strip()
            if bundle_name and value.startswith(bundle_name + "/"):
                lines = [f"superseded_by: {value[len(bundle_name) + 1:]}"] + lines[1:]
        kept.append((key, list(lines)))

    if not has_sources:
        m = re.search(r"\((https?://[^\s)]+)\)", body)
        if m:
            kept.append(("sources", ["sources:", f"  - {{ id: ticket, resource: {json.dumps(m.group(1))} }}"]))
        else:
            kept.append(("sources", ["sources:", f"  - {{ id: migrated, resource: {json.dumps(own_relpath)} }}"]))
            replaced = False
            for i, (key, lines) in enumerate(kept):
                if key == "status":
                    kept[i] = (key, ["status: draft"] + lines[1:])
                    replaced = True
            if not replaced:
                kept.append(("status", ["status: draft"]))

    out_fm = [ln for _key, lines in kept for ln in lines]

    body = "\n".join(
        "## Updates" if ln.strip() == "## Reconciliation notes" else ln
        for ln in body.split("\n")
    )

    return "---\n" + "\n".join(out_fm) + "\n---\n" + body


LOG_ENTRY_RE = re.compile(
    r"^\**\s*\*\*(?:Creation|Update|Deprecation)\*\*\s+(\d{4}-\d{2}-\d{2})\s+—\s+(.+?)\s*$"
)
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
BULLET_RE = re.compile(r"^[-*+](?:\s|$)")


def _blocks(lines):
    """Group a run of markdown lines into top-level blocks: ('bullet'|'heading'|'para', lines).

    A bullet's continuation is every following line that is indented or blank-then-indented,
    so a hard-wrapped bullet — which is what both clients' logs are made of — stays one block
    instead of being truncated at the first line break (F5).
    """
    out = []
    pending_blank = []
    for ln in lines:
        if not ln.strip():
            pending_blank.append(ln)
            continue
        indented = ln[:1].isspace()
        if HEADING_RE.match(ln) and not indented:
            out.append(["heading", [ln]])
        elif BULLET_RE.match(ln) and not indented:
            out.append(["bullet", [ln]])
        elif out and (indented or not pending_blank):
            # An indented line continues the block above it; so does an unindented one
            # with no blank line between, which is how markdown hard-wraps a paragraph —
            # both clients' logs wrap at column 0, and treating each wrapped line as its
            # own entry is the same loss as truncating it, only noisier.
            out[-1][1].extend(pending_blank)
            out[-1][1].append(ln)
        else:
            out.append(["para", [ln]])
        pending_blank = []
    for kind, blk in out:
        while blk and not blk[-1].strip():
            blk.pop()
    return [(k, b) for k, b in out if b]


def _as_bullet(kind, blk):
    """One block rendered as one bullet, with every line of it carried over.

    Nothing is dropped: a paragraph becomes the bullet's first line with its wrapped
    remainder indented under it, and a sub-heading becomes a bold bullet. `okf-log.yaml`
    wants bullets under each date and `maxDepth: 2` forbids the `###` sub-sections both
    clients' logs use, so this is the reshape that loses no text.
    """
    if kind == "bullet":
        # A hard-wrapped bullet whose continuation sits at column 0 is still one bullet;
        # left unindented it reads as loose text after the list and stops being part of it.
        return [blk[0]] + [ln if (ln[:1].isspace() or not ln.strip()) else "  " + ln
                           for ln in blk[1:]]
    if kind == "heading":
        text = HEADING_RE.match(blk[0]).group(2)
        rest = blk[1:]
        head = [f"- **{text}**"] if text else ["- **(section)**"]
        return head + [ln if ln[:1].isspace() else "  " + ln for ln in rest]
    first, rest = blk[0], blk[1:]
    return [f"- {first.strip()}"] + [ln if ln[:1].isspace() else "  " + ln for ln in rest]


def reshape_log(text):
    """Reshape a flat or prose update log to the shipped `okf-log.yaml` form: one title
    section, `## YYYY-MM-DD` groups newest first, bullets only (spec §7 step 3).

    Reshape, never delete. Every line of the input reaches the output: a `## <date> — <title>`
    heading keeps its title as the group's first bullet, `###` sub-sections and paragraphs
    become bullets of their own, and a wrapped bullet keeps its continuation lines. A log
    with no dated content at all is returned untouched rather than emitted empty — losing
    79 KB of history to a reshape is worse than a check finding saying the shape is wrong.
    """
    text = normalise_text(text)
    lines = text.split("\n")

    title = "Update log"
    start = 0
    for i, ln in enumerate(lines):
        m = HEADING_RE.match(ln)
        if m and len(m.group(1)) == 1:
            title = m.group(2) or title
            start = i + 1
            break

    groups = []          # [(date, [content lines])], in document order
    order = {}           # date -> index of its first group
    current = None
    preamble = []

    def open_group(date, seed_lines):
        nonlocal current
        if date in order:
            current = groups[order[date]][1]
        else:
            order[date] = len(groups)
            groups.append((date, []))
            current = groups[-1][1]
        current.extend(seed_lines)

    for raw in lines[start:]:
        m = HEADING_RE.match(raw)
        if m and len(m.group(1)) == 2:
            dm = DATE_RE.search(m.group(2))
            if dm:
                remainder = m.group(2).replace(dm.group(1), "", 1).strip(" —–-:·")
                open_group(dm.group(1), [f"- **{remainder}**"] if remainder else [])
                if preamble:
                    current[:0] = preamble
                    preamble = []
                continue
        entry = LOG_ENTRY_RE.match(raw.strip().lstrip("- "))
        if entry:
            open_group(entry.group(1), [f"- {entry.group(2)}"])
            if preamble:
                current[:0] = preamble
                preamble = []
            continue
        (current if current is not None else preamble).append(raw)

    if not groups:
        return text
    if preamble and any(ln.strip() for ln in preamble):
        groups[-1][1].extend(preamble)

    out = [f"# {title}", ""]
    for date, content in sorted(groups, key=lambda g: g[0], reverse=True):
        out.append(f"## {date}")
        bullets = [ln for kind, blk in _blocks(content) for ln in _as_bullet(kind, blk)]
        if not bullets:
            bullets = [f"- {date}: no entry recorded"]
        out.extend(bullets)
        out.append("")
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def seed_log(date=MIGRATE_SEED_DATE):
    """The one-entry `log.md` a bundle starts from. `okf-log.yaml` requires at least one
    `## YYYY-MM-DD` group holding a bullet, so an empty log is not a valid log — a bundle
    that has never been written to still has to pass its own check (F3)."""
    return f"# Update log\n\n## {date}\n- bundle created\n"


def index_bullet(key, title, note=""):
    """One catalog bullet: `- [<title>](<key>.md) — <note>`, bundle-root-relative."""
    line = f"- [{title or key}]({key}.md)"
    return f"{line} — {note}" if note else line


def reshape_index(text, catalog=None):
    """Reshape an index.md into the shipped `okf-index.yaml` shape: flat `# <group>`
    sections, each carrying a bullet list, no nesting (`maxDepth: 1`).

    Two fixes over the line-based original: a heading whose section ends up with no
    bullets is dropped rather than emitted as a section the shipped schema rejects (F7),
    and every `stable` concept `catalog` names that no surviving bullet links gets one —
    `check` rule 6 requires exactly that, and a catalog the reshape leaves incomplete is a
    migration that cannot pass its own gate. An index with nothing to say is seeded rather
    than emitted empty.
    """
    text = normalise_text(text) if text is not None else ""
    fm_lines, body = _split_frontmatter(text)
    groups = {}
    order = []
    current = None
    section_lines = []

    def flush():
        if current is None:
            return
        # Bullet blocks only — the index is a catalog of link bullets (spec §7 step 3) —
        # but a bullet keeps every continuation and nested line it had, so a wrapped entry
        # is not cut at the wrap point the way `log.md`'s were.
        for kind, blk in _blocks(section_lines):
            if kind == "bullet":
                groups[current].extend(blk)

    for raw in body.split("\n"):
        m = HEADING_RE.match(raw)
        if m and not BULLET_RE.match(raw.strip()):
            flush()
            section_lines = []
            current = m.group(2).strip()
            if current not in groups:
                groups[current] = []
                order.append(current)
            continue
        section_lines.append(raw)
    flush()

    order = [name for name in order if groups[name]]

    linked = set()
    for name in order:
        for bullet in groups[name]:
            for _label, target in MD_LINK_RE.findall(bullet):
                path = target.split("#", 1)[0]
                if path and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", path):
                    linked.add(_resolve_key("", path))

    for key, title, note in (catalog or []):
        if key in linked:
            continue
        group = (key.split("/", 1)[0] + "/") if "/" in key else "Concepts"
        if group not in groups:
            groups[group] = []
            order.append(group)
        groups[group].append(index_bullet(key, title, note))
        linked.add(key)

    if not order:
        order = ["Index"]
        groups["Index"] = [index_bullet("log", "Update log", "this bundle's history")]

    out_fm = fm_lines if fm_lines is not None else ['okf_version: "0.2"']
    out = ["---"] + out_fm + ["---"]
    for name in order:
        out.append(f"# {name}")
        out.extend(groups[name])
        out.append("")
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def add_epic_frontmatter(body_text, filename):
    """Prepend spec §3 Epic frontmatter to a pre-OKF epic-doc brief that has none.

    The migrated root is `status: stable` and cites the Notion epic URL from its own
    `Epic:` header line (spec §7 step 3). `retrieve` seeds on this document under
    `--filter 'status: stable'`, so a `draft` root is a root the retrieve cannot return —
    and `epic-doc`'s own template says `stable` too (F18).
    """
    body_text = normalise_text(body_text)
    lines = body_text.split("\n")
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else filename
    # The configured key grammar (`^[A-Z][A-Z0-9]{1,9}$` in the config schema): a key with a
    # digit, such as `A1`, must match or `epic:` is written empty and the schema gate fails.
    m = re.match(r"^([A-Z][A-Z0-9]{1,9}-\d+)-", filename)
    epic_id = m.group(1) if m else ""
    description = ""
    for i, ln in enumerate(lines):
        if ln.strip() == "## Goal":
            for j in range(i + 1, len(lines)):
                stripped = lines[j].strip()
                if stripped.startswith("#"):
                    break
                if stripped:
                    description = stripped
                    break
            break
    notion_url = ""
    for ln in lines:
        m = re.match(r"^Epic:\s+(\S+)", ln.strip())
        if m:
            notion_url = m.group(1)
            break
    # json.dumps yields a double-quoted YAML scalar with `"` and `\` escaped — a title or
    # Goal sentence carrying either would otherwise break the frontmatter and fail the
    # post-apply schema gate, rolling back an otherwise valid migration.
    q_title, q_desc, q_url = json.dumps(title), json.dumps(description), json.dumps(notion_url or "")
    if notion_url:
        source = f'  - {{ id: epic, resource: {q_url}, title: {q_title} }}'
    else:
        source = f"  - {{ id: migrated, resource: epic/{filename} }}"
    fm = [
        "---",
        "type: Epic",
        f'title: {q_title}',
        f'description: {q_desc}',
        "status: stable",
        f"epic: {epic_id}",
        f'generated: {{ by: notion-dev:migrate, at: "{MIGRATE_AT_SENTINEL}" }}',
        "sources:",
        source,
        "---",
    ]
    return "\n".join(fm) + "\n" + body_text


# ---------------------------------------------------------------------------
# migrate step 5: relative links broken by moving the brief (spec §7 step 5)
# ---------------------------------------------------------------------------

MD_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")


def _is_rewritable_link(target):
    """False for URLs, mailto:, and bare anchors — nothing os.path can resolve."""
    if not target or target.startswith("#"):
        return False
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target):  # any URL scheme, incl. mailto:
        return False
    if target.startswith("/"):  # root-relative (`/docs/x.md`) or protocol-relative (`//host`)
        return False            # — os.path would read it as filesystem-absolute
    return True


def _rewrite_links(text, resolve):
    """resolve(path_without_fragment) -> new relative path, or None to leave the link as-is."""

    def repl(m):
        label, target = m.group(1), m.group(2)
        # `[t](<a path with spaces.md>)` is valid Markdown: unwrap the angle brackets for
        # resolution and put them back around the relocated destination.
        wrapped = len(target) >= 2 and target[0] == "<" and target[-1] == ">"
        inner = target[1:-1] if wrapped else target
        if not _is_rewritable_link(inner):
            return m.group(0)
        path_part, sep, frag = inner.partition("#")
        new_path = resolve(path_part)
        if new_path is None:
            return m.group(0)
        dest = f"{new_path}{sep}{frag}"
        return f"[{label}](<{dest}>)" if wrapped else f"[{label}]({dest})"

    return MD_LINK_RE.sub(repl, text)


def _resolve_link_target(base_dir_abs, target):
    return os.path.normpath(os.path.join(base_dir_abs, target))


def _rewrite_brief_links(body, old_dir_abs, new_dir_abs):
    """(a) Every relative link inside the moved brief, recomputed from its new location."""

    def resolve(path_part):
        old_abs = _resolve_link_target(old_dir_abs, path_part)
        return os.path.relpath(old_abs, new_dir_abs).replace(os.sep, "/")

    return _rewrite_links(body, resolve)


def _rewrite_links_to_brief(text, file_dir_abs, old_brief_abs, new_brief_abs):
    """(b) Only links that resolve to the moved brief's OLD path get repointed."""

    def resolve(path_part):
        target_abs = _resolve_link_target(file_dir_abs, path_part)
        if target_abs != old_brief_abs:
            return None
        return os.path.relpath(new_brief_abs, file_dir_abs).replace(os.sep, "/")

    return _rewrite_links(text, resolve)


def _git_tracked_md_files(repo_root):
    """`git ls-files '*.md'` relative to repo_root, or None if not a git repo / no git."""
    try:
        p = subprocess.run(["git", "ls-files", "*.md"], cwd=repo_root,
                            capture_output=True, text=True)
    except FileNotFoundError:
        return None
    if p.returncode != 0:
        return None
    return [ln.strip() for ln in p.stdout.splitlines() if ln.strip()]


def _apply_text_rewrite(result, repo_root, relpath, rewrite):
    """Applies `rewrite(text) -> text` to the already-migrated result entry when present,
    else to the file's current on-disk content. Updates `result` only when text changes."""
    if relpath in result:
        current = result[relpath]
    else:
        abspath = os.path.join(repo_root, relpath)
        if not os.path.isfile(abspath):
            return
        with open(abspath, "rb") as f:
            current = f.read()
    text = current.decode("utf-8")
    new_text = rewrite(text)
    if new_text != text:
        result[relpath] = new_text.encode("utf-8")


def _rel(*parts):
    """Joins path parts into a repo-relative `result`/`to_delete` key, always forward-slash —
    so it agrees with `git ls-files` output (step 5b's `tracked`) and with the other keys this
    file builds, on every platform. `os.path.join` alone leaves Windows backslashes in the
    joins it performs itself (even when every part passed in is already forward-slash-clean),
    which would key an in-bundle tracked file's migrated entry twice — once here, once from
    `_apply_text_rewrite`'s forward-slash `relpath` — with the later (forward-slash) write
    silently clobbering the migrated content of the earlier (backslash) one."""
    return os.path.join(*parts).replace(os.sep, "/")


def _build_migration(bundle, repo_root, plugin_root, config_path):
    """Returns (result: {repo-relative path: new bytes}, to_delete: [repo-relative path])."""
    result = {}
    to_delete = []
    bundle_rel = os.path.relpath(bundle, repo_root).replace(os.sep, "/")

    # step 2: plugin-owned .iwe/ files, installed with LF (overwriting). Not verbatim: the
    # plugin copy's line endings depend on how the plugin was installed — a Windows cache
    # carries CRLF — and copying those into the bundle hands the client a file its own
    # normalising checkout rewrites on commit. Writing LF makes the bundle's copy the same
    # on every host; `check` compares the two as text, so neither side's endings matter.
    plugin_iwe_dir = os.path.join(plugin_root, KNOWLEDGE_IWE_REF)
    for rel in IWE_FILES:
        with open(os.path.join(plugin_iwe_dir, rel), "rb") as f:
            text = normalise_text(f.read().decode("utf-8"))
        result[_rel(bundle_rel, ".iwe", rel)] = text.encode("utf-8")

    # step 3: concept frontmatter migration, log.md and index.md reshape. The catalog is
    # built from the text this step just produced — every `stable` concept needs an
    # `index.md` bullet for check rule 6, and the reshape below is the only place that can
    # add one without a second pass over the bundle.
    catalog = []
    if os.path.isdir(bundle):
        for dirpath, dirnames, filenames in os.walk(bundle):
            dirnames[:] = [dn for dn in dirnames if not dn.startswith(".")]
            for fn in sorted(filenames):
                if not fn.endswith(".md"):
                    continue
                fpath = os.path.join(dirpath, fn)
                rel_to_bundle = os.path.relpath(fpath, bundle).replace(os.sep, "/")
                if dirpath == bundle and fn in ("log.md", "index.md"):
                    continue
                with open(fpath, "r", encoding="utf-8-sig") as f:
                    text = f.read()
                new_text = migrate_concept_text(text, rel_to_bundle,
                                                bundle_name=os.path.basename(bundle))
                result[_rel(bundle_rel, rel_to_bundle)] = new_text.encode("utf-8")
                key = rel_to_bundle[:-3].replace(os.sep, "/")
                if concept_frontmatter_value(new_text, "status") == "stable":
                    catalog.append((key, concept_frontmatter_value(new_text, "title") or key,
                                    concept_frontmatter_value(new_text, "description") or ""))

    log_path = os.path.join(bundle, "log.md")
    if os.path.isfile(log_path):
        with open(log_path, "r", encoding="utf-8-sig") as f:
            log_text = reshape_log(f.read())
    else:
        log_text = seed_log()
    result[_rel(bundle_rel, "log.md")] = log_text.encode("utf-8")

    index_path = os.path.join(bundle, "index.md")
    index_src = None
    if os.path.isfile(index_path):
        with open(index_path, "r", encoding="utf-8-sig") as f:
            index_src = f.read()

    # config (read once, used by steps 4 and 6)
    cfg = {}
    if config_path and os.path.isfile(config_path):
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)

    # step 4: move epic-doc brief(s) into epic/, adding frontmatter. `epicDocs.dir` is
    # optional and both clients relied on the documented default, so an absent key means
    # `docs/epics`, not "skip the step" (F16, spec §7 step 4).
    epic_docs_dir = None
    if isinstance(cfg.get("epicDocs"), dict):
        epic_docs_dir = cfg["epicDocs"].get("dir")
    epic_docs_dir = epic_docs_dir or DEFAULT_EPIC_DOCS_DIR
    moved_briefs = []  # [(old_repo_rel, new_repo_rel)], for step 5
    abs_epics_dir = os.path.join(repo_root, epic_docs_dir)
    briefs = sorted(fn for fn in os.listdir(abs_epics_dir)
                    if fn.endswith(".md")) if os.path.isdir(abs_epics_dir) else []
    if not briefs:
        print(f"note: migrate step 4 moved no brief — {epic_docs_dir}/ "
              f"{'holds no .md file' if os.path.isdir(abs_epics_dir) else 'does not exist'}")
    if briefs:
        new_epic_dir_abs = os.path.join(repo_root, bundle_rel, "epic")
        # A brief whose destination already exists is a collision, never an overwrite: the
        # existing epic concept may carry knowledge the legacy brief does not, and a silent
        # replacement can still pass the post-apply check. Refuse before writing anything —
        # in the dry run as well — and tell the user to merge the two by hand.
        collisions = [fn for fn in briefs if os.path.exists(os.path.join(new_epic_dir_abs, fn))]
        if collisions:
            for fn in collisions:
                print(f"{bundle_rel}/epic/{fn}: migrate: collides with "
                      f"{os.path.relpath(os.path.join(abs_epics_dir, fn), repo_root).replace(os.sep, '/')} — "
                      f"merge the two by hand, then re-run")
            sys.exit(1)
        for fn in briefs:
            src = os.path.join(abs_epics_dir, fn)
            with open(src, "r", encoding="utf-8-sig") as f:
                body = f.read()
            # 5(a): recompute this brief's own relative links before adding frontmatter.
            body = _rewrite_brief_links(body, abs_epics_dir, new_epic_dir_abs)
            new_body = add_epic_frontmatter(body, fn)
            new_rel = _rel(bundle_rel, "epic", fn)
            result[new_rel] = new_body.encode("utf-8")
            old_rel = os.path.relpath(src, repo_root).replace(os.sep, "/")
            to_delete.append(old_rel)
            moved_briefs.append((old_rel, new_rel))
            # The brief is the bundle's root concept and `status: stable`, so it needs its
            # index bullet like any other — and it only exists after this step, which is why
            # the catalog is completed here and the index written below it.
            catalog.append(("epic/" + fn[:-3],
                            concept_frontmatter_value(new_body, "title") or fn[:-3],
                            concept_frontmatter_value(new_body, "description") or ""))

    result[_rel(bundle_rel, "index.md")] = (
        reshape_index(index_src, catalog).encode("utf-8"))

    # step 5(b): every other tracked *.md file that links to a moved brief's old path gets
    # that link repointed at the new path, relative to the linking file. Requires the bundle
    # to be inside a git repo (to enumerate tracked files); otherwise this is skipped with a
    # warning, never an error — migrate still succeeds, just without this rewrite.
    if moved_briefs:
        tracked = _git_tracked_md_files(repo_root)
        if tracked is None:
            print("warn: migrate step 5b skipped — bundle is not inside a git repository "
                  "(links to the moved brief from outside the bundle were not rewritten)")
        else:
            moved_set = {old for old, _new in moved_briefs}
            for relpath in tracked:
                if relpath in moved_set:
                    continue
                file_dir_abs = os.path.join(repo_root, os.path.dirname(relpath))
                for old_rel, new_rel in moved_briefs:
                    old_abs = os.path.normpath(os.path.join(repo_root, old_rel))
                    new_abs = os.path.normpath(os.path.join(repo_root, new_rel))
                    _apply_text_rewrite(
                        result, repo_root, relpath,
                        lambda text, fd=file_dir_abs, oa=old_abs, na=new_abs:
                            _rewrite_links_to_brief(text, fd, oa, na),
                    )

    # step 6: config — drop epicDocs, add knowledge block, rename the post-merge hook
    if config_path:
        new_cfg = dict(cfg)
        new_cfg.pop("epicDocs", None)
        extras = sorted(t for t in concept_dirs(bundle) if t not in CANONICAL_TYPES)
        # `dir` is written too (spec §7 step 6): without it a client whose bundle is not at
        # the default gets a config that silently points `check` at `knowledge/` (F17). Any
        # knowledge key the client already set — `retrieveBudget`, `warnBytes` — is carried
        # through: this step adds a block, it does not replace a hand-tuned one.
        kn_block = dict(new_cfg["knowledge"]) if isinstance(new_cfg.get("knowledge"), dict) else {}
        kn_block["dir"] = bundle_rel.replace(os.sep, "/")
        kn_block["extraTypes"] = extras
        new_cfg["knowledge"] = kn_block
        git_cfg = new_cfg.get("git")
        if isinstance(git_cfg, dict) and "postMergeHooks" in git_cfg:
            git_cfg["postMergeHooks"] = [
                "notion-dev:knowledge" if h == "knowledge-capture" else h
                for h in git_cfg["postMergeHooks"]
            ]
        result[os.path.relpath(config_path, repo_root).replace(os.sep, "/")] = (
            json.dumps(new_cfg, indent=2) + "\n"
        ).encode("utf-8")

    return result, to_delete


def _config_warn_bytes(config_path):
    kn = load_config(config_path).get("knowledge")
    wb = kn.get("warnBytes") if isinstance(kn, dict) else None
    return wb if isinstance(wb, int) else 8192


def _print_diff(repo_root, result, to_delete):
    any_diff = False
    for relpath in sorted(result.keys()):
        abspath = os.path.join(repo_root, relpath)
        old = b""
        if os.path.isfile(abspath):
            with open(abspath, "rb") as f:
                old = f.read()
        new = result[relpath]
        if old == new:
            continue
        any_diff = True
        old_lines = old.decode("utf-8", "replace").splitlines(keepends=True)
        new_lines = new.decode("utf-8", "replace").splitlines(keepends=True)
        sys.stdout.writelines(difflib.unified_diff(
            old_lines, new_lines, fromfile=f"a/{relpath}", tofile=f"b/{relpath}"))
    for relpath in sorted(to_delete):
        abspath = os.path.join(repo_root, relpath)
        if not os.path.isfile(abspath):
            continue
        any_diff = True
        with open(abspath, "rb") as f:
            old = f.read()
        old_lines = old.decode("utf-8", "replace").splitlines(keepends=True)
        sys.stdout.writelines(difflib.unified_diff(
            old_lines, [], fromfile=f"a/{relpath}", tofile="/dev/null"))
    return any_diff


def cmd_migrate(a):
    bundle = os.path.abspath(a.dir)
    plugin_root = os.path.abspath(a.plugin_root or DEFAULT_PLUGIN_ROOT)
    if not os.path.isdir(os.path.join(plugin_root, KNOWLEDGE_IWE_REF)):
        die(f"--plugin-root {plugin_root}: no {KNOWLEDGE_IWE_REF}/ — migrate has nothing to install")
    config_path = os.path.abspath(a.config) if a.config else None
    repo_root = os.path.dirname(os.path.dirname(config_path)) if config_path else os.path.dirname(bundle)

    result, to_delete = _build_migration(bundle, repo_root, plugin_root, config_path)
    _print_diff(repo_root, result, to_delete)

    if not a.apply:
        sys.exit(0)

    backup = {}
    for relpath in list(result.keys()) + to_delete:
        abspath = os.path.join(repo_root, relpath)
        backup[relpath] = open(abspath, "rb").read() if os.path.isfile(abspath) else None

    # Directories os.makedirs() creates along the way that did not exist before this
    # apply. Tracked so a failed post-apply check can remove them again, not just the
    # files inside them — otherwise a reverted apply still leaves `epic/`,
    # `.iwe/schemas/`, etc. behind as new, empty directories.
    created_dirs = set()

    def restore():
        for relpath, content in backup.items():
            abspath = os.path.join(repo_root, relpath)
            if content is None:
                if os.path.isfile(abspath):
                    os.remove(abspath)
            else:
                os.makedirs(os.path.dirname(abspath), exist_ok=True)
                with open(abspath, "wb") as f:
                    f.write(content)
        # Deepest first, and only when now-empty: a directory that still holds
        # something restore() put back (or that pre-dated this apply) must survive.
        for d in sorted(created_dirs, key=lambda p: p.count(os.sep), reverse=True):
            try:
                os.rmdir(d)
            except OSError:
                pass

    for relpath, content in result.items():
        abspath = os.path.join(repo_root, relpath)
        d = os.path.dirname(abspath)
        while d and d != repo_root and not os.path.isdir(d):
            created_dirs.add(d)
            d = os.path.dirname(d)
        os.makedirs(os.path.dirname(abspath), exist_ok=True)
        with open(abspath, "wb") as f:
            f.write(content)
    for relpath in to_delete:
        abspath = os.path.join(repo_root, relpath)
        if os.path.isfile(abspath):
            os.remove(abspath)
            try:
                os.removedirs(os.path.dirname(abspath))
            except OSError:
                pass

    class _CheckArgs:
        pass

    ca = _CheckArgs()
    ca.dir = bundle
    ca.plugin_root = plugin_root
    ca.extra_types = ",".join(sorted(t for t in concept_dirs(bundle) if t not in CANONICAL_TYPES))
    # The client's own `warnBytes` — a migration is the one run that used to ignore it (F25).
    ca.warn_bytes = a.warn_bytes if a.warn_bytes is not None else _config_warn_bytes(config_path)
    # `run_check` reaches `die()` (SystemExit 2) when iwe fails or returns malformed JSON;
    # that path must restore the backup too, or a check that could not run leaves rewritten
    # concepts, installed `.iwe/` files and deleted briefs in place behind a non-zero exit.
    try:
        ok = run_check(ca)
    except SystemExit as e:
        restore()
        raise e
    except BaseException:
        restore()
        raise
    if ok:
        sys.exit(0)
    restore()
    sys.exit(1)


# ---------------------------------------------------------------------------
# brief-plan-out — the plan leaves the brief: GitHub holds it
# ---------------------------------------------------------------------------

PLAN_LINE_RE = re.compile(r"Epic: .* · Status: ")


def brief_plan_out(text):
    """({"goal", "done_when"}, the brief without its goal, its `## Next` and its status line).

    `done_when` is all that followed "Done when:", line by line, so that the epic's issue reads as the
    brief did: a line that did not parse must not vanish and leave the goal met."""
    lines = text.split("\n")
    spans = [(name, start, end) for name, start, end in ticket_model._spans(lines) if lines[start].startswith("## ")]
    head = spans[0][1] if spans else len(lines)
    gone, goal, listed = {i for i in range(head) if PLAN_LINE_RE.match(lines[i])}, [], []
    for name, start, end in spans:
        if name not in ("Goal", "Next"):
            continue
        gone.update(range(start, end))
        if name == "Goal":
            body = [line.rstrip() for line in lines[start + 1:end]]
            at = next((i for i, line in enumerate(body) if line.strip() == "Done when:"), len(body))
            goal += body[:at]
            listed += body[at + 1:]
    kept = [line for i, line in enumerate(lines) if i not in gone]
    if len(lines) - 1 in gone:          # the last section went: no blank lines before the end
        while kept and not kept[-1].strip():
            kept.pop()
        kept.append("")
    plan = {"goal": "\n".join(goal).strip("\n"), "done_when": "\n".join(listed).strip("\n").split("\n") if any(listed) else []}
    return plan, "\n".join(kept)


def cmd_brief_plan_out(a):
    try:
        with open(a.brief, "rb") as fh:
            text = fh.read().decode("utf-8")
        plan, left = brief_plan_out(text)
        if a.write and left != text:
            with open(a.brief, "wb") as fh:
                fh.write(left.encode("utf-8"))
    except (OSError, ValueError) as e:
        die("brief-plan-out: %s: %s" % (a.brief, e))
    print(json.dumps(plan, ensure_ascii=False))


# ---------------------------------------------------------------------------
# epic-goal — goal-based closure, follow-up rate and the release ledger
# ---------------------------------------------------------------------------

KEY_RE = re.compile(r"[A-Z][A-Z0-9]{1,9}-\d+")
RESOLUTION_RE = re.compile(r"^#{2,4} \[([A-Z][A-Z0-9]{1,9}-\d+)\] resolved\b")
FILED_RE = re.compile(r"^\*\*Follow-ups filed\*\* — (.*)$")
FILED_OUTSIDE_RE = re.compile(r"^\*\*Follow-ups filed outside the goal\*\* — (.*)$")
OBLIGATION_RE = re.compile(
    r"^- \[([A-Z][A-Z0-9]{1,9}-\d+)\] (.+?) — sign-off: (yes|no) — gate: (.+?) — released: (yes|no)$")
COMMITMENT_RE = re.compile(
    r"^- commitment: (.+?) — for: (.+?) — ticket: \[([A-Z][A-Z0-9]{1,9}-\d+)\] — released: (yes|no)$")
BRIEF_BUDGET = 150
# The brief is the root of every `retrieve`, so its real ceiling is the retrieve token budget,
# not a line count: a short brief with long lines can crowd out every linked concept.
RETRIEVE_BUDGET = 8000
BRIEF_RETRIEVE_SHARE = 0.5
BYTES_PER_TOKEN = 4  # a conservative estimate for mixed prose; iwe's own count is authoritative
RESCOPE_RE = re.compile(r"^- \*\*Re-scope pending\*\* — (.+)$")


def resolution_entries(text):
    """Resolution Log entries in page order, merged per ticket (a retry adds an entry)."""
    entries, current = {}, None
    for ln in _logical(text.replace("\r\n", "\n").split("\n")):
        m = RESOLUTION_RE.match(ln.strip())
        if m:
            current = entries.setdefault(m.group(1), {"key": m.group(1), "goal": [], "outside": [], "split": False})
            continue
        if ln.startswith("#"):
            current = None
            continue
        if current is None:
            continue
        # Keys come from each item's `[KEY]` label only; a URL may repeat the key.
        m = FILED_OUTSIDE_RE.match(ln.strip())
        if m:
            for k in re.findall(r"\[(" + KEY_RE.pattern + r")\]", m.group(1)):
                if k not in current["outside"]: current["outside"].append(k)
            current["split"] = True
            continue
        m = FILED_RE.match(ln.strip())
        if m:
            for k in re.findall(r"\[(" + KEY_RE.pattern + r")\]", m.group(1)):
                if k not in current["goal"]: current["goal"].append(k)
    return list(entries.values())


def followup_rate(entries, window, threshold):
    recent = entries[-window:] if window > 0 else []
    filed = sum(len(e["goal"]) for e in recent)
    exact = filed / len(recent) if recent else 0.0  # decide on the exact quotient, report it rounded
    generation = {}
    for e in entries:
        for k in e["goal"] + e["outside"]:
            generation[k] = max(generation.get(k, 0), generation.get(e["key"], 0) + 1)
    return {"window": window, "resolutions": len(recent), "filed_goal": filed,
            "filed_outside": sum(len(e["outside"]) for e in recent), "rate": round(exact, 3), "threshold": threshold,
            "rescope": len(recent) == window and window > 0 and exact > threshold,
            "legacy_entries": sum(not e["split"] for e in recent),
            "generation": {"max": max(generation.values(), default=0),
                           "by_key": dict(sorted(generation.items()))}}


def release_ledger(lines, state):
    rs, re_ = _section(lines, "## Release obligations")
    if rs is None:
        return {"present": False, "obligations": [], "commitments": [], "errors": [], "warnings": []}
    obligations, commitments, errors = [], [], []
    for s in _logical(lines[rs + 1:re_]):
        m = OBLIGATION_RE.match(s)
        if m:
            obligations.append({"key": m.group(1), "obligation": m.group(2), "signoff": m.group(3) == "yes",
                                "gate": m.group(4), "released": m.group(5) == "yes"})
            continue
        m = COMMITMENT_RE.match(s)
        if m:
            commitments.append({"deliverable": m.group(1), "for": m.group(2), "key": m.group(3),
                                "released": m.group(4) == "yes"})
            continue
        if s.startswith("- "):
            errors.append("unparsed release obligation: %s" % s[:60])
    status = {c["key"]: c["status_class"] for c in state["children"]}
    unreleased = [o for o in obligations if not o["released"]]
    warnings = []
    for c in commitments:
        if c["released"] or status.get(c["key"]) != "resolved":
            continue
        ahead = sorted({o["key"] for o in unreleased if o["key"] != c["key"]})
        if ahead:
            warnings.append("commitment %r (%s) is merged but unreleased while %s add unreleased obligations "
                            "ahead of it" % (c["deliverable"], c["key"], ", ".join(ahead)))
    return {"present": True, "obligations": obligations, "commitments": commitments, "errors": errors,
            "unreleased": len(unreleased), "signoff_pending": sum(o["signoff"] for o in unreleased),
            "warnings": warnings}


def bookkeeping_commits(repo, ref, brief):
    try:
        rel = os.path.relpath(os.path.abspath(brief), os.path.abspath(repo)).replace(os.sep, "/")
        out = subprocess.run(["git", "-C", repo, "log", "--format=%H", ref, "--", rel],
                             capture_output=True, encoding="utf-8", check=True).stdout
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        die("epic-goal: cannot count brief commits: %s" % e)
    return len(out.split())


def rescope_pending(lines):
    """`- **Re-scope pending** — <what changed>` bullets: a spec or decision change the open
    children have not been re-checked against. The follow-up rate never sees a pivot."""
    ts, te = _section(lines, "## Open threads")
    if ts is None:
        return []
    return [m.group(1) for m in (RESCOPE_RE.match(s) for s in _logical(lines[ts + 1:te])) if m]


def epic_goal(text, plan, state, log_text, window=3, threshold=1.0, budget=BRIEF_BUDGET,
              retrieve_budget=RETRIEVE_BUDGET, retrieve_share=BRIEF_RETRIEVE_SHARE):
    """`plan` (the goal's lines), `state` (the epic and its tickets) and the log come from GitHub; `text` is the brief."""
    lines = normalise_text(text).split("\n")
    goal = ticket_model.goal_state(plan, state)
    named = {item["key"] for item in goal["done_when"] if item["kind"] == "ticket"}
    size = len(normalise_text(text).encode("utf-8"))
    tokens = -(-size // BYTES_PER_TOKEN)
    pending = rescope_pending(lines)
    result = {**goal, "errors": goal["errors"] + state.get("problems", []), "epic_status": state["epic"]["status_class"],
              "rehome": [c for c in state["children"] if c["status_class"] in ("in_progress", "open") and c["key"] not in named]
                        if goal["goal"] == "met" and not pending else [],
              "brief": {"lines": len(lines) - (1 if lines and lines[-1] == "" else 0), "budget": budget,
                        "bytes": size, "estimated_tokens": tokens,
                        "token_budget": int(retrieve_budget * retrieve_share)},
              "release": release_ledger(lines, state),
              "rescope_pending": pending}
    result["brief"]["over_budget"] = (result["brief"]["lines"] > budget
                                      or tokens > result["brief"]["token_budget"])
    result["followups"] = followup_rate(resolution_entries(log_text), window, threshold)
    result["followups"]["children_after_goal"] = len(result["rehome"])
    # A pending spec change comes first: it may change the goal itself, so closing (and
    # re-homing) before the children are re-checked against it would act on a stale goal.
    open_epic = state["epic"]["status_class"] != "resolved"
    result["recommendation"] = (
        "rescope" if result["rescope_pending"] and open_epic else
        "close" if goal["goal"] == "met" and open_epic else
        "rescope" if result["followups"]["rescope"] else
        "repair-goal" if goal["goal"] == "invalid" else "continue")
    return result


def cmd_epic_goal(a):
    from ticket_store import Store
    text = ""
    try:
        if a.repo and not a.brief:
            die("epic-goal: --repo counts the commits of a brief: name it with --brief")
        if a.brief:
            with open(a.brief, encoding="utf-8", newline=None) as fh:
                text = fh.read()
        found = Store(a.project).epic(a.epic)
    except (OSError, ValueError) as e:      # also what the store refuses, and GitHub away
        die("epic-goal: %s" % e)
    result = epic_goal(text, ticket_model.goal_lines(found["body"]), found, found["log"], a.window, a.threshold, a.budget,
                       a.retrieve_budget, a.retrieve_share)
    if a.repo:
        commits, count = bookkeeping_commits(a.repo, a.ref, a.brief), len(resolution_entries(found["log"]))
        result["bookkeeping"] = {"brief_commits": commits, "resolutions": count,
                                 "per_resolution": round(commits / count, 3) if count else None}
    print(json.dumps(result, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# lock — the primary-checkout lock (spec §4)
# ---------------------------------------------------------------------------

LOCK_STALE_SECONDS = 60 * 60
LOCK_POLL_SECONDS = 15
LOCK_TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _primary_toplevel(start):
    """The PRIMARY work tree's root, even when `start` is inside a linked worktree.

    `git rev-parse --show-toplevel` answers with whichever worktree the caller is in,
    so a run launched from a ticket worktree — `/notion-dev:work`'s stop path is one,
    and it prefixes its git calls with `-C $REPO_ROOT` precisely because its own cwd is
    not the primary — would resolve a lock directory of its own and take a *different*
    lock from the one a primary-launched writer takes, while both commit, reset and push
    the same primary checkout. `--git-common-dir` is shared by every worktree of a
    repository and sits at `<primary>/.git`, so its parent is the primary work tree.
    """
    try:
        p = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=start,
                           capture_output=True, text=True)
    except FileNotFoundError:
        return None
    if p.returncode != 0:
        return None
    common = p.stdout.strip()
    if not common:
        return None
    if not os.path.isabs(common):
        common = os.path.join(start, common)
    return os.path.dirname(os.path.normpath(common)) or None


def _lock_dir(a):
    root = a.root
    if not root:
        top = _primary_toplevel(os.getcwd()) or _git_toplevel(os.getcwd()) or os.getcwd()
        root = os.path.join(top, ".claude", "notion-dev", "locks")
    return os.path.join(root, "primary")


def _read_owner(d):
    kv = {}
    try:
        with open(os.path.join(d, "owner"), encoding="utf-8") as fh:
            for ln in fh:
                if ": " in ln:
                    k, v = ln.rstrip("\n").split(": ", 1)
                    kv[k] = v
    except OSError:
        pass
    return kv


def _owner_age(kv, d):
    """Seconds since the owner was written. A `since` that is missing or unparsable means
    the owner file is either still being written (fresh directory: wait, don't break) or an
    orphan left behind by a crash (old directory: eligible once 60 minutes have passed) — the
    directory's own mtime is what tells those two apart."""
    try:
        since = datetime.datetime.strptime(kv.get("since", ""), LOCK_TIME_FMT)
    except ValueError:
        try:
            return time.time() - os.stat(d).st_mtime
        except OSError:
            return 0
    return (datetime.datetime.utcnow() - since).total_seconds()


def _held_line(kv):
    return "held by %s (%s) since %s" % (kv.get("run", "?"), kv.get("section", "?"), kv.get("since", "?"))


def _write_owner(d, run, section):
    now = datetime.datetime.utcnow().strftime(LOCK_TIME_FMT)
    with open(os.path.join(d, "owner"), "w", encoding="utf-8") as fh:
        fh.write("run: %s\nsection: %s\nsince: %s\n" % (run, section, now))


def cmd_lock(a):
    d = _lock_dir(a)
    if a.op == "status":
        kv = _read_owner(d) if os.path.isdir(d) else {}
        print(_held_line(kv) if kv else "free")
        sys.exit(0)
    if a.op == "release":
        kv = _read_owner(d) if os.path.isdir(d) else {}
        if not kv:
            print("not held")
            sys.exit(1)
        if kv.get("run") != a.run:
            print("refused: " + _held_line(kv))
            sys.exit(1)
        # Release by rename, then verify — the same shape the stale break above uses, and for
        # the same reason. Once this run's own lock has aged past the stale threshold another
        # process may legitimately break it and take a fresh one at `d`; a release that read
        # the owner and then rmtree-d `d` would delete that new, valid lock and leave two
        # writers on the primary checkout with no mutual exclusion. Renaming is atomic, so
        # only one mover wins, and re-reading the owner of what was actually moved is what
        # proves we removed our own lock rather than someone's successor.
        tmp = d + ".release-%d-%d" % (os.getpid(), time.time_ns())
        try:
            os.rename(d, tmp)
        except FileNotFoundError:
            # Gone before we could move it: a breaker retired this run's lock as stale.
            # Never retry that — half a second later `d` may be the breaker's own fresh
            # lock, and moving a successor's directory aside is exactly how a release
            # turns into two writers with no mutual exclusion.
            print("not held")
            sys.exit(1)
        except PermissionError:
            # Windows only: another process still has a handle open inside the directory
            # (a sharing violation) — transient, not evidence the lock isn't held. Retry
            # once, but re-read the owner first: the retry window is long enough for a
            # breaker to retire this lock and a successor to take `d`, and the owner is
            # what proves the directory is still ours to move.
            time.sleep(0.5)
            if _read_owner(d).get("run") != a.run:
                print("not held")
                sys.exit(1)
            try:
                os.rename(d, tmp)
            except OSError:
                print("not held")
                sys.exit(1)
        moved = _read_owner(tmp)
        if moved.get("run") != a.run:
            try:
                os.rename(tmp, d)          # not ours after all: put the holder's lock back
                print("refused: " + _held_line(moved))
            except OSError:
                # `d` exists again, so someone took the lock while this one was parked.
                # Leave the parked copy where it is and say where: deleting it would
                # destroy a lock this run never owned, and an orphaned `.release-*`
                # directory is inert — `take` and `status` read only `d`.
                print("refused: " + _held_line(moved) + "; parked copy left at " + tmp)
            sys.exit(1)
        shutil.rmtree(tmp, ignore_errors=True)
        print("released")
        sys.exit(0)
    # take
    deadline = time.time() + a.wait
    while True:
        try:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            os.mkdir(d)
        except FileExistsError:
            pass
        else:
            try:
                _write_owner(d, a.run, a.section)
            except OSError:
                continue  # the directory vanished under a racing breaker; retry
            print("taken")
            sys.exit(0)
        kv = _read_owner(d)
        if kv.get("run") == a.run:
            print("reentrant")
            sys.exit(0)
        if _owner_age(kv, d) > LOCK_STALE_SECONDS:
            # Break by rename, then verify. Reading the owner and then rmtree-ing `d`
            # races with another process that already broke and re-acquired this same
            # lock in between: that read-then-delete would tear down the new, valid
            # lock instead of the stale one it looked at. Renaming is atomic, so only
            # one breaker can win it; re-checking the age of what we actually moved
            # confirms we broke what we meant to.
            tmp = d + ".stale-%d-%d" % (os.getpid(), time.time_ns())
            try:
                os.rename(d, tmp)          # only one breaker can win this
            except OSError:
                continue                   # someone else moved or removed it; loop and re-read
            moved = _read_owner(tmp)
            if _owner_age(moved, tmp) > LOCK_STALE_SECONDS:
                print("stale: run: %s" % moved.get("run", "?"))
                shutil.rmtree(tmp, ignore_errors=True)
                continue                   # loop takes the lock with mkdir on the next pass
            try:
                os.rename(tmp, d)          # we grabbed a live lock: put it back and keep waiting
            except OSError:
                # A new lock appeared at `d` meanwhile — a third process created it while we
                # held the live one under `tmp`. Documented residual race: accepted on one
                # machine with a handful of sessions. The holder we just discarded loses its
                # lock silently; its next `release` reports `refused`/`not held`.
                shutil.rmtree(tmp, ignore_errors=True)
        if time.time() >= deadline:
            print(_held_line(kv))
            sys.exit(1)
        time.sleep(LOCK_POLL_SECONDS)


# ---------------------------------------------------------------------------
# retrieve — the epic-root context call (1.0.1)
# ---------------------------------------------------------------------------

def _retrieve_report(status, documents=0, reachable=0, nbytes=0, cause=None):
    print(json.dumps({"status": status, "documents": documents, "reachable": reachable,
                      "bytes": nbytes, "cause": cause}))
    sys.exit({"ok": 0, "truncated": 0, "empty": 3, "unavailable": 2}[status])


def _retrieve_iwe(args, cwd):
    """One iwe call -> (returncode, stdout) or None when the binary cannot be spawned."""
    try:
        p = subprocess.run([_iwe_exe(), *args], cwd=cwd, capture_output=True, encoding="utf-8")
    except OSError:
        return None
    return p.returncode, p.stdout, p.stderr.strip()


def cmd_retrieve(a):
    """Epic-root retrieve from a temporary export of the bundle at --ref.

    Never `--lexical`: with iwe 0.19 a title sharing no word with the brief yields an empty
    seed set, so the call returned 0 bytes with exit 0 and the run silently had no epic
    context. The root is named with `-k` and reference expansion supplies the rest.
    Exit 0 ok/truncated (truncated keeps its text), 3 empty, 2 unavailable; stdout is one
    JSON line either way. Platform notes: git archive is read with tarfile (no external
    tar), output is written as LF UTF-8 bytes, every path is normalised to `/`.
    """
    project = os.path.abspath(a.project)
    cfg = load_config(os.path.join(project, DEFAULT_CONFIG_REL))
    kn = cfg.get("knowledge") if isinstance(cfg.get("knowledge"), dict) else {}
    kdir = (kn.get("dir") or "knowledge").replace(os.sep, "/").strip("/")
    tmp = tempfile.mkdtemp(prefix="notion-dev-retrieve-")
    try:
        try:
            g = subprocess.run(["git", "-C", project, "archive", "--format=tar", a.ref, kdir],
                               capture_output=True)
        except OSError as exc:
            _retrieve_report("unavailable", cause="git: %s" % exc)
        if g.returncode != 0:
            _retrieve_report("unavailable", cause="git archive %s %s failed: %s" % (
                a.ref, kdir, g.stderr.decode("utf-8", "replace").strip()))
        try:
            with tarfile.open(fileobj=io.BytesIO(g.stdout), mode="r:") as tf:
                for m in tf.getmembers():
                    name = m.name.replace("\\", "/")
                    if os.path.isabs(name) or ".." in name.split("/"):
                        _retrieve_report("unavailable", cause="unsafe path in archive: %s" % name)
                # Only regular files and directories are extracted: a symlink or hardlink in
                # the bundle is skipped (it must not fail the retrieve, least of all on
                # Windows, where symlinks cannot be created). `filter="data"` is added where
                # tarfile has it, which silences the 3.12 deprecation and survives 3.14's
                # changed default.
                kw = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}
                for m in tf.getmembers():
                    if not (m.isfile() or m.isdir()):
                        continue
                    m.name = m.name.replace("\\", "/")
                    tf.extract(m, tmp, **kw)
        except (tarfile.TarError, OSError) as exc:
            _retrieve_report("unavailable", cause="export failed: %s" % exc)
        bundle = os.path.join(tmp, *kdir.split("/"))
        if not os.path.isfile(os.path.join(bundle, *(a.root + ".md").split("/"))):
            _retrieve_report("empty", cause="%s is not in %s at %s" % (a.root, kdir, a.ref))
        base = ["retrieve", "-k", a.root, "--expand-references", "1", "--filter", "status: stable",
                "--backlinks", "false", "-e", "index", "-e", "log"]
        # `--filter` narrows the seed only: reference expansion pulls a retired concept back in.
        # It is removed from this temporary export, not excluded with `-e`: one flag per retired
        # concept outgrows cmd.exe's line limit behind npm's `iwe.cmd` on Windows.
        retired = _retrieve_iwe(["find", "--filter", "status: {$in: [deprecated, draft]}", "-f", "keys"], bundle)
        if retired is None:
            _retrieve_report("unavailable", cause="iwe is not on PATH")
        if retired[0] != 0:
            _retrieve_report("unavailable", cause="iwe find failed (exit %d): %s" % (retired[0], retired[2]))
        for key in retired[1].replace("\r", "").split("\n"):
            path = os.path.join(bundle, *(key.strip() + ".md").split("/"))
            if key.strip() and key.strip() != a.root and os.path.isfile(path):
                os.remove(path)
        calls = {}
        for label, extra in (("text", ["--max-tokens", str(a.budget), "-f", "markdown"]),
                             ("kept", ["--max-tokens", str(a.budget), "-f", "keys"]),
                             ("all", ["--max-tokens", "0", "-f", "keys"])):
            r = _retrieve_iwe(base + extra, bundle)
            if r is None:
                _retrieve_report("unavailable", cause="iwe is not on PATH")
            if r[0] != 0:
                _retrieve_report("unavailable", cause="iwe %s failed (exit %d): %s" % (
                    " ".join(base + extra), r[0], r[2]))
            calls[label] = r[1]
        text = calls["text"].replace("\r\n", "\n")
        if not text.strip():
            _retrieve_report("empty", cause="iwe returned no documents for %s" % a.root)
        keys = lambda out: [k for k in out.replace("\r", "").split("\n") if k.strip()]
        documents, reachable = len(keys(calls["kept"])), len(keys(calls["all"]))
        if a.keys:   # `workflow.py knowledge-commit` compares these across a capture
            with open(a.keys, "w", encoding="utf-8", newline="\n") as f:
                json.dump({"kept": keys(calls["kept"]), "reachable": keys(calls["all"])}, f)
        data = text.encode("utf-8")
        with open(a.output, "wb") as f:
            f.write(data)
        if documents < reachable:
            _retrieve_report("truncated", documents, reachable, len(data),
                             "budget %d kept %d of %d documents" % (a.budget, documents, reachable))
        _retrieve_report("ok", documents, reachable, len(data))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    # On Windows Python translates "\n" to "\r\n" and writes a redirected stdout in the locale's code page:
    # callers read our output as UTF-8 with LF. stdout stays strict. stderr degrades instead of raising: a
    # finding can quote a file name that did not decode.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n", encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(newline="\n", encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="knowledge.py")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser(
        "check", help="check the bundle against the shipped OKF schemas and this script's rules")
    p_check.add_argument("--dir", default=None,
                         help="bundle root (default: knowledge.dir from --config, else knowledge)")
    p_check.add_argument("--plugin-root", default=None,
                         help="the notion-dev plugin directory the .iwe/ copy is compared against "
                              "(default: this script's own plugin)")
    p_check.add_argument("--extra-types", default=None,
                         help="comma-separated client type directories to accept beyond the "
                              "canonical set (default: knowledge.extraTypes from --config)")
    p_check.add_argument("--warn-bytes", type=int, default=None,
                         help="per-concept size above which check warns, never fails "
                              "(default: knowledge.warnBytes from --config, else 8192)")
    p_check.add_argument("--config", default=None,
                         help="notion-dev config to read dir/extraTypes/warnBytes from "
                              "(default: .claude/notion-dev.config.json at the git top level)")
    p_check.set_defaults(func=cmd_check)

    p_touched = sub.add_parser(
        "touched", help="list stable concepts whose applies_to globs the given commit touched")
    p_touched.add_argument("sha", help="the merge commit to intersect against")
    p_touched.add_argument("--dir", default="knowledge", help="bundle root (default: knowledge)")
    p_touched.set_defaults(func=cmd_touched)

    p_migrate = sub.add_parser(
        "migrate", help="move an existing client bundle onto this schema (spec §7 steps 2-7)")
    p_migrate.add_argument("--apply", action="store_true",
                           help="write the changes; without it the diff is printed and "
                                "nothing is written")
    p_migrate.add_argument("--dir", default="knowledge", help="bundle root (default: knowledge)")
    p_migrate.add_argument("--config", default=None,
                           help="path to .claude/notion-dev.config.json — step 6 rewrites it")
    p_migrate.add_argument("--plugin-root", default=None,
                           help="the notion-dev plugin directory the .iwe/ files are copied from "
                                "(default: this script's own plugin)")
    p_migrate.add_argument("--warn-bytes", type=int, default=None,
                           help="warnBytes for the post-apply check "
                                "(default: knowledge.warnBytes from --config, else 8192)")
    p_migrate.set_defaults(func=cmd_migrate)

    p_goal = sub.add_parser("epic-goal", help="goal-based closure, follow-up rate, generation and release ledger of an epic")
    p_goal.add_argument("--epic", required=True, help="the epic: its goal, tickets and log are read from GitHub")
    p_goal.add_argument("--project", default=".")
    p_goal.add_argument("--brief", help="its brief: sign-offs, a pending re-scope and the size come from here")
    p_goal.add_argument("--window", type=int, default=3, help="resolutions in the follow-up rate (convergence.rateWindow)")
    p_goal.add_argument("--threshold", type=float, default=1.0, help="rate above which to re-scope (convergence.rateThreshold)")
    p_goal.add_argument("--budget", type=int, default=BRIEF_BUDGET, help="brief line budget (convergence.briefBudget)")
    p_goal.add_argument("--retrieve-budget", type=int, default=RETRIEVE_BUDGET, help="knowledge.retrieveBudget (tokens)")
    p_goal.add_argument("--retrieve-share", type=float, default=BRIEF_RETRIEVE_SHARE,
                        help="share of the retrieve budget the brief may use (convergence.briefRetrieveShare)")
    p_goal.add_argument("--repo", help="count brief commits in this repository (bookkeeping per resolution)")
    p_goal.add_argument("--ref", default="HEAD", help="branch that carries the brief (git.prTargetBranch or git.baseBranch)")
    p_goal.set_defaults(func=cmd_epic_goal)

    p_plan = sub.add_parser("brief-plan-out", help="print a brief's goal and \"Done when\" list, which GitHub holds now")
    p_plan.add_argument("--brief", required=True)
    p_plan.add_argument("--write", action="store_true", help="also take them, `## Next` and the status line out of the brief")
    p_plan.set_defaults(func=cmd_brief_plan_out)

    p_lock = sub.add_parser("lock", help="the primary-checkout lock (spec §4)")
    lock_sub = p_lock.add_subparsers(dest="op", required=True)
    p_take = lock_sub.add_parser("take")
    p_take.add_argument("--run", required=True)
    p_take.add_argument("--section", required=True)
    p_take.add_argument("--wait", type=int, default=600, help="seconds to wait (default 600)")
    p_rel = lock_sub.add_parser("release")
    p_rel.add_argument("--run", required=True)
    p_stat = lock_sub.add_parser("status")
    for p in (p_take, p_rel, p_stat):
        p.add_argument("--root", default=None, help="locks directory (default: <git toplevel>/.claude/notion-dev/locks)")
        p.set_defaults(func=cmd_lock)

    p_retr = sub.add_parser(
        "retrieve", help="epic-root knowledge retrieve from a temporary export at --ref (never --lexical)")
    p_retr.add_argument("--project", required=True, help="the git repository holding the bundle")
    p_retr.add_argument("--ref", required=True, help="git ref to export, e.g. origin/<epicBranch>")
    p_retr.add_argument("--root", required=True, help="epic root key, e.g. epic/<KEY>-<n>-<slug>")
    p_retr.add_argument("--budget", type=int, default=RETRIEVE_BUDGET, help="knowledge.retrieveBudget (tokens)")
    p_retr.add_argument("--output", required=True, help="file the retrieved markdown is written to")
    p_retr.add_argument("--keys", help="also write the kept and reachable document keys, as JSON")
    p_retr.set_defaults(func=cmd_retrieve)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
