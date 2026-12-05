"""Fixture-only CLI: run workflow.py with retired runtime schemas accepted.

The shipped CLI refuses schema 1-4 states (test_legacy_refusals pins that). A few CLI tests
still drive mechanics through the schema 2-4 fixtures; they launch through this wrapper,
the subprocess counterpart of test_runtime.accept_retired_schemas. Usage:
    python retired_schema_cli.py <path/to/workflow.py> <workflow args...>
"""
from pathlib import Path
import runpy
import sys

script = Path(sys.argv[1]).resolve()
if script.name != "workflow.py":
    sys.exit("retired_schema_cli wraps workflow.py only")
sys.path.insert(0, str(script.parent))
import runtime  # noqa: E402  -- the module workflow.py will import by name

runtime.SCHEMAS = (*runtime.RETIRED_SCHEMAS, runtime.SCHEMA)
sys.argv = [str(script)] + sys.argv[2:]
runpy.run_path(str(script), run_name="__main__")
