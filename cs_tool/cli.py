import json
import os
import sys
import time
import traceback

from cs_tool import hook, store


def run_hook() -> int:
    """Never fail a session: log and exit 0."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        out = hook.handle(payload, dict(os.environ))
        if out:
            sys.stdout.write(out)
    except Exception:
        try:
            store.home().mkdir(parents=True, exist_ok=True)
            with open(store.home() / "errors.log", "a", encoding="utf-8") as log:
                log.write("%s %s\n" % (time.strftime("%F %T"), traceback.format_exc()))
        except OSError:
            pass
    return 0


def main(argv) -> int:
    if argv[:1] == ["hook"]:
        return run_hook()
    print("unknown command", file=sys.stderr)
    return 2
