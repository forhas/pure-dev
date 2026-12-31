"""Close sessions and notes, and hand what a closed one knew to the session that goes on."""
from cs_tool import importer, store, topics

MAX_CHARS = 60000


def transcript(sid) -> str:
    """What was said in the session, newest 60,000 characters. Empty when Claude Code no longer has it."""
    for path in sorted((store.config_dir() / "projects").glob("*/%s.jsonl" % sid)):
        try:
            said = importer.turns(path)
        except OSError:
            continue
        return "\n\n".join("[%s]\n%s" % turn for turn in said)[-MAX_CHARS:]
    return ""


def source_text(rec) -> str:
    if rec["kind"] == "note":
        return rec["first_prompt"]
    return transcript(rec["id"]) or "\n".join(filter(None, [
        rec["topic"], rec["action"], *rec["later"], rec["context"], ", ".join(rec["refs"])]))


def close(ids, into=None, facts=None):
    """Close records. With `into`, first give that session the facts of each ({id: [text]}).

    Raises ValueError, and closes nothing, when a record or the target is not there any more."""
    records = [store.load(i) for i in ids]
    if not all(records):
        raise ValueError("no such session")
    if into is not None:
        if into in ids:
            raise ValueError("a session cannot be merged into itself")
        entries = [{"from": r["id"], "title": topics.view(r, None)["title"], "facts": list((facts or {}).get(r["id"], []))}
                   for r in records]
        # What a closing session was given and no prompt has taken yet goes along.
        entries = [dict(c, via=r["id"]) for r in records for c in r["carry"]] + entries

        def give(rec):
            if not rec or rec["kind"] != "session" or rec["state"] != "open":
                raise ValueError("the session to go on in is closed")
            rest = [c for c in rec["carry"] if not _of(c, ids)]
            return dict(rec, carry=rest + [e for e in entries if e.get("facts")])

        store.update(into, give)
    for i in ids:
        store.change(i, state="done")


def _of(entry, ids) -> bool:
    return entry.get("from") in ids or entry.get("via") in ids


def reopen(ids):
    """Undo of close. Details that no prompt has taken yet are taken back."""
    for i in ids:
        store.change(i, state="open")
    for rec in store.all_records()[0]:
        if any(_of(c, ids) for c in rec["carry"]):
            store.update(rec["id"], lambda cur: cur and dict(cur, carry=[c for c in cur["carry"] if not _of(c, ids)]))
