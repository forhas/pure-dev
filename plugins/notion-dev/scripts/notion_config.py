#!/usr/bin/env python3
"""ticket-system's configuration resolution (spec §5.10): one call, the resolved config as JSON.

Reads `ticketSystem` from the PRIMARY checkout's `.claude/notion-dev.config.json` (from any
worktree) and applies the defaults below (PROPERTIES, STATUS_MAP, TYPE_MAP): every configured
property name, `statusMap` and `typeMap` with missing keys filled, and the resolved set
(`implemented`, `done`, `cancelled`). With `--schema <file>` (the live data source's schema as
fetched: `{"properties": {...}}`, `{"schema": {...}}` or the bare name -> property map, each value a
type name or an object with `type`) it adds the title property and, per config key, whether the
live property is present, its type, whether it is usable, and the issue-log signature an unusable
one records. Which operation records it, and when, stays with ticket-system's references;
`references/config.md` says how to read this output and keeps the rules this call cannot apply.
"""
import argparse
import json
from pathlib import Path
import re
import sys

from migrate import require_current
from runtime import Invalid, require

PROPERTIES = (("idProperty", "ID"), ("statusProperty", "Status"), ("typeProperty", "Type"), ("prProperty", "PR"),
              ("assigneeProperty", "Assignee"), ("epicProperty", "Epic"), ("phaseProperty", "Phase"),
              ("stepProperty", "Step"), ("creationDateProperty", "Creation Date"),
              ("parentTaskProperty", "Parent task"), ("epicMarkerProperty", "Is Epic"))
USABLE_TYPES = {"idProperty": {"number", "unique_id"}, "statusProperty": {"status", "select"},
                "typeProperty": {"select", "multi_select"}, "prProperty": {"url"}, "assigneeProperty": {"people"},
                "epicProperty": {"select"}, "phaseProperty": {"select"}, "stepProperty": {"number"},
                "creationDateProperty": {"date", "created_time"}, "parentTaskProperty": {"relation"},
                "epicMarkerProperty": {"checkbox"}}
STATUS_MAP = (("inProgress", "In Progress"), ("implemented", "Implemented"), ("done", "Done"), ("cancelled", "Cancelled"))
TYPE_MAP = (("feature", "Feature"), ("bug", "Bug"), ("improvement", "Improvement"), ("research", "Research"),
            ("internal", "Internal"))
RESOLVED = ("implemented", "done", "cancelled")


def identity(value):
    """An id or `collection://` URL reduced to comparable form."""
    text = str(value or "").strip().lower()
    text = text[len("collection://"):] if text.startswith("collection://") else text
    return re.sub(r"[^0-9a-z]", "", text.split("?")[0].rstrip("/").split("/")[-1])


TARGET_KINDS = {"data_source_id": "dataSourceId", "dataSourceId": "dataSourceId", "dataSourceUrl": "dataSourceId",
                "data_source_url": "dataSourceId", "database_id": "databaseId", "databaseId": "databaseId"}


def relation_targets(spec):
    """{config key of the id kind: {ids}} the relation names: a data source or a database."""
    found = {}
    for holder in (spec, spec.get("relation") if isinstance(spec.get("relation"), dict) else {}):
        for key, kind in TARGET_KINDS.items():
            if holder.get(key):
                found.setdefault(kind, set()).add(identity(holder[key]))
    return found


def self_referential(ticket_system, spec):
    """True/False when the relation's target can be compared with an id of the same kind in the
    config; None (unknown) when the schema names no target, or only a kind the config lacks."""
    comparable = [(identity(ticket_system.get(kind)), ids) for kind, ids in relation_targets(spec).items()
                  if identity(ticket_system.get(kind))]
    return any(own in ids for own, ids in comparable) if comparable else None


def live_properties(schema):
    for key in ("properties", "schema"):
        if isinstance(schema.get(key), dict):
            schema = schema[key]
            break
    require(isinstance(schema, dict), "--schema must hold a property map")
    return {name: (spec if isinstance(spec, dict) else {"type": spec}) for name, spec in schema.items()}


def usability(ticket_system, names, schema):
    live = live_properties(schema)
    titles = [name for name, spec in live.items() if spec.get("type") == "title"]
    require(len(titles) == 1, "the live schema has " + str(len(titles)) + " title properties; Notion has exactly one")
    result = {}
    for key, name in names.items():
        spec = live.get(name)
        kind = spec.get("type") if spec else None
        entry = {"name": name, "state": "absent" if spec is None else
                 "present" if kind in USABLE_TYPES[key] else "wrong-type", "type": kind}
        usable = entry["state"] == "present"
        if key == "parentTaskProperty" and usable:
            entry["self_referential"] = self_referential(ticket_system, spec)
            usable = entry["self_referential"]          # None: unknown, never a guessed wrong-type
            if usable is False:
                entry["state"] = "wrong-type"
        entry["usable"] = usable
        if usable is False:
            entry["signature"] = ("missing-property:" if entry["state"] == "absent" else "wrong-type:") + key
        result[key] = entry
    return titles[0], result


def resolve(project, schema_file=None):
    from workflow import primary
    path = primary(project) / ".claude" / "notion-dev.config.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Invalid(str(path) + " is missing; run /notion-dev:init")
    require_current(config)
    ticket_system = config.get("ticketSystem") if isinstance(config, dict) else None
    require(isinstance(ticket_system, dict) and ticket_system.get("databaseId"),
            "ticketSystem.databaseId is missing from " + str(path) + "; run /notion-dev:init")
    names = {key: ticket_system.get(key) or default for key, default in PROPERTIES}
    status_map = dict(STATUS_MAP, **(ticket_system.get("statusMap") or {}))
    type_map = dict(TYPE_MAP, **(ticket_system.get("typeMap") or {}))
    result = {"config": str(path), "databaseId": ticket_system["databaseId"],
              "dataSourceId": ticket_system.get("dataSourceId"), "properties": names,
              "statusMap": status_map, "typeMap": type_map,
              "resolvedSet": [status_map[key] for key in RESOLVED],
              "staticProperties": ticket_system.get("staticProperties") or {},
              "scopeProperties": ticket_system.get("scopeProperties") or {},
              "defaultAssignee": ticket_system.get("defaultAssignee"), "warnings": []}
    # Before 3.0.0 `staticProperties` also pinned the project. A config that never decided gets told.
    if result["staticProperties"] and "scopeProperties" not in ticket_system:
        result["warnings"].append(
            "staticProperties no longer scopes this project (3.0.0): move a project pin to "
            "ticketSystem.scopeProperties, or set scopeProperties to {} (/notion-dev:init)")
    if schema_file:
        schema = json.loads(Path(schema_file).read_text(encoding="utf-8"))
        require(isinstance(schema, dict), "--schema must be a JSON object")
        result["title"], result["schema"] = usability(ticket_system, names, schema)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("resolve", help="the resolved ticketSystem config; with --schema, each property's usability")
    p.add_argument("--project", default=".")
    p.add_argument("--schema", help="the live data source schema, saved as JSON outside the working tree")
    args = parser.parse_args()
    print(json.dumps(resolve(args.project, args.schema), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    try:
        sys.exit(main())
    except (Invalid, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
